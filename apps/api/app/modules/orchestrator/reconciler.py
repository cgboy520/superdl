"""reconciler: every 30 s compare "DB desired ↔ K8s actual" in full and converge.

- creating/starting + Pod Ready → running; a Pod that ended, or not Ready within the timeout →
  failed + cleanup (a service instance with health_path whose container actually ran: the event
  carries occupied_since, the occupied stretch is billed, no subscription refund, no
  instance-disk wipe; a Pod the node could not start: the event names the node, the operators
  get a notice)
- running + Pod gone / abnormal / not-ready for too long → failed + alert + notification
- stopping + Pod gone → stopped; releasing + Pod gone → released
- Pod present in K8s while the DB is terminal → force-deleted past the grace period (circuit
  breaker when the unknown-Pod share exceeds the threshold)
- retention GC of long stopped / failed instance disks (warn first, releasing on expiry)

One list_instance_pods per round is the status source, no per-instance get_status.
Two stuck levels for stopping/releasing: first re-send the delete via outbox, then force delete.
"""

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.errors import AppError, ErrorCode
from app.core.gpu_adapter import POOL_HAMI
from app.core.k8s import Orchestrator, PodStatus, get_orchestrator
from app.core.logging import get_logger
from app.core.metrics import (
    INSTANCE_NODE_LOST_TOTAL,
    RECONCILE_LEAK_ABORTED_TOTAL,
    RECONCILE_LEAKED_TOTAL,
    RECONCILE_STUCK_INSTANCES,
    SCHEDULE_TIMEOUT_OCCUPIED_TOTAL,
    SSH_PORT_POOL,
)
from app.core.money import hourly_cost, money_label
from app.core.outbox import enqueue
from app.core.pricing import MARKET_SUBSCRIPTION
from app.core.servercopy import copy as server_copy
from app.core.timeutil import ensure_utc, now_utc
from app.modules.billing import service as billing_service
from app.modules.nodes import service as nodes_service
from app.modules.notify import service as notify_service
from app.modules.orchestrator import placement, statemachine as sm_def
from app.modules.orchestrator.models import (
    Instance,
    InstanceEvent,
    NodeAllocation,
    PortAllocation,
)
from app.modules.orchestrator.ports import free_port, port_pool_stats
from app.modules.orchestrator.transitions import (
    enqueue_converge,
    entered_event,
    in_stop_grace,
    transition,
)

logger = get_logger(__name__)

ACTIVE_STATUSES = (
    sm_def.CREATING,
    sm_def.STARTING,
    sm_def.RUNNING,
    sm_def.STOPPING,
    sm_def.RELEASING,
)

PostCommit = Callable[[], Awaitable[None]] | None


@dataclass
class _Round:
    """Shared context of one instance reconciliation round."""

    orch: Orchestrator
    settings: Settings
    entered_at: dict[int, datetime]
    not_ready_by_node: dict[str, bool]
    counts: dict[str, int]
    stuck: dict[str, int]


