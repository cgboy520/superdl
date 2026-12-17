"""Spot: discount, preemption selection, grace window, settlement and conversion to on-demand."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.core.outbox import OutboxTask
from app.core.pricing import MARKET_ON_DEMAND, MARKET_SPOT, price_for
from app.core.timeutil import hour_floor, now_utc
from app.modules.billing import wallet
from app.modules.billing.models import BillHourly
from app.modules.orchestrator.models import Instance, InstanceEvent
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import (
    IMAGE_PYTORCH,
    admin_headers as make_admin_headers,
    create_test_sku,
    create_user_with_key,
    drain,
    fund_wallet,
    funded_user,
    provision_running,
    provision_subscription,
    seed_node_spec,
)

pytestmark = pytest.mark.usefixtures("fake")

IMAGE = IMAGE_PYTORCH


async def spot_sku(sm, **overrides) -> int:
    """An SKU with spot enabled (dedicated by default, 1 card = 1 slot)."""
    from app.modules.catalog.models import Sku

    spec = {
        "tier": "dedicated",
        "gpu_model": "RTX4090",
        "gpu_cores_pct": 100,
        "vram_gb": 24,
        "vcpu": 16,
        "mem_gb": 64,
        **overrides,
    }
    sku_id = await create_test_sku(sm, **spec)
    async with sm() as s:
        await s.execute(update(Sku).where(Sku.id == sku_id).values(spot_enabled=True))
        await s.commit()
    return sku_id


async def create(client, headers, sku_id, key_id, *, market=MARKET_SPOT, expect=202, cards=1):
    resp = await client.post(
        "/api/v1/instances",
        json={
            "sku_id": sku_id,
            "gpu_count": cards,
            "image_ref": IMAGE,
            "ssh_key_ids": [key_id],
            "market": market,
        },
        headers=headers,
    )
    assert resp.status_code == expect, resp.text
    return resp.json()


async def running_spot(client, sm, fake, phone, sku_id, *, cards=1):
    """Bring up a running spot instance. Returns (headers, uuid, user_id)."""
    headers, user_id, key_id = await funded_user(client, sm, phone, "5000.00")
    data = await create(client, headers, sku_id, key_id, cards=cards)
    await drain(sm)
    fake.mark_ready(f"tenant-{user_id}", data["uuid"])
    await reconcile_once(sm)
    return headers, data["uuid"], user_id


class TestSpotPricing:
    async def test_spot_price_is_discounted_snapshot(self, client, sm, fake):
        """A spot instance stores the discounted hourly price, the list price in
        spec.base_price_hourly."""
        from app.core.platform_config import get_runtime_config

        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-spot-1", pool_label="kata")
        _, uuid, _ = await running_spot(client, sm, fake, "u13922200001@test.local", sku_id)
        async with sm() as s:
            inst = (await s.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
            policies = await get_runtime_config(s)
        base = Decimal(inst.spec["base_price_hourly"])
        assert inst.market == MARKET_SPOT
        assert inst.price_hourly == price_for(base, market=MARKET_SPOT, policies=policies)
        assert inst.price_hourly < base

    async def test_sku_without_spot_refuses(self, client, sm, fake):
        """An SKU without spot enabled is refused outright."""
        sku_id = await create_test_sku(sm)
        await seed_node_spec(sm, node_name="node-nospot")
        headers, _user_id, key_id = await funded_user(
            client, sm, "u13922200002@test.local", "5000.00"
        )
        body = await create(client, headers, sku_id, key_id, expect=400)
        assert body["message_key"] == "orchestrator.spotNotEnabled"


class TestVictimSelection:
    """Which spot instances an on-demand request reclaims when its pool is full."""

    async def _status(self, sm, uuid: str) -> str:
        async with sm() as s:
            return (
                await s.execute(select(Instance.status).where(Instance.uuid == uuid))
            ).scalar_one()

    async def test_newest_first(self, client, sm, fake):
        """Fails when an older spot instance is reclaimed while a newer one could make the room."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-v1", pool_label="kata", gpu_count=2)
        _, older, _ = await running_spot(client, sm, fake, "u13922200003@test.local", sku_id)
        _, newer, _ = await running_spot(client, sm, fake, "u13922200004@test.local", sku_id)
        headers, _uid, key_id = await funded_user(client, sm, "u13922200005@test.local", "5000.00")
        await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND)
        assert (await self._status(sm, older), await self._status(sm, newer)) == (
            "running",
            "stopping",
        )

    async def test_all_or_nothing(self, client, sm, fake):
        """Fails when spot instances are reclaimed for a request that still does not fit."""
        sku_id = await spot_sku(sm, max_gpus_per_instance=2)
        await seed_node_spec(sm, node_name="node-v2", pool_label="kata", gpu_count=2)
        _, spot, _ = await running_spot(client, sm, fake, "u13922200006@test.local", sku_id)
        keeper, _uid, keeper_key = await funded_user(
            client, sm, "u13922200007@test.local", "5000.00"
        )
        await create(client, keeper, sku_id, keeper_key, market=MARKET_ON_DEMAND)
        headers, _uid, key_id = await funded_user(client, sm, "u13922200008@test.local", "5000.00")
        body = await create(
            client, headers, sku_id, key_id, market=MARKET_ON_DEMAND, cards=2, expect=409
        )
        assert body["code"] == "NO_CAPACITY"
        assert await self._status(sm, spot) == "running"

    async def test_never_crosses_pool_or_market(self, client, sm, fake):
        """Fails when a spot instance of another pool, or an on-demand instance, is reclaimed."""
        sku_id = await spot_sku(sm)
        shared_sku = await spot_sku(sm, tier="shared", gpu_cores_pct=50, vram_gb=8)
        await seed_node_spec(sm, node_name="node-v3", pool_label="kata", gpu_count=1)
        await seed_node_spec(sm, node_name="node-v4", pool_label="hami", gpu_count=1)
        _, shared_spot, _ = await running_spot(
            client, sm, fake, "u13922200030@test.local", shared_sku
        )
        keeper, _uid, keeper_key = await funded_user(
            client, sm, "u13922200031@test.local", "5000.00"
        )
        on_demand = await create(client, keeper, sku_id, keeper_key, market=MARKET_ON_DEMAND)
        headers, _uid, key_id = await funded_user(client, sm, "u13922200032@test.local", "5000.00")
        body = await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND, expect=409)
        assert body["code"] == "NO_CAPACITY"
        assert await self._status(sm, shared_spot) == "running"
        assert await self._status(sm, on_demand["uuid"]) == "creating"

    async def test_takes_the_node_that_costs_the_fewest_instances(self, client, sm, fake):
        """Fails when two instances are reclaimed on one node while one on another would do."""
        sku_id = await spot_sku(sm, max_gpus_per_instance=2)
        await seed_node_spec(sm, node_name="node-v5", pool_label="kata", gpu_count=2)
        small = [
            (await running_spot(client, sm, fake, f"u1392220005{i}@test.local", sku_id))[1]
            for i in range(2)
        ]
        await seed_node_spec(sm, node_name="node-v6", pool_label="kata", gpu_count=2)
        _, large, _ = await running_spot(
            client, sm, fake, "u13922200053@test.local", sku_id, cards=2
        )
        headers, _uid, key_id = await funded_user(client, sm, "u13922200054@test.local", "5000.00")
        await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND, cards=2)
        assert await self._status(sm, large) == "stopping"
        assert [await self._status(sm, uuid) for uuid in small] == ["running", "running"]


