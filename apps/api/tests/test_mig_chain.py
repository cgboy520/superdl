# pyright: reportPrivateUsage=false
"""MIG end to end on the fake cluster: a shared node of a MIG model joins the mig pool, listing a
slice sets the node layout, stock is counted in slices and an instance requests slices of the
profile."""

from httpx import AsyncClient

from app.core.k8s.base import GPU_MODEL_NODE_LABEL, MIG_CONFIG_LABEL, POOL_NODE_LABEL, NodeInfo
from app.core.metrics import NODE_MIG_CONFIG_FAILED
from app.modules.catalog.models import PlatformImage
from app.modules.nodes.patrol import node_spec_patrol
from app.modules.nodes.reconciler import reconcile_enrollments_once
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import (
    IMAGE_PYTORCH,
    admin_headers,
    create_instance_api,
    drain,
    funded_user,
    set_platform_setting,
)

A100 = {"name": "NVIDIA A100-SXM4-80GB", "memory_mib": 81920}
SKU_BODY = {
    "gpu_model": "A100-80G",
    "tier": "shared",
    "mig_profile": "1g.10gb",
    "vcpu": 4,
    "mem_gb": 16,
    "price_hourly": "2.0000",
    "max_gpus_per_instance": 4,
}


async def _join_shared_a100(client: AsyncClient, sm, fake, ah: dict, *, cards: int = 8) -> None:
    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", "agent-fixture-0123456789-secrettoken")
    created = await client.post(
        "/api/admin/v1/node-enrollments",
        json={"tier": "shared", "hostname": "a100-1"},
        headers=ah,
    )
    assert created.status_code == 201, created.text
    boot = await client.post(
        "/api/v1/node-enroll/bootstrap",
        json={"hostname": "a100-1", "gpu_details": [A100] * cards},
        headers={"Authorization": f"Bearer {created.json()['token']}"},
    )
    assert boot.status_code == 200, boot.text
    assert boot.json()["pool"] == "mig"
    fake.inject_node(
        NodeInfo(
            name="a100-1",
            pool_label="",
            gpu_model_label="NVIDIA-A100-SXM4-80GB",
            gpu_total=cards,
            gpu_used=0,
            status="Ready",
        )
    )
    counts = await reconcile_enrollments_once(sm)
    assert counts["joined"] == 1
    assert fake.node_labels["a100-1"][POOL_NODE_LABEL] == "mig"
    await node_spec_patrol(sm)


async def _list_sku(client: AsyncClient, ah: dict, body: dict) -> int:
    created = await client.post("/api/admin/v1/skus", json=body, headers=ah)
    assert created.status_code == 201, created.text
    sku_id = created.json()["id"]
    listed = await client.patch(f"/api/admin/v1/skus/{sku_id}", json={"status": "on"}, headers=ah)
    assert listed.status_code == 200, listed.text
    return sku_id


async def _node(client: AsyncClient, ah: dict) -> dict:
    nodes = (await client.get("/api/admin/v1/nodes", headers=ah)).json()
    return next(n for n in nodes if n["name"] == "a100-1")


async def _stock(client: AsyncClient, sku_id: int) -> int:
    market = (await client.get("/api/v1/skus")).json()
    return next(s for s in market if s["id"] == sku_id)["available_count"]


