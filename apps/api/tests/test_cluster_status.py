"""probe_cluster (fake), distro derivation, cluster_status single-row upsert."""

# pyright: reportPrivateUsage=false

import pytest
from sqlalchemy import func, select

from app.core.k8s import health
from app.core.k8s.base import derive_distro
from app.modules.nodes import service
from app.modules.nodes.models import ClusterStatus
from tests.helpers import (
    admin_headers,
    clear_cluster_inventory,
    create_user_with_key,
    fund_wallet,
    funded_user,
    seed_instance,
    seed_skus,
)

pytestmark = pytest.mark.usefixtures("fake_auto_ready")


def _fact(component: dict, key: str) -> tuple[str, str]:
    """(value, tone) of one fact of a health-check item."""
    f = next(x for x in component["facts"] if x["key"] == key)
    return f["value"], f["tone"]


@pytest.mark.parametrize(
    ("git_version", "expected"),
    [
        ("v1.36.2+rke2r1", "rke2"),
        ("v1.33.4+k3s1", "k3s"),
        ("v1.36.2", None),
        (None, None),
    ],
)
def test_derive_distro(git_version, expected):
    assert derive_distro(git_version) == expected


async def test_save_probe_upserts_single_row(sm, fake_auto_ready):
    probe = await fake_auto_ready.probe_cluster()
    async with sm() as session:
        await service.save_cluster_probe(session, probe)
        await session.commit()
    fake_auto_ready.probe_hami_ready = False
    probe2 = await fake_auto_ready.probe_cluster()
    async with sm() as session:
        await service.save_cluster_probe(session, probe2)
        await session.commit()
    async with sm() as session:
        count = (await session.execute(select(func.count()).select_from(ClusterStatus))).scalar()
        row = await service.get_cluster_status(session)
    assert count == 1
    assert row is not None and row.hami_ready is False and row.distro == "rke2"


async def test_patrol_unreachable_saves_error_skips_nodes(sm, fake_auto_ready):
    from app.modules.nodes.models import NodeSpec
    from app.modules.nodes.patrol import node_spec_patrol

    await clear_cluster_inventory(sm)
    fake_auto_ready.fail_probe = True
    counts = await node_spec_patrol(sm)
    assert counts["probe_ok"] == 0 and counts["upserted"] == 0
    async with sm() as session:
        row = await service.get_cluster_status(session)
        specs = (await session.execute(select(func.count()).select_from(NodeSpec))).scalar()
    assert row is not None and row.api_reachable is False and row.error
    assert specs == 0


async def test_require_hami_ready_gate(sm, fake_auto_ready):
    from datetime import timedelta

    from app.core.errors import AppError, ErrorCode

    async with sm() as session:
        row = await service.get_cluster_status(session)
        if row is not None:
            await session.delete(row)
            await session.commit()
    async with sm() as session:
        with pytest.raises(AppError) as exc:
            await service.require_hami_ready(session)
        assert exc.value.code == ErrorCode.CLUSTER_NOT_READY
    async with sm() as session:
        await service.save_cluster_probe(session, await fake_auto_ready.probe_cluster())
        await session.commit()
    async with sm() as session:
        await service.require_hami_ready(session)
    fake_auto_ready.probe_hami_ready = False
    async with sm() as session:
        await service.save_cluster_probe(session, await fake_auto_ready.probe_cluster())
        await session.commit()
    async with sm() as session:
        with pytest.raises(AppError):
            await service.require_hami_ready(session)
    fake_auto_ready.probe_hami_ready = True
    async with sm() as session:
        row = await service.save_cluster_probe(session, await fake_auto_ready.probe_cluster())
        await session.commit()
    async with sm() as session:
        row = await service.get_cluster_status(session)
        assert row is not None
        row.probed_at = row.probed_at - timedelta(minutes=11)
        await session.commit()
    async with sm() as session:
        with pytest.raises(AppError) as exc:
            await service.require_hami_ready(session)
        assert exc.value.detail == {"reason": "probe_stale"}


