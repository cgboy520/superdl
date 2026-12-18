"""Public IPs: binding and its monthly prepayment, convergence through the outbox and the patrol,
renewal, the admin pool."""

import asyncio
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update

from app.core.config import Settings
from app.core.k8s.base import (
    PUBIP_DESIRED_CONFIGMAP,
    PUBIP_LABEL,
    PUBIP_NAMESPACE,
    PublicIpSpec,
    pubip_object_name,
    pubip_pool_name,
)
from app.core.k8s.kube import CILIUM_NETWORK_POLICY, CILIUM_POD_IP_POOL, CONFIG_MAP
from app.core.k8s.publicip import build_address_pool, build_public_ip_policy
from app.core.outbox import OutboxTask, enqueue
from app.core.timeutil import ensure_utc, now_utc
from app.modules.billing import service as billing_service
from app.modules.billing.models import BalanceLedger, BillPublicIp
from app.modules.billing.reconcile import bills_vs_consume
from app.modules.notify.models import Notification
from app.modules.orchestrator import transitions
from app.modules.orchestrator.models import Instance, InstanceEvent
from app.modules.publicip import service
from app.modules.publicip.models import PublicIp, PublicIpBinding
from app.modules.publicip.patrol import public_ip_patrol, public_ip_renewal_patrol
from tests.helpers import (
    admin_headers,
    drain,
    fund_wallet,
    seed_instance,
    set_platform_setting,
    user_headers_with_id,
)

pytestmark = pytest.mark.usefixtures("fake")

KATA = {
    "tier": "dedicated",
    "vram_gb": 24,
    "vcpu": 16,
    "mem_gb": 64,
    "disk_gb": 100,
    "pool_label": "kata",
}
PUBLIC, BIND = "203.0.113.10", "10.24.2.10"
PUBLIC2, BIND2 = "203.0.113.11", "10.24.2.11"
BLOCKED = [53, 80, 443, 445, 8080, 8443]


async def _user(client, n: int = 1) -> tuple[dict[str, str], int]:
    return await user_headers_with_id(client, f"pubip{n}@test.local")


async def _pool(sm, *pairs: tuple[str, str]) -> None:
    async with sm() as session:
        session.add_all(PublicIp(address=a, bind_address=b) for a, b in pairs or [(PUBLIC, BIND)])
        await session.commit()


async def _instance(sm, user_id: int, **over: Any) -> tuple[int, str]:
    args: dict[str, Any] = {
        "status": "running",
        "spec": KATA,
        "node_name": "node-a",
        "wallet_credit": False,
    }
    args.update(over)
    return await seed_instance(sm, user_id, **args)


async def _ready(client, sm, *, price: str = "50", balance: str = "200.00", n: int = 1):
    """A user with money, one address in the pool and a running dedicated instance."""
    headers, user_id = await _user(client, n)
    await set_platform_setting(sm, "public_ip_price_month", price)
    await fund_wallet(sm, user_id, balance)
    await _pool(sm)
    instance_id, uuid = await _instance(sm, user_id)
    return headers, user_id, instance_id, uuid


async def _bind(client, headers, uuid: str, idem: str | None = None):
    extra = {"Idempotency-Key": idem} if idem else {}
    return await client.post(f"/api/v1/instances/{uuid}/public-ip", headers={**headers, **extra})


async def _balance(sm, user_id: int) -> Decimal:
    async with sm() as session:
        return await billing_service.get_balance(session, user_id)


async def _binding(sm, instance_id: int) -> PublicIpBinding:
    async with sm() as session:
        return (
            await session.scalars(
                select(PublicIpBinding)
                .where(PublicIpBinding.instance_id == instance_id)
                .order_by(PublicIpBinding.id.desc())
            )
        ).first()


async def _move(
    sm, instance_id: int, *path: str, node: str | None = None, address: str | None = None
) -> None:
    """Walk the instance through transitions the way the orchestrator does; address is the one
    its Pod got, recorded as the reconciler does on the way to running."""
    async with sm() as session:
        instance = await session.get(Instance, instance_id)
        if node is not None:
            instance.node_name = node
        if address is not None:
            instance.internal_ip = address
        for to_status in path:
            await transitions.transition(
                session, instance, to_status, reason="test", actor="system"
            )
        await session.commit()


async def _started_with_address(sm, instance_id: int, *, node: str = "node-a") -> None:
    """The stopped instance starts; its new Pod takes the bound address."""
    await _move(sm, instance_id, "starting", node=node)
    await _move(sm, instance_id, "running", address=BIND)
    await drain(sm)


