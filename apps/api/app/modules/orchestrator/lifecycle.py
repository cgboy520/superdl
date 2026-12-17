"""Instance operations started by users and admins: stop, start, restart, release and the
billing-mode changes. Status changes go only through transition(); the cluster follows through the
outbox.
"""

from decimal import Decimal

from fastapi import status as http_status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.core.money import hourly_cost
from app.core.platform_config import get_runtime_config
from app.core.pricing import (
    MARKET_ON_DEMAND,
    MARKET_SPOT,
    MARKET_SUBSCRIPTION,
    SubscriptionQuote,
    price_for,
)
from app.core.ratelimit import check_rate_limit
from app.core.servercopy import copy as server_copy
from app.core.timeutil import now_utc
from app.modules.billing import service as billing_service
from app.modules.catalog import service as catalog_service
from app.modules.notify import service as notify_service
from app.modules.orchestrator import (
    disks as disks_service,
    placement,
    preempt as preempt_mod,
    statemachine as sm_def,
)
from app.modules.orchestrator.creation import require_cluster_for_pool
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.queries import (
    admin_get_instance,
    get_instance,
    lock_instance,
    reject_service_instance,
)
from app.modules.orchestrator.transitions import enqueue_converge, transition

logger = get_logger(__name__)


LIFECYCLE_MAX_PER_HOUR = 60


async def check_lifecycle_rate_limit(user_id: int) -> None:
    """Shared bucket of start / stop / restart (instances and online services alike):
    LIFECYCLE_MAX_PER_HOUR per user per hour."""
    await check_rate_limit(
        f"instance-lifecycle:{user_id}", max_attempts=LIFECYCLE_MAX_PER_HOUR, window_seconds=3600.0
    )


