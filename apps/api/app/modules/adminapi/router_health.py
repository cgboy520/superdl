"""Admin routes (platform status / state history / worker processes / queue levels / runtime
logs / monitoring panels)."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request

from app.core.audit import mark_audited_read
from app.core.db import DbSession
from app.core.outbox import TaskTypeStats, registered_task_types, task_type_stats
from app.core.params import Cursor, Limit
from app.core.ratelimit import check_rate_limit
from app.core.timeutil import now_utc
from app.core.workerstate import (
    API_COMPONENT,
    ROLE_API,
    ROLE_WORKER,
    heartbeat_alive,
    job_state,
    list_heartbeats,
    list_job_runs,
)
from app.modules.adminapi import logs as admin_logs
from app.modules.adminapi.deps import CurrentAdmin, require_roles
from app.modules.adminapi.schemas import (
    LogsOut,
    OutboxSummaryOut,
    OutboxTotalsOut,
    OutboxTypeOut,
    ScheduledJobOut,
    WorkerComponentOut,
    WorkerInstanceOut,
    WorkersOut,
)
from app.modules.health import service as health_service
from app.modules.health.schemas import HealthHistoryOut, HealthOut
from app.modules.metering import service as metering_service
from app.modules.metering.schemas import MonitoringPanelOut
from app.modules.nodes import service as nodes_service
from app.modules.orchestrator import service as orchestrator_service
from app.workers.components import SPLIT_COMPONENTS, TASK_COMPONENT

router = APIRouter(tags=["admin"])

#: OutboxBacklogStale
QUEUE_STUCK_SECONDS = 600


@router.get("/health", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_health(session: DbSession) -> HealthOut:
    """Platform verdict: six journeys, the cluster components and the background processes, read
    from the snapshot the health sweep stores every minute. A missing or stale snapshot reads
    unknown."""
    return await health_service.read_health(session)


@router.get("/health/history", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_health_history(
    session: DbSession,
    check: str | None = Query(default=None, max_length=64),
    journey: str | None = Query(default=None, max_length=32),
    since: datetime | None = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> HealthHistoryOut:
    """State changes of the checks, newest first."""
    return await health_service.read_history(
        session, check=check, journey=journey, since=since, cursor=cursor, limit=limit
    )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@router.get("/workers", dependencies=[require_roles("ops", "readonly")])
async def admin_workers(session: DbSession) -> WorkersOut:
    """The API and each worker component with their processes, and the latest run of every
    scheduled job that ran at least once."""
    now = now_utc()
    rows = await list_heartbeats(session)
    components: list[WorkerComponentOut] = []
    for name in (API_COMPONENT, *(c.value for c in SPLIT_COMPONENTS)):
        mine = [r for r in rows if r.component == name]
        alive = sum(1 for r in mine if heartbeat_alive(r, now))
        components.append(
            WorkerComponentOut(
                component=name,
                role=ROLE_API if name == API_COMPONENT else ROLE_WORKER,
                alive=alive,
                state="ok" if alive else ("down" if mine else "never_seen"),
                last_seen_at=_iso(max((r.last_seen_at for r in mine), default=None)),
                instances=[
                    WorkerInstanceOut(
                        instance_id=r.instance_id,
                        started_at=r.started_at.isoformat(),
                        last_seen_at=r.last_seen_at.isoformat(),
                        alive=heartbeat_alive(r, now),
                        startup_warnings=list(r.startup_warnings or []),
                    )
                    for r in mine
                ],
            )
        )
    jobs = [
        ScheduledJobOut(
            job_id=run.job_id,
            component=run.component,
            period_seconds=run.period_seconds,
            state=job_state(run, now),
            last_started_at=_iso(run.last_started_at),
            last_finished_at=_iso(run.last_finished_at),
            last_success_at=_iso(run.last_success_at),
            last_error_at=_iso(run.last_error_at),
            last_error_type=run.last_error_type,
            last_error=run.last_error,
            last_duration_ms=run.last_duration_ms,
            consecutive_failures=run.consecutive_failures,
        )
        for _job_id, run in sorted((await list_job_runs(session)).items())
    ]
    return WorkersOut(components=components, jobs=jobs)


def _queue_state(stats: TaskTypeStats) -> str:
    if stats.dead > 0:
        return "dead"
    return "stuck" if stats.oldest_pending_age_seconds > QUEUE_STUCK_SECONDS else "ok"


@router.get("/outbox/summary", dependencies=[require_roles("ops", "readonly")])
async def admin_outbox_summary(session: DbSession) -> OutboxSummaryOut:
    """Queue level per task type: waiting, retrying, running, failed for good, and how long the
    oldest has waited."""
    stats = await task_type_stats(session)
    types = sorted(set(TASK_COMPONENT) | registered_task_types() | stats.keys())
    rows = [stats.get(t, TaskTypeStats(type=t)) for t in types]
    return OutboxSummaryOut(
        generated_at=now_utc().isoformat(),
        totals=OutboxTotalsOut(
            pending=sum(r.pending for r in rows),
            running=sum(r.running for r in rows),
            dead=sum(r.dead for r in rows),
        ),
        types=[
            OutboxTypeOut(
                type=r.type,
                component=TASK_COMPONENT.get(r.type),
                pending=r.pending,
                retrying=r.retrying,
                running=r.running,
                dead=r.dead,
                oldest_pending_age_seconds=r.oldest_pending_age_seconds,
                state=_queue_state(r),  # type: ignore[arg-type]
            )
            for r in rows
        ],
    )


LOGS_PER_MINUTE = 60
INSTANCE_LOGS_PER_HOUR = 30


@router.get("/logs", dependencies=[require_roles("ops", "readonly")])
async def admin_runtime_logs(
    admin: CurrentAdmin,
    source: admin_logs.LogSource = "api",
    component: str | None = Query(default=None, max_length=16),
    level: admin_logs.LogLevel | None = None,
    q: str | None = Query(default=None, max_length=admin_logs.Q_MAX_LENGTH),
    request_id: str | None = Query(default=None, max_length=64),
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=admin_logs.DEFAULT_LIMIT, ge=1, le=admin_logs.MAX_LIMIT),
    cursor: str | None = Query(default=None, max_length=32),
) -> LogsOut:
    """Runtime logs of the platform: API, task processes (optionally one component), the gateway
    or cluster events. One call spans at most 24 hours (7 days with a request id) and 500 lines;
    60 calls a minute per admin."""
    await check_rate_limit(
        f"admin-logs:{admin.id}", max_attempts=LOGS_PER_MINUTE, window_seconds=60.0
    )
    query = admin_logs.build_platform_query(
        source=source,
        component=component,
        level=level,
        q=q,
        request_id=request_id,
        since=since,
        until=until,
        limit=limit,
        now=now_utc(),
    )
    return LogsOut.model_validate(await admin_logs.run(query, cursor=cursor))


@router.get("/instances/{uuid}/logs", dependencies=[require_roles("ops")])
async def admin_instance_logs(
    uuid: str,
    admin: CurrentAdmin,
    session: DbSession,
    request: Request,
    q: str | None = Query(default=None, max_length=admin_logs.Q_MAX_LENGTH),
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=admin_logs.DEFAULT_LIMIT, ge=1, le=admin_logs.MAX_LIMIT),
    cursor: str | None = Query(default=None, max_length=32),
) -> LogsOut:
    """Output of one tenant instance. Every call writes an operation record; 30 calls an hour per
    admin. The content is the tenant's own and is not masked beyond bearer tokens and private
    keys."""
    await check_rate_limit(
        f"admin-instance-logs:{admin.id}",
        max_attempts=INSTANCE_LOGS_PER_HOUR,
        window_seconds=3600.0,
    )
    instance = await orchestrator_service.admin_get_instance(session, uuid)
    mark_audited_read(request, f"instance:{instance.uuid}", detail={"action": "view_logs"})
    query = admin_logs.build_instance_query(
        namespace=instance.k8s_namespace,
        pod=instance.uuid,
        q=q,
        since=since,
        until=until,
        limit=limit,
        now=now_utc(),
    )
    return LogsOut.model_validate(await admin_logs.run(query, cursor=cursor))


@router.get(
    "/monitoring/panels/{panel}", dependencies=[require_roles("ops", "finance", "readonly")]
)
async def admin_monitoring_panel(
    panel: str,
    session: DbSession,
    range_key: Literal["1h", "6h", "24h", "7d"] = Query(default="24h", alias="range"),
) -> MonitoringPanelOut:
    """One chart of the monitoring page from the fixed panel catalogue; unknown panel → 404. Panels
    grouped by type fold per-node series through each node's type."""
    tier_by_node = await nodes_service.tier_by_node(session)
    return await metering_service.monitoring_panel(panel, range_key, tier_by_node=tier_by_node)
