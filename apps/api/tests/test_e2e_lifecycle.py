"""Resource and money contracts of the instance, service and subscription lifecycles."""

from decimal import Decimal

from sqlalchemy import select

from app.core.config import get_settings
from app.core.k8s.base import (
    IP_POOL_ANNOTATION,
    PUBIP_DESIRED_CONFIGMAP,
    PUBIP_NAMESPACE,
    pubip_object_name,
)
from app.core.k8s.kube import CILIUM_NETWORK_POLICY, CONFIG_MAP
from app.modules.billing.models import BalanceLedger
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import (
    IMAGE_PYTORCH,
    admin_headers,
    backdate_running_event,
    create_test_sku,
    drain,
    funded_user,
    gen_ed25519_key,
    seed_node_spec,
    set_platform_setting,
)


async def test_full_lifecycle_drill(client, sm, fake, ceph):
    phone = "u13411112222@test.local"
    await client.post(
        "/api/v1/auth/verification-code",
        json={"handle": phone, "purpose": "register"},
    )
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": phone, "email_code": "123456", "accept_terms": True},
    )
    assert reg.status_code == 201
    h = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    user_id = reg.json()["user"]["id"]

    order = (
        await client.post(
            "/api/v1/wallet/recharges", json={"amount": "200.00", "channel": "mock"}, headers=h
        )
    ).json()
    await client.post(
        "/api/v1/webhooks/mock",
        json={"order_no": order["order_no"], "amount": "200.00"},
    )
    assert (await client.get("/api/v1/wallet", headers=h)).json()["balance"] == "200.00"

    key = (
        await client.post(
            "/api/v1/ssh-keys",
            json={"name": "drill", "public_key": gen_ed25519_key()},
            headers=h,
        )
    ).json()
    disk = (
        await client.post("/api/v1/disks", json={"name": "drill-data", "size_gb": 100}, headers=h)
    ).json()
    await drain(sm)

    sku_id = await create_test_sku(sm)
    await seed_node_spec(sm)
    market = (await client.get("/api/v1/skus")).json()
    assert any(s["id"] == sku_id and s["available_count"] > 0 for s in market)

    inst = (
        await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key["id"]],
            },
            headers={**h, "Idempotency-Key": "drill-1"},
        )
    ).json()
    uuid = inst["uuid"]
    assert inst["status"] == "creating"

    await drain(sm)
    pod = fake.pods[(f"tenant-{user_id}", uuid)]
    assert "JUPYTER_TOKEN" not in pod.spec.env
    assert fake.instance_secrets[(f"tenant-{user_id}", uuid)]["JUPYTER_TOKEN"]
    assert pod.spec.image_pull_secret is None and f"tenant-{user_id}" not in fake.pull_secrets
    fake.mark_ready(f"tenant-{user_id}", uuid)
    await reconcile_once(sm)
    inst = (await client.get(f"/api/v1/instances/{uuid}", headers=h)).json()
    assert inst["status"] == "running"

    access = (await client.get(f"/api/v1/instances/{uuid}/access", headers=h)).json()
    assert (
        access["ssh_command"].startswith("ssh root@")
        and str(access["ssh_port"]) in access["ssh_command"]
    )
    assert access["jupyter_url"].startswith("https://")
    assert "/superdl-bootstrap?" in access["jupyter_url"]
    assert "token=" not in access["jupyter_url"]
    pod_spec = fake.pods[(f"tenant-{user_id}", uuid)].spec
    assert pod_spec.gpu_resources["nvidia.com/gpucores"] == "50"
    assert pod_spec.host_users is False
    assert pod_spec.system_disk_pvc == f"{uuid}-root"
    assert [(m.pvc_name, m.mount_path) for m in pod_spec.extra_mounts] == [
        (f"disk-{disk['uuid']}", "/data")
    ]

    expected_secs = await backdate_running_event(sm, uuid, 30)
    await client.post(f"/api/v1/instances/{uuid}/stop", headers=h)
    await drain(sm)
    await reconcile_once(sm)
    assert (await client.get(f"/api/v1/instances/{uuid}", headers=h)).json()["status"] == "stopped"

    bills = (await client.get("/api/v1/bills/hourly", headers=h)).json()["items"]
    assert len(bills) == 1
    assert expected_secs - 2 <= bills[0]["seconds_used"] <= expected_secs + 15

    events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=h)).json()["items"]
    chain = [(e["from_status"], e["to_status"]) for e in reversed(events)]
    assert chain[0] == (None, "creating")
    assert ("creating", "running") in chain
    assert ("running", "stopping") in chain
    assert ("stopping", "stopped") in chain

    await client.delete(f"/api/v1/instances/{uuid}", headers=h)
    await drain(sm)
    await reconcile_once(sm)
    events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=h)).json()["items"]
    assert events[0]["to_status"] == "released"

    disks = (await client.get("/api/v1/disks", headers=h)).json()
    assert disks[0]["status"] == "active" and disks[0]["mounted_by"] == []
    await drain(sm)
    assert f"u{user_id}-sys-{uuid}" in ceph.removed

    wallet = (await client.get("/api/v1/wallet", headers=h)).json()
    async with sm() as session:
        entries = (
            (
                await session.execute(
                    select(BalanceLedger)
                    .where(BalanceLedger.user_id == user_id)
                    .order_by(BalanceLedger.id)
                )
            )
            .scalars()
            .all()
        )
    running_total = Decimal("0.00")
    for e in entries:
        running_total += e.amount
        assert e.balance_after == running_total
    consumed = -sum((e.amount for e in entries if e.type == "consume"), Decimal("0.00"))
    assert Decimal(wallet["balance"]) == Decimal("200.00") - consumed
    assert consumed == Decimal(bills[0]["amount"])