async def _bound_in_effect(client, sm, **ready: Any):
    """_ready plus a binding the running instance has taken up."""
    headers, user_id, instance_id, uuid = await _ready(client, sm, **ready)
    resp = await _bind(client, headers, uuid)
    assert resp.status_code == 201, resp.text
    await _move(sm, instance_id, "stopping", "stopped")
    await _started_with_address(sm, instance_id)
    return headers, user_id, instance_id, uuid


async def _state(client, headers, uuid: str) -> str | None:
    item = (await client.get(f"/api/v1/instances/{uuid}", headers=headers)).json()
    return item["public_ip"]["state"] if item["public_ip"] else None


async def _status(sm, instance_id: int) -> str:
    async with sm() as session:
        return (await session.get(Instance, instance_id)).status


def _table(fake) -> dict[str, str]:
    """Node → addresses the node agents are told to answer for."""
    cm = fake.cluster.peek(CONFIG_MAP, PUBIP_DESIRED_CONFIGMAP, PUBIP_NAMESPACE)
    return dict(cm.data or {})


def _policy(fake, user_id: int, uuid: str) -> Any:
    return fake.cluster.peek(CILIUM_NETWORK_POLICY, pubip_object_name(uuid), f"tenant-{user_id}")


def _address_pool(fake, bind_address: str = BIND) -> Any:
    return fake.cluster.peek(CILIUM_POD_IP_POOL, pubip_pool_name(bind_address))


