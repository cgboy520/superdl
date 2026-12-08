"""Listing hard check (SKU_NOT_SELLABLE/force), capacity preview, SKU list capacity columns."""

from decimal import Decimal

from httpx import AsyncClient

from tests.helpers import (
    admin_headers,
    create_test_sku,
    seed_instance,
    seed_node_spec,
)


async def seed_4090_node(
    sm, *, node_name: str = "gpu-node-1", gpu_count: int = 4, status: str = "Ready"
) -> None:
    """Insert a label-converged hami node, model RTX4090, 24G VRAM."""
    await seed_node_spec(
        sm,
        node_name=node_name,
        gpu_model_raw="NVIDIA GeForce RTX 4090",
        label_synced=True,
        gpu_count=gpu_count,
        vram_gb=24,
        disk_gb=2000,
        status=status,
    )


class TestSellableGate:
    async def test_turn_on_without_matching_node_409(self, client: AsyncClient, sm):
        sku_id = await create_test_sku(
            sm,
            status="off",
            gpu_model="L40S",
        )
        headers = await admin_headers(sm, client)
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"status": "on"},
            headers=headers,
        )
        assert resp.status_code == 409, resp.text
        body = resp.json()
        assert body["code"] == "SKU_NOT_SELLABLE"
        assert body["message_key"] == "catalog.skuNotSellable"
        assert body["params"] == {"model": "L40S", "tier": "shared"}

    async def test_matching_ready_node_passes(self, client: AsyncClient, sm):
        await seed_4090_node(sm)
        sku_id = await create_test_sku(sm, status="off")
        headers = await admin_headers(sm, client)
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"status": "on"},
            headers=headers,
        )
        assert resp.status_code == 200

    async def test_not_ready_node_rejected(self, client: AsyncClient, sm):
        await seed_4090_node(sm, status="NotReady")
        sku_id = await create_test_sku(sm, status="off")
        headers = await admin_headers(sm, client)
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"status": "on"},
            headers=headers,
        )
        assert resp.status_code == 409

    async def test_off_and_edit_skip_gate(self, client: AsyncClient, sm):
        """Delisting and editing a listed SKU skip the check (only the off→on edge)."""
        sku_id = await create_test_sku(sm, status="on", gpu_model="L40S")
        headers = await admin_headers(sm, client)
        r1 = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"vcpu": 16},
            headers=headers,
        )
        r2 = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"status": "off"},
            headers=headers,
        )
        assert r1.status_code == 200 and r2.status_code == 200