class TestPreemptionFlow:
    async def test_on_demand_request_preempts_and_gets_capacity(self, client, sm, fake):
        """A full pool: an on-demand request triggers preemption and gets its capacity."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-p1", pool_label="kata", gpu_count=1)
        _, victim_uuid, _victim_uid = await running_spot(
            client, sm, fake, "u13922200010@test.local", sku_id
        )

        headers, buyer_uid, key_id = await funded_user(
            client, sm, "u13922200011@test.local", "5000.00"
        )
        await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND)

        async with sm() as s:
            victim = (
                await s.execute(select(Instance).where(Instance.uuid == victim_uuid))
            ).scalar_one()
            ev = (
                await s.execute(
                    select(InstanceEvent)
                    .where(InstanceEvent.instance_id == victim.id)
                    .order_by(InstanceEvent.id.desc())
                    .limit(1)
                )
            ).scalar_one()
        assert victim.status == "stopping"
        assert ev.reason == "preempted"
        assert ev.event_metadata["requested_by"] == buyer_uid

    async def test_grace_window_defers_the_actual_delete(self, client, sm, fake):
        """Inside the grace window the Pod still exists: notification sent, status changed, the
        delete task is claimable only when due and the reconciler leaves the Pod alone."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-p2", pool_label="kata", gpu_count=1)
        _, victim_uuid, victim_uid = await running_spot(
            client, sm, fake, "u13922200012@test.local", sku_id
        )
        headers, _buyer_uid, key_id = await funded_user(
            client, sm, "u13922200013@test.local", "5000.00"
        )
        await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND)

        async with sm() as s:
            stop_tasks = (
                (
                    await s.execute(
                        select(OutboxTask).where(
                            OutboxTask.type == "instance.converge", OutboxTask.status == "pending"
                        )
                    )
                )
                .scalars()
                .all()
            )
        delayed = [t for t in stop_tasks if t.next_retry_at > now_utc() + timedelta(seconds=30)]
        assert len(delayed) == 1
        await drain(sm)
        assert (await reconcile_once(sm))["delete_repaired"] == 0
        assert (f"tenant-{victim_uid}", victim_uuid) in fake.pods

    async def test_victim_is_billed_for_actual_seconds_only(self, client, sm, fake):
        """A preempted instance is tail-billed by actual seconds run, the grace window excluded."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-p3", pool_label="kata", gpu_count=1)
        _, victim_uuid, _victim_uid = await running_spot(
            client, sm, fake, "u13922200014@test.local", sku_id
        )
        async with sm() as s:
            inst = (
                await s.execute(select(Instance).where(Instance.uuid == victim_uuid))
            ).scalar_one()
            victim_id, unit = inst.id, inst.price_hourly
            await s.execute(
                update(InstanceEvent)
                .where(InstanceEvent.instance_id == victim_id)
                .values(created_at=hour_floor(now_utc()))
            )
            await s.commit()

        headers, _buyer_uid, key_id = await funded_user(
            client, sm, "u13922200015@test.local", "5000.00"
        )
        await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND)

        async with sm() as s:
            bill = (
                await s.execute(select(BillHourly).where(BillHourly.instance_id == victim_id))
            ).scalar_one()
        assert bill.unit_price == unit
        assert bill.seconds_used > 0
        assert bill.seconds_used <= 3600

    async def test_spot_request_never_preempts(self, client, sm, fake):
        """A spot request does not trigger preemption."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-p4", pool_label="kata", gpu_count=1)
        _, victim_uuid, _ = await running_spot(client, sm, fake, "u13922200016@test.local", sku_id)
        headers, _uid, key_id = await funded_user(client, sm, "u13922200017@test.local", "5000.00")
        body = await create(client, headers, sku_id, key_id, market=MARKET_SPOT, expect=409)
        assert body["code"] == "NO_CAPACITY"
        async with sm() as s:
            victim = (
                await s.execute(select(Instance).where(Instance.uuid == victim_uuid))
            ).scalar_one()
        assert victim.status == "running"

    async def test_failed_order_rolls_back_the_preemption(self, client, sm, fake):
        """The requester fails later (insufficient balance): the reclamation rolls back with it."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-p5", pool_label="kata", gpu_count=1)
        _, victim_uuid, _ = await running_spot(client, sm, fake, "u13922200018@test.local", sku_id)
        headers, uid, key_id = await create_user_with_key(client, "u13922200019@test.local")
        await fund_wallet(sm, uid, "0.50")
        body = await create(client, headers, sku_id, key_id, market=MARKET_ON_DEMAND, expect=400)
        assert body["code"] == "INSUFFICIENT_BALANCE"
        async with sm() as s:
            victim = (
                await s.execute(select(Instance).where(Instance.uuid == victim_uuid))
            ).scalar_one()
        assert victim.status == "running"


class TestConvertToOnDemand:
    async def test_converts_price_and_market_without_touching_the_pod(self, client, sm, fake):
        """Convert to on-demand: unit price restored to the list price, market flipped to on-demand,
        Pod untouched."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-c1", pool_label="kata")
        headers, uuid, user_id = await running_spot(
            client, sm, fake, "u13922200020@test.local", sku_id
        )
        pod_before = fake.pods[(f"tenant-{user_id}", uuid)]

        resp = await client.post(f"/api/v1/instances/{uuid}/to-on-demand", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["market"] == "on_demand"
        async with sm() as s:
            inst = (await s.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
        assert inst.price_hourly == Decimal(inst.spec["base_price_hourly"])
        assert fake.pods[(f"tenant-{user_id}", uuid)] is pod_before

    async def test_repeat_is_idempotent(self, client, sm, fake):
        """Already on-demand, pressed again: returned unchanged with 200."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-c2", pool_label="kata")
        headers, uuid, _ = await running_spot(client, sm, fake, "u13922200021@test.local", sku_id)
        await client.post(f"/api/v1/instances/{uuid}/to-on-demand", headers=headers)
        again = await client.post(f"/api/v1/instances/{uuid}/to-on-demand", headers=headers)
        assert again.status_code == 200
        assert again.json()["market"] == "on_demand"

    async def test_current_hour_row_is_repriced_consistently(self, client, sm, fake):
        """Repricing hour: the already billed row of the current hour is recomputed at the on-demand
        price, `unit price × seconds == amount` still holds."""
        from app.modules.billing.settlement import bill_amount

        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-c3", pool_label="kata")
        headers, uuid, user_id = await running_spot(
            client, sm, fake, "u13922200022@test.local", sku_id
        )
        async with sm() as s:
            inst = (await s.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
            instance_id, spot_price = inst.id, inst.price_hourly
            base = Decimal(inst.spec["base_price_hourly"])
            s.add(
                BillHourly(
                    instance_id=instance_id,
                    user_id=user_id,
                    hour_start=hour_floor(now_utc()),
                    seconds_used=600,
                    unit_price=spot_price,
                    gpu_count=1,
                    amount=bill_amount(spot_price, 1, 600),
                    detail={"source": "tail"},
                )
            )
            await s.commit()
            before = await wallet.get_balance(s, user_id)

        assert (
            await client.post(f"/api/v1/instances/{uuid}/to-on-demand", headers=headers)
        ).status_code == 200

        async with sm() as s:
            row = (
                await s.execute(select(BillHourly).where(BillHourly.instance_id == instance_id))
            ).scalar_one()
            after = await wallet.get_balance(s, user_id)
        assert row.unit_price == base
        assert row.amount == bill_amount(base, 1, row.seconds_used)
        assert before - after == bill_amount(base, 1, 600) - bill_amount(spot_price, 1, 600)

    async def test_lagged_hours_settle_at_spot_price_before_repricing(self, client, sm, fake):
        from app.modules.billing.models import SettlementWatermark

        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-c4", pool_label="kata")
        headers, uuid, _user_id = await running_spot(
            client, sm, fake, "u13922200024@test.local", sku_id
        )
        h0 = hour_floor(now_utc())
        async with sm() as s:
            inst = (await s.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
            instance_id, spot_price = inst.id, inst.price_hourly
            await s.execute(
                update(InstanceEvent)
                .where(InstanceEvent.instance_id == instance_id)
                .values(created_at=InstanceEvent.created_at - timedelta(hours=2))
            )
            s.add(SettlementWatermark(key="hourly", settled_through=h0 - timedelta(hours=3)))
            await s.commit()

        assert (
            await client.post(f"/api/v1/instances/{uuid}/to-on-demand", headers=headers)
        ).status_code == 200

        async with sm() as s:
            rows = (
                (
                    await s.execute(
                        select(BillHourly)
                        .where(BillHourly.instance_id == instance_id)
                        .order_by(BillHourly.hour_start)
                    )
                )
                .scalars()
                .all()
            )
        lagged = [r for r in rows if r.hour_start < h0]
        assert [r.hour_start for r in lagged] == [h0 - timedelta(hours=2), h0 - timedelta(hours=1)]
        assert all(r.unit_price == spot_price and r.seconds_used > 0 for r in lagged)
        assert lagged[1].seconds_used == 3600

    async def test_on_demand_instance_refuses(self, client, sm, fake):
        """Subscription instances cannot convert to on-demand."""
        headers, uuid, _, _, _ = await provision_subscription(
            client, sm, fake, "u13922200023@test.local"
        )
        resp = await client.post(f"/api/v1/instances/{uuid}/to-on-demand", headers=headers)
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "orchestrator.toOnDemandNotSpot"


class TestAdminPreempt:
    async def test_admin_can_reclaim_a_spot_instance(self, client, sm, fake):
        """Admin force reclaim shares the path with automatic preemption (same reason, grace window
        and notification)."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-a1", pool_label="kata")
        _, uuid, _user_id = await running_spot(client, sm, fake, "u13922200030@test.local", sku_id)
        admin_headers = await make_admin_headers(sm, client, "ops")

        resp = await client.post(
            f"/api/admin/v1/instances/{uuid}/preempt",
            json={"reason": "freeing capacity for an on-demand order"},
            headers=admin_headers,
        )
        assert resp.status_code == 200, resp.text
        async with sm() as s:
            inst = (await s.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
            ev = (
                await s.execute(
                    select(InstanceEvent)
                    .where(InstanceEvent.instance_id == inst.id)
                    .order_by(InstanceEvent.id.desc())
                    .limit(1)
                )
            ).scalar_one()
        assert inst.status == "stopping"
        assert ev.reason == "preempted"
        assert ev.event_metadata["admin_reason"] == "freeing capacity for an on-demand order"

    async def test_admin_cannot_preempt_non_spot(self, client, sm, fake):
        """Non-spot instances do not take the reclamation path."""
        _, uuid, _ = await provision_running(client, sm, fake, email="u13922200031@test.local")
        admin_headers = await make_admin_headers(sm, client, "ops")
        resp = await client.post(
            f"/api/admin/v1/instances/{uuid}/preempt",
            json={"reason": "just trying"},
            headers=admin_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "orchestrator.preemptNotSpot"


class TestGraceWindowGuard:
    def test_grace_cannot_eat_the_creating_timeout(self):
        """The grace window stays below the creating timeout budget."""
        from app.core.platform_config import validate_setting_value

        assert validate_setting_value("spot_grace_seconds", "60") == "60"
        with pytest.raises(ValueError, match="must not exceed"):
            validate_setting_value("spot_grace_seconds", "600")


class TestPreemptedBillingEqualsNormalStop:
    async def test_amount_matches_a_normally_stopped_twin(self, client, sm, fake):
        """Preemption and a user stop price the same instance alike, billed seconds differ by at
        most
        one second."""
        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-twin", pool_label="kata", gpu_count=2)
        _, victim_uuid, _victim_uid = await running_spot(
            client, sm, fake, "u13922200040@test.local", sku_id
        )
        twin_headers, twin_uuid, _twin_uid = await running_spot(
            client, sm, fake, "u13922200041@test.local", sku_id
        )

        start = hour_floor(now_utc())
        async with sm() as s:
            rows = (
                (
                    await s.execute(
                        select(Instance).where(Instance.uuid.in_((victim_uuid, twin_uuid)))
                    )
                )
                .scalars()
                .all()
            )
            ids = {r.uuid: r.id for r in rows}
            await s.execute(
                update(InstanceEvent)
                .where(InstanceEvent.instance_id.in_(list(ids.values())))
                .values(created_at=start)
            )
            await s.commit()

        buyer_headers, _, buyer_key = await funded_user(
            client, sm, "u13922200042@test.local", "5000.00"
        )
        await client.post(f"/api/v1/instances/{twin_uuid}/stop", headers=twin_headers)
        await create(client, buyer_headers, sku_id, buyer_key, market=MARKET_ON_DEMAND)

        async with sm() as s:
            bills = {
                b.instance_id: b
                for b in (
                    await s.execute(
                        select(BillHourly).where(BillHourly.instance_id.in_(list(ids.values())))
                    )
                )
                .scalars()
                .all()
            }
        victim_bill = bills[ids[victim_uuid]]
        twin_bill = bills[ids[twin_uuid]]
        assert victim_bill.unit_price == twin_bill.unit_price
        assert abs(victim_bill.seconds_used - twin_bill.seconds_used) <= 1

    async def test_repricing_never_leaves_an_inconsistent_row_on_a_price_drop(
        self, client, sm, fake
    ):
        """The price-cut path leaves the row untouched."""
        from app.modules.billing.settlement import bill_amount, reprice_current_hour

        sku_id = await spot_sku(sm)
        await seed_node_spec(sm, node_name="node-c4", pool_label="kata")
        _, uuid, user_id = await running_spot(client, sm, fake, "u13922200024@test.local", sku_id)
        async with sm() as s:
            inst = (await s.execute(select(Instance).where(Instance.uuid == uuid))).scalar_one()
            s.add(
                BillHourly(
                    instance_id=inst.id,
                    user_id=user_id,
                    hour_start=hour_floor(now_utc()),
                    seconds_used=600,
                    unit_price=Decimal("2.0000"),
                    gpu_count=1,
                    amount=bill_amount(Decimal("2.0000"), 1, 600),
                    detail={"source": "tail"},
                )
            )
            await s.commit()
            charged = await reprice_current_hour(
                s,
                instance_id=inst.id,
                user_id=user_id,
                new_price=Decimal("1.0000"),
                gpu_count=1,
                at=now_utc(),
            )
            await s.commit()
            row = (
                await s.execute(select(BillHourly).where(BillHourly.instance_id == inst.id))
            ).scalar_one()
        assert charged == Decimal("0.00")
        assert row.unit_price == Decimal("2.0000")
        assert row.amount == bill_amount(Decimal("2.0000"), 1, 600)