class TestBind:
    async def test_bind_charges_first_month_and_converges(self, client, sm, fake):
        """Fails when binding stops charging the month ahead, when the bill and the ledger part
        ways, or when the cluster objects are not what the binding says."""
        headers, user_id, _instance_id, uuid = await _ready(client, sm)
        cfg = (await client.get("/api/v1/public-ips/config", headers=headers)).json()
        assert (cfg["enabled"], cfg["available"], cfg["price_month"]) == (True, 1, "50.00")
        assert cfg["blocked_ports"] == BLOCKED

        resp = await _bind(client, headers, uuid)
        assert resp.status_code == 201, resp.text
        out = resp.json()
        assert out["address"] == PUBLIC and out["state"] == "restart_required"
        assert await _balance(sm, user_id) == Decimal("150.00")
        async with sm() as session:
            bill = (await session.scalars(select(BillPublicIp))).one()
            entry = (
                await session.scalars(
                    select(BalanceLedger).where(BalanceLedger.ref_type == "bill_public_ip")
                )
            ).one()
        assert (bill.amount, bill.unit_price) == (Decimal("50.00"), Decimal("50.0000"))
        assert bill.period_end - bill.period_start == timedelta(days=30)
        assert (entry.type, entry.amount, entry.ref_id) == (
            "consume",
            Decimal("-50.00"),
            str(bill.id),
        )
        assert (entry.balance_after, PUBLIC in (entry.remark or "")) == (Decimal("150.00"), True)
        orders = (await client.get("/api/v1/orders/purchases", headers=headers)).json()["items"]
        assert [(o["kind"], o["amount"], o["detail"]["address"]) for o in orders] == [
            ("public_ip_new", "50.00", PUBLIC)
        ]

        await drain(sm)
        spec = PublicIpSpec(namespace=f"tenant-{user_id}", instance=uuid, bind_address=BIND)
        assert _policy(fake, user_id, uuid)["spec"] == build_public_ip_policy(spec, BLOCKED)["spec"]
        assert _address_pool(fake)["spec"] == build_address_pool(BIND)["spec"]
        listed = (await client.get("/api/v1/public-ips", headers=headers)).json()
        assert [(b["address"], b["instance_uuid"]) for b in listed] == [(PUBLIC, uuid)]
        cfg = (await client.get("/api/v1/public-ips/config", headers=headers)).json()
        assert cfg["available"] == 0

    @pytest.mark.parametrize(
        ("price", "charged"),
        [("10.125", "10.12"), ("10.135", "10.14"), ("0.004", None), ("0", None)],
    )
    async def test_amount_rounds_half_even_and_nothing_is_billed_for_nothing(
        self, client, sm, price, charged
    ):
        """Fails when the monthly amount is rounded another way, or a zero amount writes a bill
        or a ledger row (the ledger refuses zero amounts)."""
        headers, user_id, _iid, uuid = await _ready(client, sm, price=price)
        assert (await _bind(client, headers, uuid)).status_code == 201
        async with sm() as session:
            bills = list(await session.scalars(select(BillPublicIp.amount)))
        assert bills == ([Decimal(charged)] if charged else [])
        assert await _balance(sm, user_id) == Decimal("200.00") - Decimal(charged or "0")

    async def test_insufficient_balance_binds_nothing(self, client, sm):
        """Fails when an address is handed out, or a bill written, without the money for it."""
        headers, user_id, _instance_id, uuid = await _ready(client, sm, balance="49.99")
        resp = await _bind(client, headers, uuid)
        assert (resp.status_code, resp.json()["code"]) == (400, "INSUFFICIENT_BALANCE")
        async with sm() as session:
            assert await session.scalar(select(func.count()).select_from(PublicIpBinding)) == 0
            assert await session.scalar(select(func.count()).select_from(BillPublicIp)) == 0
            assert await session.scalar(select(func.count()).select_from(OutboxTask)) == 0
        assert await _balance(sm, user_id) == Decimal("49.99")

    async def test_only_unreleased_dedicated_instances_of_the_caller(self, client, sm):
        """Fails when a shared, released or foreign instance can take an address."""
        headers, user_id, _iid, _uuid = await _ready(client, sm)
        _other_headers, other_id = await _user(client, 2)
        _id, shared = await _instance(sm, user_id, spec=None)
        _id, released = await _instance(sm, user_id, status="released")
        _id, foreign = await _instance(sm, other_id)
        for uuid in (shared, released):
            resp = await _bind(client, headers, uuid)
            assert resp.status_code == 400, resp.text
            assert resp.json()["message_key"] == "publicip.instanceNotEligible"
        assert (await _bind(client, headers, foreign)).status_code == 404

    async def test_one_per_instance_and_per_user_limit(self, client, sm):
        """Fails when an instance gets a second address or a user more than the policy allows."""
        headers, user_id, _iid, uuid = await _ready(client, sm)
        await _pool(sm, (PUBLIC2, BIND2))
        await set_platform_setting(sm, "max_public_ips_per_user", "1")
        assert (await _bind(client, headers, uuid)).status_code == 201
        resp = await _bind(client, headers, uuid)
        assert (resp.status_code, resp.json()["message_key"]) == (409, "publicip.alreadyBound")
        _id, second = await _instance(sm, user_id)
        resp = await _bind(client, headers, second)
        assert (resp.status_code, resp.json()["message_key"]) == (400, "publicip.quota")
        assert resp.json()["params"] == {"max": 1}

    async def test_last_address_goes_to_exactly_one(self, client, sm):
        """Fails when two users racing for the last address both get it, or both pay."""
        headers, user_id, _iid, uuid = await _ready(client, sm)
        other_headers, other_id = await _user(client, 2)
        await fund_wallet(sm, other_id, "200.00")
        _id, other_uuid = await _instance(sm, other_id)
        first, second = await asyncio.gather(
            _bind(client, headers, uuid), _bind(client, other_headers, other_uuid)
        )
        assert sorted((first.status_code, second.status_code)) == [201, 409]
        loser = first if first.status_code == 409 else second
        assert loser.json()["message_key"] == "publicip.noneAvailable"
        async with sm() as session:
            assert await session.scalar(select(func.count()).select_from(PublicIpBinding)) == 1
            assert await session.scalar(select(func.count()).select_from(BillPublicIp)) == 1
        assert await _balance(sm, user_id) + await _balance(sm, other_id) == Decimal("350.00")

    async def test_idempotency_key_replays_without_a_second_charge(self, client, sm):
        """Fails when a retried bind charges again, or the same key passes for another request."""
        headers, user_id, _iid, uuid = await _ready(client, sm)
        await _pool(sm, (PUBLIC2, BIND2))
        first = await _bind(client, headers, uuid, idem="bind-1")
        again = await _bind(client, headers, uuid, idem="bind-1")
        assert (first.status_code, again.status_code) == (201, 200)
        assert again.headers["X-Idempotent-Replay"] == "true"
        assert again.json()["uuid"] == first.json()["uuid"]
        assert await _balance(sm, user_id) == Decimal("150.00")
        _id, second = await _instance(sm, user_id)
        other = await _bind(client, headers, second, idem="bind-1")
        assert (other.status_code, other.json()["message_key"]) == (
            409,
            "common.idempotencyKeyMismatch",
        )

    async def test_disabled_and_empty_pools_offer_nothing(self, client, sm):
        """Fails when a disabled address is handed out, or a deployment without a pool looks
        enabled."""
        headers, user_id = await _user(client)
        await fund_wallet(sm, user_id, "200.00")
        _id, uuid = await _instance(sm, user_id)
        cfg = (await client.get("/api/v1/public-ips/config", headers=headers)).json()
        assert (cfg["enabled"], cfg["available"]) == (False, 0)
        await _pool(sm)
        async with sm() as session:
            await session.execute(update(PublicIp).values(status="disabled"))
            await session.commit()
        resp = await _bind(client, headers, uuid)
        assert (resp.status_code, resp.json()["message_key"]) == (409, "publicip.noneAvailable")


