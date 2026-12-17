"""worker entry point: outbox loop + APScheduler scheduled jobs (list in workers/jobs.py)."""

import asyncio
import contextlib
import hashlib
import os
import signal
import socket
import socketserver
import threading
import time
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from prometheus_client import make_wsgi_app

from app.core.components import (
    WorkerComponent,
    current_component,
    served_components,
)
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.http import bearer_matches
from app.core.locks import Leadership, drop_stale_gauges
from app.core.logging import get_logger, setup_logging
from app.core.metrics import WORKER_HEARTBEAT_TS
from app.core.outbox import listen_for_tasks, process_one, task_types_for
from app.core.platform_config import CLOUD_PROVIDER_KEYS, assert_env_layer
from app.core.timeutil import now_utc
from app.core.workerstate import ROLE_WORKER, record_job_run, write_heartbeats
from app.modules.billing.service import assert_billing_identity
from app.wiring import wire_modules
from app.workers.jobs import scheduled_jobs_for
from app.workers.watch import watch_instance_pods, watch_nodes

logger = get_logger(__name__)

#: Fallback when no notification arrives: delayed tasks and retries become due on the clock.
POLL_INTERVAL_SECONDS = 5.0
HEARTBEAT_INTERVAL_SECONDS = 10.0
#: The database heartbeat row is written every Nth tick of the heartbeat loop.
DB_HEARTBEAT_EVERY = 3
OUTBOX_CONCURRENCY = get_settings().worker_outbox_concurrency

MAX_WORKER_ID_LEN = 120


def make_worker_id() -> str:
    """hostname-pid identifier of at most MAX_WORKER_ID_LEN; an over-long hostname is truncated and
    suffixed with a hash."""
    hostname = socket.gethostname()
    pid = str(os.getpid())
    budget = MAX_WORKER_ID_LEN - len(pid) - 1
    if len(hostname) <= budget:
        return f"{hostname}-{pid}"
    digest = hashlib.sha256(hostname.encode()).hexdigest()[:8]
    return f"{hostname[: budget - 9]}-{digest}-{pid}"


HEARTBEAT_FILE = Path(get_settings().worker_heartbeat or "/tmp/superdl-worker-heartbeat")

METRICS_PORT = get_settings().worker_metrics_port

_stop = asyncio.Event()


def _touch_heartbeat(components: tuple[str, ...]) -> None:
    now = now_utc()
    for component in components:
        WORKER_HEARTBEAT_TS.labels(component=component).set(now.timestamp())
    with contextlib.suppress(OSError):
        HEARTBEAT_FILE.write_text(now.isoformat())


async def _db_heartbeat(worker_id: str, components: tuple[str, ...], started_at: Any) -> None:
    """Write the heartbeat rows; the file and metric heartbeat never depend on the database."""
    try:
        await write_heartbeats(
            get_sessionmaker(),
            instance_id=worker_id,
            role=ROLE_WORKER,
            components=components,
            started_at=started_at,
        )
    except Exception:
        logger.warning("worker_db_heartbeat_failed", worker_id=worker_id)


async def heartbeat_loop(worker_id: str = "", components: tuple[str, ...] = ()) -> None:
    """Independent heartbeat: only proves the event loop is alive, unrelated to task duration."""
    started_at = now_utc()
    tick = 0
    while not _stop.is_set():
        _touch_heartbeat(components)
        if worker_id and tick % DB_HEARTBEAT_EVERY == 0:
            await _db_heartbeat(worker_id, components, started_at)
        tick += 1
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(_stop.wait(), timeout=HEARTBEAT_INTERVAL_SECONDS)