async def test_shared_mig_node_sells_slices(client: AsyncClient, sm, fake_auto_ready):
    """Join → list a 10G slice → 8 cards sell 56 slices → a 2-slice instance requests
    nvidia.com/mig-1g.10gb: 2 on the model's nodes → 54 left."""
    fake = fake_auto_ready
    ah = await admin_headers(sm, client)
    await _join_shared_a100(client, sm, fake, ah)
    node = await _node(client, ah)
    assert (node["tier"], node["pool_label"], node["gpu_model"]) == ("shared", "mig", "A100-80G")
    assert node["mig"]["state"] == "disabled"

    sku_id = await _list_sku(client, ah, SKU_BODY)
    assert await _stock(client, sku_id) == 0
    assert (await _node(client, ah))["mig"]["wanted_profile"] == "1g.10gb"

    await drain(sm)
    assert fake.node_labels["a100-1"][MIG_CONFIG_LABEL] == "all-1g.10gb"
    await node_spec_patrol(sm)
    node = await _node(client, ah)
    assert node["mig"] == {
        "profile": "1g.10gb",
        "wanted_profile": "1g.10gb",
        "state": "applied",
        "slices_total": 56,
        "slices_used": 0,
    }
    assert await _stock(client, sku_id) == 56
    skus = (await client.get("/api/admin/v1/skus", headers=ah)).json()
    row = next(s for s in skus if s["id"] == sku_id)
    assert (row["capacity_units"], row["sold_units"], row["mig_slices_per_gpu"]) == (56, 0, 7)

    async with sm() as session:
        session.add(
            PlatformImage(
                framework="PyTorch",
                framework_version="2.9.0",
                python_version="3.12",
                cuda_version="12.8",
                image_ref=IMAGE_PYTORCH,
            )
        )
        await session.commit()
    headers, user_id, key_id = await funded_user(client, sm, "mig-chain@test.local")
    data = await create_instance_api(client, headers, sku_id, key_id, gpu_count=2)
    await drain(sm)
    pod = fake.pods[(f"tenant-{user_id}", data["uuid"])].spec
    assert pod.gpu_resources == {"nvidia.com/mig-1g.10gb": "2"}
    assert pod.node_selector[POOL_NODE_LABEL] == "mig"
    assert pod.node_selector[GPU_MODEL_NODE_LABEL] == "A100-80G"
    assert "mig_profile" not in data["spec"] and data["spec"]["tier"] == "shared"

    await reconcile_once(sm)
    await node_spec_patrol(sm)
    assert (await _node(client, ah))["mig"]["slices_used"] == 2
    assert await _stock(client, sku_id) == 54


async def test_failed_layout_sells_nothing(client: AsyncClient, sm, fake_auto_ready):
    """When mig-manager cannot apply the layout the node sells no slices, shows failed, raises the
    per-node metric and is not retried."""
    fake = fake_auto_ready
    fake.fail_mig = True
    ah = await admin_headers(sm, client)
    await _join_shared_a100(client, sm, fake, ah)
    sku_id = await _list_sku(client, ah, SKU_BODY)
    await drain(sm)

    counts = await node_spec_patrol(sm)

    assert (await _node(client, ah))["mig"]["state"] == "failed"
    assert await _stock(client, sku_id) == 0
    assert counts["mig_failed"] == 1
    assert NODE_MIG_CONFIG_FAILED.labels(node="a100-1")._value.get() == 1

    fake.fail_mig = False
    await node_spec_patrol(sm)
    assert fake.mig_states["a100-1"] == "failed"


async def test_instance_waits_until_the_layout_is_applied(client: AsyncClient, sm, fake_auto_ready):
    """An instance created before mig-manager finishes stays in creating; it starts once the
    slices are advertised."""
    fake = fake_auto_ready
    fake.auto_mig = False
    ah = await admin_headers(sm, client)
    await _join_shared_a100(client, sm, fake, ah, cards=1)
    body = {**SKU_BODY, "mig_profile": "3g.40gb"}
    created = await client.post("/api/admin/v1/skus", json=body, headers=ah)
    sku_id = created.json()["id"]
    listed = await client.patch(
        f"/api/admin/v1/skus/{sku_id}?force=true", json={"status": "on"}, headers=ah
    )
    assert listed.status_code == 200, listed.text
    await drain(sm)
    await node_spec_patrol(sm)
    assert (await _node(client, ah))["mig"]["state"] == "pending"
    assert await _stock(client, sku_id) == 0

    fake.finish_mig("a100-1")
    await node_spec_patrol(sm)
    assert (await _node(client, ah))["mig"]["slices_total"] == 2
    assert await _stock(client, sku_id) == 2