class TestConverge:
    async def test_address_takes_effect_at_the_next_start(self, client, sm, fake):
        """Fails when an address shows as in effect on a Pod that does not have it, or the node
        does not answer for it from the moment the Pod that takes it is created."""
        headers, _uid, instance_id, uuid = await _ready(client, sm)
        await _bind(client, headers, uuid)
        await drain(sm)
        assert await _state(client, headers, uuid) == "restart_required"
        assert _table(fake) == {}

        await _move(sm, instance_id, "stopping", "stopped")
        await drain(sm)
        assert await _state(client, headers, uuid) == "standby"
        await _move(sm, instance_id, "starting")
        await drain(sm)
        assert _table(fake) == {"node-a": BIND}
        await _move(sm, instance_id, "running", address=BIND)
        await drain(sm)
        assert await _state(client, headers, uuid) == "in_effect"
        assert _table(fake) == {"node-a": BIND}

    async def test_replayed_task_changes_nothing(self, client, sm, fake):
        """Fails when running publicip.converge twice leaves different objects."""
        _headers, user_id, instance_id, uuid = await _bound_in_effect(client, sm)
        seen = lambda: (  # noqa: E731
            _policy(fake, user_id, uuid)["spec"],
            _address_pool(fake)["spec"],
            _table(fake),
        )
        before = seen()
        binding = await _binding(sm, instance_id)
        async with sm() as session:
            enqueue(session, service.CONVERGE_TASK, {"binding_id": binding.id})
            await session.commit()
        assert await drain(sm) == 1
        assert seen() == before
        assert (await _binding(sm, instance_id)).status == "active"

    async def test_address_follows_the_instance(self, client, sm, fake):
        """Fails when a node keeps answering for the address of a stopped instance, or a start
        on another node leaves the address with the old one."""
        headers, user_id, instance_id, uuid = await _bound_in_effect(client, sm)

        await _move(sm, instance_id, "stopping", "stopped")
        await drain(sm)
        assert _table(fake) == {}
        assert _policy(fake, user_id, uuid) is not None
        assert await _state(client, headers, uuid) == "standby"

        await _started_with_address(sm, instance_id, node="node-b")
        assert _table(fake) == {"node-b": BIND}
        assert await _state(client, headers, uuid) == "in_effect"

    async def test_released_with_its_instance(self, client, sm, fake):
        """Fails when releasing an instance leaves its address taken or its policy behind, or
        frees the address while the Pod that has it is still there."""
        headers, user_id, instance_id, uuid = await _bound_in_effect(client, sm)
        await _move(sm, instance_id, "stopping", "releasing")
        await drain(sm)
        assert (await _binding(sm, instance_id)).status == "active"
        await _move(sm, instance_id, "released")
        await drain(sm)
        binding = await _binding(sm, instance_id)
        assert (binding.status, binding.release_reason) == ("released", "instance_released")
        assert binding.released_at is not None
        assert (_policy(fake, user_id, uuid), _table(fake)) == (None, {})
        assert await _balance(sm, user_id) == Decimal("150.00")
        cfg = (await client.get("/api/v1/public-ips/config", headers=headers)).json()
        assert cfg["available"] == 1

    async def test_unbind_waits_until_the_instance_lets_go(self, client, sm, fake):
        """Fails when unbinding refunds, hands the address to the next instance while a running
        Pod still has it, or never frees it."""
        headers, user_id, instance_id, uuid = await _bound_in_effect(client, sm)
        resp = await client.delete(f"/api/v1/instances/{uuid}/public-ip", headers=headers)
        assert (resp.status_code, resp.json()["state"]) == (202, "releasing")
        await drain(sm)
        assert (await _binding(sm, instance_id)).status == "releasing"
        assert _policy(fake, user_id, uuid) is not None and _table(fake) == {"node-a": BIND}
        assert await _status(sm, instance_id) == "running"
        cfg = (await client.get("/api/v1/public-ips/config", headers=headers)).json()
        assert cfg["available"] == 0

        await _move(sm, instance_id, "stopping", "stopped")
        await drain(sm)
        binding = await _binding(sm, instance_id)
        assert (binding.status, binding.release_reason) == ("released", "user")
        assert (_policy(fake, user_id, uuid), _table(fake)) == (None, {})
        assert await _balance(sm, user_id) == Decimal("150.00")
        assert await _state(client, headers, uuid) is None

        _id, second = await _instance(sm, user_id, node_name="node-b")
        assert (await _bind(client, headers, second)).json()["address"] == PUBLIC
        resp = await client.delete(f"/api/v1/instances/{uuid}/public-ip", headers=headers)
        assert (resp.status_code, resp.json()["message_key"]) == (404, "publicip.notBound")

    async def test_unbind_of_an_address_no_pod_has_is_immediate(self, client, sm, fake):
        """Fails when an address the running instance never took up stays reserved until it
        restarts."""
        headers, user_id, instance_id, uuid = await _ready(client, sm)
        await _bind(client, headers, uuid)
        await drain(sm)
        await client.delete(f"/api/v1/instances/{uuid}/public-ip", headers=headers)
        await drain(sm)
        assert (await _binding(sm, instance_id)).status == "released"
        assert _policy(fake, user_id, uuid) is None
        assert await _status(sm, instance_id) == "running"

    async def test_release_past_the_paid_period_restarts_the_instance(self, client, sm, fake):
        """Fails when an unbound address stays with a running instance beyond the period that
        was paid for."""
        headers, _uid, instance_id, uuid = await _bound_in_effect(client, sm)
        await client.delete(f"/api/v1/instances/{uuid}/public-ip", headers=headers)
        await drain(sm)
        await public_ip_patrol(sm)
        assert await drain(sm) == 0

        async with sm() as session:
            await session.execute(
                update(PublicIpBinding).values(paid_through=now_utc() - timedelta(minutes=1))
            )
            await session.commit()
        await public_ip_patrol(sm)
        await drain(sm)
        async with sm() as session:
            event = (
                await session.scalars(
                    select(InstanceEvent)
                    .where(InstanceEvent.instance_id == instance_id)
                    .order_by(InstanceEvent.id.desc())
                )
            ).first()
        assert (event.to_status, event.reason, event.actor) == ("stopping", "restart", "system")
        assert event.event_metadata == {"cause": "public_ip_released"}
        assert (await _binding(sm, instance_id)).status == "releasing"
        await _move(sm, instance_id, "stopped")
        await drain(sm)
        assert (await _binding(sm, instance_id)).status == "released"

    async def test_patrol_repairs_drift_and_reclaims_orphans(self, client, sm, fake):
        """Fails when a lost policy, address pool or address table stays lost, or objects
        without a binding survive."""
        _headers, user_id, _instance_id, uuid = await _bound_in_effect(client, sm)
        await public_ip_patrol(sm)
        assert await drain(sm) == 0

        fake.cluster.drop(CILIUM_NETWORK_POLICY, pubip_object_name(uuid), f"tenant-{user_id}")
        fake.cluster.drop(CILIUM_POD_IP_POOL, pubip_pool_name(BIND))
        await fake.write_public_ip_addresses({})
        ghost = PublicIpSpec(namespace="tenant-9", instance="ghost", bind_address=BIND2)
        await fake.ensure_namespace(ghost.namespace)
        await fake.apply_public_ip(ghost, BLOCKED)
        await public_ip_patrol(sm)
        assert _table(fake) == {"node-a": BIND}
        assert _policy(fake, 9, "ghost") is None and _address_pool(fake, BIND2) is None
        assert await drain(sm) == 1
        assert _policy(fake, user_id, uuid) is not None and _address_pool(fake) is not None
        await public_ip_patrol(sm)
        assert await drain(sm) == 0

    async def test_patrol_picks_up_what_a_lost_task_left(self, client, sm, fake):
        """Fails when a binding whose task was lost stays unapplied, or half released, for
        good."""
        headers, user_id, instance_id, uuid = await _ready(client, sm)
        await _bind(client, headers, uuid)
        async with sm() as session:
            await session.execute(update(OutboxTask).values(status="dead"))
            await session.commit()
        await public_ip_patrol(sm)
        assert await drain(sm) == 1
        assert _policy(fake, user_id, uuid) is not None

        await client.delete(f"/api/v1/instances/{uuid}/public-ip", headers=headers)
        async with sm() as session:
            await session.execute(
                update(OutboxTask).where(OutboxTask.status == "pending").values(status="dead")
            )
            await session.commit()
        await public_ip_patrol(sm)
        assert await drain(sm) == 1
        assert (await _binding(sm, instance_id)).status == "released"