async def _idle(wake: asyncio.Event) -> None:
    """Wait for a task notification, the stop signal or the polling interval."""
    waits = [asyncio.ensure_future(wake.wait()), asyncio.ensure_future(_stop.wait())]
    try:
        await asyncio.wait(
            waits, timeout=POLL_INTERVAL_SECONDS, return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        for wait in waits:
            wait.cancel()
    wake.clear()


async def outbox_loop(worker_id: str, task_types: frozenset[str] | None = None) -> None:
    """Process the outbox concurrently; task_types None = no filter, an empty set claims nothing.
    A committed task of a served type wakes the lanes at once."""
    sm = get_sessionmaker()
    logger.info(
        "outbox_worker_started",
        worker_id=worker_id,
        concurrency=OUTBOX_CONCURRENCY,
        task_types=sorted(task_types) if task_types is not None else "all",
    )
    wake = asyncio.Event()

    def on_task(task_type: str) -> None:
        if task_types is None or task_type in task_types:
            wake.set()

    async def claim_loop(lane: int) -> None:
        lane_id = f"{worker_id}-{lane}"
        while not _stop.is_set():
            try:
                processed = await process_one(sm, lane_id, task_types)
            except Exception:
                logger.exception("outbox_loop_error")
                processed = False
            if not processed and not _stop.is_set():
                await _idle(wake)

    listener = asyncio.create_task(listen_for_tasks(on_task))
    try:
        await asyncio.gather(*(claim_loop(i) for i in range(OUTBOX_CONCURRENCY)))
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener


def _metrics_wsgi_app(token: str | None) -> Callable[..., Any]:
    """Prometheus WSGI app; with a configured token the matching Bearer credential is required."""
    inner = make_wsgi_app()

    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Any:
        if token and not bearer_matches(environ.get("HTTP_AUTHORIZATION"), token):
            start_response(
                "401 Unauthorized",
                [("Content-Type", "text/plain"), ("WWW-Authenticate", "Bearer")],
            )
            return [b"unauthorized"]
        return inner(environ, start_response)

    return app


def _start_metrics_server(port: int, token: str | None) -> None:
    """Listen on every IPv4 interface in a daemon thread; Bearer check enabled when a token is
    configured."""

    class _QuietHandler(WSGIRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: ARG002
            return

    class _ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
        daemon_threads = True

    httpd = _ThreadingWSGIServer(("0.0.0.0", port), _QuietHandler)
    httpd.set_app(_metrics_wsgi_app(token))
    threading.Thread(target=httpd.serve_forever, daemon=True, name="metrics-httpd").start()


def _timed_job(
    job_id: str,
    fn: Callable[..., Awaitable[Any]],
    period_seconds: float,
    *,
    component: str = "",
    worker_id: str = "",
    leads: Callable[[], Awaitable[bool]] | None = None,
) -> Callable[..., Awaitable[Any]]:
    """Wrap with the leadership check, the job's component in the log context, duration
    observation and the run record: a process that does not lead the component skips the round
    and stops exporting the job's gauges; one round above 80 % of the period logs a warning; the
    outcome is stored in scheduled_job_runs and the exception re-raised."""

    context = {"component": component} if component else {}

    async def wrapped(*args: Any) -> Any:
        if leads is not None and not await leads():
            drop_stale_gauges(job_id)
            return None
        started = time.monotonic()
        started_at = now_utc()
        error: BaseException | None = None
        try:
            with structlog.contextvars.bound_contextvars(**context):
                return await fn(*args)
        except Exception as exc:
            error = exc
            raise
        finally:
            elapsed = time.monotonic() - started
            if elapsed > 0.8 * period_seconds:
                logger.warning(
                    "scheduled_tick_slow",
                    job=job_id,
                    elapsed_seconds=round(elapsed, 1),
                    period_seconds=period_seconds,
                )
            if component:
                await _record_run(job_id, component, period_seconds, started_at, elapsed, error)

    async def _record_run(
        job_id: str,
        component: str,
        period_seconds: float,
        started_at: Any,
        elapsed: float,
        error: BaseException | None,
    ) -> None:
        try:
            await record_job_run(
                get_sessionmaker(),
                job_id=job_id,
                component=component,
                period_seconds=period_seconds,
                started_at=started_at,
                duration_ms=int(elapsed * 1000),
                worker_id=worker_id,
                error=error,
            )
        except Exception:
            logger.warning("scheduled_job_run_record_failed", job=job_id)

    return wrapped


def register_scheduled_jobs(
    scheduler: AsyncIOScheduler, worker_id: str = "", leadership: Leadership | None = None
) -> None:
    """Register the current component's scheduled jobs; with a leadership each runs only while
    this process leads the job's component."""
    sm = get_sessionmaker()
    for job in scheduled_jobs_for(current_component()):
        kwargs: dict[str, Any] = {
            **job.trigger,
            "args": [sm],
            "id": job.id,
            "coalesce": job.coalesce,
        }
        if job.max_instances is not None:
            kwargs["max_instances"] = job.max_instances
        if job.misfire_grace_time is not None:
            kwargs["misfire_grace_time"] = job.misfire_grace_time
        if job.run_immediately:
            kwargs["next_run_time"] = now_utc()
        scheduler.add_job(
            _timed_job(
                job.id,
                job.fn,
                job.period_seconds,
                component=job.component.value,
                worker_id=worker_id,
                leads=partial(leadership.confirm, job.component) if leadership else None,
            ),
            **kwargs,
        )


async def main() -> None:
    setup_logging()
    wire_modules()
    settings = get_settings()
    if "cloud" in settings.secret_domains():
        assert_env_layer(settings.environment, CLOUD_PROVIDER_KEYS)
    async with get_sessionmaker()() as session:
        await assert_billing_identity(session)
    worker_id = make_worker_id()
    component = current_component()
    structlog.contextvars.bind_contextvars(component=component.value)
    logger.info("worker_component_resolved")

    _start_metrics_server(METRICS_PORT, get_settings().metrics_token)
    logger.info("worker_metrics_listening", port=METRICS_PORT)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):  # pragma: no cover
            loop.add_signal_handler(sig, _stop.set)

    components = served_components(component)
    leadership = Leadership(tuple(WorkerComponent(name) for name in components))
    await leadership.campaign()
    scheduler = AsyncIOScheduler(timezone="UTC")
    register_scheduled_jobs(scheduler, worker_id, leadership)
    scheduler.start()
    _touch_heartbeat(components)
    background = [
        asyncio.create_task(heartbeat_loop(worker_id, components)),
        asyncio.create_task(leadership.run()),
    ]
    if WorkerComponent.CLUSTER.value in components:
        leads = partial(leadership.confirm, WorkerComponent.CLUSTER)
        background.append(asyncio.create_task(watch_instance_pods(get_sessionmaker(), leads)))
        background.append(asyncio.create_task(watch_nodes(get_sessionmaker(), leads)))
    try:
        await outbox_loop(worker_id, task_types_for(component))
    finally:
        _stop.set()
        for task in background:
            task.cancel()
        for task in background:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        scheduler.shutdown(wait=False)
        logger.info("worker_shutdown_complete", worker_id=worker_id)


if __name__ == "__main__":
    asyncio.run(main())
