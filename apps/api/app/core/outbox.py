"""Transactional outbox: business writes commit together with enqueue(); the worker claims and runs
tasks, failures back off exponentially, exhausted retries go dead; a task type declared as one
that must complete never goes dead and keeps retrying.

Claiming has three stages: claim (FOR UPDATE SKIP LOCKED → running, commit) → run the handler
(own transaction, must be idempotent) → done / back to pending with backoff / dead. The reaper
reclaims timed-out tasks by locked_at, counting one failure and backing off or going dead.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

import structlog
from sqlalchemy import (
    CheckConstraint,
    Connection,
    CursorResult,
    Index,
    String,
    Text,
    event,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.core.components import WorkerComponent
from app.core.db import Base, get_engine
from app.core.errors import current_request_id
from app.core.logging import get_logger
from app.core.metrics import (
    OUTBOX_DEAD_TOTAL,
    OUTBOX_PENDING_OLDEST_AGE,
    OUTBOX_STALLED_TOTAL,
    OUTBOX_TASK_TIMEOUT_TOTAL,
    OUTBOX_TASKS,
)
from app.core.timeutil import ensure_utc, now_utc

logger = get_logger(__name__)

MAX_RETRIES = 5
#: Failed attempts after which a task that must complete is reported as stalled.
STALLED_ATTEMPTS = 8
BACKOFF_BASE_SECONDS = 10
BACKOFF_MAX_SECONDS = 600
TASK_TIMEOUT_SECONDS = 600.0
RUNNING_TIMEOUT = timedelta(seconds=2 * TASK_TIMEOUT_SECONDS)


@dataclass(frozen=True)
class RetryPolicy:
    """Retry budget, backoff and timeout of a task type; timeout_seconds None or 0 uses the global
    timeout. max_retries None marks a task that must complete: it never goes dead and keeps
    retrying at the capped backoff."""

    max_retries: int | None = MAX_RETRIES
    backoff_base_seconds: int = BACKOFF_BASE_SECONDS
    backoff_max_seconds: int = BACKOFF_MAX_SECONDS
    timeout_seconds: float | None = None


DEFAULT_RETRY_POLICY = RetryPolicy()
_retry_policies: dict[str, RetryPolicy] = {}


def retry_policy_for(task_type: str) -> RetryPolicy:
    return _retry_policies.get(task_type, DEFAULT_RETRY_POLICY)


def backoff_delay(policy: RetryPolicy, attempt: int) -> timedelta:
    """Exponential backoff (capped) after the attempt-th failure. Retries and running-reclamation
    share the formula."""
    return timedelta(
        seconds=min(
            policy.backoff_base_seconds * 2 ** min(attempt - 1, 32), policy.backoff_max_seconds
        )
    )


def _retries(policy: RetryPolicy, attempt: int) -> bool:
    """Whether the task goes back to pending after its attempt-th failure."""
    return policy.max_retries is None or attempt <= policy.max_retries


def _note_stalled(policy: RetryPolicy, task: "OutboxTask", attempt: int, error: str | None) -> None:
    """A task that must complete and keeps failing is reported from STALLED_ATTEMPTS on."""
    if policy.max_retries is None and attempt >= STALLED_ATTEMPTS:
        logger.error(
            "outbox_task_stalled",
            task_id=task.id,
            task_type=task.type,
            attempts=attempt,
            error=error,
        )
        OUTBOX_STALLED_TOTAL.labels(task_type=task.type).inc()


class OutboxTask(Base):
    __tablename__ = "outbox_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'done', 'dead', 'discarded')", name="status"
        ),
        Index("ix_outbox_tasks_status_next_retry_at_id", "status", "next_retry_at", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    retries: Mapped[int] = mapped_column(default=0)
    next_retry_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    locked_by: Mapped[str | None] = mapped_column(String(128))
    locked_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


#: Channel a commit that inserted a task notifies, with the task type as payload.
NOTIFY_CHANNEL = "superdl_outbox"
LISTEN_KEEPALIVE_SECONDS = 30.0
LISTEN_RETRY_SECONDS = 5.0


@event.listens_for(OutboxTask, "after_insert")
def _notify_inserted(_mapper: Any, connection: Connection, task: OutboxTask) -> None:
    """Same transaction as the insert: the notification is delivered when it commits."""
    connection.execute(
        text("SELECT pg_notify(:channel, :type)"), {"channel": NOTIFY_CHANNEL, "type": task.type}
    )


async def listen_for_tasks(on_task: Callable[[str], None]) -> None:
    """Runs until cancelled: on_task(type) for every task a transaction committed, on a connection
    of its own. A lost connection is re-established; callers keep polling as the fallback."""
    while True:
        try:
            async with get_engine().connect() as connection:
                raw = await connection.get_raw_connection()
                driver: Any = raw.driver_connection

                def notified(_conn: Any, _pid: int, _channel: str, payload: str) -> None:
                    on_task(payload)

                await driver.add_listener(NOTIFY_CHANNEL, notified)
                try:
                    while True:
                        await asyncio.sleep(LISTEN_KEEPALIVE_SECONDS)
                        await driver.fetchval("SELECT 1")
                finally:
                    await connection.invalidate()
        except Exception:
            logger.warning("outbox_listen_reconnecting", exc_info=True)
            await asyncio.sleep(LISTEN_RETRY_SECONDS)


Handler = Callable[[AsyncSession, "OutboxTask"], Awaitable[None]]

Outcome = Literal["done", "retry", "dead"]

_registry: dict[str, Handler] = {}
_components: dict[str, WorkerComponent] = {}

REQUEST_ID_KEY = "_request_id"


def outbox_handler(
    task_type: str, *, component: WorkerComponent, retry: RetryPolicy | None = None
) -> Callable[[Handler], Handler]:
    """Register an outbox task handler. The handler must be idempotent (at-least-once); component
    is the worker component that claims the type, retry overrides the type's retry budget."""

    def deco(fn: Handler) -> Handler:
        if task_type in _registry:
            raise RuntimeError(f"duplicate outbox handler: {task_type}")
        _registry[task_type] = fn
        _components[task_type] = component
        if retry is not None:
            _retry_policies[task_type] = retry
        return fn

    return deco