async def test_pull_secret_managed_per_tenant_when_registry_configured(client, sm, fake):
    """With a Harbor robot configured: the pull-credential Secret is managed in the tenant ns by
    fingerprint and referenced through imagePullSecrets;
    changing the secret changes the fingerprint."""
    from app.core.platform_config import set_platform_settings
    from app.core.registry import PULL_SECRET_NAME, pull_secret_fingerprint

    async with sm() as session:
        await set_platform_settings(
            session,
            {
                "registry_host": "harbor.example.com",
                "registry_robot_name": "robot$superdl+pull",
                "registry_robot_secret": "s3cret-one",
            },
            updated_by=None,
        )
        await session.commit()
    headers, user_id, key_id = await funded_user(client, sm, "u13411113333@test.local")
    sku_id = await create_test_sku(sm)
    await seed_node_spec(sm)
    resp = await client.post(
        "/api/v1/instances",
        json={
            "sku_id": sku_id,
            "image_ref": "harbor.example.com/superdl/pytorch:2.9.0-cu128",
            "ssh_key_ids": [key_id],
        },
        headers=headers,
    )
    assert resp.status_code == 202, resp.text
    uuid = resp.json()["uuid"]
    await drain(sm)
    ns = f"tenant-{user_id}"
    assert fake.pods[(ns, uuid)].spec.image_pull_secret == PULL_SECRET_NAME
    assert fake.pull_secrets[ns] == pull_secret_fingerprint(
        "harbor.example.com", "robot$superdl+pull", "s3cret-one"
    )
    assert fake.pull_secrets[ns] != pull_secret_fingerprint(
        "harbor.example.com", "robot$superdl+pull", "rotated"
    )