async def reconcile_once(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """One full reconciliation round, returns action counts."""
    counts = _new_counts()
    for stage in (
        _converge_namespaces,
        _reconcile_instances,
        _adopt_cards,
        _reclaim_leaked_pods,
        _recheck_blocked_ports,
    ):
        try:
            await stage(sm, counts)
        except Exception:
            logger.exception("reconcile_stage_failed", stage=stage.__name__)
    await _refresh_port_pool_gauge(sm)
    return counts


async def _converge_namespaces(
    sm: async_sessionmaker[AsyncSession], counts: dict[str, int]
) -> None:
    """Tenant namespaces whose baseline is not the current one are rewritten (a changed role
    binding, policy, quota or limit range reaches the namespaces that exist)."""
    del sm
    counts["namespaces_converged"] += await get_orchestrator().converge_tenant_namespaces()


async def _adopt_cards(sm: async_sessionmaker[AsyncSession], counts: dict[str, int]) -> None:
    """A shared-pool ledger row without cards gets them: the cards the scheduler gave its Pod,
    or, once the cards of every Pod are known, free cards for an instance that has no Pod."""
    async with sm() as session:
        rows = (
            await session.execute(
                select(NodeAllocation, Instance)
                .join(Instance, Instance.id == NodeAllocation.instance_id)
                .where(
                    NodeAllocation.pool == POOL_HAMI,
                    NodeAllocation.gpus > 0,
                    func.jsonb_array_length(NodeAllocation.cards) == 0,
                )
                .order_by(NodeAllocation.instance_id)
            )
        ).all()
        idle: list[int] = []
        unread = 0
        for row, instance in rows:
            if instance.status not in sm_def.POD_STATUSES:
                idle.append(instance.id)
                continue
            status = await get_orchestrator().get_status(instance.k8s_namespace, instance.uuid)
            if status.gpu_uuids:
                row.cards = list(status.gpu_uuids)
                counts["cards_adopted"] += 1
            else:
                unread += 1
        await session.commit()
    if unread:
        return
    for instance_id in idle:
        async with sm() as session:
            instance = await session.get_one(Instance, instance_id)
            try:
                await placement.ensure(session, instance, preempt=False)
            except AppError:
                continue
            await session.commit()
            counts["cards_adopted"] += 1


async def _refresh_port_pool_gauge(sm: async_sessionmaker[AsyncSession]) -> None:
    """Report the port pool metric; capacity = range length minus excluded ports in range."""
    settings = get_settings()
    excluded_in_range = sum(
        1
        for p in settings.ssh_port_excluded
        if settings.ssh_port_range_start <= p <= settings.ssh_port_range_end
    )
    capacity = settings.ssh_port_range_end - settings.ssh_port_range_start + 1 - excluded_in_range
    async with sm() as session:
        stats = await port_pool_stats(session)
    SSH_PORT_POOL.labels(state="assigned").set(stats.assigned)
    SSH_PORT_POOL.labels(state="blocked").set(stats.blocked)
    SSH_PORT_POOL.labels(state="free").set(max(0, capacity - stats.assigned - stats.blocked))


def _status_keys(instances: Iterable[Instance]) -> list[tuple[int, str, Any]]:
    """Input shape of _entered_status_map: (instance_id, current status, created_at)."""
    return [(i.id, i.status, i.created_at) for i in instances]


async def _entered_status_map(
    session: AsyncSession, keys: Iterable[tuple[int, str, Any]]
) -> dict[int, Any]:
    """Batch "moment of entering the current status": the time of the status's last event (not
    updated_at),
    falling back to created_at without events."""
    keys = list(keys)
    if not keys:
        return {}
    rows = (
        await session.execute(
            select(
                InstanceEvent.instance_id,
                InstanceEvent.to_status,
                func.max(InstanceEvent.created_at),
            )
            .where(
                InstanceEvent.instance_id.in_([iid for iid, _s, _c in keys]),
                InstanceEvent.to_status.in_({status for _i, status, _c in keys}),
            )
            .group_by(InstanceEvent.instance_id, InstanceEvent.to_status)
        )
    ).all()
    latest = {(iid, to): ensure_utc(ts) for iid, to, ts in rows}
    return {iid: latest.get((iid, status), ensure_utc(created)) for iid, status, created in keys}


async def _running_pod_lost_reason(
    session: AsyncSession,
    instance: Instance,
    st: PodStatus,
    unready_timeout: timedelta,
    node_not_ready: bool | None,
) -> str | None:
    """Whether a running instance is gone: returns the transition reason, None = still alive.
    A Pod being deleted is node_lost on a NotReady node (the eviction of a lost node) and
    pod_lost otherwise. Not-ready beyond the grace splits: node lost (or node view unavailable)
    → node_lost, node healthy → pod_unready;
    service instances are never judged pod_unready. unready_since is reset only in the st.ready
    branch; callers must not reset it on None.
    """
    if not st.exists or st.ended:
        return "pod_lost"
    if st.deleting:
        return "node_lost" if node_not_ready else "pod_lost"
    if st.ready:
        if instance.unready_since is not None:
            instance.unready_since = None
            await session.flush()
        return None
    if instance.unready_since is None:
        instance.unready_since = now_utc()
        await session.flush()
        return None
    if now_utc() - ensure_utc(instance.unready_since) > unready_timeout:
        if node_not_ready is not False:
            return "node_lost"
        return "pod_unready" if instance.workload_type != "service" else None
    return None


async def _restart_continues(session: AsyncSession, instance: Instance) -> bool:
    """Whether a restart may start the instance again: it keeps its place (or finds another when
    its node no longer sells, without reclaiming anyone's), then the balance or subscription
    gate. A refusal leaves it stopped and tells the owner."""
    try:
        await placement.ensure(session, instance, preempt=False)
        if instance.market == MARKET_SUBSCRIPTION:
            await billing_service.assert_subscription_active(session, instance.id)
        else:
            estimate = hourly_cost(instance.price_hourly, instance.gpu_count)
            await billing_service.assert_can_afford(
                session, instance.user_id, additional_hourly=estimate
            )
    except AppError as exc:
        notices = {
            ErrorCode.INSUFFICIENT_BALANCE: "restart_no_balance",
            ErrorCode.SUBSCRIPTION_EXPIRED: "restart_subscription_expired",
            ErrorCode.NO_CAPACITY: "restart_no_capacity",
        }
        notice = notices.get(exc.code)
        if notice is None:
            raise
        logger.warning(notice, instance_id=instance.id)
        await notify_service.notify(
            session,
            instance.user_id,
            type_="instance",
            title=server_copy(f"orchestrator.{notice}.title"),
            content=server_copy(f"orchestrator.{notice}.content", name=instance.name),
            severity="warning",
            dedup_key=f"{notice}:{instance.id}:{now_utc():%Y%m%d}",
            target_id=instance.uuid,
        )
        await placement.settle(session, instance)
        return False
    return True


_MISSING_POD = PodStatus(exists=False)


def _statuses_from_listing(rows: Sequence[Any], listing: list[PodStatus]) -> list[PodStatus]:
    """The full LIST is the status source, the same definition as get_status
    (ready/phase/node_name/deleting)."""
    by_key = {(e.namespace, e.name): e for e in listing}
    return [by_key.get((ns, uuid), _MISSING_POD) for _id, _status, ns, uuid, _created in rows]


async def _node_readiness(sm: async_sessionmaker[AsyncSession]) -> dict[str, bool]:
    """Node → whether it is not Ready, from the node inventory; a node left out is unknown."""
    async with sm() as session:
        return await nodes_service.nodes_not_ready(session)


#: Statuses a Pod event or the clock can move: everything that waits for the cluster.
TRANSITIONAL_STATUSES = (sm_def.CREATING, sm_def.STARTING, sm_def.STOPPING, sm_def.RELEASING)

#: (id, status, namespace, uuid, created_at) of an instance.
_Row = Any


def _active_rows() -> Any:
    return select(
        Instance.id, Instance.status, Instance.k8s_namespace, Instance.uuid, Instance.created_at
    )


async def _observe_rows(
    sm: async_sessionmaker[AsyncSession],
    rows: Sequence[_Row],
    statuses: Sequence[PodStatus],
    counts: dict[str, int],
    not_ready_by_node: dict[str, bool],
) -> dict[str, int]:
    """Converge the given instances from the Pod status seen for each: one transaction each, a
    failure does not take the rest down; K8s cleanup runs after commit. Returns the stuck counts
    per status."""
    async with sm() as session:
        entered_at = await _entered_status_map(
            session, [(iid, status, created) for iid, status, _ns, _uuid, created in rows]
        )
    ctx = _Round(
        orch=get_orchestrator(),
        settings=get_settings(),
        entered_at=entered_at,
        not_ready_by_node=not_ready_by_node,
        counts=counts,
        stuck={sm_def.STOPPING: 0, sm_def.RELEASING: 0},
    )
    for (instance_id, row_status, _ns, _uuid, _created), st in zip(rows, statuses, strict=True):
        try:
            post_commit: PostCommit = None
            async with sm() as session:
                instance = await session.get(Instance, instance_id)
                if instance is None or instance.status != row_status:
                    continue
                post_commit = await _reconcile_one(session, ctx, instance, st)
                await session.commit()
            if post_commit is not None:
                try:
                    await post_commit()
                except Exception:
                    logger.exception("reconcile_k8s_cleanup_failed", instance_id=instance_id)
        except Exception:
            logger.exception("reconcile_instance_failed", instance_id=instance_id)
    return ctx.stuck


def _report_stuck(stuck: dict[str, int]) -> None:
    for status in (sm_def.STOPPING, sm_def.RELEASING):
        RECONCILE_STUCK_INSTANCES.labels(status=status).set(stuck.get(status, 0))


async def _reconcile_instances(
    sm: async_sessionmaker[AsyncSession], counts: dict[str, int]
) -> None:
    """Full pass: every active instance against one listing of the instance Pods."""
    async with sm() as session:
        rows = list(
            (
                await session.execute(_active_rows().where(Instance.status.in_(ACTIVE_STATUSES)))
            ).all()
        )
    if not rows:
        return
    try:
        listing = await get_orchestrator().list_instance_pods()
    except Exception:
        logger.exception("reconcile_list_pods_failed")
        return
    await _observe_rows(
        sm, rows, _statuses_from_listing(rows, listing), counts, await _node_readiness(sm)
    )


def _new_counts() -> dict[str, int]:
    return dict.fromkeys(
        (
            "to_running",
            "to_failed",
            "to_stopped",
            "to_released",
            "leaked",
            "namespaces_converged",
            "cards_adopted",
            "delete_repaired",
            "force_deleted",
            "ports_unblocked",
        ),
        0,
    )


async def tick(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Timer pass between full passes: the instances the clock can move (waiting for the cluster,
    or running with a Pod that is not ready), each against its own Pod. Covers the timeouts and a
    Pod event the watch missed."""
    counts = _new_counts()
    async with sm() as session:
        rows: list[Any] = list(
            (
                await session.execute(
                    _active_rows().where(
                        or_(
                            Instance.status.in_(TRANSITIONAL_STATUSES),
                            and_(
                                Instance.status == sm_def.RUNNING,
                                Instance.unready_since.is_not(None),
                            ),
                        )
                    )
                )
            ).all()
        )
    if not rows:
        _report_stuck({})
        return counts
    orch = get_orchestrator()
    statuses = [await orch.get_status(row[2], row[3]) for row in rows]
    _report_stuck(await _observe_rows(sm, rows, statuses, counts, await _node_readiness(sm)))
    return counts


async def observe_pod(sm: async_sessionmaker[AsyncSession], namespace: str, name: str) -> None:
    """A Pod changed: converge its instance from the Pod's current status."""
    async with sm() as session:
        rows = list(
            (
                await session.execute(
                    _active_rows().where(
                        Instance.uuid == name,
                        Instance.k8s_namespace == namespace,
                        Instance.status.in_(ACTIVE_STATUSES),
                    )
                )
            ).all()
        )
    if not rows:
        return
    status = await get_orchestrator().get_status(namespace, name)
    await _observe_rows(sm, rows, [status], _new_counts(), await _node_readiness(sm))


async def _reconcile_one(
    session: AsyncSession, ctx: _Round, instance: Instance, st: PodStatus
) -> PostCommit:
    """Dispatch one instance by status; inside the transaction only transitions / marks / enqueues,
    returning the K8s actions to run after commit."""
    match instance.status:
        case sm_def.CREATING | sm_def.STARTING:
            return await _reconcile_booting(session, ctx, instance, st)
        case sm_def.RUNNING:
            return await _reconcile_running(session, ctx, instance, st)
        case sm_def.STOPPING:
            return await _reconcile_terminating(
                session,
                ctx,
                instance,
                st,
                target=sm_def.STOPPED,
                reason="pod_deleted",
                counter="to_stopped",
                stuck_after=timedelta(seconds=ctx.settings.stopping_timeout_seconds),
            )
        case sm_def.RELEASING:
            return await _reconcile_terminating(
                session,
                ctx,
                instance,
                st,
                target=sm_def.RELEASED,
                reason="released",
                counter="to_released",
                stuck_after=timedelta(seconds=ctx.settings.releasing_timeout_seconds),
            )
    return None


async def _reconcile_booting(
    session: AsyncSession, ctx: _Round, instance: Instance, st: PodStatus
) -> PostCommit:
    """creating / starting: Pod Ready (and the SSH port stored) → running; a Pod that ended, or
    the timeout → failed + cleanup."""
    ready = st.exists and st.ready
    port_ok = instance.ssh_port is not None or not instance.with_ssh
    if ready and port_ok:
        instance.node_name = st.node_name
        instance.internal_ip = st.pod_ip
        await transition(session, instance, sm_def.RUNNING, reason="pod_ready", actor="system")
        ctx.counts["to_running"] += 1
        return None
    if st.ended and not st.deleting:
        return await _fail_boot(session, ctx, instance, st, reason="pod_lost")
    timeout = timedelta(seconds=ctx.settings.creating_timeout_seconds)
    if now_utc() - ctx.entered_at[instance.id] <= timeout:
        if ready:
            logger.warning("instance_ready_without_port", instance_id=instance.id)
        return None
    return await _fail_boot(session, ctx, instance, st, reason="schedule_timeout")


async def _fail_boot(
    session: AsyncSession, ctx: _Round, instance: Instance, st: PodStatus, *, reason: str
) -> PostCommit:
    """A boot that did not reach running → failed. A first boot the tenant did not occupy returns
    the subscription prepayment and wipes the instance disk. A Pod that ended before its
    workspace container started names its node in the event and to the operators."""
    first_boot = instance.status == sm_def.CREATING
    timed_out = reason == "schedule_timeout"
    occupied_since = _tenant_occupied_since(instance, st) if timed_out else None
    failed_node = None if timed_out or st.started_at is not None else st.node_name
    meta: dict[str, Any] = {}
    if occupied_since is not None:
        meta["occupied_since"] = occupied_since.isoformat()
    if failed_node is not None:
        meta[sm_def.META_FAILED_NODE] = failed_node
    post_commit = await _fail_instance(session, ctx, instance, reason=reason, metadata=meta or None)
    refunded: Decimal | None = None
    if first_boot and occupied_since is None:
        if instance.market == MARKET_SUBSCRIPTION:
            refunded = await billing_service.refund_unstarted_subscription(
                session, instance.id, instance.user_id
            )
        enqueue(session, "instance.disk_cleanup", {"instance_id": instance.id})
    if occupied_since is not None:
        SCHEDULE_TIMEOUT_OCCUPIED_TOTAL.inc()
        logger.warning(
            "instance_schedule_timeout_occupied",
            instance_id=instance.id,
            occupied_seconds=int((now_utc() - occupied_since).total_seconds()),
        )
    elif timed_out:
        logger.warning("instance_schedule_timeout", instance_id=instance.id)
    else:
        logger.warning(
            "instance_boot_ended", instance_id=instance.id, node=st.node_name, failure=st.failure
        )
    if failed_node is not None:
        await _report_failed_node(session, instance, failed_node, st.failure)
    await _notify_boot_failed(
        session,
        instance,
        first_boot=first_boot,
        refunded=refunded,
        tenant_fault=occupied_since is not None,
        entered=ctx.entered_at[instance.id],
    )
    return post_commit


async def _report_failed_node(
    session: AsyncSession, instance: Instance, node: str, failure: str | None
) -> None:
    """One operator notice per node and day for a Pod the node could not start."""
    await notify_service.admin_notice(
        session,
        "node.boot_failed",
        severity="warning",
        title=server_copy("orchestrator.node_boot_failed.title", node=node),
        summary=server_copy(
            "orchestrator.node_boot_failed.content",
            instance=instance.uuid,
            cause=failure or server_copy("orchestrator.node_boot_failed.no_cause"),
        ),
        params={"node": node, "instance": instance.uuid},
        dedup_key=f"node-boot-failed:{node}:{now_utc():%Y-%m-%d}",
        target_kind="node",
        target_id=node,
    )


def _tenant_occupied_since(instance: Instance, st: PodStatus) -> datetime | None:
    """Readiness controlled by the tenant (service + health_path) and the workspace container
    actually ran → occupancy start;
    every other timeout is the platform's fault and returns None."""
    if instance.workload_type != "service" or not instance.health_path:
        return None
    if not st.exists or st.started_at is None:
        return None
    return ensure_utc(st.started_at)


async def _notify_boot_failed(
    session: AsyncSession,
    instance: Instance,
    *,
    first_boot: bool,
    refunded: Decimal | None,
    tenant_fault: bool,
    entered: datetime,
) -> None:
    if tenant_fault:
        title = server_copy("orchestrator.health_timeout.title")
        content = server_copy("orchestrator.health_timeout.content", name=instance.name)
    elif first_boot:
        title = server_copy("orchestrator.create_failed.title")
        charge = (
            server_copy("orchestrator.create_failed.refunded", amount=money_label(refunded))
            if refunded
            else server_copy("orchestrator.create_failed.no_charge")
        )
        content = server_copy(
            "orchestrator.create_failed.content", name=instance.name, charge=charge
        )
    else:
        title = server_copy("orchestrator.start_failed.title")
        content = server_copy("orchestrator.start_failed.content", name=instance.name)
    await notify_service.notify(
        session,
        instance.user_id,
        type_="instance",
        title=title,
        content=content,
        severity="warning",
        dedup_key=f"boot_failed:{instance.id}:{int(entered.timestamp() * 1000)}",
        target_id=instance.uuid,
    )


async def _reconcile_running(
    session: AsyncSession, ctx: _Round, instance: Instance, st: PodStatus
) -> PostCommit:
    """running: Pod gone / abnormal / not-ready past the grace → failed (node_lost force-deletes and
    notifies)."""
    node_not_ready = ctx.not_ready_by_node.get(instance.node_name or "")
    unready_timeout = timedelta(seconds=ctx.settings.running_unready_timeout_seconds)
    lost = await _running_pod_lost_reason(session, instance, st, unready_timeout, node_not_ready)
    if lost is None:
        if st.pod_ip and st.pod_ip != instance.internal_ip:
            instance.internal_ip = st.pod_ip
        return None
    meta: dict[str, Any] = {"phase": st.phase if st.exists else "Missing", "ready": st.ready}
    if lost in ("node_lost", "pod_lost") and instance.unready_since is not None:
        meta["unready_since"] = ensure_utc(instance.unready_since).isoformat()
    post_commit = await _fail_instance(
        session, ctx, instance, reason=lost, metadata=meta, force_delete=lost == "node_lost"
    )
    if lost != "node_lost":
        logger.error("instance_pod_lost", instance_id=instance.id, reason=lost)
        return post_commit
    INSTANCE_NODE_LOST_TOTAL.inc()
    logger.error("instance_node_lost", instance_id=instance.id, node=instance.node_name)
    await notify_service.notify(
        session,
        instance.user_id,
        type_="instance",
        title=server_copy("orchestrator.node_lost.title"),
        content=server_copy("orchestrator.node_lost.content", name=instance.name),
        severity="error",
        dedup_key=f"node_lost:{instance.id}:{int(ctx.entered_at[instance.id].timestamp() * 1000)}",
        target_id=instance.uuid,
    )
    return post_commit


async def _fail_instance(
    session: AsyncSession,
    ctx: _Round,
    instance: Instance,
    *,
    reason: str,
    metadata: dict[str, Any] | None = None,
    force_delete: bool = False,
) -> PostCommit:
    """Shared wrap-up of → failed: transition, release the port, count;
    returns the out-of-transaction Pod/Service/HTTPRoute delete actions
    (404 tolerated; failures are covered by leak reclamation)."""
    await transition(
        session, instance, sm_def.FAILED, reason=reason, actor="system", metadata=metadata
    )
    await free_port(session, instance.id)
    ctx.counts["to_failed"] += 1
    orch, ns, uuid = ctx.orch, instance.k8s_namespace, instance.uuid

    async def delete_pod() -> None:
        await orch.delete_instance(ns, uuid, force=force_delete)

    return delete_pod


async def _reconcile_terminating(
    session: AsyncSession,
    ctx: _Round,
    instance: Instance,
    st: PodStatus,
    *,
    target: str,
    reason: str,
    counter: str,
    stuck_after: timedelta,
) -> PostCommit:
    """stopping / releasing: the Pod gone = terminal reached, and a stop asked for by a restart
    continues into starting in the same transaction. A Pod still present is deleted again when
    nothing is deleting it, and force-deleted once it is stuck for twice the timeout."""
    if st.exists:
        return await _delete_lingering(session, ctx, instance, st, stuck_after=stuck_after)
    entered = await entered_event(session, instance)
    restart = (
        target == sm_def.STOPPED and entered is not None and entered.reason == sm_def.REASON_RESTART
    )
    await transition(
        session,
        instance,
        target,
        reason=sm_def.REASON_RESTART if restart else reason,
        actor="system",
    )
    if target == sm_def.RELEASED:
        await free_port(session, instance.id)
        enqueue(session, "instance.disk_cleanup", {"instance_id": instance.id})
    ctx.counts[counter] += 1
    if restart and await _restart_continues(session, instance):
        await transition(
            session, instance, sm_def.STARTING, reason=sm_def.REASON_RESTART, actor="system"
        )
        instance.unready_since = None
        enqueue_converge(session, instance)
    return None


async def _delete_lingering(
    session: AsyncSession,
    ctx: _Round,
    instance: Instance,
    st: PodStatus,
    *,
    stuck_after: timedelta,
) -> PostCommit:
    """The Pod of a stopping / releasing instance is still there: past twice the timeout it is
    force-deleted; one nobody is deleting (outside a preemption grace window) is deleted again."""
    status = instance.status
    age = now_utc() - ctx.entered_at[instance.id]
    age_s = int(age.total_seconds())
    orch, ns, uuid, iid = ctx.orch, instance.k8s_namespace, instance.uuid, instance.id
    if age > stuck_after:
        ctx.stuck[status] += 1
    if age > stuck_after * 2:

        async def force_delete() -> None:
            await orch.delete_instance(ns, uuid, force=True)
            ctx.counts["force_deleted"] += 1
            logger.error(f"{status}_force_deleted", instance_id=iid, age_seconds=age_s)

        return force_delete
    if st.deleting or await in_stop_grace(session, instance):
        return None

    async def delete_again() -> None:
        await orch.delete_instance(ns, uuid)
        ctx.counts["delete_repaired"] += 1
        logger.warning(f"{status}_delete_repaired", instance_id=iid, age_seconds=age_s)

    return delete_again


async def _reclaim_leaked_pods(
    sm: async_sessionmaker[AsyncSession], counts: dict[str, int]
) -> None:
    """Pods present in K8s while the DB is terminal / unknown → force-deleted after the grace
    period; the round trips when the unknown-Pod share exceeds the threshold."""
    settings = get_settings()
    orch = get_orchestrator()
    pods = await orch.list_instance_pods()
    by_uuid, entered_at = await _instances_by_object_name(sm, [e.name for e in pods])
    unknown = sum(1 for e in pods if e.name not in by_uuid)
    if pods and _breaker_tripped(unknown, len(pods), label="leak_reclaim_aborted"):
        return

    stop_grace = timedelta(seconds=settings.stopping_timeout_seconds) * 2
    release_grace = timedelta(seconds=settings.releasing_timeout_seconds) * 2
    now = now_utc()
    for e in pods:
        instance = by_uuid.get(e.name)
        if instance is None:
            await _reclaim(orch, e.namespace, e.name, "leaked_pod_reclaimed", None, counts)
            continue
        if instance.status in (sm_def.CREATING, sm_def.STARTING, sm_def.RUNNING):
            continue
        grace = release_grace if instance.status == sm_def.RELEASING else stop_grace
        if now - entered_at[instance.id] <= grace:
            continue
        await _reclaim(orch, e.namespace, e.name, "leaked_pod_reclaimed", instance.status, counts)


async def _instances_by_object_name(
    sm: async_sessionmaker[AsyncSession], names: Iterable[str]
) -> tuple[dict[str, Instance], dict[int, Any]]:
    """K8s object name (= instance uuid) → instance, plus the "entered status" moment for inactive
    instances."""
    uuids = list(names)
    if not uuids:
        return {}, {}
    async with sm() as session:
        instances = list(
            (await session.execute(select(Instance).where(Instance.uuid.in_(uuids)))).scalars()
        )
        in_flight = [
            i
            for i in instances
            if i.status not in (sm_def.CREATING, sm_def.STARTING, sm_def.RUNNING)
        ]
        entered_at = await _entered_status_map(session, _status_keys(in_flight))
    return {i.uuid: i for i in instances}, entered_at


def _breaker_tripped(unknown: int, total: int, *, label: str) -> bool:
    """Unknown (no DB record) object share above the threshold → abort the round and count the
    metric."""
    ratio = get_settings().leak_reclaim_abort_ratio
    if unknown and unknown / total > ratio:
        RECONCILE_LEAK_ABORTED_TOTAL.inc()
        logger.error(label, total=total, unknown=unknown, ratio=ratio)
        return True
    return False


async def _reclaim(
    orch: Orchestrator,
    ns: str,
    name: str,
    label: str,
    db_status: str | None,
    counts: dict[str, int],
) -> None:
    """Force-delete a leaked Pod (the objects it owns go with it) and count."""
    logger.error(label, namespace=ns, name=name, db_status=db_status)
    RECONCILE_LEAKED_TOTAL.inc()
    await orch.delete_instance(ns, name, force=True)
    counts["leaked"] += 1


async def _recheck_blocked_ports(
    sm: async_sessionmaker[AsyncSession], counts: dict[str, int]
) -> None:
    """Periodic re-check of blocked ports: returned to the pool once the cluster-side holder is
    gone."""
    orch = get_orchestrator()
    try:
        used = await orch.used_node_ports()
    except Exception:
        logger.exception("recheck_blocked_ports_failed")
        return
    async with sm() as session:
        blocked = list(
            (
                await session.execute(
                    select(PortAllocation).where(PortAllocation.blocked.is_(True))
                )
            ).scalars()
        )
        recovered = [row for row in blocked if row.port not in used]
        for row in recovered:
            row.blocked = False
        if recovered:
            await session.commit()
            logger.info("blocked_ports_recovered", count=len(recovered))
    counts["ports_unblocked"] = len(recovered)


async def retention_pass(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Retention of long stopped / failed instances (scheduled job): stopped is warned first
    (retention − warn_days) then moved to releasing, failed moves to releasing on expiry; both go
    through the release chain, data disks are unaffected. Returns the warned and released counts.
    """
    counts = {"gc_warned": 0, "gc_released": 0}
    settings = get_settings()
    now = now_utc()
    stop_after = timedelta(days=settings.stopped_retention_days)
    warn_after = stop_after - timedelta(days=settings.stopped_retention_warn_days)
    fail_after = timedelta(days=settings.failed_retention_days)
    oldest_relevant = now - min(warn_after, fail_after)
    async with sm() as session:
        instances = list(
            (
                await session.execute(
                    select(Instance)
                    .where(Instance.status.in_((sm_def.STOPPED, sm_def.FAILED)))
                    .where(Instance.created_at < oldest_relevant)
                )
            ).scalars()
        )
        entered_at = await _entered_status_map(session, _status_keys(instances))

    for instance in instances:
        entered = entered_at[instance.id]
        age = now - entered
        try:
            if instance.status == sm_def.FAILED and age > fail_after:
                released = await _gc_release(
                    sm,
                    instance,
                    reason="failed_retention_reclaim",
                    title=server_copy("orchestrator.failed_retention.title"),
                    content=server_copy(
                        "orchestrator.failed_retention.content",
                        name=instance.name,
                        days=settings.failed_retention_days,
                    ),
                    dedup_prefix="failed_retention",
                )
                counts["gc_released"] += released
            elif instance.status == sm_def.STOPPED and age > stop_after:
                released = await _gc_release(
                    sm,
                    instance,
                    reason="retention_reclaim",
                    title=server_copy("orchestrator.retention_reclaim.title"),
                    content=server_copy(
                        "orchestrator.retention_reclaim.content",
                        name=instance.name,
                        days=settings.stopped_retention_days,
                    ),
                    dedup_prefix="retention_reclaim",
                )
                counts["gc_released"] += released
            elif instance.status == sm_def.STOPPED and age > warn_after:
                warn_days = settings.stopped_retention_days - settings.stopped_retention_warn_days
                async with sm() as session:
                    await notify_service.notify(
                        session,
                        instance.user_id,
                        type_="instance",
                        title=server_copy("orchestrator.retention_warn.title"),
                        content=server_copy(
                            "orchestrator.retention_warn.content",
                            name=instance.name,
                            warn_days=warn_days,
                            days=settings.stopped_retention_days,
                        ),
                        severity="warning",
                        dedup_key=f"retention_warn:{instance.id}:{int(entered.timestamp())}",
                        target_id=instance.uuid,
                    )
                    await session.commit()
                    counts["gc_warned"] += 1
        except Exception:
            logger.exception("gc_retention_failed", instance_id=instance.id)
    return counts


async def _gc_release(
    sm: async_sessionmaker[AsyncSession],
    instance: Instance,
    *,
    reason: str,
    title: str,
    content: str,
    dedup_prefix: str,
) -> int:
    """Release on retention expiry: re-read, confirm the status is unchanged → releasing + outbox +
    in-app notification, committed in one transaction. Returns 0/1."""
    async with sm() as session:
        fresh = await session.get(Instance, instance.id)
        if fresh is None or fresh.status != instance.status:
            return 0
        await transition(session, fresh, sm_def.RELEASING, reason=reason, actor="system")
        enqueue_converge(session, fresh)
        await notify_service.notify(
            session,
            fresh.user_id,
            type_="instance",
            title=title,
            content=content,
            severity="warning",
            dedup_key=f"{dedup_prefix}:{fresh.id}",
            target_id=fresh.uuid,
        )
        await session.commit()
    return 1