def component_of(task_type: str) -> WorkerComponent | None:
    """Component that claims the task type; None for a type without a handler."""
    return _components.get(task_type)


def task_types_for(component: WorkerComponent) -> frozenset[str] | None:
    """The component's claim set; ALL claims every type (None, no filter)."""
    if component is WorkerComponent.ALL:
        return None
    return frozenset(t for t, owner in _components.items() if owner is component)


def enqueue(
    session: AsyncSession,
    task_type: str,
    payload: dict[str, Any],
    *,
    delay_seconds: int = 0,
) -> OutboxTask:
    """Enqueue without commit (the caller puts it in the business transaction); request_id is stored
    with the payload; delay_seconds postpones the due time."""
    if REQUEST_ID_KEY not in payload and (request_id := current_request_id()):
        payload = {**payload, REQUEST_ID_KEY: request_id}
    task = OutboxTask(type=task_type, payload=payload)
    if delay_seconds > 0:
        task.next_retry_at = now_utc() + timedelta(seconds=delay_seconds)
    session.add(task)
    return task


async def _claim_one(
    session: AsyncSession, worker_id: str, task_types: frozenset[str] | None = None
) -> OutboxTask | None:
    """Claim and commit one task by due time and id; None means no type filter, an empty set claims
    nothing."""
    stmt = (
        select(OutboxTask)
        .where(OutboxTask.status == "pending", OutboxTask.next_retry_at <= now_utc())
        .order_by(OutboxTask.next_retry_at, OutboxTask.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if task_types is not None:
        stmt = stmt.where(OutboxTask.type.in_(sorted(task_types)))
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        return None
    row.status = "running"
    row.locked_by = worker_id
    row.locked_at = now_utc()
    await session.commit()
    return row


async def _process_one(
    sm: async_sessionmaker[AsyncSession],
    worker_id: str = "worker-0",
    task_types: frozenset[str] | None = None,
) -> Outcome | None:
    """Claim and run one task, returning the outcome; None when nothing is claimable."""
    async with sm() as session:
        task = await _claim_one(session, worker_id, task_types)
    if task is None:
        return None
    policy = retry_policy_for(task.type)
    attempt = task.retries + 1
    will_retry = _retries(policy, attempt)
    error = await _run_handler(sm, task, policy, attempt=attempt, will_retry=will_retry)
    outcome: Outcome = "done" if error is None else ("retry" if will_retry else "dead")
    if outcome == "done":
        new_values: dict[str, Any] = {"status": "done"}
    elif outcome == "retry":
        new_values = {
            "status": "pending",
            "retries": attempt,
            "next_retry_at": now_utc() + backoff_delay(policy, attempt),
            "last_error": error,
        }
    else:
        new_values = {"status": "dead", "retries": attempt, "last_error": error}

    async with sm() as session:
        result = cast(
            CursorResult[Any],
            await session.execute(
                update(OutboxTask)
                .where(
                    OutboxTask.id == task.id,
                    OutboxTask.status == "running",
                    OutboxTask.locked_by == worker_id,
                )
                .values(**new_values)
            ),
        )
        await session.commit()
    if result.rowcount == 0:
        logger.warning(
            "outbox_task_ownership_lost", task_id=task.id, task_type=task.type, worker_id=worker_id
        )
    elif outcome == "dead":
        logger.error("outbox_task_dead", task_id=task.id, task_type=task.type, error=error)
        OUTBOX_DEAD_TOTAL.labels(task_type=task.type).inc()
    elif outcome == "retry":
        _note_stalled(policy, task, attempt, error)
    return outcome


async def _run_handler(
    sm: async_sessionmaker[AsyncSession],
    task: OutboxTask,
    policy: RetryPolicy,
    *,
    attempt: int,
    will_retry: bool,
) -> str | None:
    """Run the handler in its own transaction, committing on success; returns an error summary or
    None.

    Applies the coroutine timeout and binds the type's component and the payload's request_id to
    the log context.
    """
    timeout = policy.timeout_seconds or TASK_TIMEOUT_SECONDS
    request_id = task.payload.get(REQUEST_ID_KEY)
    try:
        handler = _registry.get(task.type)
        if handler is None:
            raise RuntimeError(f"no handler for outbox task type: {task.type}")
        context: dict[str, str] = {}
        if (owner := _components.get(task.type)) is not None:
            context["component"] = owner.value
        if request_id:
            context["request_id"] = str(request_id)
        with structlog.contextvars.bound_contextvars(**context):
            async with sm() as session:
                await asyncio.wait_for(handler(session, task), timeout=timeout)
                await session.commit()
    except TimeoutError:
        error = f"TimeoutError: handler exceeded {timeout:.0f}s"
        OUTBOX_TASK_TIMEOUT_TOTAL.labels(task_type=task.type).inc()
        _log_failure("outbox_task_timeout", task, policy, attempt, will_retry, error)
        return error
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        _log_failure("outbox_task", task, policy, attempt, will_retry, error)
        return error
    return None


def _log_failure(
    event: str, task: OutboxTask, policy: RetryPolicy, attempt: int, will_retry: bool, error: str
) -> None:
    if will_retry:
        logger.warning(
            f"{event}_retry",
            task_id=task.id,
            task_type=task.type,
            attempt=attempt,
            max_retries=policy.max_retries,
            error=error,
        )
    elif event == "outbox_task_timeout":
        logger.error(event, task_id=task.id, task_type=task.type, error=error)
    else:
        logger.exception("outbox_task_failed", task_id=task.id, task_type=task.type)


async def process_one(
    sm: async_sessionmaker[AsyncSession],
    worker_id: str = "worker-0",
    task_types: frozenset[str] | None = None,
) -> bool:
    """Claim and run one task. Returns whether a task was processed."""
    return await _process_one(sm, worker_id, task_types) is not None


def running_timeout(task_type: str) -> timedelta:
    """How long a task may stay claimed before the reaper revives it: twice its handler timeout,
    never below RUNNING_TIMEOUT."""
    policy = retry_policy_for(task_type)
    return max(RUNNING_TIMEOUT, timedelta(seconds=2 * (policy.timeout_seconds or 0)))


async def reap_stuck_running(sm: async_sessionmaker[AsyncSession]) -> int:
    """Return timed-out running tasks to pending (scheduled job); a revival counts one failure, an
    exhausted budget goes dead."""
    now = now_utc()
    async with sm() as session:
        candidates = list(
            (
                await session.execute(
                    select(OutboxTask)
                    .where(
                        OutboxTask.status == "running",
                        OutboxTask.locked_at < now - RUNNING_TIMEOUT,
                    )
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
        rows = [
            t
            for t in candidates
            if t.locked_at is not None and ensure_utc(t.locked_at) < now - running_timeout(t.type)
        ]
        for task in rows:
            policy = retry_policy_for(task.type)
            attempt = task.retries + 1
            if _retries(policy, attempt):
                task.status = "pending"
                task.retries = attempt
                task.next_retry_at = now_utc() + backoff_delay(policy, attempt)
                task.last_error = "reaped: running timeout (worker lost)"
                _note_stalled(policy, task, attempt, task.last_error)
            else:
                task.status = "dead"
                task.retries = attempt
                task.last_error = "reaped: running timeout (worker lost)"
                OUTBOX_DEAD_TOTAL.labels(task_type=task.type).inc()
            task.locked_by = None
            task.locked_at = None
        await session.commit()
        if rows:
            logger.warning("outbox_reaped_stuck_tasks", count=len(rows))
        return len(rows)


@dataclass(frozen=True)
class TaskTypeStats:
    """Queue level of one task type. retrying = pending rows that already failed at least once."""

    type: str
    pending: int = 0
    retrying: int = 0
    running: int = 0
    dead: int = 0
    oldest_pending_age_seconds: float = 0.0


def registered_task_types() -> frozenset[str]:
    """Task types with a handler registered in this process."""
    return frozenset(_registry)


async def task_type_stats(session: AsyncSession) -> dict[str, TaskTypeStats]:
    """Pending / retrying / running / dead counts and the oldest pending age per task type, one
    grouped query; types without live rows are absent."""
    now = now_utc()
    rows = (
        await session.execute(
            select(
                OutboxTask.type,
                func.count().filter(OutboxTask.status == "pending"),
                func.count().filter(OutboxTask.status == "pending", OutboxTask.retries > 0),
                func.count().filter(OutboxTask.status == "running"),
                func.count().filter(OutboxTask.status == "dead"),
                func.min(OutboxTask.created_at).filter(OutboxTask.status == "pending"),
            )
            .where(OutboxTask.status.in_(("pending", "running", "dead")))
            .group_by(OutboxTask.type)
        )
    ).all()
    out: dict[str, TaskTypeStats] = {}
    for task_type, pending, retrying, running, dead, oldest_raw in rows:
        oldest = cast("datetime | None", oldest_raw)
        age = 0.0 if oldest is None else max((now - ensure_utc(oldest)).total_seconds(), 0.0)
        out[task_type] = TaskTypeStats(
            type=task_type,
            pending=int(pending),
            retrying=int(retrying),
            running=int(running),
            dead=int(dead),
            oldest_pending_age_seconds=age,
        )
    return out


async def report_pending_metrics(sm: async_sessionmaker[AsyncSession]) -> None:
    """Report queue levels and the oldest pending age per task type; types with a handler but no
    rows report 0."""
    async with sm() as session:
        stats = await task_type_stats(session)
    for task_type in sorted(registered_task_types() | stats.keys()):
        row = stats.get(task_type, TaskTypeStats(type=task_type))
        OUTBOX_PENDING_OLDEST_AGE.labels(task_type=task_type).set(row.oldest_pending_age_seconds)
        OUTBOX_TASKS.labels(task_type=task_type, status="pending").set(row.pending)
        OUTBOX_TASKS.labels(task_type=task_type, status="running").set(row.running)
        OUTBOX_TASKS.labels(task_type=task_type, status="dead").set(row.dead)


ErrorKind = Literal["timeout", "worker_lost", "no_handler", "exception"]


@dataclass(frozen=True)
class TaskError:
    kind: ErrorKind
    error_type: str | None
    summary: str


def parse_task_error(last_error: str | None) -> TaskError | None:
    """Classify last_error as written by the worker: handler timeout, reaped (worker lost),
    missing handler, or an exception rendered as `Type: message`."""
    if not last_error:
        return None
    text = last_error.strip()
    if text.startswith("reaped:"):
        return TaskError("worker_lost", None, text.removeprefix("reaped:").strip()[:200])
    if text.startswith("TimeoutError: handler exceeded"):
        return TaskError("timeout", "TimeoutError", text.removeprefix("TimeoutError:").strip())
    head, sep, tail = text.partition(": ")
    error_type = head if sep and head.isidentifier() else None
    summary = (tail if error_type else text).splitlines()[0][:200] if text else ""
    if error_type == "RuntimeError" and summary.startswith("no handler for outbox task type"):
        return TaskError("no_handler", error_type, summary)
    return TaskError("exception", error_type, summary)
