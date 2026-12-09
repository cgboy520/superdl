# pyright: reportPrivateUsage=false
from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.audit import AuditLog
from app.core.errors import AppError
from app.core.money import price_label
from app.core.timeutil import now_utc
from app.modules.notify.models import AdminAlert
from tests.helpers import admin_headers, seed_node_spec, seed_skus

_SKU_BODY = {
    "gpu_model": "A100",
    "tier": "dedicated",
    "vram_gb": 80,
    "vcpu": 8,
    "mem_gb": 32,
    "price_hourly": "10.0000",
}


async def _admin_alerts(sm) -> list[AdminAlert]:
    """Only the price-change alerts (other admin_alerts such as MFA enrolment are excluded)."""
    async with sm() as session:
        return list(
            (
                await session.execute(
                    select(AdminAlert)
                    .where(AdminAlert.rule.like("sku.price_move%"))
                    .order_by(AdminAlert.id)
                )
            ).scalars()
        )


async def _set_price(client, headers, sku_id: int, price: str):
    return await client.patch(
        f"/api/admin/v1/skus/{sku_id}",
        json={"price_hourly": price},
        headers=headers,
    )


class TestPriceChangeAlerts:
    async def test_cumulative_24h_change_is_critical(self, client: AsyncClient, sm):
        """Two steps each below 50 % but ≥50 % cumulative against the 24-hour baseline: critical
        alert;
        a single step below 50 % without cumulation: no alert; audit rows older than 24 hours leave
        the baseline."""
        headers = await admin_headers(sm, client)
        resp = await client.post("/api/admin/v1/skus", json=_SKU_BODY, headers=headers)
        assert resp.status_code == 201, resp.text
        sku_id = resp.json()["id"]

        assert (await _set_price(client, headers, sku_id, "13.0000")).status_code == 200
        assert await _admin_alerts(sm) == []

        assert (await _set_price(client, headers, sku_id, "16.0000")).status_code == 200
        alerts = await _admin_alerts(sm)
        assert [a.severity for a in alerts] == ["critical"]
        assert alerts[0].title == "Price changed sharply within 24 hours: A100 dedicated"
        expected = f"{price_label('10')}/h 24 hours ago → {price_label('16')}/h now"
        assert expected in alerts[0].summary and "60%" in alerts[0].summary
        assert f"this change {price_label('13')} → {price_label('16')}" in alerts[0].summary

        async with sm() as session:
            await session.execute(
                update(AuditLog).values(created_at=now_utc() - timedelta(hours=25))
            )
            await session.commit()
        assert (await _set_price(client, headers, sku_id, "17.0000")).status_code == 200
        assert len(await _admin_alerts(sm)) == 1

    async def test_single_step_change_is_warning(self, client: AsyncClient, sm):
        """A single step ≥50 % that is also ≥50 % against the 24-hour baseline: one critical only;
        a single step ≥50 % back near the baseline (cumulative <50 %): warning."""
        headers = await admin_headers(sm, client)
        resp = await client.post("/api/admin/v1/skus", json=_SKU_BODY, headers=headers)
        sku_id = resp.json()["id"]
        assert (await _set_price(client, headers, sku_id, "5.0000")).status_code == 200
        alerts = await _admin_alerts(sm)
        assert [a.severity for a in alerts] == ["critical"]

        assert (await _set_price(client, headers, sku_id, "10.0000")).status_code == 200
        alerts = await _admin_alerts(sm)
        assert [a.severity for a in alerts] == ["critical", "warning"]
        assert alerts[1].title == "Price changed sharply: A100 dedicated"
        assert "100%" in alerts[1].summary

    async def test_returning_to_an_earlier_price_is_reported_again(self, client: AsyncClient, sm):
        """Each sharp change raises its own notice. Broken = moving a price back to a value it
        already had (a second mistake, or someone repeating one) goes unreported."""
        headers = await admin_headers(sm, client)
        resp = await client.post("/api/admin/v1/skus", json=_SKU_BODY, headers=headers)
        sku_id = resp.json()["id"]
        for price in ("5.0000", "10.0000", "5.0000", "10.0000"):
            assert (await _set_price(client, headers, sku_id, price)).status_code == 200
        assert [a.severity for a in await _admin_alerts(sm)] == [
            "critical",
            "warning",
            "critical",
            "warning",
        ]

    async def test_pricing_writes_rate_limited_per_admin(self, client: AsyncClient, sm):
        """SKU create / update share the per-admin 20-per-hour bucket: the 21st is 429."""
        headers = await admin_headers(sm, client)
        resp = await client.post("/api/admin/v1/skus", json=_SKU_BODY, headers=headers)
        sku_id = resp.json()["id"]
        for _ in range(19):
            resp = await client.patch(
                f"/api/admin/v1/skus/{sku_id}",
                json={"vcpu": 8},
                headers=headers,
            )
            assert resp.status_code == 200, resp.text
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"vcpu": 8},
            headers=headers,
        )
        assert resp.status_code == 429
        assert resp.json()["code"] == "RATE_LIMITED"
        other = await admin_headers(sm, client, username="admin-two")
        resp = await client.patch(
            f"/api/admin/v1/skus/{sku_id}",
            json={"vcpu": 8},
            headers=other,
        )
        assert resp.status_code == 200, resp.text


