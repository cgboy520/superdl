"""Process heartbeats and scheduled-job run records: the API and every worker write them, the
health sweep and the admin console read them."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import String, func, select
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.opscopy import JOBS
from app.core.timeutil import ensure_utc, now_utc

ROLE_API = "api"
ROLE_WORKER = "worker"
#: Component value of API heartbeat rows.
API_COMPONENT = "api"

HEARTBEAT_ALIVE_SECONDS = 90
JOB_OVERDUE_SLACK_SECONDS = 60
ERROR_MAX_LENGTH = 500

JobState = Literal["ok", "failing", "overdue", "never_ran"]


class ServiceHeartbeat(Base):
    """One row per process and component; a worker running every component writes one row each."""

    __tablename__ = "service_heartbeats"

    instance_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    component: Mapped[str] = mapped_column(String(16), primary_key=True)
    role: Mapped[str] = mapped_column(String(8))
    started_at: Mapped[datetime]
    last_seen_at: Mapped[datetime] = mapped_column(index=True)
    startup_warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class ScheduledJobRun(Base):
    """Latest run of a scheduled job. A replica that skipped on the advisory lock records a
    success; errors swallowed inside a patrol stay visible only through its metrics."""

    __tablename__ = "scheduled_job_runs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    component: Mapped[str] = mapped_column(String(16))
    period_seconds: Mapped[int]
    last_started_at: Mapped[datetime | None]
    last_finished_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    last_error_at: Mapped[datetime | None]
    last_error_type: Mapped[str | None] = mapped_column(String(128))
    last_error: Mapped[str | None] = mapped_column(String(ERROR_MAX_LENGTH))
    last_duration_ms: Mapped[int | None]
    consecutive_failures: Mapped[int] = mapped_column(default=0, server_default="0")
    last_worker_id: Mapped[str | None] = mapped_column(String(128))


async def write_heartbeats(
    sm: async_sessionmaker[AsyncSession],
    *,
    instance_id: str,
    role: str,
    components: tuple[str, ...],
    started_at: datetime,
    startup_warnings: list[dict[str, Any]] | None = None,
) -> None:
    """Upsert one heartbeat row per component in its own transaction."""
    now = now_utc()
    rows = [
        {
            "instance_id": instance_id,
            "component": component,
            "role": role,
            "started_at": started_at,
            "last_seen_at": now,
            "startup_warnings": startup_warnings or [],
        }
        for component in components
    ]
    stmt = pg_insert(ServiceHeartbeat).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["instance_id", "component"],
        set_={
            "last_seen_at": stmt.excluded.last_seen_at,
            "started_at": stmt.excluded.started_at,
            "startup_warnings": stmt.excluded.startup_warnings,
        },
    )
    async with sm() as session:
        await session.execute(stmt)
        await session.commit()


async def record_job_run(
    sm: async_sessionmaker[AsyncSession],
    *,
    job_id: str,
    component: str,
    period_seconds: float,
    started_at: datetime,
    duration_ms: int,
    worker_id: str,
    error: BaseException | None,
) -> None:
    """Upsert the job's latest run; an error bumps consecutive_failures, a success resets it."""
    finished = now_utc()
    values: dict[str, Any] = {
        "job_id": job_id,
        "component": component,
        "period_seconds": int(period_seconds),
        "last_started_at": started_at,
        "last_finished_at": finished,
        "last_duration_ms": duration_ms,
        "last_worker_id": worker_id,
    }
    if error is None:
        values |= {"last_success_at": finished, "consecutive_failures": 0}
    else:
        values |= {
            "last_error_at": finished,
            "last_error_type": type(error).__name__[:128],
            "last_error": str(error)[:ERROR_MAX_LENGTH],
            "consecutive_failures": 1,
        }
    stmt = pg_insert(ScheduledJobRun).values(values)
    updates: dict[str, Any] = {k: stmt.excluded[k] for k in values if k != "job_id"}
    if error is not None:
        updates["consecutive_failures"] = ScheduledJobRun.consecutive_failures + 1
    async with sm() as session:
        await session.execute(stmt.on_conflict_do_update(index_elements=["job_id"], set_=updates))
        await session.commit()


def job_state(row: ScheduledJobRun | None, now: datetime) -> JobState:
    """failing: the last error is newer than the last success; overdue: nothing finished within two
    periods plus the slack."""
    if row is None or row.last_finished_at is None:
        return "never_ran"
    if row.last_error_at is not None and (
        row.last_success_at is None
        or ensure_utc(row.last_error_at) >= ensure_utc(row.last_success_at)
    ):
        return "failing"
    limit = timedelta(seconds=2 * row.period_seconds + JOB_OVERDUE_SLACK_SECONDS)
    if now - ensure_utc(row.last_finished_at) > limit:
        return "overdue"
    return "ok"


def heartbeat_alive(row: ServiceHeartbeat, now: datetime) -> bool:
    return (now - ensure_utc(row.last_seen_at)).total_seconds() <= HEARTBEAT_ALIVE_SECONDS


async def list_heartbeats(session: AsyncSession) -> list[ServiceHeartbeat]:
    return list(
        (
            await session.execute(
                select(ServiceHeartbeat).order_by(
                    ServiceHeartbeat.component, ServiceHeartbeat.instance_id
                )
            )
        ).scalars()
    )


async def list_job_runs(session: AsyncSession) -> dict[str, ScheduledJobRun]:
    """Latest run per job the code still has; rows of removed or renamed jobs are left out."""
    rows = (await session.execute(select(ScheduledJobRun))).scalars()
    return {r.job_id: r for r in rows if r.job_id in JOBS}


@dataclass(frozen=True)
class ComponentLiveness:
    alive: int
    last_seen_at: datetime | None


async def component_liveness(session: AsyncSession, now: datetime) -> dict[str, ComponentLiveness]:
    """Alive process count and latest heartbeat per component (the API under API_COMPONENT)."""
    cutoff = now - timedelta(seconds=HEARTBEAT_ALIVE_SECONDS)
    rows = (
        await session.execute(
            select(
                ServiceHeartbeat.component,
                func.count().filter(ServiceHeartbeat.last_seen_at >= cutoff),
                func.max(ServiceHeartbeat.last_seen_at),
            ).group_by(ServiceHeartbeat.component)
        )
    ).all()
    return {
        component: ComponentLiveness(alive=int(alive), last_seen_at=last_seen)
        for component, alive, last_seen in rows
    }
