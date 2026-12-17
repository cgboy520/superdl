"""Instance state transitions and data-disk arrears chain primitives; event and outbox in the same
transaction, no commit."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import conflict
from app.core.logging import get_logger
from app.core.metrics import INSTANCE_CREATE_DURATION, INSTANCE_CREATE_TOTAL
from app.core.outbox import enqueue
from app.core.platform_config import get_runtime_config
from app.core.timeutil import ensure_utc, now_utc
from app.modules.orchestrator import statemachine as sm_def
from app.modules.orchestrator.models import DataDisk, Instance, InstanceEvent, NodeAllocation
from app.modules.orchestrator.queries import DISK_ARREARS_CHAIN_STATUSES
from app.modules.orchestrator.statemachine import validate_transition

logger = get_logger(__name__)

TransitionListener = Callable[[AsyncSession, Instance, InstanceEvent], Awaitable[None]]
_transition_listeners: list[TransitionListener] = []


def register_transition_listener(listener: TransitionListener) -> None:
    """Run the listener in the transaction of every transition; registering twice is one."""
    if listener not in _transition_listeners:
        _transition_listeners.append(listener)


CONVERGE_TASK = "instance.converge"


def enqueue_converge(session: AsyncSession, instance: Instance, *, delay_seconds: int = 0) -> None:
    """Ask the worker to make the cluster match the instance's status (same transaction as the
    transition that changed it)."""
    enqueue(session, CONVERGE_TASK, {"instance_id": instance.id}, delay_seconds=delay_seconds)


async def entered_event(session: AsyncSession, instance: Instance) -> InstanceEvent | None:
    """The event that brought the instance into its current status."""
    return (
        await session.execute(
            select(InstanceEvent)
            .where(
                InstanceEvent.instance_id == instance.id,
                InstanceEvent.to_status == instance.status,
            )
            .order_by(InstanceEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def in_stop_grace(session: AsyncSession, instance: Instance) -> bool:
    """A preempted instance keeps its Pod until the grace window of its stopping event ends."""
    if instance.status != sm_def.STOPPING:
        return False
    event = await entered_event(session, instance)
    if event is None or event.reason != sm_def.REASON_PREEMPTED:
        return False
    grace = int((event.event_metadata or {}).get("grace_seconds") or 0)
    return now_utc() < ensure_utc(event.created_at) + timedelta(seconds=grace)


def _record_create_outcome(instance: Instance, to_status: str, at: datetime) -> None:
    """Count a creation that reached running or failed; the duration only for running."""
    tier = str((instance.spec or {}).get("tier") or "unknown")
    INSTANCE_CREATE_TOTAL.labels(tier=tier, outcome=to_status).inc()
    if to_status == sm_def.RUNNING:
        elapsed = (at - ensure_utc(instance.created_at)).total_seconds()
        INSTANCE_CREATE_DURATION.labels(tier=tier).observe(max(0.0, elapsed))


async def transition(
    session: AsyncSession,
    instance: Instance,
    to_status: str,
    *,
    reason: str,
    actor: str,
    metadata: dict[str, Any] | None = None,
) -> InstanceEvent:
    """Validate + optimistic-lock update + event + listeners; no commit."""
    from_status = instance.status
    validate_transition(from_status, to_status)
    result = cast(
        CursorResult[Any],
        await session.execute(
            update(Instance)
            .where(Instance.id == instance.id, Instance.version == instance.version)
            .values(status=to_status, version=instance.version + 1)
        ),
    )
    if result.rowcount == 0:
        raise conflict(key="orchestrator.stateChangedRetry")
    instance.status = to_status
    instance.version += 1
    event = InstanceEvent(
        instance_id=instance.id,
        from_status=from_status,
        to_status=to_status,
        reason=reason,
        actor=actor,
        event_metadata=metadata,
        created_at=now_utc(),
    )
    session.add(event)
    await session.flush()
    if from_status == sm_def.CREATING and to_status in (sm_def.RUNNING, sm_def.FAILED):
        _record_create_outcome(instance, to_status, event.created_at)
    for listener in _transition_listeners:
        await listener(session, instance, event)
    return event


async def system_stop(session: AsyncSession, instance: Instance, *, reason: str) -> None:
    """Platform-side stop; the caller supplies reason (arrears_stop / subscription_expired ...)."""
    await transition(session, instance, sm_def.STOPPING, reason=reason, actor="system")
    enqueue_converge(session, instance)


async def system_restart(session: AsyncSession, instance: Instance, *, cause: str) -> None:
    """Platform-side restart of a running instance: it stops and starts again with a new Pod."""
    await transition(
        session,
        instance,
        sm_def.STOPPING,
        reason=sm_def.REASON_RESTART,
        actor="system",
        metadata={"cause": cause},
    )
    enqueue_converge(session, instance)


async def freeze_instance(
    session: AsyncSession, instance: Instance, deadline: datetime, *, reason: str = "arrears_freeze"
) -> None:
    await transition(
        session,
        instance,
        sm_def.FROZEN,
        reason=reason,
        actor="system",
        metadata={"deadline": deadline.isoformat()},
    )
    instance.frozen_deadline = deadline


async def unfreeze_instance(session: AsyncSession, instance: Instance) -> None:
    await transition(session, instance, sm_def.STOPPED, reason="recharge_unfreeze", actor="system")
    instance.frozen_deadline = None


async def reclaim_frozen(session: AsyncSession, instance: Instance) -> None:
    await transition(session, instance, sm_def.RELEASING, reason="arrears_reclaim", actor="system")
    instance.frozen_deadline = None
    enqueue_converge(session, instance)


async def stop_all_for_user(session: AsyncSession, user_id: int, *, reason: str) -> int:
    """Stop every running instance of the user (for freezing), returning the count;
    creating/starting are caught later by billing.patrol."""
    rows = list(
        (
            await session.execute(
                select(Instance).where(
                    Instance.user_id == user_id, Instance.status == sm_def.RUNNING
                )
            )
        ).scalars()
    )
    for inst in rows:
        await transition(session, inst, sm_def.STOPPING, reason=reason, actor="admin")
        enqueue_converge(session, inst)
    if rows:
        logger.warning("tenant_frozen_instances_stopped", user_id=user_id, count=len(rows))
    return len(rows)


async def drop_idle_allocations(session: AsyncSession, node_name: str) -> int:
    """Delete the places instances without a Pod keep on the node (it changes type or leaves the
    cluster); they are placed again when they start. Returns the count, no commit."""
    idle = list(
        (
            await session.execute(
                select(NodeAllocation.instance_id)
                .join(Instance, Instance.id == NodeAllocation.instance_id)
                .where(
                    NodeAllocation.node_name == node_name,
                    Instance.status.notin_(sm_def.POD_STATUSES),
                )
            )
        ).scalars()
    )
    if idle:
        await session.execute(delete(NodeAllocation).where(NodeAllocation.instance_id.in_(idle)))
    return len(idle)


SettleDiskPending = Callable[[AsyncSession, DataDisk], Awaitable[object]]


def _frozen_clock_forgiven(disk: DataDisk, now: datetime, frozen_days: int) -> bool:
    """The frozen-deletion clock resets only after staying in good standing for more than
    disk_frozen_days after payment; otherwise the next freeze continues the old clock."""
    return disk.grace_ended_at is not None and now - disk.grace_ended_at > timedelta(
        days=frozen_days
    )


def _recover_disk(disk: DataDisk, now: datetime) -> bool:
    """Payment: grace / frozen → active, grace_ended_at recorded; frozen_started_at kept."""
    if disk.status not in ("grace", "frozen"):
        return False
    disk.status = "active"
    disk.grace_ended_at = now
    return True


async def _advance_disk_arrears(
    session: AsyncSession,
    disk: DataDisk,
    now: datetime,
    *,
    grace_days: int,
    frozen_days: int,
    settle_pending: SettleDiskPending,
) -> bool:
    """Arrears: active → grace → frozen → deleting; the grace clock never resets, the frozen clock
    restarts only after it was reset."""
    if disk.status == "active":
        await settle_pending(session, disk)
        disk.status = "grace"
        if disk.grace_started_at is None:
            disk.grace_started_at = now
        if _frozen_clock_forgiven(disk, now, frozen_days):
            disk.frozen_started_at = None
        disk.grace_ended_at = None
        return True
    if disk.status == "grace" and disk.grace_started_at is not None:
        if now - disk.grace_started_at <= timedelta(days=grace_days):
            return False
        disk.status = "frozen"
        if disk.frozen_started_at is None:
            disk.frozen_started_at = now
        return True
    if disk.status == "frozen" and disk.frozen_started_at is not None:
        if now - disk.frozen_started_at <= timedelta(days=frozen_days):
            return False
        disk.status = "deleting"
        enqueue(session, "disk.deprovision", {"disk_id": disk.id})
        logger.warning("disk_arrears_wipe_scheduled", disk_id=disk.id)
        return True
    return False


async def arrears_transition_disks(
    session: AsyncSession, user_id: int, in_arrears: bool, *, settle_pending: SettleDiskPending
) -> int:
    """Arrears patrol hook: advance / roll back the user's data-disk arrears chain by available
    balance, returning the change count.
    grace_started_at is not reset once grace was entered; frozen_started_at is not reset by payment
    and the next freeze continues the old clock,
    only staying in good standing for more than disk_frozen_days after payment resets it.
    """
    policies = await get_runtime_config(session)
    now = now_utc()
    changed = 0
    disks = list(
        (
            await session.execute(
                select(DataDisk).where(
                    DataDisk.user_id == user_id,
                    DataDisk.status.in_(DISK_ARREARS_CHAIN_STATUSES),
                )
            )
        ).scalars()
    )
    for disk in disks:
        if not in_arrears:
            changed += _recover_disk(disk, now)
            continue
        changed += await _advance_disk_arrears(
            session,
            disk,
            now,
            grace_days=policies.disk_grace_days,
            frozen_days=policies.disk_frozen_days,
            settle_pending=settle_pending,
        )
    return changed