class TestRenewal:
    async def _expire(self, sm, instance_id: int, delta: timedelta) -> PublicIpBinding:
        async with sm() as session:
            await session.execute(
                update(PublicIpBinding)
                .where(PublicIpBinding.instance_id == instance_id)
                .values(paid_through=now_utc() + delta)
            )
            await session.commit()
        return await _binding(sm, instance_id)

    async def test_period_end_charges_the_next_month_once(self, client, sm):
        """Fails when a period is charged twice, skipped, or does not start where the last one
        ended."""
        headers, user_id, instance_id, uuid = await _ready(client, sm)
        await _bind(client, headers, uuid)
        due = await self._expire(sm, instance_id, timedelta(minutes=-1))
        assert await public_ip_renewal_patrol(sm) == {"warned": 0, "renewed": 1, "released": 0}
        assert await public_ip_renewal_patrol(sm) == {"warned": 0, "renewed": 0, "released": 0}
        renewed = await _binding(sm, instance_id)
        assert ensure_utc(renewed.paid_through) == ensure_utc(due.paid_through) + timedelta(days=30)
        async with sm() as session:
            starts = list(
                await session.scalars(select(BillPublicIp.period_start).order_by(BillPublicIp.id))
            )
            assert await billing_service.charge_public_ip(
                session,
                user_id=user_id,
                binding_id=renewed.id,
                instance_id=instance_id,
                address=PUBLIC,
                period_start=starts[1],
                period_end=renewed.paid_through,
                price_month=Decimal("50"),
                remark="again",
                instance_name="again",
                renewal=True,
            ) == Decimal("0.00")
            await session.commit()
        assert len(starts) == 2 and ensure_utc(starts[1]) == ensure_utc(due.paid_through)
        assert await _balance(sm, user_id) == Decimal("100.00")

    async def test_unpaid_renewal_releases_the_address(self, client, sm, fake):
        """Fails when an address stays with its instance past a period nobody paid for, the
        wallet goes negative for it, or the owner is not told."""
        _headers, user_id, instance_id, uuid = await _bound_in_effect(client, sm, balance="60.00")
        await self._expire(sm, instance_id, timedelta(minutes=-1))
        assert await public_ip_renewal_patrol(sm) == {"warned": 0, "renewed": 0, "released": 1}
        await drain(sm)
        assert await _status(sm, instance_id) == "stopping"
        await _move(sm, instance_id, "stopped")
        await drain(sm)
        binding = await _binding(sm, instance_id)
        assert (binding.status, binding.release_reason) == ("released", "unpaid")
        assert _policy(fake, user_id, uuid) is None
        assert await _balance(sm, user_id) == Decimal("10.00")
        async with sm() as session:
            note = (await session.scalars(select(Notification))).one()
            assert await session.scalar(select(func.count()).select_from(BillPublicIp)) == 1
        assert (note.user_id, note.target_id, PUBLIC in note.content) == (user_id, uuid, True)

    async def test_short_balance_is_warned_about_once_per_period(self, client, sm):
        """Fails when the warning ahead of an unaffordable renewal is missing or repeats every
        round."""
        headers, user_id, instance_id, uuid = await _ready(client, sm, balance="60.00")
        await _bind(client, headers, uuid)
        assert (await public_ip_renewal_patrol(sm))["warned"] == 0
        await self._expire(sm, instance_id, timedelta(days=1))
        assert await public_ip_renewal_patrol(sm) == {"warned": 1, "renewed": 0, "released": 0}
        assert await public_ip_renewal_patrol(sm) == {"warned": 0, "renewed": 0, "released": 0}
        assert (await _binding(sm, instance_id)).status == "active"
        await fund_wallet(sm, user_id, "100.00")
        await self._expire(sm, instance_id, timedelta(hours=12))
        assert (await public_ip_renewal_patrol(sm))["warned"] == 0

    async def test_free_addresses_renew_without_a_bill(self, client, sm):
        """Fails when a zero price stops periods from advancing, or bills them."""
        headers, _user_id, instance_id, uuid = await _ready(client, sm, price="0", balance="1.00")
        await _bind(client, headers, uuid)
        await self._expire(sm, instance_id, timedelta(minutes=-1))
        assert (await public_ip_renewal_patrol(sm))["renewed"] == 1
        assert ensure_utc((await _binding(sm, instance_id)).paid_through) > now_utc()
        async with sm() as session:
            assert await session.scalar(select(func.count()).select_from(BillPublicIp)) == 0

    async def test_reconciliation_and_revenue_count_public_ip_bills(self, client, sm):
        """Fails when public IP bills fall outside the bills-versus-ledger reconciliation or the
        prepaid part of the revenue report."""
        headers, _uid, _iid, uuid = await _ready(client, sm)
        await _bind(client, headers, uuid)
        now = now_utc()
        async with sm() as session:
            billed, consumed = await bills_vs_consume(
                session, now - timedelta(hours=1), now + timedelta(hours=1)
            )
            revenue = await billing_service.revenue_summary(session)
        assert billed == consumed == Decimal("50.00")
        assert (revenue["today_prepaid"], revenue["month_revenue"]) == ("50.00", "50.00")


