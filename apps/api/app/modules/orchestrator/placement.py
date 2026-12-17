"""Admission is placement: an instance gets its node, and in the shared pool its cards, from the
allocation ledger in the transaction that creates or starts it; the Pod is then bound to exactly
that place.

One row of NodeAllocation is one instance's claim. reserve() finds the place under the placement
lock, record() writes the row; the row is deleted when the capacity is given back: the instance
failed or was released, it stopped without an active subscription, or the platform took its place
for another instance (spot preemption, the replaced revision of a service). A stopped instance
with an active subscription keeps its row, so its start is not refused for capacity.

A node that could not start an instance's Pod is the last choice for SUSPECT_FOR: the failure
event names it, and nothing else about the node changes.

Lock order: the placement lock, then the wallets of reclaimed spot instances, then the buyer's.
"""

from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

from fastapi import status as http_status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.core.gpu_adapter import POOL_HAMI, TIER_CPU
from app.core.locks import LockKey
from app.core.logging import get_logger
from app.core.placement import Demand, Hold, Room, build_demand, choose, fit, give, take, units
from app.core.platform_config import get_runtime_config
from app.core.pricing import MARKET_SPOT, MARKET_SUBSCRIPTION
from app.core.timeutil import now_utc
from app.modules.billing import service as billing_service
from app.modules.fabric import service as fabric_service
from app.modules.nodes import service as nodes_service
from app.modules.orchestrator import preempt as preempt_mod, statemachine as sm_def
from app.modules.orchestrator.models import Instance, InstanceEvent, NodeAllocation
from app.modules.orchestrator.transitions import register_transition_listener

logger = get_logger(__name__)

#: How long a node that could not start a Pod is chosen last.
SUSPECT_FOR = timedelta(hours=1)


async def lock(session: AsyncSession) -> None:
    """Serialise placements until the transaction ends."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(LockKey.PLACEMENT)}
    )


def register_listener() -> None:
    """Called from wiring."""
    register_transition_listener(on_transition)


def hold_of(row: NodeAllocation) -> Hold:
    return Hold(
        node=row.node_name,
        pool=row.pool,
        cpu_m=row.cpu_m,
        mem_mi=row.mem_mi,
        gpus=row.gpus,
        points=row.gpu_cores_pct,
        vram_mb=row.vram_mb,
        cards=tuple(row.cards or ()),
        fabric_vf=row.fabric_vf,
    )


async def demand_for(
    session: AsyncSession, *, spec: Mapping[str, Any], gpu_count: int, user_id: int
) -> Demand:
    """What a Pod of this SKU snapshot (the keys of Instance.spec) needs for the account."""
    cfg = await get_runtime_config(session)
    return build_demand(
        spec,
        gpu_count,
        side_vcpu_cap=cfg.gpu_node_cpu_instance_vcpu_cap,
        overheads=await nodes_service.runtime_overheads(session),
        fabric_vf=fabric_service.eligible_for(user_id, spec.get("pool_label"), gpu_count),
    )


async def free_rooms(
    session: AsyncSession, *, without: Iterable[int] = ()
) -> tuple[dict[str, Room], list[NodeAllocation]]:
    """Every sellable node's room after the ledger is subtracted, and the ledger rows; the rows of
    the instances in without are left out of both."""
    cfg = await get_runtime_config(session)
    specs = await nodes_service.list_node_specs(session)
    rooms = {
        room.node: room
        for room in nodes_service.rooms(specs, side_vcpu_cap=cfg.gpu_node_cpu_instance_vcpu_cap)
    }
    skipped = frozenset(without)
    rows = [
        row
        for row in (await session.execute(select(NodeAllocation))).scalars()
        if row.instance_id not in skipped
    ]
    for row in rows:
        room = rooms.get(row.node_name)
        if room is not None:
            take(room, hold_of(row))
    return rooms, rows


async def release(session: AsyncSession, instance_id: int) -> None:
    """Give the instance's place back; no commit."""
    row = await session.get(NodeAllocation, instance_id)
    if row is not None:
        await session.delete(row)
        await session.flush()


def _no_capacity(spec: Mapping[str, Any]) -> AppError:
    cpu = spec.get("tier") == TIER_CPU
    return AppError(
        ErrorCode.NO_CAPACITY,
        key="orchestrator.noCapacityCpu" if cpu else "orchestrator.noCapacity",
        params=None if cpu else {"model": spec.get("display_model") or spec.get("gpu_model")},
        http_status=http_status.HTTP_409_CONFLICT,
    )


async def suspect_nodes(session: AsyncSession) -> frozenset[str]:
    """The nodes named by the boot failures of the last SUSPECT_FOR."""
    node = InstanceEvent.event_metadata[sm_def.META_FAILED_NODE].astext
    rows = await session.execute(
        select(node)
        .where(
            InstanceEvent.to_status == sm_def.FAILED,
            InstanceEvent.created_at > now_utc() - SUSPECT_FOR,
            node.is_not(None),
        )
        .distinct()
    )
    return frozenset(rows.scalars())


async def reserve(
    session: AsyncSession,
    *,
    spec: Mapping[str, Any],
    gpu_count: int,
    user_id: int,
    market: str,
    freeing: Iterable[int] = (),
    preempt: bool = True,
) -> Hold:
    """Find the place of an instance under the placement lock, which is held until the
    transaction ends; record() writes it. 409 NO_CAPACITY when no node takes it. The places of
    the instances in freeing (the one it replaces, its own stale place) count as free. A node
    that lately could not start a Pod is taken only when no other fits. A request other than
    spot that needs cards may reclaim running spot instances (preempt=False never does)."""
    await lock(session)
    demand = await demand_for(session, spec=spec, gpu_count=gpu_count, user_id=user_id)
    rooms, rows = await free_rooms(session, without=freeing)
    hold = choose(rooms.values(), demand, last=await suspect_nodes(session))
    if hold is None and preempt and market != MARKET_SPOT and demand.gpus > 0:
        hold = await _reclaim_spot(session, demand, rooms, rows, requested_by=user_id)
    if hold is None:
        raise _no_capacity(spec)
    return hold


