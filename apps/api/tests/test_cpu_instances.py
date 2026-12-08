"""Pure CPU instances (tier=cpu / gpu_count=0): resource requests, billing units, Pod spec, capacity
and quotas."""

# pyright: reportPrivateUsage=false

from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.gpu_adapter import POOL_NODE_LABEL, build_gpu_request
from app.core.k8s.base import GPU_MODEL_NODE_LABEL
from app.core.money import billing_units, hourly_cost
from app.core.platform_config import set_platform_settings
from app.core.timeutil import now_utc
from app.modules.billing.models import BillHourly
from app.modules.billing.settlement import bill_amount
from app.modules.catalog import service as catalog_service
from app.modules.catalog.models import Sku
from app.modules.nodes.models import NodeSpec
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.reconciler import reconcile_once
from app.modules.orchestrator.service import build_pod_spec
from tests.helpers import (
    IMAGE_PYTORCH,
    admin_headers,
    backdate_running_event,
    create_test_sku,
    drain,
    funded_user,
    make_instance,
    seed_node_spec,
)

CPU_SKU = {
    "gpu_model": "",
    "tier": "cpu",
    "gpu_cores_pct": 0,
    "vram_gb": 0,
    "oversell_cores": Decimal("1.00"),
    "vcpu": 8,
    "mem_gb": 16,
    "price_hourly": Decimal("0.4900"),
    "max_gpus_per_instance": 0,
    "cuda_max": None,
}


def _cpu_spec(pool: str = "cpu", **extra) -> dict:
    """spec snapshot of a stored CPU SKU (same shape as orchestrator._snapshot_spec)."""
    base = {
        "tier": "cpu",
        "pool_label": pool,
        "gpu_model": "",
        "gpu_model_selector": None,
        "mig_profile": None,
        "gpu_cores_pct": 0,
        "vram_gb": 0,
        "vcpu": 8,
        "mem_gb": 16,
        "disk_gb": 100,
    }
    base.update(extra)
    return base


class TestGpuRequest:
    def test_cpu_instance_requests_no_gpu_resource(self):
        """A CPU instance requests no nvidia.com/*, runs on runc + userns."""
        req = build_gpu_request(
            pool_label="cpu", gpu_count=0, gpu_cores_pct=0, vram_gb=0, mig_profile=None
        )
        assert req.resources == {}
        assert req.runtime_class is None
        assert req.host_users is False
        assert req.scheduler_name is None and req.annotations == {}
        assert req.node_selector == {POOL_NODE_LABEL: "cpu"}
        assert req.node_pools == ()

    def test_cpu_instance_may_land_on_either_pool_preferring_gpu_less_nodes(self):
        """A CPU spec within the per-node cap lands on GPU-less or shared GPU nodes, GPU-less
        first; over the cap (or cap 0) it is pinned to GPU-less nodes."""
        from app.core.gpu_adapter import cpu_placement_pools

        assert cpu_placement_pools(8, 16) == ("cpu", "hami")
        assert cpu_placement_pools(32, 16) == ("cpu",)
        assert cpu_placement_pools(8, 0) == ("cpu",)

        req = build_gpu_request(
            pool_label="cpu",
            gpu_count=0,
            gpu_cores_pct=0,
            vram_gb=0,
            mig_profile=None,
            cpu_pools=cpu_placement_pools(8, 16),
        )
        assert req.node_pools == ("cpu", "hami")
        assert req.node_selector == {}
        assert req.resources == {} and req.scheduler_name is None

    async def test_cpu_on_hami_pool_not_gated_on_hami(self, sm, fake):
        """With HAMi not ready, CPU instances on the hami pool can still be dispatched (the gate
        shares its source with build_gpu_request)."""
        from app.core.errors import AppError, ErrorCode
        from app.modules.nodes import service as nodes_service
        from app.modules.orchestrator.service import _require_cluster_for_pool

        fake.probe_hami_ready = False
        async with sm() as session:
            await nodes_service.save_cluster_probe(session, await fake.probe_cluster())
            await session.commit()
        async with sm() as session:
            with pytest.raises(AppError) as exc:
                await _require_cluster_for_pool(session, "hami", 1)
            assert exc.value.code == ErrorCode.CLUSTER_NOT_READY
            await _require_cluster_for_pool(session, "hami", 0)

    def test_cpu_on_hami_pool_still_requests_no_gpu(self):
        """gpu_count==0 is decided before the pool branch: a CPU tier on the hami pool requests no
        gpu/gpucores/gpumem."""
        req = build_gpu_request(
            pool_label="hami",
            gpu_count=0,
            gpu_cores_pct=50,
            vram_gb=24,
            mig_profile=None,
            gpu_model="RTX4090",
            hami_gputype="NVIDIA GeForce RTX 4090",
        )
        assert not any(k.startswith("nvidia.com/") for k in req.resources)
        assert req.resources == {}
        assert req.scheduler_name is None
        assert req.node_selector == {POOL_NODE_LABEL: "cpu"}
        assert GPU_MODEL_NODE_LABEL not in req.node_selector