class TestMarket:
    async def test_only_on_sale_visible(self, client: AsyncClient, sm):
        await seed_skus(sm)
        resp = await client.get("/api/v1/skus")
        assert resp.status_code == 200
        market = resp.json()
        assert "A100" not in [s["gpu_model"] for s in market]
        assert len(market) == 2

    async def test_market_hides_the_mechanism(self, client: AsyncClient, sm):
        """Tenants see the type; the pool, the slice name and a stored SKU name are not exposed."""
        await seed_skus(sm)
        for item in (await client.get("/api/v1/skus")).json():
            assert not {"pool_label", "mig_profile", "name"} & set(item)

    async def test_filters(self, client: AsyncClient, sm):
        await seed_skus(sm)
        resp = await client.get("/api/v1/skus", params={"tier": "dedicated"})
        assert [s["tier"] for s in resp.json()] == ["dedicated"]
        resp = await client.get("/api/v1/skus", params={"gpu_model": "RTX4090"})
        assert len(resp.json()) == 2


class TestSellablePerGpu:
    def test_decimal_floor_division(self):
        """Sellable per card uses Decimal integer division; market stock and the admin capacity
        preview share the definition."""
        from app.modules.catalog.service import sellable_per_gpu

        assert sellable_per_gpu("hami", 5, Decimal("1.15")) == 23
        assert sellable_per_gpu("hami", 50, Decimal("1.50")) == 3
        assert sellable_per_gpu("kata", 100, Decimal("1.50")) == 1
        assert sellable_per_gpu("mig", 100, Decimal("1.50")) == 1


_MIG_BODY = {
    "gpu_model": "H100-80G",
    "tier": "shared",
    "mig_profile": "1g.10gb",
    "vcpu": 8,
    "mem_gb": 32,
    "price_hourly": "2.5000",
}