async def test_service_container_drill(client, sm, fake):
    """Endpoint auth, resource isolation and the money ledger stay consistent through the service
    lifecycle."""
    phone = "u13411113333@test.local"
    await client.post(
        "/api/v1/auth/verification-code", json={"handle": phone, "purpose": "register"}
    )
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": phone, "email_code": "123456", "accept_terms": True},
    )
    h = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    user_id = reg.json()["user"]["id"]

    order = (
        await client.post(
            "/api/v1/wallet/recharges", json={"amount": "200.00", "channel": "mock"}, headers=h
        )
    ).json()
    await client.post(
        "/api/v1/webhooks/mock", json={"order_no": order["order_no"], "amount": "200.00"}
    )

    sku_id = await create_test_sku(sm)
    await seed_node_spec(sm)

    svc = (
        await client.post(
            "/api/v1/services",
            json={
                "sku_id": sku_id,
                "image_ref": "registry.superdl.local/vllm:v0.6.3",
                "ssh_key_ids": [],
                "name": "drill",
                "container_command": ["python"],
                "container_args": ["-m", "vllm.entrypoints.openai.api_server"],
                "env": {"MAX_MODEL_LEN": "8192", "HF_TOKEN": "hf_drill_secret"},
                "env_secret_keys": ["HF_TOKEN"],
                "service_port": 8000,
                "health_path": "/health",
            },
            headers=h,
        )
    ).json()
    slug = svc["slug"]
    uuid = svc["current_instance"]["uuid"]
    assert svc["status"] == "deploying"
    await drain(sm)
    fake.mark_ready(f"tenant-{user_id}", uuid)
    await reconcile_once(sm)
    svc = (await client.get(f"/api/v1/services/{slug}", headers=h)).json()
    assert svc["status"] == "running" and svc["ready"] is True

    async with sm() as session:
        instance = (
            await session.execute(select(Instance).where(Instance.uuid == uuid))
        ).scalar_one()
        assert instance.node_ports == {}

    pod_spec = fake.pods[(f"tenant-{user_id}", uuid)].spec
    assert "hf_drill_secret" not in str(pod_spec.env)
    assert pod_spec.secret_env["HF_TOKEN"] == "hf_drill_secret"
    assert pod_spec.env["MAX_MODEL_LEN"] == "8192"
    assert pod_spec.restart_policy == "Always"
    assert pod_spec.service_port == 8000 and pod_spec.with_ssh is False

    listed = (await client.get("/api/v1/instances", headers=h)).json()["items"]
    assert [i["uuid"] for i in listed] == []
    assert (await client.get(f"/api/v1/instances/{uuid}", headers=h)).status_code == 200

    assert svc["url"].endswith(f"{slug}.{get_settings().instance_domain_suffix}")
    assert svc["require_api_key"] is True
    assert svc["container"]["env"] == {"MAX_MODEL_LEN": "8192"}
    assert svc["container"]["env_secret_keys"] == ["HF_TOKEN"]

    created = (
        await client.post(f"/api/v1/services/{slug}/api-keys", json={"name": "drill"}, headers=h)
    ).json()
    plain = created["key"]
    assert plain.startswith("sk-")
    listed_keys = (await client.get(f"/api/v1/services/{slug}/api-keys", headers=h)).json()
    assert plain not in str(listed_keys)

    auth_url = "/api/internal/v1/endpoint-auth"
    host = {"host": f"{slug}.{get_settings().instance_domain_suffix}"}
    ok = await client.post(auth_url, headers={**host, "authorization": f"Bearer {plain}"})
    assert ok.status_code == 200
    assert ok.headers["x-superdl-endpoint"] == slug
    assert ok.headers["x-superdl-key-id"] == str(created["id"])

    rollout = (
        await client.post(
            f"/api/v1/services/{slug}/revisions",
            json={
                "sku_id": sku_id,
                "image_ref": "registry.superdl.local/vllm:v0.7.0",
                "ssh_key_ids": [],
                "env": {"MAX_MODEL_LEN": "16384"},
                "env_secret_keep": ["HF_TOKEN"],
                "service_port": 8000,
                "health_path": "/health",
            },
            headers=h,
        )
    ).json()
    assert rollout["status"] == "deploying" and rollout["revision"] == 2
    uuid_v2 = rollout["rollout_instance"]["uuid"]
    await drain(sm)
    fake.finish_delete(f"tenant-{user_id}", uuid)
    fake.mark_ready(f"tenant-{user_id}", uuid_v2)
    await reconcile_once(sm)
    await drain(sm)
    await reconcile_once(sm)
    svc = (await client.get(f"/api/v1/services/{slug}", headers=h)).json()
    assert svc["status"] == "running" and svc["current_instance"]["uuid"] == uuid_v2
    assert svc["container"]["image_ref"] == "registry.superdl.local/vllm:v0.7.0"
    assert svc["container"]["env"] == {"MAX_MODEL_LEN": "16384"}
    assert (
        fake.pods[(f"tenant-{user_id}", uuid_v2)].spec.secret_env["HF_TOKEN"] == "hf_drill_secret"
    )
    assert (await client.get(f"/api/v1/instances/{uuid}", headers=h)).json()["status"] == "released"
    assert (
        await client.post(auth_url, headers={**host, "authorization": f"Bearer {plain}"})
    ).status_code == 200
    uuid = uuid_v2

    assert (
        await client.delete(f"/api/v1/services/{slug}/api-keys/{created['id']}", headers=h)
    ).status_code == 200
    denied = await client.post(auth_url, headers={**host, "authorization": f"Bearer {plain}"})
    assert denied.status_code == 401
    assert denied.json()["code"] == "API_KEY_INVALID"

    stopped = await client.post(f"/api/v1/services/{slug}/stop", headers=h)
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["status"] == "stopping"
    await drain(sm)
    fake.finish_delete(f"tenant-{user_id}", uuid)
    await reconcile_once(sm)
    svc = (await client.get(f"/api/v1/services/{slug}", headers=h)).json()
    assert svc["status"] == "stopped" and svc["desired_state"] == "stopped"

    deleted = await client.delete(f"/api/v1/services/{slug}", headers=h)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["status"] == "releasing"
    await drain(sm)
    await reconcile_once(sm)
    svc = (await client.get(f"/api/v1/services/{slug}", headers=h)).json()
    assert svc["status"] == "released" and svc["released_at"] is not None
    assert (await client.get("/api/v1/services", headers=h)).json()["items"] == []

    async with sm() as session:
        entries = list(
            (
                await session.execute(
                    select(BalanceLedger)
                    .where(BalanceLedger.user_id == user_id)
                    .order_by(BalanceLedger.id)
                )
            ).scalars()
        )
    running = Decimal("0.00")
    for e in entries:
        running += e.amount
        assert e.balance_after == running
    balance = Decimal((await client.get("/api/v1/wallet", headers=h)).json()["balance"])
    assert running == balance