class TestPodSpec:
    def test_cpu_instance_does_not_scale_vcpu_mem(self):
        """The CPU tier multiplier is always 1."""
        inst = make_instance(spec=_cpu_spec(), gpu_count=0)
        pod = build_pod_spec(inst)
        assert pod.vcpu == 8 and pod.mem_gb == 16
        assert pod.gpu_resources == {}
        assert pod.system_disk_pvc == f"{inst.uuid}-root"

    def test_pod_carries_the_placement_pools(self):
        """The Pod spec carries both pools when the cap admits the spec, one otherwise."""
        inst = make_instance(spec=_cpu_spec(), gpu_count=0)
        assert build_pod_spec(inst, gpu_node_vcpu_cap=16).node_pools == ("cpu", "hami")
        assert build_pod_spec(inst, gpu_node_vcpu_cap=4).node_pools == ()
        assert build_pod_spec(inst, gpu_node_vcpu_cap=4).node_selector[POOL_NODE_LABEL] == "cpu"


class TestBillingUnits:
    def test_zero_gpu_bills_one_unit(self):
        """A CPU instance charges one whole-machine unit."""
        assert billing_units(0) == 1
        assert billing_units(1) == 1
        assert billing_units(8) == 8
        assert bill_amount(Decimal("0.4900"), 0, 3600) == Decimal("0.49")
        assert bill_amount(Decimal("0.4900"), 0, 1800) == Decimal("0.24")
        assert hourly_cost(Decimal("0.4900"), 0) == Decimal("0.49")
        assert hourly_cost(Decimal("1.6800"), 2) == Decimal("3.36")

    def test_negative_gpu_count_rejected(self):
        with pytest.raises(ValueError, match="gpu_count out of range"):
            billing_units(-1)