class TestCapacityPreview:
    async def test_numbers_and_est(self, client: AsyncClient, sm):
        await seed_4090_node(sm)
        await seed_4090_node(sm, node_name="gpu-node-2", gpu_count=2, status="NotReady")
        headers = await admin_headers(sm, client, role="readonly")
        resp = await client.get(
            "/api/admin/v1/skus/capacity-preview",
            params={
                "gpu_model": "RTX4090",
                "tier": "shared",
                "gpu_cores_pct": 50,
                "oversell_cores": "1.50",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["matching_nodes"] == 2
        assert body["ready_gpus"] == 4 and body["total_gpus"] == 6
        assert body["est_instances"] == 4 * 3
        assert body["warnings"] == []

    async def test_vram_warning_and_no_node(self, client: AsyncClient, sm):
        await seed_4090_node(sm)
        headers = await admin_headers(sm, client)
        resp = await client.get(
            "/api/admin/v1/skus/capacity-preview",
            params={
                "gpu_model": "RTX4090",
                "tier": "shared",
                "vram_gb": 48,
            },
            headers=headers,
        )
        codes = [w["code"] for w in resp.json()["warnings"]]
        assert codes == ["vram_exceeds_node"]
        resp2 = await client.get(
            "/api/admin/v1/skus/capacity-preview",
            params={"gpu_model": "H20", "tier": "dedicated"},
            headers=headers,
        )
        body2 = resp2.json()
        assert body2["ready_gpus"] == 0
        assert [w["code"] for w in body2["warnings"]] == ["no_ready_node"]

    async def test_unrecognized_model_warning(self, client: AsyncClient, sm):
        headers = await admin_headers(sm, client)
        resp = await client.get(
            "/api/admin/v1/skus/capacity-preview",
            params={"gpu_model": "Banana 9000", "tier": "shared"},
            headers=headers,
        )
        codes = [w["code"] for w in resp.json()["warnings"]]
        assert "unrecognized_model" in codes and "no_ready_node" in codes

    async def test_dedicated_on_a_card_that_cannot_pass_through_warns(self, client, sm):
        headers = await admin_headers(sm, client)
        resp = await client.get(
            "/api/admin/v1/skus/capacity-preview",
            params={"gpu_model": "GB10", "tier": "dedicated"},
            headers=headers,
        )
        assert "tier_blocked" in [w["code"] for w in resp.json()["warnings"]]

    async def test_mig_preview_counts_slices_from_the_table(self, client: AsyncClient, sm):
        """A MIG SKU's estimate is cards × slices per card, known before the layout is applied;
        the pending layout and a layout held by another slice are flagged."""
        from app.modules.nodes.models import MigLayout
        from tests.helpers import make_sku

        await seed_node_spec(
            sm, node_name="mig-1", pool_label="mig", gpu_model="H100-80G", gpu_count=4
        )
        headers = await admin_headers(sm, client)

        async def preview(profile: str) -> dict:
            resp = await client.get(
                "/api/admin/v1/skus/capacity-preview",
                params={"gpu_model": "H100-80G", "tier": "shared", "mig_profile": profile},
                headers=headers,
            )
            assert resp.status_code == 200, resp.text
            return resp.json()

        body = await preview("1g.10gb")
        assert (body["ready_gpus"], body["est_instances"]) == (4, 28)
        assert [w["code"] for w in body["warnings"]] == ["mig_layout_pending"]

        async with sm() as session:
            session.add(MigLayout(gpu_model="H100-80G", profile="1g.10gb"))
            session.add(
                make_sku(gpu_model="H100-80G", mig_profile="1g.10gb", gpu_cores_pct=14, vram_gb=10)
            )
            await session.commit()
        body = await preview("3g.40gb")
        assert body["est_instances"] == 8
        assert [w["code"] for w in body["warnings"]] == ["mig_layout_conflict"]


class TestSkuListAssembly:
    async def test_capacity_and_sold_columns(self, client: AsyncClient, sm):
        await seed_4090_node(sm)
        sku_id = await create_test_sku(sm)
        await seed_instance(
            sm,
            user_id=1,
            sku_id=sku_id,
            name="cap-test",
            status="running",
            gpu_count=2,
            spec={},
            wallet_credit=False,
        )
        headers = await admin_headers(sm, client)
        resp = await client.get("/api/admin/v1/skus", headers=headers)
        row = next(r for r in resp.json() if r["id"] == sku_id)
        assert row["capacity_gpus"] == 4
        assert row["actual_oversell"] == "0.25"
        assert Decimal(row["sold_share"]) == Decimal("0.17")
        assert (row["sold_units"], row["capacity_units"]) == (2, 12)

    async def test_empty_ledger_defaults(self, client: AsyncClient, sm):
        sku_id = await create_test_sku(sm)
        headers = await admin_headers(sm, client)
        resp = await client.get("/api/admin/v1/skus", headers=headers)
        row = next(r for r in resp.json() if r["id"] == sku_id)
        assert row["capacity_gpus"] == 0
        assert row["sold_share"] is None and row["actual_oversell"] is None


class TestGpuModelAggregates:
    async def test_per_gpu_ratio_min_across_nodes(self, client: AsyncClient, sm):
        await seed_4090_node(sm)
        await seed_4090_node(sm, node_name="gpu-node-2", gpu_count=8)
        headers = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/cluster/gpu-models", headers=headers)
        row = next(r for r in resp.json() if r["gpu_model"] == "RTX4090")
        assert row["vcpu_per_gpu"] == 8 and row["mem_gb_per_gpu"] == 32
        assert row["ready_gpu_total"] == 12