class TestGateWiring:
    """The three entry-point gates and the k3s runtimeClassName."""

    async def test_shared_create_blocked_when_hami_down(self, sm, fake_auto_ready, client):
        from app.modules.nodes.models import ClusterStatus

        await seed_skus(sm)
        headers, user_id, key_id = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        async with sm() as session:
            row = await session.get(ClusterStatus, 1)
            assert row is not None
            row.hami_ready = False
            await session.commit()
        skus = (await client.get("/api/v1/skus")).json()
        shared = next(s for s in skus if s["tier"] == "shared")
        dedicated = next(s for s in skus if s["tier"] == "dedicated")
        images = (await client.get("/api/v1/images")).json()
        body = {
            "sku_id": shared["id"],
            "gpu_count": 1,
            "image_ref": images[0]["image_ref"],
            "ssh_key_ids": [key_id],
        }
        resp = await client.post("/api/v1/instances", json=body, headers=headers)
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "CLUSTER_NOT_READY"
        resp2 = await client.post(
            "/api/v1/instances", json={**body, "sku_id": dedicated["id"]}, headers=headers
        )
        assert resp2.status_code == 202, resp2.text

    async def test_dedicated_create_blocked_when_kata_runtimeclass_missing(
        self, sm, fake_auto_ready, client
    ):
        """Dedicated tier without RuntimeClass kata-qemu-nvidia-gpu → immediate 409; the shared tier
        is unaffected."""
        from app.modules.nodes.models import ClusterStatus

        await seed_skus(sm)
        headers, user_id, key_id = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        async with sm() as session:
            row = await session.get(ClusterStatus, 1)
            assert row is not None
            row.kata_runtimeclass = False
            await session.commit()
        skus = (await client.get("/api/v1/skus")).json()
        dedicated = next(s for s in skus if s["tier"] == "dedicated")
        shared = next(s for s in skus if s["tier"] == "shared")
        images = (await client.get("/api/v1/images")).json()
        body = {
            "sku_id": dedicated["id"],
            "gpu_count": 1,
            "image_ref": images[0]["image_ref"],
            "ssh_key_ids": [key_id],
        }
        resp = await client.post("/api/v1/instances", json=body, headers=headers)
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "CLUSTER_NOT_READY"
        resp2 = await client.post(
            "/api/v1/instances", json={**body, "sku_id": shared["id"]}, headers=headers
        )
        assert resp2.status_code == 202, resp2.text

    async def test_create_blocked_when_storage_not_ready(self, sm, fake_auto_ready, client):
        """No CephFS CSI node plugin, or a Ceph probe that failed: creation of instances and
        disks → immediate 409 naming the reason."""
        from app.core.ceph.status import save_storage_status
        from app.modules.nodes.models import ClusterStatus

        await seed_skus(sm)
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000077@test.local")
        async with sm() as session:
            row = await session.get(ClusterStatus, 1)
            assert row is not None
            row.ceph_csi_ready = False
            await session.commit()
        skus = (await client.get("/api/v1/skus")).json()
        images = (await client.get("/api/v1/images")).json()
        body = {
            "sku_id": next(s for s in skus if s["tier"] == "dedicated")["id"],
            "gpu_count": 1,
            "image_ref": images[0]["image_ref"],
            "ssh_key_ids": [key_id],
        }
        resp = await client.post("/api/v1/instances", json=body, headers=headers)
        assert resp.status_code == 409, resp.text
        assert resp.json()["message_key"] == "nodes.storageNotReady"
        assert resp.json()["detail"]["reason"] == "ceph_csi_missing"
        async with sm() as session:
            row = await session.get(ClusterStatus, 1)
            assert row is not None
            row.ceph_csi_ready = True
            await save_storage_status(session, usage=None, error="ceph: timed out after 60s")
            await session.commit()
        resp = await client.post("/api/v1/instances", json=body, headers=headers)
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["reason"] == "ceph_unreachable"
        resp = await client.post(
            "/api/v1/disks", json={"name": "d", "size_gb": 100}, headers=headers
        )
        assert resp.status_code == 409, resp.text

    async def test_k3s_hami_pod_gets_nvidia_runtime(self, sm, fake_auto_ready):
        from app.core.gpu_adapter import build_gpu_request

        k3s = build_gpu_request(
            gpu_count=1,
            gpu_cores_pct=50,
            vram_gb=8,
            mig_profile=None,
            pool_label="hami",
            distro="k3s",
        )
        assert k3s.runtime_class == "nvidia"
        rke2 = build_gpu_request(
            gpu_count=1,
            gpu_cores_pct=50,
            vram_gb=8,
            mig_profile=None,
            pool_label="hami",
            distro="rke2",
        )
        assert rke2.runtime_class is None
        kata = build_gpu_request(
            gpu_count=1,
            gpu_cores_pct=100,
            vram_gb=24,
            mig_profile=None,
            pool_label="kata",
            distro="k3s",
        )
        assert kata.runtime_class == "kata-qemu-nvidia-gpu"

    async def test_build_pod_spec_with_cluster_reads_distro_and_place(self, sm, fake_auto_ready):
        """Fails when the worker's Pod spec ignores the probed distribution, or is not bound to
        the node and cards the ledger holds for the instance."""
        from app.core.k8s.base import ClusterProbe
        from app.modules.orchestrator.access import encode_token
        from app.modules.orchestrator.models import Instance, NodeAllocation
        from app.modules.orchestrator.podspec import build_pod_spec_with_cluster

        async with sm() as session:
            await service.save_cluster_probe(
                session, ClusterProbe(api_reachable=True, k8s_version="v1.33.4+k3s1", distro="k3s")
            )
            await session.commit()
        instance_id, uuid = await seed_instance(sm, status="creating", node_name="fake-hami-node-1")
        async with sm() as session:
            instance = await session.get_one(Instance, instance_id)
            instance.ssh_port = 30022
            instance.jupyter_token = encode_token("t", instance_uuid=uuid)
            place = await session.get_one(NodeAllocation, instance_id)
            place.cards = ["GPU-fake-hami-node-1-00"]
            pod = await build_pod_spec_with_cluster(session, instance)
        assert pod.runtime_class == "nvidia"
        assert pod.node_name == "fake-hami-node-1"
        assert pod.annotations["nvidia.com/use-gpuuuid"] == "GPU-fake-hami-node-1-00"