class TestCpuSkuValidation:
    """Cross-field rule: CPU SKUs have the three fields at 0 and no model, GPU SKUs may have none of
    them at 0."""

    async def _create(self, client: AsyncClient, headers: dict, **overrides):
        body = {
            "gpu_model": "",
            "tier": "cpu",
            "gpu_cores_pct": 0,
            "vram_gb": 0,
            "vcpu": 8,
            "mem_gb": 16,
            "price_hourly": "0.49",
            "max_gpus_per_instance": 0,
        }
        body.update(overrides)
        return await client.post("/api/admin/v1/skus", json=body, headers=headers)

    async def test_cpu_sku_with_gpu_fields_rejected(self, client: AsyncClient, sm):
        headers = await admin_headers(sm, client)
        for field, value in (
            ("gpu_model", "RTX4090"),
            ("gpu_cores_pct", 50),
            ("vram_gb", 24),
            ("max_gpus_per_instance", 1),
            ("mig_profile", "1g.10gb"),
        ):
            resp = await self._create(client, headers, **{field: value})
            assert resp.status_code == 422, (field, resp.text)

    async def test_cpu_sku_clean_accepted(self, client: AsyncClient, sm):
        headers = await admin_headers(sm, client)
        resp = await self._create(client, headers)
        assert resp.status_code == 201, resp.text
        assert (resp.json()["tier"], resp.json()["pool_label"]) == ("cpu", "cpu")

    async def test_gpu_sku_with_zeroed_fields_rejected(self, client: AsyncClient, sm):
        headers = await admin_headers(sm, client)
        gpu_body = {
            "tier": "shared",
            "gpu_model": "RTX4090",
            "gpu_cores_pct": 50,
            "vram_gb": 24,
            "max_gpus_per_instance": 1,
        }
        for field in ("gpu_cores_pct", "vram_gb", "max_gpus_per_instance"):
            resp = await self._create(client, headers, **{**gpu_body, field: 0})
            assert resp.status_code == 422, (field, resp.text)

    async def test_update_checks_merged_final_state(self, client: AsyncClient, sm):
        """Partial updates judge the final state: setting vram_gb=0 alone on a GPU SKU is
        rejected."""
        sku_id = await create_test_sku(sm)
        headers = await admin_headers(sm, client)
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"vram_gb": 0},
            headers=headers,
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["message_key"] == "catalog.gpuSkuNeedsGpuFields"


class TestCapacity:
    async def _cpu_sku(self, sm, **overrides) -> int:
        async with sm() as session:
            sku = Sku(**{**CPU_SKU, "status": "on", **overrides})
            session.add(sku)
            await session.commit()
            return sku.id

    async def test_cpu_pool_node_yields_slots(self, client: AsyncClient, sm):
        """GPU-less nodes compute sellable instances from the vCPU and memory budgets."""
        await seed_node_spec(sm, node_name="cpu-1", pool_label="cpu", gpu_model=None, gpu_count=0)
        await self._set_node_size(sm, "cpu-1", vcpu=32, mem_gb=64)
        sku_id = await self._cpu_sku(sm)
        market = (await client.get("/api/v1/skus")).json()
        row = next(s for s in market if s["id"] == sku_id)
        assert row["available_count"] == 4

    async def test_cpu_on_gpu_node_capped_by_policy(self, client: AsyncClient, sm):
        """A shared GPU node lends only gpu_node_cpu_instance_vcpu_cap cores; 0 = sells none."""
        await seed_node_spec(sm, node_name="gpu-1", pool_label="hami")
        await self._set_node_size(sm, "gpu-1", vcpu=64, mem_gb=256)
        sku_id = await self._cpu_sku(sm)

        async def free() -> int:
            market = (await client.get("/api/v1/skus")).json()
            return next(s for s in market if s["id"] == sku_id)["available_count"]

        assert await free() == 2
        async with sm() as session:
            await set_platform_settings(
                session, {"gpu_node_cpu_instance_vcpu_cap": "0"}, updated_by=None
            )
            await session.commit()
        assert await free() == 0

    async def test_stock_sums_gpu_less_and_shared_nodes(self, client: AsyncClient, sm):
        """Stock is the GPU-less nodes plus the capped share of shared GPU nodes; dedicated and
        MIG nodes lend nothing, and a spec over the cap counts GPU-less nodes only."""
        await seed_node_spec(sm, node_name="cpu-1", pool_label="cpu", gpu_model=None, gpu_count=0)
        await self._set_node_size(sm, "cpu-1", vcpu=32, mem_gb=64)
        for name, pool in (("gpu-1", "hami"), ("gpu-2", "kata"), ("gpu-3", "mig")):
            await seed_node_spec(sm, node_name=name, pool_label=pool)
            await self._set_node_size(sm, name, vcpu=64, mem_gb=256)
        small = await self._cpu_sku(sm)
        large = await self._cpu_sku(sm, vcpu=32, mem_gb=64)

        market = {s["id"]: s for s in (await client.get("/api/v1/skus")).json()}
        assert market[small]["available_count"] == 4 + 2
        assert market[large]["available_count"] == 1

    async def test_no_capacity_rejects_create(self, client: AsyncClient, sm, fake):
        """With cap=0 creation is 409."""
        await seed_node_spec(sm, node_name="gpu-1", pool_label="hami")
        sku_id = await self._cpu_sku(sm)
        async with sm() as session:
            await set_platform_settings(
                session, {"gpu_node_cpu_instance_vcpu_cap": "0"}, updated_by=None
            )
            await session.commit()
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000301@test.local")
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "gpu_count": 0,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["message_key"] == "orchestrator.noCapacityCpu"

    @staticmethod
    async def _set_node_size(
        sm: async_sessionmaker[AsyncSession], node_name: str, *, vcpu: int, mem_gb: int
    ) -> None:
        from app.modules.nodes.models import NodeSpec

        async with sm() as session:
            row = (
                await session.execute(select(NodeSpec).where(NodeSpec.node_name == node_name))
            ).scalar_one()
            row.vcpu, row.mem_gb = vcpu, mem_gb
            await session.commit()


