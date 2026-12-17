"""Admission is placement: the capacity model, and the allocation ledger through an instance's
life."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.core.k8s.base import PodStatus
from app.core.placement import (
    Card,
    Demand,
    Hold,
    Room,
    build_demand,
    choose,
    fit,
    give,
    take,
    units,
)
from app.core.timeutil import now_utc
from app.modules.billing.subscriptions import Subscription
from app.modules.nodes import service as nodes_service
from app.modules.nodes.models import NodeSpec
from app.modules.orchestrator import placement, queries
from app.modules.orchestrator.models import Instance, InstanceEvent, NodeAllocation
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import (
    IMAGE_PYTORCH,
    create_instance_api,
    create_test_sku,
    drain,
    funded_user,
    provision_running,
    provision_subscription,
    seed_instance,
    seed_node_spec,
)

CARD_MB = 24 * 1024


def _room(**over) -> Room:
    base = {
        "node": "n1",
        "pool": "hami",
        "cpu_m": 64_000,
        "mem_mi": 256 * 1024,
        "disk_gi": 1000,
        "gpu_model": "RTX4090",
    }
    return Room(**{**base, **over})


def _cards(count: int) -> list[Card]:
    return [
        Card(uuid=f"GPU-{index}", points=100, vram_mb=CARD_MB, slots=10) for index in range(count)
    ]


def _demand(**over) -> Demand:
    base = {
        "pools": ("hami",),
        "cpu_m": 8000,
        "mem_mi": 32 * 1024,
        "gpus": 1,
        "gpu_model": "RTX4090",
        "points": 50,
        "vram_mb": 8 * 1024,
    }
    return Demand(**{**base, **over})


class TestSharedCards:
    @pytest.mark.parametrize(("points", "expected"), [(100, 1), (60, 1), (50, 2), (30, 3), (5, 3)])
    def test_card_sells_its_compute_and_memory_once(self, points: int, expected: int):
        """Fails when a shared card sells more than 100% of its compute or more memory than it
        has (5% shares of 8 GB stop at three on a 24 GB card)."""
        assert units(_room(cards=_cards(1)), _demand(points=points)) == expected

    def test_card_takes_no_more_containers_than_its_plugin_shares_it_among(self):
        """Fails when the ledger admits an instance the scheduler refuses: twelve shares of 5%
        fit a card by compute and memory, its device plugin shares it among ten."""
        small = _demand(points=5, vram_mb=1024)
        assert units(_room(cards=_cards(1), cpu_m=640_000, mem_mi=4096 * 1024), small) == 10

    def test_instances_spread_over_the_cards_of_a_node(self):
        """Fails when shares pile onto one card while another is empty."""
        room = _room(cards=_cards(2))
        first = fit(room, _demand())
        assert first is not None
        take(room, first)
        second = fit(room, _demand())
        assert second is not None and second.cards != first.cards

    def test_multi_card_instance_takes_distinct_cards(self):
        hold = fit(_room(cards=_cards(2)), _demand(gpus=2))
        assert hold is not None and sorted(hold.cards) == ["GPU-0", "GPU-1"]
        assert fit(_room(cards=_cards(1)), _demand(gpus=2)) is None

    def test_take_then_give_restores_the_room(self):
        room = _room(cards=_cards(2), fabric_vfs=1)
        before = room.copy()
        hold = fit(room, _demand(fabric_vf=True))
        assert hold is not None
        take(room, hold)
        assert room != before
        give(room, hold)
        assert room == before


class TestNodeBudgets:
    @pytest.mark.parametrize("short", [{"cpu_m": 7999}, {"mem_mi": 32 * 1024 - 1}, {"disk_gi": 9}])
    def test_cpu_memory_and_scratch_bound_the_node(self, short: dict):
        """Fails when a node with free cards takes an instance its CPU, memory or scratch disk
        cannot carry."""
        assert fit(_room(cards=_cards(4), **short), _demand()) is None

    def test_cards_alone_never_fit_more_than_the_cpu(self):
        assert units(_room(cards=_cards(32)), _demand()) == 8

    @pytest.mark.parametrize(
        "mismatch",
        [{"pool": "kata"}, {"gpu_model": "A100-80G"}, {"gpu_model": None}, {"arch": "arm64"}],
    )
    def test_pool_model_and_arch_must_match(self, mismatch: dict):
        room = _room(**{"cards": _cards(1), "arch": "amd64", **mismatch})
        assert fit(room, _demand(arch="amd64")) is None

    def test_family_sku_fits_a_node_with_the_vram_suffix(self):
        room = _room(pool="kata", gpu_model="A100-80G", gpus=1)
        assert fit(room, _demand(pools=("kata",), gpu_model="A100")) is not None

    def test_dedicated_cards_and_mig_slices_are_counted(self):
        kata = _room(pool="kata", gpus=2)
        assert units(kata, _demand(pools=("kata",), gpus=2)) == 1
        mig = _room(pool="mig", gpus=7, mig_profile="1g.10gb", gpu_model="A100-80G")
        slice_ = _demand(pools=("mig",), gpu_model="A100-80G", mig_profile="1g.10gb", gpus=2)
        assert units(mig, replace(slice_, cpu_m=1000, mem_mi=1024)) == 3
        assert fit(mig, replace(slice_, mig_profile="3g.40gb")) is None

    def test_fabric_instance_needs_a_free_vf(self):
        room = _room(cards=_cards(2), fabric_vfs=1)
        assert units(room, _demand(fabric_vf=True)) == 1
        assert units(room, _demand()) == 4


def _placed_one_by_one(room: Room, demand: Demand) -> int:
    scratch, count = room.copy(), 0
    while (hold := fit(scratch, demand)) is not None:
        take(scratch, hold)
        count += 1
    return count


class TestUnits:
    ROOMS = (
        _room(cards=_cards(3), fabric_vfs=2, side_cpu_m=16_000, side_mem_mi=64 * 1024),
        _room(cards=_cards(2), cpu_m=20_000, disk_gi=35),
        _room(pool="kata", gpus=5, mem_mi=100 * 1024),
        _room(pool="mig", gpus=14, mig_profile="1g.10gb", gpu_model="A100-80G"),
        _room(pool="cpu", gpu_model=None, cpu_m=30_000),
    )
    DEMANDS = (
        _demand(),
        _demand(points=30, vram_mb=10 * 1024),
        _demand(points=5, vram_mb=0, cpu_m=1000, mem_mi=1024),
        _demand(fabric_vf=True),
        _demand(gpus=2),
        _demand(pools=("kata",), gpus=2, mem_mi=40 * 1024),
        _demand(pools=("mig",), gpu_model="A100-80G", mig_profile="1g.10gb", gpus=3),
        Demand(pools=("cpu", "hami"), cpu_m=4000, mem_mi=8 * 1024),
    )

    def test_count_is_what_placing_one_instance_after_another_reaches(self):
        """Fails when the stock a spec shows differs from what admission then accepts."""
        for room in self.ROOMS:
            for demand in self.DEMANDS:
                assert units(room, demand) == _placed_one_by_one(room, demand), (room, demand)

    def test_card_sold_beyond_its_compute_counts_as_full(self):
        room = _room(cards=[Card(uuid="GPU-0", points=-20, vram_mb=CARD_MB, slots=7)])
        assert units(room, _demand()) == 0


class TestCpuInstances:
    CPU = Demand(pools=("cpu", "hami"), cpu_m=8000, mem_mi=16 * 1024)

    def test_memory_dimension_binds(self):
        """Cores for eight, memory for two: two."""
        room = _room(pool="cpu", gpu_model=None, cpu_m=64_000, mem_mi=32 * 1024)
        assert units(room, self.CPU) == 2

    def test_gpu_node_lends_its_side_budget_only(self):
        """Fails when CPU instances eat the cores the cards of a shared node need: the node
        lends 16 of its 64 cores, memory in the same proportion."""
        room = _room(cards=_cards(4), side_cpu_m=16_000, side_mem_mi=64 * 1024)
        assert units(room, self.CPU) == 2
        assert units(room, replace(self.CPU, mem_mi=64 * 1024)) == 1

    def test_gpu_instances_do_not_use_the_side_budget(self):
        room = _room(cards=_cards(4), side_cpu_m=16_000, side_mem_mi=64 * 1024)
        hold = fit(room, _demand())
        assert hold is not None
        take(room, hold)
        assert (room.side_cpu_m, room.cpu_m) == (16_000, 56_000)

    def test_gpu_less_nodes_are_preferred(self):
        rooms = [
            _room(node="gpu-1", cards=_cards(4), side_cpu_m=16_000, side_mem_mi=64 * 1024),
            _room(node="cpu-1", pool="cpu", gpu_model=None),
        ]
        hold = choose(rooms, self.CPU)
        assert hold is not None and (hold.node, hold.pool) == ("cpu-1", "cpu")
        assert choose(rooms[:1], self.CPU) == Hold("gpu-1", "hami", 8000, 16 * 1024)

    def test_dedicated_and_mig_nodes_lend_nothing(self):
        rooms = [_room(node="k", pool="kata", gpus=8), _room(node="m", pool="mig", gpus=8)]
        assert choose(rooms, self.CPU) is None


class TestChoose:
    def test_packs_the_fullest_node_first(self):
        """Fails when a small request takes a card of the emptiest node: large requests would
        stop finding room while the pool is half empty."""
        rooms = [
            _room(node="a", pool="kata", gpus=8),
            _room(node="b", pool="kata", gpus=2),
            _room(node="c", pool="kata", gpus=0),
        ]
        hold = choose(rooms, _demand(pools=("kata",)))
        assert hold is not None and hold.node == "b"

    def test_no_node_no_hold(self):
        assert choose([], _demand()) is None

    def test_named_node_is_the_last_choice_and_still_a_choice(self):
        """Fails when a node that just could not start a Pod keeps winning the packing order,
        or is refused although nothing else has room."""
        rooms = [_room(node="a", pool="kata", gpus=8), _room(node="b", pool="kata", gpus=2)]
        demand = _demand(pools=("kata",))
        hold = choose(rooms, demand, last={"b"})
        assert hold is not None and hold.node == "a"
        only = choose(rooms[1:], demand, last={"b"})
        assert only is not None and only.node == "b"


KATA_SPEC = {
    "vcpu": 8,
    "mem_gb": 32,
    "pool_label": "kata",
    "gpu_model_selector": "RTX4090",
    "gpu_cores_pct": 100,
    "vram_gb": 24,
}


class TestBuildDemand:
    def test_cpu_and_memory_scale_with_the_cards(self):
        demand = build_demand(KATA_SPEC, 2, side_vcpu_cap=16, overheads={})
        assert (demand.cpu_m, demand.mem_mi, demand.gpus) == (16_000, 64 * 1024, 2)

    def test_dedicated_instance_adds_its_runtime_overhead(self):
        """Fails when the VM's own cores and memory are not charged to the node: the scheduler
        counts them, so the Pod would stay Pending on a node the ledger called free."""
        overheads = {"kata-qemu-nvidia-gpu": {"cpu_m": 500, "mem_mi": 2048}}
        demand = build_demand(KATA_SPEC, 1, side_vcpu_cap=16, overheads=overheads)
        assert (demand.cpu_m, demand.mem_mi) == (8500, 32 * 1024 + 2048)
        shared = build_demand(
            {**KATA_SPEC, "pool_label": "hami"}, 1, side_vcpu_cap=16, overheads=overheads
        )
        assert (shared.cpu_m, shared.points, shared.vram_mb) == (8000, 100, 24 * 1024)

    def test_cpu_instance_pools_follow_the_cap(self):
        spec = {"vcpu": 8, "mem_gb": 16, "pool_label": "cpu"}
        assert build_demand(spec, 0, side_vcpu_cap=16, overheads={}).pools == ("cpu", "hami")
        assert build_demand(spec, 0, side_vcpu_cap=4, overheads={}).pools == ("cpu",)


class TestRooms:
    @staticmethod
    def _spec(**over) -> NodeSpec:
        base = {
            "node_name": "n1",
            "pool": "hami",
            "gpu_model": "RTX4090",
            "gpu_count": 2,
            "gpu_cards": [
                {"uuid": "GPU-a", "vram_mb": CARD_MB, "slots": 10},
                {"uuid": "GPU-b", "vram_mb": 0},
            ],
            "tenant_cpu_m": 64_000,
            "tenant_mem_mi": 256 * 1024,
            "tenant_disk_gi": 500,
            "fabric_vfs": 0,
            "mig_slices": 0,
            "status": "Ready",
            "last_seen": now_utc(),
        }
        return NodeSpec(**{**base, **over})

    def test_only_ready_pooled_nodes_that_were_not_removed_sell(self):
        specs = [
            self._spec(node_name="ok"),
            self._spec(node_name="down", status="NotReady"),
            self._spec(node_name="cordoned", status="Cordoned"),
            self._spec(node_name="bare", pool=None),
            self._spec(node_name="gone", removed_at=now_utc()),
        ]
        assert [r.node for r in nodes_service.rooms(specs, side_vcpu_cap=16)] == ["ok"]

    def test_node_asked_to_stop_selling_sells_nothing_before_the_cluster_follows(self):
        """Fails when an instance can still be placed on a node between the operator's stop of
        selling (or type switch) and the cordon reaching the cluster."""
        specs = [self._spec(node_name="asked", desired_unschedulable=True)]
        assert nodes_service.rooms(specs, side_vcpu_cap=16) == []

    def test_shared_node_offers_its_registered_cards_and_a_side_budget(self):
        [room] = nodes_service.rooms([self._spec()], side_vcpu_cap=16)
        assert room.cards == [
            Card(uuid="GPU-a", points=100, vram_mb=CARD_MB, slots=10),
            Card(uuid="GPU-b", points=100, vram_mb=0, slots=0),
        ]
        assert (room.side_cpu_m, room.side_mem_mi) == (16_000, 64 * 1024)

    def test_mig_node_sells_slices_only_once_the_layout_is_applied(self):
        spec = self._spec(pool="mig", gpu_cards=[], mig_profile="1g.10gb", mig_slices=14)
        for state, slices in (("success", 14), ("pending", 0), ("failed", 0), (None, 0)):
            spec.mig_state = state
            [room] = nodes_service.rooms([spec], side_vcpu_cap=0)
            assert (room.gpus, room.mig_profile) == (slices, "1g.10gb")

    def test_gpu_less_node_offers_the_whole_machine(self):
        spec = self._spec(pool="cpu", gpu_model=None, gpu_count=0, gpu_cards=[])
        [room] = nodes_service.rooms([spec], side_vcpu_cap=16)
        assert (room.side_cpu_m, room.cpu_m, room.gpus) == (None, 64_000, 0)


async def _place(sm, uuid: str) -> NodeAllocation | None:
    async with sm() as session:
        instance_id = (
            await session.execute(select(Instance.id).where(Instance.uuid == uuid))
        ).scalar_one()
        return await session.get(NodeAllocation, instance_id)


async def _status(sm, uuid: str) -> str:
    async with sm() as session:
        return (
            await session.execute(select(Instance.status).where(Instance.uuid == uuid))
        ).scalar_one()


async def _stop(client, sm, headers, uuid: str) -> None:
    assert (await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)).status_code == 200
    await drain(sm)
    await reconcile_once(sm)
    assert await _status(sm, uuid) == "stopped"


async def _dedicated_sku(sm, **over) -> int:
    spec = {"tier": "dedicated", "gpu_cores_pct": 100, "vram_gb": 24, "vcpu": 16, "mem_gb": 64}
    return await create_test_sku(sm, **{**spec, **over})


class TestLedger:
    async def test_creation_binds_the_pod_to_its_place(self, client, sm, fake):
        """Fails when the Pod may land anywhere but the node the ledger charged."""
        sku_id = await _dedicated_sku(sm)
        await seed_node_spec(sm, node_name="k-1", pool="kata", gpu_count=1)
        await seed_node_spec(sm, node_name="k-2", pool="kata", gpu_count=0)
        headers, user_id, key_id = await funded_user(client, sm, "u13955500001@test.local")
        data = await create_instance_api(client, headers, sku_id, key_id)
        await drain(sm)
        row = await _place(sm, data["uuid"])
        assert row is not None
        assert (row.node_name, row.pool, row.gpus, row.cpu_m) == ("k-1", "kata", 1, 16_000)
        assert fake.pods[(f"tenant-{user_id}", data["uuid"])].spec.node_name == "k-1"

    async def test_last_card_is_sold_once_under_concurrency(self, client, sm, fake):
        """Fails when two requests racing for the last card both pass admission."""
        sku_id = await _dedicated_sku(sm)
        await seed_node_spec(sm, node_name="k-1", pool="kata", gpu_count=1)
        buyers = [
            await funded_user(client, sm, f"u1395550001{i}@test.local", "500.00") for i in range(3)
        ]

        async def buy(headers: dict, key_id: int) -> int:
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
            return resp.status_code

        codes = await asyncio.gather(*(buy(headers, key_id) for headers, _uid, key_id in buyers))
        assert sorted(codes) == [202, 409, 409]

    async def test_stop_gives_the_place_back_and_start_takes_one(self, client, sm, fake):
        """Fails when a stopped pay-as-you-go instance keeps holding its card, or starts
        without one."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        assert await _place(sm, uuid) is not None
        await _stop(client, sm, headers, uuid)
        assert await _place(sm, uuid) is None
        resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        assert resp.status_code == 200, resp.text
        assert await _place(sm, uuid) is not None

    async def test_start_is_refused_when_nothing_is_free(self, client, sm, fake):
        sku_id = await _dedicated_sku(sm)
        await seed_node_spec(sm, node_name="k-1", pool="kata", gpu_count=1)
        headers, user_id, key_id = await funded_user(
            client, sm, "u13955500020@test.local", "500.00"
        )
        data = await create_instance_api(client, headers, sku_id, key_id)
        await drain(sm)
        fake.mark_ready(f"tenant-{user_id}", data["uuid"])
        await reconcile_once(sm)
        await _stop(client, sm, headers, data["uuid"])
        other, _uid, other_key = await funded_user(client, sm, "u13955500021@test.local", "500.00")
        await create_instance_api(client, other, sku_id, other_key)

        resp = await client.post(f"/api/v1/instances/{data['uuid']}/start", headers=headers)
        assert (resp.status_code, resp.json()["code"]) == (409, "NO_CAPACITY")
        assert await _status(sm, data["uuid"]) == "stopped"

    async def test_node_that_could_not_start_a_pod_is_taken_last_for_a_while(
        self, client, sm, fake
    ):
        """Fails when the retry after a failed boot, or the next buyer, is packed onto the node
        that just could not start a Pod, or when that node stays out of favour for good."""
        sku_id = await _dedicated_sku(sm)
        await seed_node_spec(sm, node_name="k-1", pool="kata", gpu_count=1)
        await seed_node_spec(sm, node_name="k-2", pool="kata", gpu_count=4)

        async def buy(email: str) -> tuple[dict, int, str]:
            headers, user_id, key_id = await funded_user(client, sm, email, "500.00")
            data = await create_instance_api(client, headers, sku_id, key_id)
            return headers, user_id, data["uuid"]

        async def node_of(uuid: str) -> str:
            row = await _place(sm, uuid)
            assert row is not None
            return row.node_name

        headers, user_id, uuid = await buy("u13955500030@test.local")
        await drain(sm)
        assert await node_of(uuid) == "k-1"
        fake.end_pod(f"tenant-{user_id}", uuid, reason="StartError", message="nvml error")
        await reconcile_once(sm)
        assert await _status(sm, uuid) == "failed"
        await drain(sm)

        resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        assert resp.status_code == 200, resp.text
        assert await node_of(uuid) == "k-2"
        _h, _u, next_uuid = await buy("u13955500031@test.local")
        assert await node_of(next_uuid) == "k-2"

        async with sm() as session:
            await session.execute(
                update(InstanceEvent)
                .where(InstanceEvent.to_status == "failed")
                .values(created_at=now_utc() - placement.SUSPECT_FOR - timedelta(minutes=1))
            )
            await session.commit()
        _h, _u, late_uuid = await buy("u13955500032@test.local")
        assert await node_of(late_uuid) == "k-1"

    async def test_restart_keeps_the_place(self, client, sm, fake):
        """Fails when a restart gives the card away between its stop and its start."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        before = await _place(sm, uuid)
        assert before is not None
        resp = await client.post(f"/api/v1/instances/{uuid}/restart", headers=headers)
        assert resp.status_code == 200, resp.text
        await drain(sm)
        await reconcile_once(sm)
        assert await _status(sm, uuid) == "starting"
        after = await _place(sm, uuid)
        assert after is not None
        assert (after.node_name, after.cards, after.created_at) == (
            before.node_name,
            before.cards,
            before.created_at,
        )
        await drain(sm)
        assert (f"tenant-{user_id}", uuid) in fake.pods

    async def test_restart_off_a_node_that_stopped_selling_moves_or_stays_stopped(
        self, client, sm, fake
    ):
        """Fails when a restarted instance is bound to a node that no longer sells, or is left
        without telling its owner when no other node has room."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        async with sm() as session:
            await session.execute(update(NodeSpec).values(status="NotReady"))
            await session.commit()
        await client.post(f"/api/v1/instances/{uuid}/restart", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        assert await _status(sm, uuid) == "stopped"
        assert await _place(sm, uuid) is None
        notices = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any("no capacity" in n["title"] for n in notices)

    async def test_release_gives_the_place_back(self, client, sm, fake):
        """Fails when a released instance keeps holding its card."""
        headers, _user_id, key_id = await funded_user(client, sm, "u13955500022@test.local")
        uuid = (await create_instance_api(client, headers, await create_test_sku(sm), key_id))[
            "uuid"
        ]
        assert await _place(sm, uuid) is not None
        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.status_code < 300, resp.text
        await drain(sm)
        await reconcile_once(sm)
        assert await _status(sm, uuid) == "released"
        assert await _place(sm, uuid) is None


class TestSubscriptionPlace:
    async def test_stopped_instance_moves_off_a_node_that_stopped_selling(self, client, sm, fake):
        """Fails when the place a stopped subscription instance kept pins its next Pod to a node
        that left the pool."""
        headers, uuid, user_id, _sku, _key = await provision_subscription(
            client, sm, fake, "u13955500030@test.local"
        )
        await _stop(client, sm, headers, uuid)
        kept = await _place(sm, uuid)
        assert kept is not None and kept.node_name == f"node-{user_id}"
        async with sm() as session:
            await session.execute(update(NodeSpec).values(status="NotReady"))
            await session.commit()
        await seed_node_spec(sm, node_name="spare")
        resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        assert resp.status_code == 200, resp.text
        moved = await _place(sm, uuid)
        assert moved is not None and moved.node_name == "spare"

    async def test_expiry_gives_the_place_back_and_renewal_takes_one(self, client, sm, fake):
        """Fails when an expired subscription keeps its card, or a renewal is sold without a
        card to start on."""
        headers, uuid, _user_id, sku_id, _key = await provision_subscription(
            client,
            sm,
            fake,
            "u13955500031@test.local",
            sku={"gpu_cores_pct": 100, "vcpu": 16, "mem_gb": 64},
            cards=1,
        )
        await _stop(client, sm, headers, uuid)
        assert await _place(sm, uuid) is not None
        async with sm() as session:
            await session.execute(
                update(Subscription).values(expires_at=now_utc() - timedelta(minutes=1))
            )
            await session.commit()
        from app.modules.billing.subscriptions import subscription_patrol

        await subscription_patrol(sm)
        assert await _status(sm, uuid) == "frozen"
        assert await _place(sm, uuid) is None

        other, _uid, other_key = await funded_user(client, sm, "u13955500032@test.local", "500.00")
        taken = await create_instance_api(client, other, sku_id, other_key)
        body = {"period": "month", "period_count": 1}
        resp = await client.post(f"/api/v1/instances/{uuid}/renew", json=body, headers=headers)
        assert (resp.status_code, resp.json()["code"]) == (409, "NO_CAPACITY")
        assert await _status(sm, uuid) == "frozen"

        await client.delete(f"/api/v1/instances/{taken['uuid']}", headers=other)
        await drain(sm)
        await reconcile_once(sm)
        resp = await client.post(f"/api/v1/instances/{uuid}/renew", json=body, headers=headers)
        assert resp.status_code == 200, resp.text
        assert await _status(sm, uuid) == "stopped"
        assert await _place(sm, uuid) is not None

    async def test_replayed_renewal_asks_for_no_place(self, client, sm, fake):
        """Fails when the retry of a renewal that was already paid is refused for capacity
        instead of answering with the order it placed."""
        headers, uuid, _user_id, _sku, _key = await provision_subscription(
            client, sm, fake, "u13955500033@test.local"
        )
        await _stop(client, sm, headers, uuid)
        body = {"period": "month", "period_count": 1}
        keyed = {**headers, "Idempotency-Key": "renew-once"}
        first = await client.post(f"/api/v1/instances/{uuid}/renew", json=body, headers=keyed)
        assert first.status_code == 200, first.text
        async with sm() as session:
            await session.execute(update(NodeSpec).values(status="NotReady"))
            await session.commit()
        again = await client.post(f"/api/v1/instances/{uuid}/renew", json=body, headers=keyed)
        assert again.status_code == 200, again.text
        assert again.json()["quote"] == first.json()["quote"]
        async with sm() as session:
            renewals = await session.scalar(
                select(func.count())
                .select_from(Subscription)
                .where(Subscription.renewed_from_id.is_not(None))
            )
        assert renewals == 1


class TestNodeChanges:
    async def test_pod_going_away_without_a_place_still_counts_on_its_node(self, sm, fake):
        """Fails when a node counts as empty (type switch, removal, MIG layout) while the Pod of
        an instance whose place went to another is still there."""
        await seed_node_spec(sm, node_name="n-1")
        leaving, _ = await seed_instance(sm, status="stopping", node_name="n-1")
        async with sm() as session:
            await placement.release(session, leaving)
            await session.commit()
        async with sm() as session:
            assert await queries.count_active_instances_on_node(session, "n-1") == 1

    async def test_switching_a_node_drops_the_places_idle_instances_kept(self, sm, fake):
        """Fails when a node that changed type still carries the place of a stopped instance:
        its next Pod would be bound to cards the node no longer sells."""
        from app.modules.orchestrator.transitions import drop_idle_allocations

        await seed_node_spec(sm, node_name="n-1")
        idle, _ = await seed_instance(sm, status="stopped", node_name="n-1")
        busy, _ = await seed_instance(sm, status="running", node_name="n-1")
        other, _ = await seed_instance(sm, status="stopped", node_name="n-2")
        async with sm() as session:
            assert await drop_idle_allocations(session, "n-1") == 1
            await session.commit()
        async with sm() as session:
            left = set((await session.execute(select(NodeAllocation.instance_id))).scalars())
        assert left == {busy, other} and idle not in left


class TestCardAdoption:
    async def test_shared_row_without_cards_takes_them_from_its_pod(
        self, client, sm, fake, monkeypatch: pytest.MonkeyPatch
    ):
        """Fails when an instance that was running before its row was written keeps a row
        without cards: the ledger would sell its cards again."""
        _headers, uuid, _user_id = await provision_running(client, sm, fake)
        async with sm() as session:
            await session.execute(update(NodeAllocation).values(cards=[]))
            await session.commit()
        cards = ("GPU-node-1-07",)
        original = fake.get_status

        async def status(namespace: str, name: str) -> PodStatus:
            return replace(await original(namespace, name), gpu_uuids=cards)

        monkeypatch.setattr(fake, "get_status", status)
        assert (await reconcile_once(sm))["cards_adopted"] == 1
        row = await _place(sm, uuid)
        assert row is not None and row.cards == list(cards)
        assert (await reconcile_once(sm))["cards_adopted"] == 0

    async def test_idle_row_takes_free_cards_once_every_pod_is_read(
        self, client, sm, fake, monkeypatch: pytest.MonkeyPatch
    ):
        """Fails when the place a stopped subscription instance kept holds no card, or is given
        a card before the cards of the running Pods are known."""
        headers, idle, user_id, sku_id, _key = await provision_subscription(
            client, sm, fake, "u13955500040@test.local", cards=2
        )
        await _stop(client, sm, headers, idle)
        other, other_id, other_key = await funded_user(client, sm, "u13955500041@test.local")
        busy = (await create_instance_api(client, other, sku_id, other_key))["uuid"]
        await drain(sm)
        fake.mark_ready(f"tenant-{other_id}", busy)
        async with sm() as session:
            await session.execute(update(NodeAllocation).values(cards=[]))
            await session.commit()

        assert (await reconcile_once(sm))["cards_adopted"] == 0
        idle_row = await _place(sm, idle)
        assert idle_row is not None and idle_row.cards == []

        card = f"GPU-node-{user_id}-00"
        original = fake.get_status

        async def status(namespace: str, name: str) -> PodStatus:
            return replace(await original(namespace, name), gpu_uuids=(card,))

        monkeypatch.setattr(fake, "get_status", status)
        assert (await reconcile_once(sm))["cards_adopted"] == 2
        idle_row, busy_row = await _place(sm, idle), await _place(sm, busy)
        assert idle_row is not None and busy_row is not None
        assert (busy_row.cards, idle_row.cards) == ([card], [f"GPU-node-{user_id}-01"])

    async def test_start_takes_cards_for_a_row_that_has_none(self, client, sm, fake):
        """Fails when an instance starts on a place without cards: its Pod would take whatever
        card the scheduler picks, outside the ledger."""
        headers, uuid, _user_id, _sku, _key = await provision_subscription(
            client, sm, fake, "u13955500042@test.local"
        )
        await _stop(client, sm, headers, uuid)
        async with sm() as session:
            await session.execute(update(NodeAllocation).values(cards=[]))
            await session.commit()
        resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        assert resp.status_code == 200, resp.text
        row = await _place(sm, uuid)
        assert row is not None and len(row.cards) == 1
