"""PostgreSQL advisory locks: the transaction locks of a few serialised writes, and the leadership
of a worker component (one process at a time runs its scheduled jobs and watches)."""

import asyncio
import contextlib
from enum import IntEnum

from prometheus_client import Gauge
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core import metrics
from app.core.components import SPLIT_COMPONENTS, WorkerComponent
from app.core.db import get_engine
from app.core.logging import get_logger

logger = get_logger(__name__)


class LockKey(IntEnum):
    """Transaction-level locks (pg_advisory_xact_lock) of serialised writes; each is taken with a
    scope (xact_lock)."""

    PLATFORM_CONFIG_WRITE = 1014
    PLACEMENT = 1020
    PUBLIC_IP_ADDRESS_TABLE = 1023
    PUBLIC_IP_POOL = 1024
    PUBLIC_IP_BINDING = 1025
    NETGW_L3 = 1026
    FABRIC_VLAN = 1027
    FABRIC_ACCOUNT = 1028
    CUSTOM_IMAGES = 1029
    VERIFICATION_SEND = 1030
    MIG_LAYOUT = 1031


async def xact_lock(session: AsyncSession, key: LockKey, scope: int | str = 0) -> None:
    """Hold the lock of (key, scope) until the transaction ends; a text scope is hashed."""
    second = "hashtext(:scope)" if isinstance(scope, str) else ":scope"
    await session.execute(
        text(f"SELECT pg_advisory_xact_lock(:key, {second})"), {"key": int(key), "scope": scope}
    )


#: Session-level lock of a component's leadership: LEADER_KEY_BASE + its position.
LEADER_KEY_BASE = 2000
LEADER_RETRY_SECONDS = 5.0


def leader_key(component: WorkerComponent) -> int:
    return LEADER_KEY_BASE + SPLIT_COMPONENTS.index(component)


#: Gauges a scheduled job refreshes with a labelled set (cleared when the replica does not run
#: the job) and with a single value (set to NaN: no comparison matches it, and max / min pass
#: over it while the leader reports).
_LABELLED_GAUGES: dict[str, tuple[Gauge, ...]] = {
    "instance_tick": (metrics.RECONCILE_STUCK_INSTANCES,),
    "health_sweep": (metrics.CAPACITY_SLOTS, metrics.INSTANCES),
    "cert_probe": (metrics.CERT_NOT_AFTER, metrics.CERT_PROBE_SUCCESS),
    "storage_patrol": (metrics.CEPH_GROUP_BYTES,),
    "node_spec_patrol": (metrics.NODE_MIG_CONFIG_FAILED,),
    "balance_patrol": (metrics.SETTLEMENT_GAP_UNRESOLVED,),
}
_PLAIN_GAUGES: dict[str, tuple[Gauge, ...]] = {
    "storage_patrol": (metrics.CEPH_REACHABLE,),
    "node_spec_patrol": (
        metrics.LIGHT_DISTRO_IN_PROD,
        metrics.NODE_POOL_DRIFT,
        metrics.NODE_UNENROLLED,
    ),
    "balance_patrol": (metrics.WALLET_NEGATIVE_COUNT, metrics.WALLET_NEGATIVE_SUM),
    "subscription_patrol": (metrics.SUBSCRIPTION_UNPAID_RUNNING,),
}
#: Settlement kinds share one lag gauge: a replica that does not settle drops only its own series.
_SETTLEMENT_KIND: dict[str, str] = {
    "hourly_settlement": "hourly",
    "daily_disk_settlement": "daily_disk",
}


def drop_stale_gauges(job_id: str) -> None:
    """Stop exporting what the job refreshes: this replica does not run it, so the values it holds
    are those of an earlier round. The leader exports the current ones."""
    for gauge in _LABELLED_GAUGES.get(job_id, ()):
        gauge.clear()
    for gauge in _PLAIN_GAUGES.get(job_id, ()):
        gauge.set(float("nan"))
    kind = _SETTLEMENT_KIND.get(job_id)
    if kind is not None:
        metrics.SETTLEMENT_LAG.remove(kind)


class Leadership:
    """Which of its components this process leads. One autocommit connection holds the session
    lock of every component it won; when that connection is lost the locks are released by the
    server and the leads are dropped here."""

    def __init__(self, components: tuple[WorkerComponent, ...]) -> None:
        self._components = components
        self._connection: AsyncConnection | None = None
        self._led: set[WorkerComponent] = set()

    def leads(self, component: WorkerComponent) -> bool:
        """As of the last check; confirm() asks the server."""
        return component in self._led

    async def confirm(self, component: WorkerComponent) -> bool:
        """True while this process still holds the component's lock: the connection that took it
        answers."""
        if component not in self._led or self._connection is None:
            return False
        try:
            await self._connection.execute(text("SELECT 1"))
        except Exception:
            await self._drop()
            return False
        return True

    async def campaign(self) -> None:
        """One round: reconnect when needed and try the locks of the components not led yet."""
        try:
            if self._connection is None:
                raw = await get_engine().connect()
                self._connection = await raw.execution_options(isolation_level="AUTOCOMMIT")
            for component in self._components:
                if component in self._led:
                    continue
                got = (
                    await self._connection.execute(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": leader_key(component)}
                    )
                ).scalar_one()
                if got:
                    self._led.add(component)
                    logger.info("worker_leadership_acquired", led=component.value)
        except Exception:
            logger.warning("worker_leadership_connection_lost", exc_info=True)
            await self._drop()

    async def run(self) -> None:
        """Campaign until cancelled; the locks are released on the way out."""
        try:
            while True:
                await self.campaign()
                await asyncio.sleep(LEADER_RETRY_SECONDS)
        finally:
            await self.resign()

    async def resign(self) -> None:
        """Release every lead: closing the connection releases its session locks."""
        await self._drop()

    async def _drop(self) -> None:
        connection, self._connection = self._connection, None
        if self._led:
            logger.info("worker_leadership_released", led=sorted(c.value for c in self._led))
        self._led.clear()
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.invalidate()
            with contextlib.suppress(Exception):
                await connection.close()
