"""PostgreSQL advisory locks: single-instance execution of scheduled jobs (settlement / patrols /
reconciler) across replicas."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import IntEnum

from prometheus_client import Gauge
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import metrics


class LockKey(IntEnum):
    HOURLY_SETTLEMENT = 1001
    DAILY_DISK_SETTLEMENT = 1002
    BALANCE_PATROL = 1003
    RECONCILER = 1004
    USAGE_AGGREGATION = 1006
    PAYMENT_RECONCILE = 1007
    PREWARM_PATROL = 1008
    NODE_ENROLL_RECONCILER = 1009
    NODE_SPEC_PATROL = 1010
    FUND_RECONCILE = 1011
    TICKET_STALE_PATROL = 1012
    SUBSCRIPTION_PATROL = 1013
    PLATFORM_CONFIG_WRITE = 1014
    NETGW_PATROL = 1015
    STORAGE_PATROL = 1016
    CUSTOM_IMAGE_PATROL = 1017
    IMAGE_SIZE_PATROL = 1018
    HEALTH_SWEEP = 1019
    DELETION_PATROL = 1020
    PUBLIC_IP_PATROL = 1021
    PUBLIC_IP_RENEWAL = 1022
    PUBLIC_IP_ADDRESS_TABLE = 1023
    PUBLIC_IP_POOL = 1024
    PUBLIC_IP_BINDING = 1025
    INSTANCE_TICK = 1026
    POD_WATCH = 1027


@asynccontextmanager
async def try_advisory_lock(session: AsyncSession, key: LockKey) -> AsyncIterator[bool]:
    """Try to take a PostgreSQL connection-level lock, yield whether it succeeded, unlock on exit.

    While holding the lock the caller must not commit, roll back or switch the underlying
    connection.
    """
    got = (
        await session.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": int(key)})
    ).scalar_one()
    try:
        yield bool(got)
    finally:
        if got:
            await session.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": int(key)})


#: Gauges each locked job refreshes: labelled ones (every series is dropped) and plain ones (set
#: to NaN: no comparison matches it, and max / min pass over it while another replica reports).
_LABELLED_GAUGES: dict[LockKey, tuple[Gauge, ...]] = {
    LockKey.RECONCILER: (metrics.SSH_PORT_POOL,),
    LockKey.INSTANCE_TICK: (metrics.RECONCILE_STUCK_INSTANCES,),
    LockKey.HEALTH_SWEEP: (metrics.CAPACITY_SLOTS, metrics.INSTANCES),
    LockKey.STORAGE_PATROL: (metrics.CEPH_GROUP_BYTES,),
    LockKey.NODE_SPEC_PATROL: (metrics.NODE_MIG_CONFIG_FAILED,),
    LockKey.BALANCE_PATROL: (metrics.SETTLEMENT_GAP_UNRESOLVED,),
}
_PLAIN_GAUGES: dict[LockKey, tuple[Gauge, ...]] = {
    LockKey.STORAGE_PATROL: (metrics.CEPH_REACHABLE,),
    LockKey.NODE_SPEC_PATROL: (
        metrics.LIGHT_DISTRO_IN_PROD,
        metrics.NODE_POOL_DRIFT,
        metrics.NODE_UNENROLLED,
    ),
    LockKey.BALANCE_PATROL: (metrics.WALLET_NEGATIVE_COUNT, metrics.WALLET_NEGATIVE_SUM),
    LockKey.SUBSCRIPTION_PATROL: (metrics.SUBSCRIPTION_UNPAID_RUNNING,),
}
#: Settlement kinds share one lag gauge: a skipped round drops only its own series.
_SETTLEMENT_KIND: dict[LockKey, str] = {
    LockKey.HOURLY_SETTLEMENT: "hourly",
    LockKey.DAILY_DISK_SETTLEMENT: "daily_disk",
}


def drop_stale_gauges(key: LockKey) -> None:
    """Stop exporting what the job behind key refreshes: this replica did not run the round, so
    the values it holds are those of an earlier one. The replica that ran it exports the current
    ones."""
    for gauge in _LABELLED_GAUGES.get(key, ()):
        gauge.clear()
    for gauge in _PLAIN_GAUGES.get(key, ()):
        gauge.set(float("nan"))
    kind = _SETTLEMENT_KIND.get(key)
    if kind is not None:
        metrics.SETTLEMENT_LAG.remove(kind)


@asynccontextmanager
async def advisory_lock(sm: async_sessionmaker[AsyncSession], key: LockKey) -> AsyncIterator[bool]:
    """Scheduled-job lock skeleton: try-lock on an independent session, yield whether it was
    taken. A round that is skipped drops the gauges the job refreshes."""
    async with sm() as lock_session, try_advisory_lock(lock_session, key) as got:
        if not got:
            drop_stale_gauges(key)
        yield got