class TestAdmin:
    async def test_pool_management(self, client, sm, fake):
        """Fails when the pool accepts an address the node agent would refuse, one inside the
        cluster's Pod or Service range, a duplicate, or loses an address that is still bound; or
        when an address pool does not come and go with its pool row."""
        ops = await admin_headers(sm, client, "ops")
        add = lambda body: client.post("/api/admin/v1/public-ips", json=body, headers=ops)  # noqa: E731
        resp = await add({"address": PUBLIC, "bind_address": BIND, "note": "rack 4"})
        assert resp.status_code == 201, resp.text
        ip_id = resp.json()["id"]
        routed = (await add({"address": PUBLIC2})).json()
        assert routed["bind_address"] == PUBLIC2
        for bad in ("not-an-ip", "127.0.0.1", "224.0.0.1", "0.0.0.0", "169.254.1.1", "2001:db8::1"):
            resp = await add({"address": bad})
            assert (resp.status_code, resp.json()["message_key"]) == (
                400,
                "publicip.addressInvalid",
            ), bad
        for inside in ("10.42.7.9", "10.43.0.20"):
            resp = await add({"address": "203.0.113.98", "bind_address": inside})
            assert (resp.status_code, resp.json()["message_key"]) == (
                400,
                "publicip.addressInvalid",
            ), inside
        for dup in ({"address": PUBLIC}, {"address": "203.0.113.99", "bind_address": BIND}):
            resp = await add(dup)
            assert (resp.status_code, resp.json()["message_key"]) == (409, "publicip.addressTaken")
        await drain(sm)
        assert _address_pool(fake) is not None and _address_pool(fake, PUBLIC2) is not None

        headers, user_id = await _user(client)
        _id, uuid = await _instance(sm, user_id)
        assert (await _bind(client, headers, uuid)).json()["address"] == PUBLIC
        pool = (await client.get("/api/admin/v1/public-ips", headers=ops)).json()
        assert [(p["address"], p["binding"] and p["binding"]["instance_uuid"]) for p in pool] == [
            (PUBLIC, uuid),
            (PUBLIC2, None),
        ]
        resp = await client.delete(f"/api/admin/v1/public-ips/{ip_id}", headers=ops)
        assert (resp.status_code, resp.json()["message_key"]) == (409, "publicip.addressInUse")
        resp = await client.patch(
            f"/api/admin/v1/public-ips/{routed['id']}", json={"status": "disabled"}, headers=ops
        )
        assert (resp.status_code, resp.json()["status"]) == (200, "disabled")
        assert (await client.get("/api/v1/public-ips/config", headers=headers)).json()[
            "available"
        ] == 0
        resp = await client.delete(f"/api/admin/v1/public-ips/{routed['id']}", headers=ops)
        assert resp.status_code == 204
        await drain(sm)
        assert _address_pool(fake) is not None and _address_pool(fake, PUBLIC2) is None

    async def test_release_by_an_operator_and_history(self, client, sm, fake):
        """Fails when an operator cannot take an address back from a running instance, the
        owner is not told, or the record of who held the address goes with the pool row."""
        ops = await admin_headers(sm, client, "ops")
        _headers, user_id, instance_id, uuid = await _bound_in_effect(client, sm)
        page = (await client.get("/api/admin/v1/public-ips/bindings", headers=ops)).json()
        assert [(b["state"], b["node"]) for b in page["items"]] == [("in_effect", "node-a")]
        binding_uuid = page["items"][0]["uuid"]
        resp = await client.post(
            f"/api/admin/v1/public-ips/bindings/{binding_uuid}/release", headers=ops
        )
        assert (resp.status_code, resp.json()["status"]) == (200, "releasing")
        await drain(sm)
        assert await _status(sm, instance_id) == "stopping"
        await _move(sm, instance_id, "stopped")
        await drain(sm)
        async with sm() as session:
            note = (await session.scalars(select(Notification))).one()
            ip_id = await session.scalar(select(PublicIp.id))
        assert (note.user_id, note.target_id) == (user_id, uuid)
        assert (
            await client.delete(f"/api/admin/v1/public-ips/{ip_id}", headers=ops)
        ).status_code == 204
        page = (
            await client.get(f"/api/admin/v1/public-ips/bindings?address={PUBLIC}", headers=ops)
        ).json()
        assert [
            (b["status"], b["release_reason"], b["user_id"], b["bind_address"])
            for b in page["items"]
        ] == [("released", "admin", user_id, BIND)]
        assert page["items"][0]["released_at"] is not None

    async def test_roles_and_audiences(self, client, sm):
        """Fails when a read-only or finance operator can change the pool, or a user token
        opens the admin side."""
        readonly = await admin_headers(sm, client, "readonly")
        finance = await admin_headers(sm, client, "finance")
        headers, _user_id = await _user(client)
        for who in (readonly, finance):
            assert (await client.get("/api/admin/v1/public-ips", headers=who)).status_code == 200
            resp = await client.post(
                "/api/admin/v1/public-ips", json={"address": PUBLIC}, headers=who
            )
            assert resp.status_code == 403
        assert (await client.get("/api/admin/v1/public-ips", headers=headers)).status_code == 401
        assert (await client.get("/api/v1/public-ips", headers=readonly)).status_code == 401