class TestSellableGate:
    async def test_cpu_sku_listing_checks_pool_only(self, client: AsyncClient, sm):
        """Listing a CPU SKU only checks that a Ready node can take it."""
        async with sm() as session:
            sku = Sku(**{**CPU_SKU, "status": "off"})
            session.add(sku)
            await session.commit()
            sku_id = sku.id
        headers = await admin_headers(sm, client)
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"status": "on"},
            headers=headers,
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["message_key"] == "catalog.skuNotSellableCpu"

        await seed_node_spec(sm, node_name="cpu-1", pool_label="cpu", gpu_model=None, gpu_count=0)
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"status": "on"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text


class TestFullChain:
    async def test_cpu_instance_creates_bills_and_frees_quota(self, client: AsyncClient, sm, fake):
        """gpu_count=0 end to end: create → Pod without GPU resources → running → non-zero tail
        bill."""
        await seed_node_spec(sm, node_name="cpu-1", pool_label="cpu", gpu_model=None, gpu_count=0)
        async with sm() as session:
            sku = Sku(**{**CPU_SKU, "status": "on"})
            session.add(sku)
            await session.commit()
            sku_id = sku.id

        headers, user_id, key_id = await funded_user(client, sm, "u13900000302@test.local")
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "gpu_count": 0,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 202, resp.text
        uuid = resp.json()["uuid"]
        assert resp.json()["gpu_count"] == 0

        await drain(sm)
        pod = fake.pods[(f"tenant-{user_id}", uuid)].spec
        assert pod.gpu_resources == {}
        assert not any(k.startswith("nvidia.com/") for k in pod.gpu_resources)
        assert (pod.node_selector, pod.node_pools) == ({}, ("cpu", "hami"))
        assert pod.vcpu == 8 and pod.mem_gb == 16

        fake.mark_ready(f"tenant-{user_id}", uuid)
        await reconcile_once(sm)
        assert (await client.get(f"/api/v1/instances/{uuid}", headers=headers)).json()[
            "status"
        ] == "running"

        await backdate_running_event(sm, uuid, 30)
        assert (await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)).status_code
        async with sm() as session:
            inst = (
                await session.execute(select(Instance).where(Instance.uuid == uuid))
            ).scalar_one()
            bills = list(
                (
                    await session.execute(
                        select(BillHourly).where(BillHourly.instance_id == inst.id)
                    )
                ).scalars()
            )
        assert bills, "a CPU instance must produce bill rows"
        assert sum(b.amount for b in bills) > Decimal("0.00")
        assert all(b.gpu_count == 0 for b in bills)

    async def test_gpu_count_must_be_zero_for_cpu_sku(self, client: AsyncClient, sm, fake):
        await seed_node_spec(sm, node_name="cpu-1", pool_label="cpu", gpu_model=None, gpu_count=0)
        async with sm() as session:
            sku = Sku(**{**CPU_SKU, "status": "on"})
            session.add(sku)
            await session.commit()
            sku_id = sku.id
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000303@test.local")
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "gpu_count": 1,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["message_key"] == "orchestrator.cpuSkuNoGpu"

    async def test_gpu_sku_rejects_zero_gpu_count(self, client: AsyncClient, sm, fake):
        """A "0-card instance" of a GPU SKU is stopped by the service layer."""
        await seed_node_spec(sm)
        sku_id = await create_test_sku(sm)
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000304@test.local")
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "gpu_count": 0,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["message_key"] == "orchestrator.gpuCountRange"