async def record(
    session: AsyncSession, instance: Instance, hold: Hold, *, replacing: int | None = None
) -> NodeAllocation:
    """Write the hold as the instance's ledger row (its one row) and drop the row of the
    instance it replaces; no commit."""
    if replacing is not None:
        await release(session, replacing)
    row = await session.get(NodeAllocation, instance.id)
    if row is None:
        row = NodeAllocation(instance_id=instance.id)
        session.add(row)
    row.node_name = hold.node
    row.pool = hold.pool
    row.gpus = hold.gpus
    row.gpu_cores_pct = hold.points
    row.vram_mb = hold.vram_mb
    row.cards = list(hold.cards)
    row.cpu_m = hold.cpu_m
    row.mem_mi = hold.mem_mi
    row.fabric_vf = hold.fabric_vf
    await session.flush()
    logger.info("instance_placed", instance_id=instance.id, node=hold.node, cards=len(hold.cards))
    return row


async def _reclaim_spot(
    session: AsyncSession,
    demand: Demand,
    rooms: dict[str, Room],
    rows: list[NodeAllocation],
    *,
    requested_by: int,
) -> Hold | None:
    """Make room on one node by reclaiming its running spot instances, newest first, until the
    demand fits there; the node that costs the fewest instances is taken. Nothing is reclaimed
    unless the demand then fits."""
    held = {row.instance_id: row for row in rows}
    spot = list(
        (
            await session.execute(
                select(Instance)
                .where(
                    Instance.id.in_(held),
                    Instance.status == sm_def.RUNNING,
                    Instance.market == MARKET_SPOT,
                )
                .order_by(Instance.created_at.desc(), Instance.id.desc())
            )
        ).scalars()
    )
    by_node: dict[str, list[Instance]] = {}
    for victim in spot:
        by_node.setdefault(held[victim.id].node_name, []).append(victim)
    best: tuple[Hold, list[Instance]] | None = None
    for node, candidates in sorted(by_node.items()):
        room = rooms.get(node)
        if room is None:
            continue
        trial = room.copy()
        for index, victim in enumerate(candidates, start=1):
            give(trial, hold_of(held[victim.id]))
            hold = fit(trial, demand)
            if hold is not None:
                if best is None or index < len(best[1]):
                    best = (hold, candidates[:index])
                break
    if best is None:
        return None
    hold, victims = best
    cfg = await get_runtime_config(session)
    await preempt_mod.preempt(
        session, victims, grace_seconds=cfg.spot_grace_seconds, requested_by=requested_by
    )
    for victim in victims:
        await release(session, victim.id)
    return hold


def _still_there(row: NodeAllocation, room: Room | None) -> bool:
    """The node still sells in the row's pool and still has the row's cards, one for each card
    of a shared instance."""
    if room is None or room.pool != row.pool:
        return False
    cards = set(row.cards or ())
    if row.pool == POOL_HAMI and len(cards) != row.gpus:
        return False
    return cards <= {card.uuid for card in room.cards}


async def ensure(session: AsyncSession, instance: Instance, *, preempt: bool = True) -> None:
    """The instance's place for its next Pod: the row it kept while its node still offers it, a
    new placement otherwise; no commit, 409 NO_CAPACITY."""
    await lock(session)
    row = await session.get(NodeAllocation, instance.id)
    if row is not None:
        rooms, _rows = await free_rooms(session)
        if _still_there(row, rooms.get(row.node_name)):
            return
    hold = await reserve(
        session,
        spec=instance.spec,
        gpu_count=instance.gpu_count,
        user_id=instance.user_id,
        market=instance.market,
        freeing=(instance.id,),
        preempt=preempt,
    )
    await record(session, instance, hold)


async def _reserved(session: AsyncSession, instance: Instance) -> bool:
    """A subscription instance keeps its place while its subscription is active."""
    if instance.market != MARKET_SUBSCRIPTION:
        return False
    reserved = await billing_service.reserved_subscription_instance_ids(session, [instance.id])
    return instance.id in reserved


async def settle(session: AsyncSession, instance: Instance) -> None:
    """An instance without a Pod gives its place back unless its subscription holds it."""
    if not await _reserved(session, instance):
        await release(session, instance.id)


async def on_transition(session: AsyncSession, instance: Instance, event: InstanceEvent) -> None:
    """Give the place back when the instance fails or is released, and when it stops or freezes
    without an active subscription. A stop asked for by a restart keeps it: the reconciler starts
    the instance again or settles it."""
    if event.to_status in (sm_def.FAILED, sm_def.RELEASED):
        await release(session, instance.id)
    elif (
        event.to_status in (sm_def.STOPPED, sm_def.FROZEN) and event.reason != sm_def.REASON_RESTART
    ):
        await settle(session, instance)


async def available_units(session: AsyncSession, demands: dict[int, Demand]) -> dict[int, int]:
    """Key → how many instances of its demand the free rooms take now."""
    rooms, _rows = await free_rooms(session)
    return {
        key: sum(units(room, demand) for room in rooms.values()) for key, demand in demands.items()
    }