class TestObjects:
    SPEC = PublicIpSpec(namespace="tenant-7", instance="abc", bind_address=BIND)

    def test_pool_holds_one_address_that_is_never_masqueraded(self):
        """Fails when a Pod asking for the pool could get another address, or its traffic would
        leave the cluster with the node's address."""
        pool = build_address_pool(BIND)
        assert pool["metadata"]["name"] == "pubip-10-24-2-10"
        assert pool["metadata"]["labels"] == {PUBIP_LABEL: BIND}
        assert pool["metadata"]["annotations"] == {"ipam.cilium.io/skip-masquerade": "true"}
        assert pool["spec"] == {"ipv4": {"cidrs": [f"{BIND}/32"], "maskSize": 32}}

    def test_policy_opens_the_instance_to_the_internet_except_the_blocked_ports(self):
        """Fails when the policy selects more than the one instance, opens it to anything but
        sources outside the cluster, or leaves a blocked port reachable on TCP or UDP."""
        policy = build_public_ip_policy(self.SPEC, [53, 443])
        assert (policy["metadata"]["name"], policy["metadata"]["namespace"]) == (
            "pubip-abc",
            "tenant-7",
        )
        spec = policy["spec"]
        assert spec["endpointSelector"] == {"matchLabels": {"superdl.io/instance": "abc"}}
        assert spec["ingress"] == [{"fromEntities": ["world"]}]
        (deny,) = spec["ingressDeny"]
        assert deny["fromEntities"] == ["world"]
        assert [(p["port"], p["protocol"]) for p in deny["toPorts"][0]["ports"]] == [
            ("53", "TCP"),
            ("53", "UDP"),
            ("443", "TCP"),
            ("443", "UDP"),
        ]
        assert "ingressDeny" not in build_public_ip_policy(self.SPEC, [])["spec"]

    async def test_ssh_command_is_offered_only_while_port_22_is_open(
        self, client, sm, fake, monkeypatch
    ):
        """Fails when the console offers an SSH command for a port the deployment closes on
        public addresses."""
        _headers, _user_id, instance_id, _uuid = await _bound_in_effect(client, sm)

        async def address() -> str | None:
            async with sm() as session:
                instance = await session.get(Instance, instance_id)
                return await service.ssh_address(session, instance)

        assert await address() == PUBLIC
        monkeypatch.setattr(service.get_settings(), "public_ip_blocked_ports", "22,53")
        assert await address() is None

    def test_blocked_ports_setting(self):
        """Fails when the default list is not the six blocked ports, or a value that is not a
        port list starts the process."""

        def parsed(**over: Any) -> tuple[int, ...]:
            return Settings(environment="test", **over).parsed_public_ip_blocked_ports()

        assert list(parsed()) == BLOCKED
        assert parsed(public_ip_blocked_ports=" 443, 80,443 ,") == (80, 443)
        assert parsed(public_ip_blocked_ports="") == ()
        for bad in ("http", "0", "70000", "80-90"):
            with pytest.raises(ValidationError):
                parsed(public_ip_blocked_ports=bad)