async def test_subscription_drill(client, sm, fake):
    """A subscription instance stops and is reclaimed on expiry without duplicate hourly bills."""
    from datetime import timedelta

    from sqlalchemy import update

    from app.core.timeutil import now_utc
    from app.modules.billing.models import BillHourly, Subscription
    from app.modules.billing.patrol import balance_patrol
    from app.modules.billing.subscriptions import subscription_patrol
    from app.modules.orchestrator.models import Instance

    phone = "u13411113333@test.local"
    await client.post(
        "/api/v1/auth/verification-code", json={"handle": phone, "purpose": "register"}
    )
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": phone, "email_code": "123456", "accept_terms": True},
    )
    h = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    user_id = reg.json()["user"]["id"]
    order = (
        await client.post(
            "/api/v1/wallet/recharges", json={"amount": "3000.00", "channel": "mock"}, headers=h
        )
    ).json()
    await client.post(
        "/api/v1/webhooks/mock", json={"order_no": order["order_no"], "amount": "3000.00"}
    )
    assert Decimal((await client.get("/api/v1/wallet", headers=h)).json()["balance"]) == Decimal(
        "3000.00"
    )

    key = await client.post(
        "/api/v1/ssh-keys", json={"name": "k", "public_key": gen_ed25519_key()}, headers=h
    )
    sku_id = await create_test_sku(
        sm,
        gpu_cores_pct=100,
        vcpu=16,
        mem_gb=64,
        tier="dedicated",
        gpu_model="RTX4090",
        vram_gb=24,
        price_hourly=Decimal("3.9900"),
    )
    await seed_node_spec(sm, node_name="node-sub", pool="kata")
    resp = await client.post(
        "/api/v1/instances",
        json={
            "sku_id": sku_id,
            "gpu_count": 1,
            "image_ref": IMAGE_PYTORCH,
            "ssh_key_ids": [key.json()["id"]],
            "market": "subscription",
            "period": "month",
            "period_count": 1,
        },
        headers=h,
    )
    assert resp.status_code == 202, resp.text
    uuid = resp.json()["uuid"]
    assert Decimal((await client.get("/api/v1/wallet", headers=h)).json()["balance"]) == Decimal(
        "701.76"
    )

    await drain(sm)
    fake.mark_ready(f"tenant-{user_id}", uuid)
    await reconcile_once(sm)
    item = next(
        i
        for i in (await client.get("/api/v1/instances", headers=h)).json()["items"]
        if i["uuid"] == uuid
    )
    assert item["status"] == "running"
    assert item["market"] == "subscription"
    assert item["subscription"]["period"] == "month"

    async with sm() as session:
        await session.execute(
            update(Subscription)
            .where(Subscription.user_id == user_id)
            .values(expires_at=now_utc() - timedelta(minutes=1))
        )
        await session.commit()
    assert (await subscription_patrol(sm))["stopped"] == 1
    await drain(sm)
    await reconcile_once(sm)
    assert (await subscription_patrol(sm))["frozen"] == 1

    async with sm() as session:
        inst = (await session.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
        assert inst.status == "frozen" and inst.frozen_deadline is not None
        await session.execute(
            update(Instance)
            .where(Instance.id == inst.id)
            .values(frozen_deadline=now_utc() - timedelta(minutes=1))
        )
        await session.commit()
        instance_id = inst.id
    await balance_patrol(sm)
    await drain(sm)
    await reconcile_once(sm)
    events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=h)).json()["items"]
    assert events[0]["to_status"] == "released"
    chain = [(e["from_status"], e["to_status"]) for e in reversed(events)]
    assert ("running", "stopping") in chain
    assert ("stopped", "frozen") in chain
    assert ("frozen", "releasing") in chain

    async with sm() as session:
        bills = (
            (await session.execute(select(BillHourly).where(BillHourly.instance_id == instance_id)))
            .scalars()
            .all()
        )
    assert bills == []

    async with sm() as session:
        entries = (
            (
                await session.execute(
                    select(BalanceLedger)
                    .where(BalanceLedger.user_id == user_id)
                    .order_by(BalanceLedger.id)
                )
            )
            .scalars()
            .all()
        )
    running_total = Decimal("0.00")
    for e in entries:
        running_total += e.amount
        assert e.balance_after == running_total
    consume = [e for e in entries if e.type == "consume"]
    assert len(consume) == 1
    assert consume[0].ref_type == "subscription"
    assert consume[0].amount == Decimal("-2298.24")
    wallet = (await client.get("/api/v1/wallet", headers=h)).json()
    assert Decimal(wallet["balance"]) == Decimal("701.76")