async def stop_instance_row(
    session: AsyncSession, instance: Instance, *, reason: str = "user_stop", actor: str = "user"
) -> Instance:
    """Row-level core of stop: running guard → stopping + outbox, **no commit**."""
    if instance.status != sm_def.RUNNING:
        raise AppError(ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.stopNeedsRunning")
    await transition(session, instance, sm_def.STOPPING, reason=reason, actor=actor)
    enqueue_converge(session, instance)
    return instance


async def stop_instance(session: AsyncSession, user_id: int, uuid: str) -> Instance:
    instance = await get_instance(session, user_id, uuid)
    reject_service_instance(instance)
    await stop_instance_row(session, instance)
    await session.commit()
    return instance


async def lock_instance_row(session: AsyncSession, instance: Instance) -> Instance:
    """FOR UPDATE on an already fetched instance row and re-read (it cannot vanish within the
    transaction)."""
    locked = await lock_instance(session, instance.id)
    assert locked is not None
    return locked


async def start_instance_row(session: AsyncSession, user_id: int, instance: Instance) -> Instance:
    """Row-level core of start: lock the instance → frozen / status / cluster / subscription
    gates → its place on a node (the one it kept, else a new placement, 409 when no node takes
    it) → data disk / balance gates → starting + outbox, **no commit**. Disks live on the
    storage cluster, so the instance starts on any node of its pool."""
    instance = await lock_instance_row(session, instance)
    if instance.status == sm_def.FROZEN:
        raise AppError(ErrorCode.INSTANCE_FROZEN, key="orchestrator.frozenNeedsRecharge")
    recovered = instance.status == sm_def.FAILED
    if instance.status != sm_def.STOPPED and not recovered:
        raise AppError(ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.startNeedsStopped")
    await require_cluster_for_pool(session, instance.spec.get("pool_label"), instance.gpu_count)
    if instance.market == MARKET_SUBSCRIPTION:
        await billing_service.assert_subscription_active(session, instance.id)
    if recovered:
        await transition(session, instance, sm_def.STOPPED, reason="failed_recover", actor="user")
    await placement.ensure(session, instance)
    instance.data_disk_ids = await disks_service.mountable_disk_ids(session, instance.user_id)
    if instance.market != MARKET_SUBSCRIPTION:
        estimate = hourly_cost(instance.price_hourly, instance.gpu_count)
        await billing_service.assert_can_afford(session, user_id, additional_hourly=estimate)
    await transition(session, instance, sm_def.STARTING, reason="user_start", actor="user")
    instance.unready_since = None
    enqueue_converge(session, instance)
    return instance


async def start_instance(session: AsyncSession, user_id: int, uuid: str) -> Instance:
    instance = await get_instance(session, user_id, uuid)
    reject_service_instance(instance)
    instance = await start_instance_row(session, user_id, instance)
    await session.commit()
    return instance


async def restart_instance(session: AsyncSession, user_id: int, uuid: str) -> Instance:
    instance = await get_instance(session, user_id, uuid)
    reject_service_instance(instance)
    if instance.status != sm_def.RUNNING:
        raise AppError(
            ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.restartNeedsRunning"
        )
    await require_cluster_for_pool(session, instance.spec.get("pool_label"), instance.gpu_count)
    await transition(session, instance, sm_def.STOPPING, reason=sm_def.REASON_RESTART, actor="user")
    instance.data_disk_ids = await disks_service.mountable_disk_ids(session, instance.user_id)
    enqueue_converge(session, instance)
    await session.commit()
    return instance


async def _subscription_replay(
    session: AsyncSession,
    instance: Instance,
    *,
    period: str,
    period_count: int,
    idempotency_key: str | None,
    renewal: bool,
) -> SubscriptionQuote | None:
    """The quote of the order this key already placed for the instance; None for a new order."""
    if not idempotency_key:
        return None
    replayed = await billing_service.find_subscription_replay(
        session,
        user_id=instance.user_id,
        key=idempotency_key,
        instance_id=instance.id,
        period=period,
        period_count=period_count,
        renewal=renewal,
    )
    if replayed is None:
        return None
    return await billing_service.quote_of_subscription_row(session, replayed, instance.gpu_count)


async def renew_instance(
    session: AsyncSession,
    user_id: int,
    uuid: str,
    *,
    period: str,
    period_count: int,
    idempotency_key: str | None,
) -> tuple[Instance, SubscriptionQuote, bool]:
    """Renew a subscription instance. Returns (instance, quote, created); created=False = idempotent
    replay.
    Renewing with a different period refreshes `instances.price_hourly`; renewing while frozen
    unfreezes back to stopped. A stopped or frozen instance gets its place on a node back first
    (409 when no node takes it), so the period it pays for can start; a replay asks for none.
    """
    instance = await get_instance(session, user_id, uuid)
    replayed = await _subscription_replay(
        session,
        instance,
        period=period,
        period_count=period_count,
        idempotency_key=idempotency_key,
        renewal=True,
    )
    if replayed is not None:
        return instance, replayed, False
    instance = await lock_instance_row(session, instance)
    if instance.market != MARKET_SUBSCRIPTION:
        raise AppError(
            ErrorCode.SUBSCRIPTION_NOT_RENEWABLE, key="orchestrator.renewNotSubscription"
        )
    if instance.status in (sm_def.RELEASING, sm_def.RELEASED):
        raise AppError(ErrorCode.SUBSCRIPTION_NOT_RENEWABLE, key="orchestrator.renewReleased")
    if instance.status in (sm_def.STOPPED, sm_def.FROZEN):
        await placement.ensure(session, instance)
    await billing_service.lock_wallet(session, user_id)
    row, quoted, created = await billing_service.renew_subscription(
        session,
        instance=instance,
        period=period,
        period_count=period_count,
        idempotency_key=idempotency_key,
    )
    if not created:
        return await get_instance(session, user_id, uuid), quoted, False
    policies = await get_runtime_config(session)
    instance.price_hourly = price_for(
        row.unit_price, market=MARKET_SUBSCRIPTION, policies=policies, period=period
    )
    if instance.status == sm_def.FROZEN:
        await transition(
            session, instance, sm_def.STOPPED, reason="subscription_renew", actor="user"
        )
        instance.frozen_deadline = None
    await session.commit()
    return instance, quoted, True


async def subscribe_instance(
    session: AsyncSession,
    user_id: int,
    uuid: str,
    *,
    period: str,
    period_count: int,
    idempotency_key: str | None,
) -> tuple[Instance, SubscriptionQuote, bool]:
    """Convert an on-demand instance to a subscription. Returns (instance, quote, created);
    created=False = idempotent replay.
    The on-demand bill is settled at the pre-conversion price first, then `market` flips; running /
    stopped only.
    """
    instance = await get_instance(session, user_id, uuid)
    replayed = await _subscription_replay(
        session,
        instance,
        period=period,
        period_count=period_count,
        idempotency_key=idempotency_key,
        renewal=False,
    )
    if replayed is not None:
        return instance, replayed, False
    instance = await lock_instance_row(session, instance)
    if instance.market != MARKET_ON_DEMAND:
        raise AppError(ErrorCode.SUBSCRIPTION_NOT_RENEWABLE, key="orchestrator.convertNotOnDemand")
    if instance.status not in (sm_def.RUNNING, sm_def.STOPPED):
        raise AppError(
            ErrorCode.INSTANCE_INVALID_TRANSITION,
            key="orchestrator.convertNeedsRunningOrStopped",
            http_status=http_status.HTTP_409_CONFLICT,
        )
    sku = await catalog_service.get_sku(session, instance.sku_id)
    if not sku.period_enabled:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.periodNotEnabled")
    if instance.status == sm_def.STOPPED:
        await placement.ensure(session, instance)

    await billing_service.settle_on_demand_up_to(
        session,
        instance_id=instance.id,
        user_id=user_id,
        unit_price=instance.price_hourly,
        gpu_count=instance.gpu_count,
        at=now_utc(),
    )
    row, quoted, created = await billing_service.convert_to_subscription(
        session,
        instance=instance,
        period=period,
        period_count=period_count,
        idempotency_key=idempotency_key,
    )
    if not created:
        return await get_instance(session, user_id, uuid), quoted, False
    policies = await get_runtime_config(session)
    instance.market = MARKET_SUBSCRIPTION
    instance.price_hourly = price_for(
        row.unit_price, market=MARKET_SUBSCRIPTION, policies=policies, period=period
    )
    await billing_service.assert_can_afford(session, user_id)
    await session.commit()
    logger.info("instance_converted_to_subscription", instance_id=instance.id, period=period)
    return instance, quoted, True


async def convert_to_on_demand(session: AsyncSession, user_id: int, uuid: str) -> Instance:
    """Convert a spot instance to on-demand; already on-demand returns unchanged. Only `market`
    flips, the Pod is untouched;
    the current clock hour is settled entirely at the on-demand price
    (billing.reprice_current_hour), the list price comes from `spec.base_price_hourly`.
    """
    instance = await get_instance(session, user_id, uuid)
    if instance.market == MARKET_ON_DEMAND:
        return instance
    instance = await lock_instance_row(session, instance)
    if instance.market != MARKET_SPOT:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.toOnDemandNotSpot")
    if instance.status not in (sm_def.RUNNING, sm_def.STOPPED):
        raise AppError(
            ErrorCode.INSTANCE_INVALID_TRANSITION,
            key="orchestrator.convertNeedsRunningOrStopped",
            http_status=http_status.HTTP_409_CONFLICT,
        )
    base = Decimal(str(instance.spec.get("base_price_hourly") or instance.price_hourly))
    await billing_service.settle_on_demand_up_to(
        session,
        instance_id=instance.id,
        user_id=user_id,
        unit_price=instance.price_hourly,
        gpu_count=instance.gpu_count,
        at=now_utc(),
    )
    if instance.status == sm_def.RUNNING:
        await billing_service.reprice_current_hour(
            session,
            instance_id=instance.id,
            user_id=user_id,
            new_price=base,
            gpu_count=instance.gpu_count,
            at=now_utc(),
        )
    instance.market = MARKET_ON_DEMAND
    instance.price_hourly = base
    await billing_service.assert_can_afford(session, user_id)
    await session.commit()
    logger.info("spot_converted_to_on_demand", instance_id=instance.id, user_id=user_id)
    return instance


async def set_instance_auto_renew(
    session: AsyncSession, user_id: int, uuid: str, *, enabled: bool
) -> Instance:
    """Toggle auto-renewal."""
    instance = await get_instance(session, user_id, uuid)
    if instance.market != MARKET_SUBSCRIPTION:
        raise AppError(
            ErrorCode.SUBSCRIPTION_NOT_RENEWABLE, key="orchestrator.renewNotSubscription"
        )
    await billing_service.set_subscription_auto_renew(
        session, user_id=user_id, instance_id=instance.id, enabled=enabled
    )
    await session.commit()
    return instance


async def release_instance_row(
    session: AsyncSession, instance: Instance, *, actor: str = "user", reason: str | None = None
) -> Instance:
    """Row-level core of release: status guard → releasing + outbox, **no commit**; releasing /
    released return idempotently."""
    if instance.status in (sm_def.RELEASING, sm_def.RELEASED):
        return instance
    if instance.status not in (
        sm_def.STOPPED,
        sm_def.FROZEN,
        sm_def.FAILED,
        sm_def.CREATING,
        sm_def.STOPPING,
    ):
        raise AppError(ErrorCode.INSTANCE_NOT_STOPPED, key="orchestrator.releaseNeedsStopped")
    await transition(
        session, instance, sm_def.RELEASING, reason=reason or f"{actor}_release", actor=actor
    )
    enqueue_converge(session, instance)
    return instance


async def release_instance(
    session: AsyncSession, user_id: int, uuid: str, *, actor: str = "user"
) -> Instance:
    instance = await get_instance(session, user_id, uuid)
    reject_service_instance(instance)
    if instance.status in (sm_def.RELEASING, sm_def.RELEASED):
        return instance
    await release_instance_row(session, instance, actor=actor)
    await session.commit()
    return instance


async def admin_force_stop(
    session: AsyncSession, instance_uuid: str, *, reason: str | None = None
) -> Instance:
    """Stop a running instance and tell its user; the reason is added to the notice when given."""
    reason = (reason or "").strip() or None
    instance = await admin_get_instance(session, instance_uuid)
    if instance.status != sm_def.RUNNING:
        raise AppError(
            ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.forceStopNeedsRunning"
        )
    await transition(
        session,
        instance,
        sm_def.STOPPING,
        reason="admin_force_stop",
        actor="admin",
        metadata={"admin_reason": reason} if reason else None,
    )
    enqueue_converge(session, instance)
    await notify_service.notify(
        session,
        instance.user_id,
        type_="instance",
        title=server_copy("orchestrator.admin_force_stop.title"),
        content=(
            server_copy(
                "orchestrator.admin_force_stop.content_reason", name=instance.name, reason=reason
            )
            if reason
            else server_copy("orchestrator.admin_force_stop.content", name=instance.name)
        ),
        severity="warning",
        target_id=instance.uuid,
    )
    await session.commit()
    return instance


async def admin_preempt(
    session: AsyncSession, instance_uuid: str, *, reason: str | None = None
) -> Instance:
    """Admin force-reclaim of one spot instance, through the same reclamation path as automatic
    preemption (reason differs from admin_force_stop)."""
    instance = await admin_get_instance(session, instance_uuid)
    if instance.market != MARKET_SPOT:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.preemptNotSpot")
    if instance.status != sm_def.RUNNING:
        raise AppError(
            ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.forceStopNeedsRunning"
        )
    policies = await get_runtime_config(session)
    await preempt_mod.preempt(
        session,
        [instance],
        grace_seconds=policies.spot_grace_seconds,
        requested_by=0,
        admin_reason=(reason or "").strip() or None,
    )
    await session.commit()
    return instance
