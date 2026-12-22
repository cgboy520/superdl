"""Online service aggregate: deploy / views / lifecycle / keys / idempotency / contract / boundary
with the instance layer."""

import asyncio
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.crypto import decrypt_str
from app.core.k8s.kube import CILIUM_NETWORK_POLICY, SERVICE
from app.modules.orchestrator import service as orchestrator_service
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.reconciler import reconcile_once
from app.modules.services import service
from app.modules.services.models import Service
from app.modules.services.schemas import ServiceCreate
from app.modules.services.state import derive_status
from tests.helpers import (
    admin_headers,
    drain,
    drain_strict,
    new_user,
    provision_service,
    service_body,
)

pytestmark = pytest.mark.usefixtures("fake")

IMAGE = "registry.superdl.local/vllm:0.11.0"


async def load_instance(sm, uuid: str) -> Instance:
    async with sm() as session:
        return (await session.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()


async def load_service(sm, slug: str) -> Service:
    async with sm() as session:
        return (
            await session.execute(select(Service).where(Service.public_slug == slug))
        ).scalar_one()


class TestDeploy:
    async def test_service_row_and_instance_snapshot(self, client, sm, fake):
        """Deploying writes one services row + one revision instance; the slug is random base32; the
        exposure spec is snapshotted on the instance row."""
        _headers, svc, _ = await provision_service(client, sm, fake, health_path="/health")
        assert svc["slug"].startswith("svc-") and len(svc["slug"]) == 14
        inst = svc["current_instance"]
        assert inst["uuid"] not in svc["slug"]
        assert svc["url"] == f"https://{svc['slug']}.{get_settings().instance_domain_suffix}"
        assert svc["status"] == "running" and svc["ready"] is True
        assert svc["revision"] == 1 and svc["desired_state"] == "running"
        assert svc["container"]["service_port"] == 8000
        assert svc["container"]["health_path"] == "/health"
        row = await load_service(sm, svc["slug"])
        instance = await load_instance(sm, inst["uuid"])
        assert row.current_instance_id == instance.id and row.rollout_instance_id is None
        assert instance.service_id == row.id and instance.service_revision == 1
        assert instance.service_slug == svc["slug"]
        assert instance.service_port == 8000 and instance.health_path == "/health"
        assert instance.workload_type == "service"
        assert instance.name == svc["name"] == inst["name"]

    async def test_no_ssh_means_no_node_port(self, client, sm, fake):
        """with_ssh=False maps no port: no NodePort Service, no port policy."""
        _headers, svc, user_id = await provision_service(client, sm, fake)
        uuid = svc["current_instance"]["uuid"]
        instance = await load_instance(sm, uuid)
        assert instance.with_ssh is False and instance.node_ports == {}
        assert fake.cluster.peek(SERVICE, uuid, f"tenant-{user_id}") is None
        assert fake.cluster.peek(CILIUM_NETWORK_POLICY, uuid, f"tenant-{user_id}") is None
        spec = fake.pods[(f"tenant-{user_id}", uuid)].spec
        assert spec.with_ssh is False
        assert spec.authorized_keys == ()

    async def test_a_revision_instance_maps_no_port_of_its_own(self, client, sm, fake):
        """A port mapped on a revision instance is lost with the next rollout."""
        headers, svc, _user_id = await provision_service(client, sm, fake)
        uuid = svc["current_instance"]["uuid"]
        resp = await client.put(
            f"/api/v1/instances/{uuid}/ports", json={"ports": [8080]}, headers=headers
        )
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "orchestrator.serviceInstanceLifecycle"

    async def test_with_ssh_maps_the_ssh_port(self, client, sm, fake):
        """A service with SSH enabled gets a node port for it."""
        _headers, svc, user_id = await provision_service(
            client, sm, fake, email="u13900000302@test.local", with_ssh=True
        )
        uuid = svc["current_instance"]["uuid"]
        instance = await load_instance(sm, uuid)
        assert instance.with_ssh is True and instance.ssh_port is not None
        spec = fake.pods[(f"tenant-{user_id}", uuid)].spec
        assert spec.with_ssh is True
        service = fake.cluster.peek(SERVICE, uuid, f"tenant-{user_id}")
        assert [(p.port, p.node_port) for p in service.spec.ports] == [(22, instance.ssh_port)]
        assert len(spec.authorized_keys) == 1
        assert svc["container"]["with_ssh"] is True

    async def test_pod_spec_service_fork(self, client, sm, fake):
        """Pod spec of a service revision instance: Always restart + user command + public Service +
        probes."""
        _headers, svc, user_id = await provision_service(
            client,
            sm,
            fake,
            email="u13900000303@test.local",
            container_command=["python", "-m", "vllm.entrypoints.openai.api_server"],
            container_args=["--port", "8000"],
            health_path="/health",
        )
        spec = fake.pods[(f"tenant-{user_id}", svc["current_instance"]["uuid"])].spec
        assert spec.restart_policy == "Always"
        assert spec.command == ("python", "-m", "vllm.entrypoints.openai.api_server")
        assert spec.args == ("--port", "8000")
        assert spec.service_port == 8000 and spec.health_path == "/health"
        assert spec.service_host == f"{svc['slug']}.{get_settings().instance_domain_suffix}"
        assert "JUPYTER_TOKEN" not in spec.secret_env
        assert "JUPYTER_ALLOW_ORIGIN" not in spec.env

    async def test_dev_fork_unchanged(self, client, sm, fake):
        """A dev Pod uses the Never restart policy, no service endpoint, the Jupyter token via
        Secret."""
        headers, user_id, key_id, sku_id = await new_user(client, sm, "u13900000304@test.local")
        resp = await client.post(
            "/api/v1/instances",
            json={"sku_id": sku_id, "gpu_count": 1, "image_ref": IMAGE, "ssh_key_ids": [key_id]},
            headers=headers,
        )
        assert resp.status_code == 202, resp.text
        assert resp.json()["workload_type"] == "dev" and resp.json()["with_ssh"] is True
        assert resp.json()["service_slug"] is None
        await drain_strict(sm)
        spec = fake.pods[(f"tenant-{user_id}", resp.json()["uuid"])].spec
        assert spec.restart_policy == "Never"
        assert spec.service_port is None and spec.service_host is None
        assert spec.command is None and spec.args is None
        assert spec.with_ssh is True
        assert "JUPYTER_TOKEN" in spec.secret_env and "JUPYTER_ALLOW_ORIGIN" in spec.env

    async def test_other_users_service_is_404(self, client, sm, fake):
        """Non-owners always get 404."""
        _, svc, _ = await provision_service(client, sm, fake, email="u13900000342@test.local")
        other, *_ = await new_user(client, sm, "u13900000343@test.local")
        slug = svc["slug"]
        for call in (
            client.get(f"/api/v1/services/{slug}", headers=other),
            client.get(f"/api/v1/services/{slug}/api-keys", headers=other),
            client.post(f"/api/v1/services/{slug}/api-keys", json={"name": "x"}, headers=other),
            client.post(f"/api/v1/services/{slug}/stop", headers=other),
            client.delete(f"/api/v1/services/{slug}", headers=other),
        ):
            assert (await call).status_code == 404


class TestInstanceBoundary:
    """Revision instances of a service: the instance layer cannot change their lifecycle."""

    async def test_instance_lifecycle_endpoints_reject_service_instance(self, client, sm, fake):
        """DELETE / stop / start / restart on a service instance are always 409."""
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000471@test.local")
        uuid = svc["current_instance"]["uuid"]
        for call in (
            client.post(f"/api/v1/instances/{uuid}/stop", headers=headers),
            client.post(f"/api/v1/instances/{uuid}/restart", headers=headers),
            client.post(f"/api/v1/instances/{uuid}/reset-jupyter-token", headers=headers),
            client.delete(f"/api/v1/instances/{uuid}", headers=headers),
        ):
            resp = await call
            assert resp.status_code == 409, resp.text
            assert resp.json()["message_key"] == "orchestrator.serviceInstanceLifecycle"

    async def test_dev_create_rejects_service_fields(self, client, sm, fake):
        """POST /instances does not accept service fields (422)."""
        headers, _user_id, key_id, sku_id = await new_user(client, sm, "u13900000472@test.local")
        for extra in ({"service_port": 8000}, {"workload_type": "service"}, {"env": {"A": "1"}}):
            resp = await client.post(
                "/api/v1/instances",
                json={"sku_id": sku_id, "image_ref": IMAGE, "ssh_key_ids": [key_id], **extra},
                headers=headers,
            )
            assert resp.status_code == 422, resp.text

    async def test_access_shape(self, client, sm, fake):
        """Access information by form: service instances get the endpoint URL, no Jupyter; no SSH
        either when SSH is off."""
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000332@test.local")
        data = (
            await client.get(
                f"/api/v1/instances/{svc['current_instance']['uuid']}/access", headers=headers
            )
        ).json()
        assert data["jupyter_url"] is None
        assert data["ssh_host"] is None and data["ssh_port"] is None
        assert data["endpoint_url"] == svc["url"]


class TestEnvHandling:
    async def test_env_is_ciphertext_in_db(self, client, sm, fake):
        """env is stored encrypted as a whole; AAD bound to the instance uuid."""
        _headers, svc, _ = await provision_service(
            client,
            sm,
            fake,
            email="u13900000311@test.local",
            env={"MAX_MODEL_LEN": "8192", "HF_TOKEN": "hf_super_secret"},
            env_secret_keys=["HF_TOKEN"],
        )
        instance = await load_instance(sm, svc["current_instance"]["uuid"])
        blob = instance.env_encrypted
        assert blob is not None and blob.startswith("enc:v2:")
        assert "HF_TOKEN" not in blob and "hf_super_secret" not in blob
        plain, secret = orchestrator_service.instance_env(instance)
        assert plain == {"MAX_MODEL_LEN": "8192"} and secret == {"HF_TOKEN": "hf_super_secret"}
        with pytest.raises(InvalidTag):
            decrypt_str(blob, aad="instance-env:0" * 4)


class TestPinnedImage:
    """Service images must pin a version."""

    @pytest.mark.parametrize(
        "image", ["registry.example.com/vllm:latest", "registry.example.com/vllm"]
    )
    async def test_rejects_mutable_tag(self, client, sm, fake, image):
        headers, *_, sku_id = await new_user(client, sm, "u13900000460@test.local")
        resp = await client.post(
            "/api/v1/services", json=service_body(sku_id, image_ref=image), headers=headers
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["message_key"] == "orchestrator.imageRefNotPinned"
        async with sm() as session:
            assert (
                await session.execute(select(func.count()).select_from(Service))
            ).scalar_one() == 0

    @pytest.mark.parametrize(
        "image",
        [
            "registry.example.com/vllm:v0.6.3",
            "registry.example.com/vllm@sha256:" + "a" * 64,
            "registry.example.com:5000/vllm:v1",
        ],
    )
    async def test_accepts_pinned(self, client, sm, fake, image):
        headers, *_, sku_id = await new_user(client, sm, "u13900000461@test.local")
        resp = await client.post(
            "/api/v1/services", json=service_body(sku_id, image_ref=image), headers=headers
        )
        assert resp.status_code == 202, resp.text


class TestCreateContract:
    """Contract matrix (pure schema)."""

    @pytest.mark.parametrize("port", [22, 8888])
    def test_reserved_ports_rejected(self, port):
        with pytest.raises(ValidationError):
            ServiceCreate(**service_body(1, service_port=port))

    def test_health_path_needs_leading_slash(self):
        with pytest.raises(ValidationError):
            ServiceCreate(**service_body(1, health_path="health"))

    @pytest.mark.parametrize(
        "name",
        [
            "JUPYTER_TOKEN",
            "SUPERDL_ANYTHING",
            "AUTHORIZED_KEYS",
            "NVIDIA_VISIBLE_DEVICES",
            "NVIDIA_DRIVER_CAPABILITIES",
            "1BAD",
            "BAD-KEY",
            "with space",
        ],
    )
    def test_env_key_blacklist(self, name):
        with pytest.raises(ValidationError):
            ServiceCreate(**service_body(1, env={name: "x"}))

    def test_env_secret_keys_must_be_subset(self):
        with pytest.raises(ValidationError):
            ServiceCreate(**service_body(1, env={"A": "1"}, env_secret_keys=["B"]))

    def test_with_ssh_requires_ssh_key(self):
        with pytest.raises(ValidationError):
            ServiceCreate(**service_body(1, with_ssh=True, ssh_key_ids=[]))

    def test_subscription_requires_period(self):
        with pytest.raises(ValidationError):
            ServiceCreate(**service_body(1, market="subscription"))


class TestIdempotency:
    async def test_same_key_replays_same_service(self, client, sm, fake):
        """Same key and params resubmitted → 200 + X-Idempotent-Replay with the same service; one
        row in the DB."""
        headers, *_, sku_id = await new_user(client, sm, "u13900000480@test.local")
        h = {**headers, "Idempotency-Key": "deploy-1"}
        first = await client.post("/api/v1/services", json=service_body(sku_id), headers=h)
        assert first.status_code == 202, first.text
        second = await client.post("/api/v1/services", json=service_body(sku_id), headers=h)
        assert second.status_code == 200, second.text
        assert second.headers.get("x-idempotent-replay") == "true"
        assert second.json()["slug"] == first.json()["slug"]
        async with sm() as session:
            assert (
                await session.execute(select(func.count()).select_from(Service))
            ).scalar_one() == 1

    async def test_same_key_different_params_is_409(self, client, sm, fake):
        headers, *_, sku_id = await new_user(client, sm, "u13900000481@test.local")
        h = {**headers, "Idempotency-Key": "deploy-2"}
        assert (
            await client.post("/api/v1/services", json=service_body(sku_id), headers=h)
        ).status_code == 202
        again = await client.post(
            "/api/v1/services", json=service_body(sku_id, service_port=9000), headers=h
        )
        assert again.status_code == 409, again.text

    async def test_concurrent_same_key_deploys_once(self, client, sm, fake):
        """Concurrent same-key requests create one service and no orphan services rows."""
        _headers, user_id, _key_id, sku_id = await new_user(client, sm, "u13900000482@test.local")
        spec = ServiceCreate(**service_body(sku_id))

        async def deploy() -> str:
            async with sm() as session:
                svc, _ = await service.create_service(
                    session, user_id, spec=spec, idempotency_key="race"
                )
                return svc.public_slug

        slugs = await asyncio.gather(deploy(), deploy(), return_exceptions=True)
        ok = [s for s in slugs if isinstance(s, str)]
        assert len(ok) >= 1 and len(set(ok)) == 1, slugs
        async with sm() as session:
            assert (
                await session.execute(select(func.count()).select_from(Service))
            ).scalar_one() == 1
            assert (
                await session.execute(select(func.count()).select_from(Instance))
            ).scalar_one() == 1


class TestServiceApi:
    async def test_patch_name_and_auth_switch(self, client, sm, fake):
        """Rename and the auth switch only change the services row: no redeployment, instance uuid
        and slug unchanged."""
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000330@test.local")
        resp = await client.patch(
            f"/api/v1/services/{svc['slug']}",
            json={"name": "renamed", "require_api_key": False},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "renamed" and resp.json()["require_api_key"] is False
        assert resp.json()["current_instance"]["uuid"] == svc["current_instance"]["uuid"]
        assert resp.json()["slug"] == svc["slug"]

    async def test_list_only_mine_and_not_released(self, client, sm, fake):
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000331@test.local")
        _, _other, _ = await provision_service(client, sm, fake, email="u13900000334@test.local")
        items = (await client.get("/api/v1/services", headers=headers)).json()["items"]
        assert [i["slug"] for i in items] == [svc["slug"]]
        by_slug = (
            await client.get("/api/v1/services", params={"name": svc["slug"][:6]}, headers=headers)
        ).json()["items"]
        assert [i["slug"] for i in by_slug] == [svc["slug"]]
        none = (
            await client.get("/api/v1/services", params={"status": "stopped"}, headers=headers)
        ).json()["items"]
        assert none == []


class TestLifecycle:
    async def test_stop_start_keeps_slug_and_instance(self, client, sm, fake):
        """Stop / start only touch the current instance, slug and API keys unchanged."""
        headers, svc, user_id = await provision_service(
            client, sm, fake, email="u13900000350@test.local"
        )
        slug = svc["slug"]
        stopped = await client.post(f"/api/v1/services/{slug}/stop", headers=headers)
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["status"] == "stopping"
        assert stopped.json()["desired_state"] == "stopped"
        await drain(sm)
        fake.finish_delete(f"tenant-{user_id}", svc["current_instance"]["uuid"])
        await reconcile_once(sm)
        svc2 = (await client.get(f"/api/v1/services/{slug}", headers=headers)).json()
        assert svc2["status"] == "stopped" and svc2["ready"] is False
        assert (
            await client.post(f"/api/v1/services/{slug}/stop", headers=headers)
        ).status_code == 400

        started = await client.post(f"/api/v1/services/{slug}/start", headers=headers)
        assert started.status_code == 200, started.text
        assert started.json()["status"] == "deploying"
        await drain_strict(sm)
        fake.mark_ready(f"tenant-{user_id}", svc["current_instance"]["uuid"])
        await reconcile_once(sm)
        svc3 = (await client.get(f"/api/v1/services/{slug}", headers=headers)).json()
        assert svc3["status"] == "running" and svc3["desired_state"] == "running"
        assert svc3["current_instance"]["uuid"] == svc["current_instance"]["uuid"]
        instance = await load_instance(sm, svc["current_instance"]["uuid"])
        assert instance.node_ports == {}

    async def test_delete_requires_stopped_then_lands_released(self, client, sm, fake):
        """Cannot delete while running (409); deleting once stopped = release the instance + revoke
        every key, the released instance is the service's terminal state."""
        headers, svc, user_id = await provision_service(
            client, sm, fake, email="u13900000351@test.local"
        )
        slug = svc["slug"]
        key = (
            await client.post(
                f"/api/v1/services/{slug}/api-keys", json={"name": "k"}, headers=headers
            )
        ).json()
        denied = await client.delete(f"/api/v1/services/{slug}", headers=headers)
        assert (
            denied.status_code == 409
            and denied.json()["message_key"] == "services.deleteNeedsStopped"
        )

        await client.post(f"/api/v1/services/{slug}/stop", headers=headers)
        await drain(sm)
        fake.finish_delete(f"tenant-{user_id}", svc["current_instance"]["uuid"])
        await reconcile_once(sm)
        deleted = await client.delete(f"/api/v1/services/{slug}", headers=headers)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["status"] == "releasing"
        assert (await client.delete(f"/api/v1/services/{slug}", headers=headers)).status_code == 200
        await drain(sm)
        await reconcile_once(sm)
        final = (await client.get(f"/api/v1/services/{slug}", headers=headers)).json()
        assert final["status"] == "released" and final["released_at"] is not None
        assert (await client.get("/api/v1/services", headers=headers)).json()["items"] == []
        keys = (await client.get(f"/api/v1/services/{slug}/api-keys", headers=headers)).json()
        assert keys[0]["id"] == key["id"] and keys[0]["revoked_at"] is not None
        assert (
            await client.post(
                f"/api/v1/services/{slug}/api-keys", json={"name": "x"}, headers=headers
            )
        ).status_code == 409
        assert (
            await client.post(f"/api/v1/services/{slug}/start", headers=headers)
        ).status_code == 409


class TestAdminList:
    async def test_admin_sees_all_tenants_with_owner_and_filters(self, client, sm, fake):
        """The admin global service table spans tenants with ownership; q matches the slug prefix;
        a user_id filter carries total;
        deleted services are hidden by default and listed only with include_released."""
        headers, svc, user_id = await provision_service(
            client, sm, fake, email="u13900000360@test.local"
        )
        _, other, other_user = await provision_service(
            client, sm, fake, email="u13900000361@test.local"
        )
        ah = await admin_headers(sm, client, role="readonly")
        listed = await client.get("/api/admin/v1/services", headers=ah)
        assert listed.status_code == 200, listed.text
        rows = {i["slug"]: i for i in listed.json()["items"]}
        assert rows[svc["slug"]]["user_id"] == user_id
        assert rows[other["slug"]]["user_id"] == other_user
        assert "node_name" in rows[svc["slug"]]
        by_q = (
            await client.get("/api/admin/v1/services", params={"q": svc["slug"][:8]}, headers=ah)
        ).json()
        assert [i["slug"] for i in by_q["items"]] == [svc["slug"]]
        by_user = (
            await client.get("/api/admin/v1/services", params={"user_id": user_id}, headers=ah)
        ).json()
        assert [i["slug"] for i in by_user["items"]] == [svc["slug"]] and by_user["total"] == 1

        slug = svc["slug"]
        await client.post(f"/api/v1/services/{slug}/stop", headers=headers)
        await drain(sm)
        fake.finish_delete(f"tenant-{user_id}", svc["current_instance"]["uuid"])
        await reconcile_once(sm)
        assert (await client.delete(f"/api/v1/services/{slug}", headers=headers)).status_code == 200
        await drain(sm)
        await reconcile_once(sm)
        default = (
            await client.get("/api/admin/v1/services", params={"user_id": user_id}, headers=ah)
        ).json()
        assert default["items"] == [] and default["total"] == 0
        with_released = (
            await client.get(
                "/api/admin/v1/services",
                params={"user_id": user_id, "include_released": "true"},
                headers=ah,
            )
        ).json()
        assert [i["status"] for i in with_released["items"]] == ["released"]


class TestDeriveStatus:
    """Derived status table."""

    class _Svc:
        def __init__(self, released_at=None):
            self.released_at = released_at

    class _Inst:
        def __init__(self, status, unready=None):
            self.status = status
            self.unready_since = unready

    @pytest.mark.parametrize(
        "released,rollout,current,unready,expected,ready",
        [
            ("t", None, "running", None, "released", False),
            (None, "creating", "running", None, "deploying", False),
            (None, None, "creating", None, "deploying", False),
            (None, None, "starting", None, "deploying", False),
            (None, None, "running", None, "running", True),
            (None, None, "running", "t", "unready", False),
            (None, None, "stopping", None, "stopping", False),
            (None, None, "stopped", None, "stopped", False),
            (None, None, "frozen", None, "frozen", False),
            (None, None, "failed", None, "failed", False),
            (None, None, "releasing", None, "releasing", False),
            (None, None, None, None, "stopped", False),
        ],
    )
    def test_table(self, released, rollout, current, unready, expected, ready):
        svc: Any = self._Svc(released)
        cur: Any = self._Inst(current, unready) if current else None
        rol: Any = self._Inst(rollout) if rollout else None
        assert derive_status(svc, cur, rol) == (expected, ready)


class TestApiKeyCrud:
    async def test_plaintext_only_once(self, client, sm, fake):
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000340@test.local")
        slug = svc["slug"]
        resp = await client.post(
            f"/api/v1/services/{slug}/api-keys", json={"name": "prod"}, headers=headers
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()
        assert created["key"].startswith("sk-") and created["key_prefix"] == created["key"][:11]
        listed = (await client.get(f"/api/v1/services/{slug}/api-keys", headers=headers)).json()
        assert len(listed) == 1 and "key" not in listed[0]

    async def test_revoke_writes_timestamp_and_is_idempotent(self, client, sm, fake):
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000341@test.local")
        slug = svc["slug"]
        key_id = (
            await client.post(
                f"/api/v1/services/{slug}/api-keys", json={"name": "k"}, headers=headers
            )
        ).json()["id"]
        first = await client.delete(f"/api/v1/services/{slug}/api-keys/{key_id}", headers=headers)
        assert first.status_code == 200 and first.json()["revoked_at"] is not None
        second = await client.delete(f"/api/v1/services/{slug}/api-keys/{key_id}", headers=headers)
        assert second.json()["revoked_at"] == first.json()["revoked_at"]
        assert (
            await client.delete(f"/api/v1/services/{slug}/api-keys/999999", headers=headers)
        ).status_code == 404

    async def test_key_quota(self, client, sm, fake):
        headers, svc, _ = await provision_service(client, sm, fake, email="u13900000344@test.local")
        slug = svc["slug"]
        for i in range(service.MAX_API_KEYS_PER_SERVICE):
            resp = await client.post(
                f"/api/v1/services/{slug}/api-keys", json={"name": f"k{i}"}, headers=headers
            )
            assert resp.status_code == 201, resp.text
        over = await client.post(
            f"/api/v1/services/{slug}/api-keys", json={"name": "over"}, headers=headers
        )
        assert over.status_code == 400 and over.json()["message_key"] == "services.apiKeyQuota"


class TestSlugHostParsing:
    """Host → slug resolution."""

    def test_matches_the_instance_suffix_only(self):
        suffix = get_settings().instance_domain_suffix
        assert service.endpoint_slug_from_host(f"svc-abc123.{suffix}") == "svc-abc123"
        assert service.endpoint_slug_from_host(f"svc-abc123.{suffix}:443") == "svc-abc123"
        assert service.endpoint_slug_from_host(f"SVC-ABC123.{suffix.upper()}.") == "svc-abc123"

    def test_rejects_other_domains(self):
        assert service.endpoint_slug_from_host(f"x.{get_settings().instance_domain_suffix}") is None
        assert service.endpoint_slug_from_host("evil.example.com") is None
        assert service.endpoint_slug_from_host(None) is None
        suffix = get_settings().instance_domain_suffix
        assert service.endpoint_slug_from_host(f"a.svc-abc123.{suffix}") is None