async def test_derive_node_distro_chain(sm, fake_auto_ready):
    """Derivation chain: probe cache > agent version suffix > rke2 fallback."""
    from app.core.k8s.base import ClusterProbe
    from app.core.platform_config import runtime_config_from_strings as rc

    async with sm() as session:
        assert await service.derive_node_distro(session, rc({})) == "rke2"
    async with sm() as session:
        await service.save_cluster_probe(
            session, ClusterProbe(api_reachable=True, k8s_version="v1.33.4+k3s1", distro="k3s")
        )
        await session.commit()
    async with sm() as session:
        assert await service.derive_node_distro(session, rc({})) == "k3s"
        row = await service.get_cluster_status(session)
        assert row is not None
        row.distro = None
        await session.commit()
    async with sm() as session:
        cfg = rc({"cluster_agent_version": "v1.36.3+k3s1"})
        assert await service.derive_node_distro(session, cfg) == "k3s"
        assert (
            await service.derive_node_distro(session, rc({"cluster_agent_version": "v1.36.2"}))
            == "rke2"
        )


class TestClusterEndpoints:
    async def test_status_endpoint_reads_cache(self, sm, fake_auto_ready, client):
        from app.modules.nodes.patrol import node_spec_patrol

        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/cluster/status", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["api_reachable"] is True and body["distro"] == "rke2"
        assert body["pools"] == {"kata": 1, "hami": 1, "mig": 1, "cpu": 1}
        assert body["pools_ready"] == {"kata": 1, "hami": 1, "mig": 1, "cpu": 1}
        comp = {c["key"]: c for c in body["components"]}
        assert comp["hami"]["state"] == "ok"
        assert comp["monitoring"]["state"] == "ok" and comp["storage"]["state"] == "ok"
        assert comp["hami"]["fix_hint"] is None
        assert comp["gateway"]["diag_hint"] and "kubectl" in comp["gateway"]["diag_hint"]
        assert body["config"]["server_url_set"] is False
        assert body["config"]["prometheus_url_set"] is False

    async def test_panel_carries_checkable_numbers_not_prose(self, sm, fake_auto_ready, client):
        """Panel facts return numbers and identifiers."""
        from app.modules.nodes.patrol import node_spec_patrol

        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        comp = {c["key"]: c for c in body["components"]}
        assert "detail" not in comp["nodes"]
        assert comp["nodes"]["headline"] == {"key": "ready", "value": "4/4", "tone": "normal"}
        gateway = comp["gateway"]
        assert gateway["headline"]["value"] == "6/6"
        names = {o["name"] for o in gateway["objects"]}
        assert {"api-https", "app-https", "svc-https"} <= names
        listener = next(o for o in gateway["objects"] if o["name"] == "svc-https")
        assert listener["fields"]["port"] == "443"
        assert listener["fields"]["programmed"] == "true"
        for c in body["components"]:
            for f in [*c["facts"], c["headline"] or {"value": ""}]:
                assert not any("\u4e00" <= ch <= "\u9fff" for ch in f["value"]), f

    async def test_admission_policies_are_a_checked_item(self, sm, fake_auto_ready, client):
        """Fails when a missing admission policy stays invisible: without it the cluster admits
        every Pod and nothing else reports that."""
        from app.modules.nodes.patrol import node_spec_patrol

        headers = await admin_headers(sm, client, role="readonly")

        async def admission() -> dict:
            await node_spec_patrol(sm)
            body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
            return next(c for c in body["components"] if c["key"] == "admission")

        item = await admission()
        assert item["state"] == "ok" and item["headline"]["value"] == "3/3"
        assert item["facts"] == [] and item["fix_hint"] is None

        fake_auto_ready.probe_admission_missing = {"superdl-tenant-pod-baseline"}
        item = await admission()
        assert item["state"] == "down" and item["headline"]["value"] == "2/3"
        assert item["facts"] == [
            {"key": "policiesMissing", "value": "superdl-tenant-pod-baseline", "tone": "bad"}
        ]
        assert "admission/tenant-restrictions.yaml" in item["fix_hint"]

    def test_admission_policies_not_read_are_unknown(self):
        """Fails when an unreadable policy list reads as either verdict."""
        assert health.admission_facts([]).state == "unknown"

    async def test_status_empty_cache_shows_checklist(self, sm, client):
        """Without a probe cache the component state is unknown and the install commands are still
        returned."""
        from app.modules.nodes.models import ClusterStatus

        async with sm() as session:
            row = await session.get(ClusterStatus, 1)
            if row:
                await session.delete(row)
                await session.commit()
        headers = await admin_headers(sm, client)
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        assert body["api_reachable"] is False and body["probed_at"] is None
        comp = {c["key"]: c for c in body["components"]}
        assert comp["hami"]["state"] == "unknown" and comp["hami"]["fix_hint"]
        assert "apply.sh" in comp["monitoring"]["fix_hint"]
        assert "apply.sh <full|light>" in comp["monitoring"]["fix_hint"]

    async def test_stale_probe_is_unknown_not_green(self, sm, fake_auto_ready, client):
        """A stale snapshot returns unknown without repair commands."""
        from datetime import timedelta

        from app.modules.nodes.models import ClusterStatus
        from app.modules.nodes.patrol import node_spec_patrol

        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        assert all(c["state"] == "ok" for c in body["components"])
        async with sm() as session:
            row = await session.get(ClusterStatus, 1)
            assert row is not None
            row.probed_at = row.probed_at - timedelta(minutes=11)
            await session.commit()
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        assert all(c["state"] == "unknown" for c in body["components"])
        assert all(c["fix_hint"] is None for c in body["components"])
        comp = {c["key"]: c for c in body["components"]}
        assert comp["nodes"]["headline"]["value"] == "4/4"

    async def test_api_unreachable_is_unknown(self, sm, fake_auto_ready, client):
        """With the API unreachable the component state is unknown."""
        from app.modules.nodes.patrol import node_spec_patrol

        await node_spec_patrol(sm)
        fake_auto_ready.fail_probe = True
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        assert all(c["state"] == "unknown" for c in body["components"])

    async def test_fix_hint_env_follows_probed_distro(self, sm, fake_auto_ready, client):
        """The repair command tier follows the probed distribution: k3s → -e light."""
        from app.modules.nodes.patrol import node_spec_patrol

        fake_auto_ready.probe_hami_ready = False
        fake_auto_ready.probe_k8s_version = "v1.36.3+k3s1"
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        assert body["distro"] == "k3s"
        comp = {c["key"]: c for c in body["components"]}
        assert comp["hami"]["fix_hint"] == "deploy/cluster/apply.sh light -l name=hami"

    async def test_storage_component_merges_csi_and_ceph_status(
        self, sm, fake_auto_ready, client, ceph
    ):
        """The storage item is down without the CSI driver, ok with it and a fresh Ceph probe,
        and down again when the storage patrol cannot reach Ceph."""
        from app.modules.nodes.patrol import node_spec_patrol
        from app.modules.orchestrator.storage_patrol import storage_patrol

        fake_auto_ready.probe_ceph_csi_ready = False
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        storage = {c["key"]: c for c in body["components"]}["storage"]
        assert storage["state"] == "down"
        assert _fact(storage, "csiDriver") == ("-", "bad")
        fake_auto_ready.probe_ceph_csi_ready = True
        await node_spec_patrol(sm)
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        storage = {c["key"]: c for c in body["components"]}["storage"]
        assert storage["state"] == "ok"
        assert _fact(storage, "csiDriver") == ("cephfs.csi.ceph.com", "normal")
        assert _fact(storage, "cephCluster") == ("reachable", "normal")
        ceph.unreachable = True
        await storage_patrol(sm)
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        storage = {c["key"]: c for c in body["components"]}["storage"]
        assert storage["state"] == "down"
        assert _fact(storage, "cephCluster") == ("unreachable", "bad")

    async def test_kata_with_empty_pool_is_disabled_not_ok(self, sm, fake_auto_ready, client):
        """The kata pool without Ready nodes is disabled."""
        from app.modules.nodes.patrol import node_spec_patrol

        fake_auto_ready.pool_capacity.pop("kata", None)
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        kata = {c["key"]: c for c in body["components"]}["kata_runtimeclass"]
        assert kata["state"] == "disabled"
        assert kata["headline"] == {"key": "poolNodes", "value": "0", "tone": "normal"}
        assert _fact(kata, "runtimeClass")[0] == "kata-qemu-nvidia-gpu"
        assert body["pools_ready"].get("kata", 0) == 0

    async def test_kata_pool_counts_only_ready_nodes(self, sm, fake_auto_ready, client):
        """The kata pool node count counts Ready nodes only."""
        from app.core.k8s.base import NodeInfo
        from app.modules.nodes.patrol import node_spec_patrol

        fake_auto_ready.pool_capacity.pop("kata", None)
        fake_auto_ready.extra_nodes = [
            NodeInfo(
                name=f"kata-dead-{i}",
                pool_label="kata",
                gpu_total=8,
                status="NotReady",
            )
            for i in range(3)
        ]
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        assert body["pools"]["kata"] == 3 and body["pools_ready"].get("kata", 0) == 0
        kata = {c["key"]: c for c in body["components"]}["kata_runtimeclass"]
        assert kata["state"] == "disabled" and kata["headline"]["value"] == "0"
        assert {o["fields"]["status"] for o in kata["objects"]} == {"NotReady"}

    async def test_partial_operand_rollout_is_degraded(self, sm, fake_auto_ready, client):
        """gpu-operator operands not all ready → degraded."""
        from app.modules.nodes.patrol import node_spec_patrol

        fake_auto_ready.probe_gpu_operand_ready = 1
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        comp = {c["key"]: c for c in body["components"]}
        assert comp["gpu_operator"]["state"] == "degraded"
        assert comp["gpu_operator"]["headline"]["value"] == "3/9"
        assert "apply.sh" in comp["gpu_operator"]["fix_hint"]
        assert comp["dcgm"]["state"] == "degraded" and comp["dcgm"]["headline"]["value"] == "1/3"

    async def test_one_bad_listener_degrades_gateway(self, sm, fake_auto_ready, client):
        """Any listener not Programmed degrades the gateway and the object table shows its
        state."""
        from app.modules.nodes.patrol import node_spec_patrol

        fake_auto_ready.probe_unprogrammed_listeners = ("svc-https",)
        await node_spec_patrol(sm)
        headers = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/cluster/status", headers=headers)).json()
        gateway = {c["key"]: c for c in body["components"]}["gateway"]
        assert gateway["state"] == "degraded" and gateway["headline"]["value"] == "5/6"
        bad = next(o for o in gateway["objects"] if o["name"] == "svc-https")
        assert bad["fields"]["programmed"] == "false" and bad["fields"]["reason"] == "Invalid"

    async def test_test_connection_upserts_and_returns(self, sm, fake_auto_ready, client):
        headers = await admin_headers(sm, client)
        resp = await client.post("/api/admin/v1/cluster/test-connection", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["api_reachable"] is True
        async with sm() as session:
            row = await service.get_cluster_status(session)
        assert row is not None and row.hami_ready

    async def test_test_connection_unreachable_502(self, sm, fake_auto_ready, client):
        fake_auto_ready.fail_probe = True
        headers = await admin_headers(sm, client)
        resp = await client.post("/api/admin/v1/cluster/test-connection", headers=headers)
        assert resp.status_code == 502, resp.text
        body = resp.json()
        assert body["code"] == "CLUSTER_NOT_READY"
        assert "fake: connection refused" in body["message"]
        async with sm() as session:
            row = await service.get_cluster_status(session)
        assert row is not None and row.api_reachable is False and row.error


class TestComponentProbe:
    """Diagnostic, degradation and permission contracts of the live component probe."""

    async def test_probe_returns_pod_level_reasons(self, sm, fake_auto_ready, client):
        """The live probe returns Pod-level diagnostics and events."""
        from app.core.k8s.base import ComponentObject

        fake_auto_ready.detail_pods = {
            "hami": (
                ComponentObject(
                    name="hami-scheduler-abc",
                    fields={
                        "namespace": "kube-system",
                        "phase": "Pending",
                        "node": "spark-fdd3",
                        "reason": "ImagePullBackOff",
                        "restarts": "0",
                    },
                ),
            )
        }
        fake_auto_ready.detail_events = {
            "hami": (
                ComponentObject(
                    name="hami-scheduler-abc",
                    fields={
                        "reason": "Failed",
                        "message": "Back-off pulling image",
                        "count": "7",
                        "lastSeen": "2026-09-14T10:00:00Z",
                    },
                ),
            )
        }
        headers = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/cluster/components/hami/probe", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["key"] == "hami"
        assert body["pods"][0]["fields"]["reason"] == "ImagePullBackOff"
        assert body["events"][0]["fields"]["count"] == "7"
        assert _fact(body, "podsNotReady") == ("1", "bad")

    async def test_probe_failure_degrades_to_503_not_500(self, sm, fake_auto_ready, client):
        """A failed live probe returns 503, the snapshot stays readable."""
        fake_auto_ready.fail_probe = True
        headers = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/cluster/components/gateway/probe", headers=headers)
        assert resp.status_code == 503, resp.text
        assert resp.json()["message_key"] == "nodes.componentProbeFailed"
        assert (
            await client.get("/api/admin/v1/cluster/status", headers=headers)
        ).status_code == 200

    async def test_probe_unknown_key_404(self, sm, fake_auto_ready, client):
        headers = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/cluster/components/nope/probe", headers=headers)
        assert resp.status_code == 404, resp.text

    async def test_probe_rate_limited(self, sm, fake_auto_ready, client):
        """A component probe beyond the rate limit returns 429."""
        from app.modules.nodes import service as nodes_service

        headers = await admin_headers(sm, client, role="readonly")
        for _ in range(nodes_service.COMPONENT_PROBE_MAX_PER_HOUR):
            assert (
                await client.get("/api/admin/v1/cluster/components/dcgm/probe", headers=headers)
            ).status_code == 200
        resp = await client.get("/api/admin/v1/cluster/components/dcgm/probe", headers=headers)
        assert resp.status_code == 429, resp.text


def _facts_with(pool: str) -> dict[str, health.ComponentFacts]:
    """One ready node in `pool`, the shared scheduler up, nothing scheduled for the shared device
    plugin and the metrics exporter."""
    rows = health.ProbeRows(
        nodes=[health.NodeRow("n1", pool, ready=True)],
        hami_scheduler=health.WorkloadRow("hami-scheduler", "kube-system", 1, 1),
        hami_device_plugin=health.WorkloadRow("hami-device-plugin", "kube-system", 0, 0),
        dcgm=[health.WorkloadRow("nvidia-dcgm-exporter", "gpu-operator", 0, 0)],
    )
    return health.build_facts(rows, csi_driver="cephfs.csi.ceph.com")


def test_components_no_node_uses_are_not_in_use() -> None:
    """A pool the operator emptied leaves its DaemonSets with nothing scheduled; a failure reports
    shared scheduling and the GPU metrics as broken and the platform as down."""
    facts = _facts_with("kata")
    assert (facts["hami"].state, facts["dcgm"].state) == ("disabled", "disabled")


def test_nothing_scheduled_on_a_pool_with_nodes_is_down() -> None:
    """Nodes in the shared pool without the device plugin or the exporter is a fault."""
    facts = _facts_with("hami")
    assert (facts["hami"].state, facts["dcgm"].state) == ("down", "down")


def test_cordoned_node_is_listed_without_degrading_the_nodes_component() -> None:
    """A node the operator stopped selling is not an outage; a node that is not ready is."""
    paused = health.NodeRow("n1", "kata", ready=True, schedulable=False)
    lost = health.NodeRow("n2", "kata", ready=False)
    up = health.NodeRow("n3", "kata", ready=True)
    facts = health.nodes_facts([paused, up], {"kata": 1})
    assert facts.state == "ok" and [o.name for o in facts.objects] == ["n1"]
    assert health.nodes_facts([paused, lost], {}).state == "degraded"
    assert health.nodes_facts([lost], {}).state == "down"