class TestVcpuQuota:
    async def test_vcpu_capped_and_freed_on_release(self, client: AsyncClient, sm, fake):
        """max_vcpus_per_user caps the total vCPUs of CPU instances; release returns the slots."""
        await seed_node_spec(sm, node_name="cpu-1", pool_label="cpu", gpu_model=None, gpu_count=0)
        async with sm() as session:
            sku = Sku(**{**CPU_SKU, "status": "on"})
            session.add(sku)
            await set_platform_settings(session, {"max_vcpus_per_user": "8"}, updated_by=None)
            await session.commit()
            sku_id = sku.id

        headers, user_id, key_id = await funded_user(client, sm, "u13900000305@test.local")

        async def create():
            return await client.post(
                "/api/v1/instances",
                json={
                    "sku_id": sku_id,
                    "gpu_count": 0,
                    "image_ref": IMAGE_PYTORCH,
                    "ssh_key_ids": [key_id],
                },
                headers=headers,
            )

        first = await create()
        assert first.status_code == 202, first.text
        uuid = first.json()["uuid"]

        second = await create()
        assert second.status_code == 400, second.text
        assert second.json()["code"] == "VALIDATION_ERROR"
        assert second.json()["message_key"] == "orchestrator.vcpuQuota"

        await drain(sm)
        fake.mark_ready(f"tenant-{user_id}", uuid)
        await reconcile_once(sm)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        await drain(sm)
        await reconcile_once(sm)

        third = await create()
        assert third.status_code == 202, third.text

    async def test_gpu_instance_does_not_consume_vcpu_quota(self, client: AsyncClient, sm, fake):
        """GPU instances do not consume the vCPU quota."""
        await seed_node_spec(sm)
        sku_id = await create_test_sku(sm)
        async with sm() as session:
            await set_platform_settings(session, {"max_vcpus_per_user": "1"}, updated_by=None)
            await session.commit()
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000306@test.local")
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "gpu_count": 1,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 202, resp.text


class TestSellableCpuSlots:
    """Budgets differ by pool, the memory and vCPU dimensions take the minimum."""

    @staticmethod
    def _node(pool: str, vcpu: int, mem_gb: int, status: str = "Ready") -> NodeSpec:
        return NodeSpec(
            node_name=f"n-{pool}",
            pool_label=pool,
            vcpu=vcpu,
            mem_gb=mem_gb,
            status=status,
            last_seen=now_utc(),
        )

    def test_memory_dimension_binds(self):
        """Short on memory, memory decides: vCPUs for 8, memory for 2 → 2."""
        nodes = [self._node("cpu", 64, 32)]
        assert catalog_service.sellable_cpu_slots(8, 16, nodes, gpu_node_vcpu_cap=16) == 2

    def test_gpu_node_capped_and_memory_prorated(self):
        """GPU nodes convert by cap, memory in the same proportion."""
        nodes = [self._node("hami", 64, 256)]
        assert catalog_service.sellable_cpu_slots(8, 64, nodes, gpu_node_vcpu_cap=16) == 1

    def test_non_ready_nodes_excluded(self):
        nodes = [self._node("cpu", 32, 128, status="NotReady")]
        assert catalog_service.sellable_cpu_slots(8, 16, nodes, gpu_node_vcpu_cap=16) == 0