async def _create(client, headers, body: dict) -> dict:
    resp = await client.post("/api/admin/v1/skus", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _patch(client, headers, sku_id: int, body: dict, *, force: bool = False):
    qs = "?force=true" if force else ""
    return await client.patch(f"/api/admin/v1/skus/{sku_id}{qs}", json=body, headers=headers)


class TestAdminSku:
    async def test_admin_crud(self, client: AsyncClient, sm):
        headers = await admin_headers(sm, client)
        created = await _create(client, headers, _MIG_BODY)
        assert created["status"] == "off"

        resp = await _patch(
            client, headers, created["id"], {"status": "on", "price_hourly": "2.8000"}, force=True
        )
        assert resp.json()["price_hourly"] == "2.8000"

        market = (await client.get("/api/v1/skus")).json()
        assert any(s["id"] == created["id"] for s in market)

    async def test_mechanism_follows_type_and_model(self, client: AsyncClient, sm):
        """The operator picks a type; the pool is derived from it and the model, and a MIG SKU
        takes its VRAM and compute share from the slice table."""
        headers = await admin_headers(sm, client)
        base = {"vram_gb": 24, "vcpu": 8, "mem_gb": 32, "price_hourly": "1.0000"}

        dedicated = await _create(
            client, headers, {**base, "gpu_model": "RTX4090", "tier": "dedicated"}
        )
        shared = await _create(
            client, headers, {**base, "gpu_model": "RTX4090", "tier": "shared", "gpu_cores_pct": 50}
        )
        mig = await _create(client, headers, {**_MIG_BODY, "vram_gb": 99, "gpu_cores_pct": 77})

        assert (dedicated["pool_label"], shared["pool_label"], mig["pool_label"]) == (
            "kata",
            "hami",
            "mig",
        )
        assert (mig["vram_gb"], mig["gpu_cores_pct"], mig["mig_slices_per_gpu"]) == (10, 14, 7)
        assert shared["mig_slices_per_gpu"] is None

    async def test_shape_rules(self, client: AsyncClient, sm):
        """A type the model cannot serve and a slice the model does not have are refused at
        creation."""
        headers = await admin_headers(sm, client)
        base = {"vram_gb": 24, "vcpu": 8, "mem_gb": 32, "price_hourly": "1.0000"}
        cases = [
            ({**base, "gpu_model": "GB10", "tier": "dedicated"}, "cannot be sold as dedicated"),
            (
                {**base, "gpu_model": "Mystery-9000", "tier": "dedicated"},
                "cannot be sold as dedicated",
            ),
            ({**_MIG_BODY, "mig_profile": None}, "Choose a slice"),
            ({**_MIG_BODY, "mig_profile": "1g.5gb"}, "is not a slice"),
            ({**_MIG_BODY, "gpu_model": "H100"}, "several memory sizes"),
            (
                {**base, "gpu_model": "RTX4090", "tier": "shared", "mig_profile": "1g.10gb"},
                "is not a slice",
            ),
            (
                {**base, "gpu_model": "A100-80G", "tier": "dedicated", "mig_profile": "1g.10gb"},
                "is not a slice",
            ),
        ]
        for body, fragment in cases:
            resp = await client.post("/api/admin/v1/skus", json=body, headers=headers)
            assert resp.status_code == 422, (body, resp.text)
            assert fragment in resp.text, (body, resp.text)

    async def test_slice_change_only_when_off_sale(self, client: AsyncClient, sm):
        """A listed SKU keeps its slice; once delisted the slice changes and VRAM and compute
        follow it."""
        await seed_node_spec(sm, pool_label="mig", gpu_model="H100-80G")
        headers = await admin_headers(sm, client)
        sku_id = (await _create(client, headers, _MIG_BODY))["id"]
        assert (await _patch(client, headers, sku_id, {"status": "on"})).status_code == 200
        for force in (False, True):
            resp = await _patch(client, headers, sku_id, {"mig_profile": "2g.20gb"}, force=force)
            assert resp.status_code == 409, resp.text
            assert resp.json()["message_key"] == "catalog.isolationChangeNeedsOffSale"
        assert (
            await _patch(client, headers, sku_id, {"price_hourly": "2.6000"})
        ).status_code == 200
        assert (await _patch(client, headers, sku_id, {"status": "off"})).status_code == 200

        resp = await _patch(client, headers, sku_id, {"mig_profile": "1g.5gb"})
        assert resp.status_code == 400, resp.text
        assert resp.json()["message_key"] == "catalog.migProfileUnsupported"
        resp = await _patch(client, headers, sku_id, {"mig_profile": "3g.40gb"})
        assert resp.status_code == 200, resp.text
        assert (resp.json()["vram_gb"], resp.json()["gpu_cores_pct"]) == (40, 43)

    async def test_update_colliding_business_key_is_409(self, client: AsyncClient, sm):
        """Updating an SKU into another SKU's business key → 409."""
        headers = await admin_headers(sm, client)
        base = {
            "gpu_model": "L40S",
            "tier": "shared",
            "vram_gb": 24,
            "vcpu": 8,
            "mem_gb": 32,
            "price_hourly": "1.0000",
        }
        await _create(client, headers, {**base, "gpu_cores_pct": 30})
        b = await _create(client, headers, {**base, "gpu_cores_pct": 50})
        resp = await _patch(client, headers, b["id"], {"gpu_cores_pct": 30})
        assert resp.status_code == 409, resp.text
        assert resp.json()["message_key"] == "catalog.skuBusinessKeyExists"

    async def test_display_model_shown_to_tenants_while_stock_matches_gpu_model(
        self, client: AsyncClient, sm
    ):
        """Tenants see display_model (gpu_model when unset); stock and the listing check still
        match nodes by gpu_model, and a blank value clears the override."""
        headers = await admin_headers(sm, client)
        await seed_node_spec(sm, node_name="gpu-a100", gpu_model="A100-80G", pool_label="kata")
        created = await _create(
            client, headers, {**_SKU_BODY, "display_model": "  GA100-PCIE-80GB "}
        )
        sku_id = created["id"]
        assert created["display_model"] == "GA100-PCIE-80GB"
        assert (await _patch(client, headers, sku_id, {"status": "on"})).status_code == 200

        [item] = [s for s in (await client.get("/api/v1/skus")).json() if s["id"] == sku_id]
        assert (item["gpu_model"], item["display_model"]) == ("A100", "GA100-PCIE-80GB")
        assert item["available_count"] > 0

        resp = await _patch(client, headers, sku_id, {"display_model": " "})
        assert resp.json()["display_model"] is None
        [item] = [s for s in (await client.get("/api/v1/skus")).json() if s["id"] == sku_id]
        assert item["display_model"] == "A100"

    async def test_cpu_sku_rejects_display_model(self, client: AsyncClient, sm):
        headers = await admin_headers(sm, client)
        body = {
            "gpu_model": "",
            "display_model": "GA100-PCIE-64GB",
            "tier": "cpu",
            "gpu_cores_pct": 0,
            "vram_gb": 0,
            "max_gpus_per_instance": 0,
            "vcpu": 8,
            "mem_gb": 16,
            "price_hourly": "0.5000",
        }
        resp = await client.post("/api/admin/v1/skus", json=body, headers=headers)
        assert resp.status_code == 422, resp.text

    async def test_listing_needs_a_node_of_the_type(self, client: AsyncClient, sm):
        """Listing is refused without a Ready node the SKU can land on; force lists it anyway,
        except for a model the platform does not recognise."""
        headers = await admin_headers(sm, client)
        base = {"vram_gb": 24, "vcpu": 8, "mem_gb": 32, "price_hourly": "1.0000", "tier": "shared"}
        await seed_node_spec(sm, node_name="k-1", pool_label="kata", gpu_model="L40S")
        known = (await _create(client, headers, {**base, "gpu_model": "L40S"}))["id"]
        unknown = (await _create(client, headers, {**base, "gpu_model": "Mystery-9000"}))["id"]

        resp = await _patch(client, headers, known, {"status": "on"})
        assert resp.status_code == 409 and resp.json()["message_key"] == "catalog.skuNotSellable"
        assert (
            await _patch(client, headers, known, {"status": "on"}, force=True)
        ).status_code == 200

        for force in (False, True):
            resp = await _patch(client, headers, unknown, {"status": "on"}, force=force)
            assert resp.status_code == 409, resp.text
            assert resp.json()["message_key"] == "catalog.modelUnrecognized"


class TestMigLayout:
    """One model is cut one way across the platform; the slice is claimed when a SKU is listed."""

    async def _two_slices(self, client, headers) -> tuple[int, int]:
        small = (await _create(client, headers, _MIG_BODY))["id"]
        large = (await _create(client, headers, {**_MIG_BODY, "mig_profile": "3g.40gb"}))["id"]
        return small, large

    async def test_listing_claims_the_layout_and_enqueues_convergence(self, client, sm):
        from app.core.outbox import OutboxTask
        from app.modules.nodes.models import MigLayout

        headers = await admin_headers(sm, client)
        small, _large = await self._two_slices(client, headers)
        async with sm() as session:
            assert await session.get(MigLayout, "H100-80G") is None

        assert (
            await _patch(client, headers, small, {"status": "on"}, force=True)
        ).status_code == 200

        async with sm() as session:
            layout = await session.get(MigLayout, "H100-80G")
            assert layout is not None and layout.profile == "1g.10gb"
            tasks = (
                await session.execute(
                    select(OutboxTask).where(OutboxTask.type == "node.mig_layout")
                )
            ).scalars()
            assert [t.payload["gpu_model"] for t in tasks] == ["H100-80G"]

    async def test_second_slice_cannot_be_listed_even_with_force(self, client, sm):
        """While one slice of the model is on sale another is refused; delisting the first frees
        the model, and listing the same slice twice is fine."""
        await seed_node_spec(sm, node_name="mig-1", pool_label="mig", gpu_model="H100-80G")
        headers = await admin_headers(sm, client)
        small, large = await self._two_slices(client, headers)
        twin = (await _create(client, headers, {**_MIG_BODY, "vcpu": 4}))["id"]
        assert (
            await _patch(client, headers, small, {"status": "on"}, force=True)
        ).status_code == 200
        assert (
            await _patch(client, headers, twin, {"status": "on"}, force=True)
        ).status_code == 200

        for force in (False, True):
            resp = await _patch(client, headers, large, {"status": "on"}, force=force)
            assert resp.status_code == 409, resp.text
            assert resp.json()["message_key"] == "catalog.migLayoutConflict"
            assert resp.json()["params"] == {"model": "H100-80G", "profile": "1g.10gb"}

        for sku_id in (small, twin):
            assert (await _patch(client, headers, sku_id, {"status": "off"})).status_code == 200
        assert (
            await _patch(client, headers, large, {"status": "on"}, force=True)
        ).status_code == 200

    async def test_concurrent_listings_of_two_slices_admit_one(self, client, sm):
        """Two slices of one model listed at the same moment: the claim is serialised per model,
        so one is listed and the other gets the conflict."""
        import asyncio

        headers = await admin_headers(sm, client)
        small, large = await self._two_slices(client, headers)

        results = await asyncio.gather(
            _patch(client, headers, small, {"status": "on"}, force=True),
            _patch(client, headers, large, {"status": "on"}, force=True),
        )

        assert sorted(r.status_code for r in results) == [200, 409]
        refused = next(r for r in results if r.status_code == 409)
        assert refused.json()["message_key"] == "catalog.migLayoutConflict"
        assert len((await client.get("/api/v1/skus")).json()) == 1

    @pytest.mark.parametrize("status", ["stopped", "failed"])
    async def test_unreleased_instance_on_another_slice_blocks_the_change(self, client, sm, status):
        """A stopped or failed instance created on the old slice can be started again and still
        needs it; the layout cannot move until the instance is released."""
        from tests.helpers import gpu_spec, seed_instance

        headers = await admin_headers(sm, client)
        _small, large = await self._two_slices(client, headers)
        await seed_instance(
            sm,
            status=status,
            spec=gpu_spec("shared", "mig", gpu_model_selector="H100-80G", mig_profile="1g.10gb"),
        )

        resp = await _patch(client, headers, large, {"status": "on"}, force=True)
        assert resp.status_code == 409, resp.text
        assert resp.json()["message_key"] == "catalog.migLayoutInUse"
        assert resp.json()["params"] == {"model": "H100-80G", "count": 1}

    async def test_released_instance_on_another_slice_frees_the_layout(self, client, sm):
        """A released instance holds no slice: the model's layout can move to another one."""
        from tests.helpers import gpu_spec, seed_instance

        headers = await admin_headers(sm, client)
        _small, large = await self._two_slices(client, headers)
        await seed_instance(
            sm,
            status="released",
            spec=gpu_spec("shared", "mig", gpu_model_selector="H100-80G", mig_profile="1g.10gb"),
        )

        resp = await _patch(client, headers, large, {"status": "on"}, force=True)
        assert resp.status_code == 200, resp.text

    async def test_placement_lookup_drives_the_form(self, client, sm):
        """The placement lookup names the mechanism, the slices to choose from and the layout the
        model holds; it locks once a listed SKU uses it."""
        headers = await admin_headers(sm, client)
        small, _large = await self._two_slices(client, headers)

        async def placement(tier: str, model: str) -> dict:
            resp = await client.get(
                "/api/admin/v1/skus/placement",
                params={"tier": tier, "gpu_model": model},
                headers=headers,
            )
            assert resp.status_code == 200, resp.text
            return resp.json()

        mig = await placement("shared", "NVIDIA H100 80GB HBM3")
        assert (mig["gpu_model"], mig["pool"], mig["blocked"]) == ("H100-80G", "mig", None)
        assert mig["mig"]["layout_profile"] is None and mig["mig"]["layout_locked"] is False
        assert [
            (o["profile"], o["slices_per_gpu"], o["vram_gb"]) for o in mig["mig"]["options"]
        ] == [
            ("1g.10gb", 7, 10),
            ("1g.20gb", 4, 20),
            ("2g.20gb", 3, 20),
            ("3g.40gb", 2, 40),
        ]
        assert (await placement("shared", "RTX4090"))["mig"] is None
        assert (await placement("shared", "H100"))["blocked"] == "needs_vram"
        assert (await placement("dedicated", "GB10"))["blocked"] == "passthrough_unsupported"
        assert (await placement("dedicated", "Mystery-9000"))["blocked"] == "model_unknown"
        assert (await placement("cpu", ""))["pool"] == "cpu"

        assert (
            await _patch(client, headers, small, {"status": "on"}, force=True)
        ).status_code == 200
        mig = await placement("shared", "H100-80G")
        assert (mig["mig"]["layout_profile"], mig["mig"]["layout_locked"]) == ("1g.10gb", True)


class TestPriceFloor:
    """Listing / repricing rejects free prices and prices with more than 2 decimals."""

    def test_min_billable_price_accepted(self):
        from app.modules.catalog.service import _checked_price

        assert _checked_price(Decimal("0.01")) == Decimal("0.01")
        assert _checked_price(Decimal("1.6800")) == Decimal("1.6800")

    def test_sub_cent_precision_rejected(self):
        """Hourly-billed SKUs with more than 2 decimals are rejected."""
        from app.modules.catalog.service import _checked_price

        with pytest.raises(AppError) as exc:
            _checked_price(Decimal("0.0051"))
        assert exc.value.message_key == "catalog.priceHourlyTwoDecimals"
        with pytest.raises(AppError) as exc:
            _checked_price(Decimal("1.2345"))
        assert exc.value.message_key == "catalog.priceHourlyTwoDecimals"

    def test_zero_price_still_rejected_with_original_key(self):
        from app.modules.catalog.service import _checked_price

        with pytest.raises(AppError) as exc:
            _checked_price(Decimal("0.0000"))
        assert exc.value.message_key == "catalog.priceTooSmall"