async def test_public_ip_drill(client, sm, fake):
    """Fails when a public IP stops following its instance through bind → restart → stop →
    start → release (its Pod does not take the address, or the node is not told to answer for
    it), or the month paid at binding is charged again or handed back along the way."""
    h, user_id, key_id = await funded_user(client, sm, "u13411113333@test.local", "200.00")
    ops = await admin_headers(sm, client, "ops")
    await set_platform_setting(sm, "public_ip_price_month", "50")
    resp = await client.post(
        "/api/admin/v1/public-ips",
        json={"address": "203.0.113.20", "bind_address": "10.24.2.20"},
        headers=ops,
    )
    assert resp.status_code == 201, resp.text
    sku_id = await create_test_sku(
        sm,
        gpu_cores_pct=100,
        vcpu=16,
        mem_gb=64,
        tier="dedicated",
        gpu_model="RTX4090",
        vram_gb=24,
        price_hourly=Decimal("3.9900"),
    )
    await seed_node_spec(sm, node_name="node-ip", pool="kata")
    ns = f"tenant-{user_id}"

    async def running() -> dict:
        await drain(sm)
        fake.mark_ready(ns, uuid)
        await reconcile_once(sm)
        await drain(sm)
        return (await client.get(f"/api/v1/instances/{uuid}", headers=h)).json()

    def table() -> dict[str, str]:
        cm = fake.cluster.peek(CONFIG_MAP, PUBIP_DESIRED_CONFIGMAP, PUBIP_NAMESPACE)
        return dict(cm.data or {})

    def policy():
        return fake.cluster.peek(CILIUM_NETWORK_POLICY, pubip_object_name(uuid), ns)

    resp = await client.post(
        "/api/v1/instances",
        json={"sku_id": sku_id, "image_ref": IMAGE_PYTORCH, "ssh_key_ids": [key_id]},
        headers=h,
    )
    assert resp.status_code == 202, resp.text
    uuid = resp.json()["uuid"]
    assert (await running())["status"] == "running"

    bound = await client.post(f"/api/v1/instances/{uuid}/public-ip", headers=h)
    assert bound.status_code == 201, bound.text
    await drain(sm)
    item = (await client.get(f"/api/v1/instances/{uuid}", headers=h)).json()
    assert (item["public_ip"]["address"], item["public_ip"]["state"]) == (
        "203.0.113.20",
        "restart_required",
    )
    assert table() == {}

    await client.post(f"/api/v1/instances/{uuid}/restart", headers=h)
    await drain(sm)
    await reconcile_once(sm)
    item = await running()
    assert (item["status"], item["public_ip"]["state"]) == ("running", "in_effect")
    pod = fake.pods[(ns, uuid)]
    assert pod.spec.annotations[IP_POOL_ANNOTATION] == "pubip-10-24-2-20"
    assert (pod.pod_ip, table()) == ("10.24.2.20", {pod.node_name: "10.24.2.20"})
    assert policy() is not None
    access = (await client.get(f"/api/v1/instances/{uuid}/access", headers=h)).json()
    assert access["public_ssh_command"] == "ssh root@203.0.113.20"

    await client.post(f"/api/v1/instances/{uuid}/stop", headers=h)
    await drain(sm)
    await reconcile_once(sm)
    await drain(sm)
    item = (await client.get(f"/api/v1/instances/{uuid}", headers=h)).json()
    assert (item["status"], item["public_ip"]["state"]) == ("stopped", "standby")
    assert table() == {} and policy() is not None

    await client.post(f"/api/v1/instances/{uuid}/start", headers=h)
    item = await running()
    assert (item["status"], item["public_ip"]["state"]) == ("running", "in_effect")
    assert table() == {fake.pods[(ns, uuid)].node_name: "10.24.2.20"}

    await client.post(f"/api/v1/instances/{uuid}/stop", headers=h)
    await drain(sm)
    await reconcile_once(sm)
    await client.delete(f"/api/v1/instances/{uuid}", headers=h)
    await drain(sm)
    await reconcile_once(sm)
    await drain(sm)
    assert (policy(), table()) == (None, {})
    pool = (await client.get("/api/admin/v1/public-ips", headers=ops)).json()
    assert [(p["address"], p["binding"]) for p in pool] == [("203.0.113.20", None)]
    history = (await client.get("/api/admin/v1/public-ips/bindings", headers=ops)).json()["items"]
    assert [(b["status"], b["release_reason"]) for b in history] == [
        ("released", "instance_released")
    ]

    async with sm() as session:
        entries = list(
            await session.scalars(
                select(BalanceLedger)
                .where(BalanceLedger.user_id == user_id)
                .order_by(BalanceLedger.id)
            )
        )
    running_total = Decimal("0.00")
    for e in entries:
        running_total += e.amount
        assert e.balance_after == running_total
    assert [e.amount for e in entries if e.ref_type == "bill_public_ip"] == [Decimal("-50.00")]
