# pyright: reportPrivateUsage=false
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import outbox
from app.core.metrics import OUTBOX_PENDING_OLDEST_AGE, OUTBOX_TASKS
from app.core.outbox import (
    OutboxTask,
    enqueue,
    process_one,
    reap_stuck_running,
    report_pending_metrics,
)
from app.core.timeutil import now_utc


async def test_enqueue_same_transaction_rollback(sm: async_sessionmaker[AsyncSession]):
    """Outbox tasks vanish with a rolled-back business transaction."""
    async with sm() as session:
        enqueue(session, "noop", {"k": 1})
        await session.rollback()
    async with sm() as session:
        count = len((await session.execute(select(OutboxTask))).scalars().all())
    assert count == 0


async def test_process_success(sm: async_sessionmaker[AsyncSession], monkeypatch):
    calls: list[dict] = []

    async def handler(_session: AsyncSession, task: OutboxTask) -> None:
        calls.append(task.payload)

    monkeypatch.setitem(outbox._registry, "t_ok", handler)

    async with sm() as session:
        enqueue(session, "t_ok", {"x": 42})
        await session.commit()

    assert await process_one(sm) is True
    assert calls == [{"x": 42}]

    async with sm() as session:
        task = (await session.execute(select(OutboxTask))).scalar_one()
        assert task.status == "done"


async def test_enqueue_carries_request_id_into_handler_context(
    sm: async_sessionmaker[AsyncSession], monkeypatch
):
    """enqueue writes request_id into the payload (_request_id); execution restores it into the log
    context and unbinds afterwards."""
    import structlog

    seen: list[object] = []

    async def handler(_session: AsyncSession, _task: OutboxTask) -> None:
        seen.append(structlog.contextvars.get_contextvars().get("request_id"))

    monkeypatch.setitem(outbox._registry, "t_rid", handler)
    structlog.contextvars.bind_contextvars(request_id="rid-test-1")
    try:
        async with sm() as session:
            task = enqueue(session, "t_rid", {"x": 1})
            assert task.payload["_request_id"] == "rid-test-1"
            await session.commit()
    finally:
        structlog.contextvars.unbind_contextvars("request_id")

    assert await process_one(sm) is True
    assert seen == ["rid-test-1"]
    assert structlog.contextvars.get_contextvars().get("request_id") is None


async def test_process_failure_retries_then_dead(sm: async_sessionmaker[AsyncSession], monkeypatch):
    async def bad_handler(_session: AsyncSession, _task: OutboxTask) -> None:
        raise RuntimeError("boom")

    monkeypatch.setitem(outbox._registry, "t_bad", bad_handler)
    monkeypatch.setattr(outbox, "DEFAULT_RETRY_POLICY", outbox.RetryPolicy(backoff_base_seconds=0))

    async with sm() as session:
        enqueue(session, "t_bad", {})
        await session.commit()

    for _ in range(outbox.MAX_RETRIES + 1):
        assert await process_one(sm) is True

    async with sm() as session:
        task = (await session.execute(select(OutboxTask))).scalar_one()
        assert task.status == "dead"
        assert task.retries == outbox.MAX_RETRIES + 1
        assert "boom" in (task.last_error or "")

    assert await process_one(sm) is False


async def test_backoff_schedule(sm: async_sessionmaker[AsyncSession], monkeypatch):
    async def bad_handler(_session: AsyncSession, _task: OutboxTask) -> None:
        raise RuntimeError("boom")

    monkeypatch.setitem(outbox._registry, "t_backoff", bad_handler)

    async with sm() as session:
        enqueue(session, "t_backoff", {})
        await session.commit()

    assert await process_one(sm) is True
    async with sm() as session:
        task = (await session.execute(select(OutboxTask))).scalar_one()
        assert task.status == "pending"
        assert task.retries == 1
        assert task.next_retry_at > now_utc()

    assert await process_one(sm) is False


async def test_reaper_requeues_stuck_running(sm: async_sessionmaker[AsyncSession]):
    async with sm() as session:
        task = OutboxTask(
            type="t_stuck",
            payload={},
            status="running",
            locked_by="dead-worker",
            locked_at=now_utc() - timedelta(minutes=30),
        )
        session.add(task)
        await session.commit()

    assert await reap_stuck_running(sm) == 1
    async with sm() as session:
        task = (await session.execute(select(OutboxTask))).scalar_one()
        assert task.status == "pending"
        assert task.locked_by is None
        assert task.retries == 1
        assert task.next_retry_at > now_utc()


async def test_reaper_dead_letter_after_budget_exhausted(sm: async_sessionmaker[AsyncSession]):
    """A crash-looping task goes dead once its retry budget is exhausted."""
    async with sm() as session:
        task = OutboxTask(
            type="t_stuck",
            payload={},
            status="running",
            retries=outbox.MAX_RETRIES,
            locked_by="dead-worker",
            locked_at=now_utc() - timedelta(minutes=30),
        )
        session.add(task)
        await session.commit()

    assert await reap_stuck_running(sm) == 1
    async with sm() as session:
        task = (await session.execute(select(OutboxTask))).scalar_one()
        assert task.status == "dead"
        assert task.retries == outbox.MAX_RETRIES + 1
        assert task.last_error is not None and "reaped" in task.last_error


class TestRetryPolicy:
    async def test_per_type_budget_overrides_default(self, sm):
        from app.core.outbox import DEFAULT_RETRY_POLICY, retry_policy_for

        assert retry_policy_for("no.such.task") is DEFAULT_RETRY_POLICY
        assert retry_policy_for("instance.converge").max_retries == 8

    async def test_storage_tasks_must_complete(self, sm):
        """A data disk that never gets its subvolume, a deleted disk or a released instance whose
        data stays in Ceph: these tasks have no state in which giving up is right."""
        from app.core.outbox import retry_policy_for

        for task_type in ("disk.provision", "disk.deprovision", "instance.disk_cleanup"):
            assert retry_policy_for(task_type).max_retries is None, task_type

    async def test_a_task_that_must_complete_never_goes_dead(self, sm, monkeypatch):
        """It keeps retrying at the capped backoff and is reported once it has failed
        STALLED_ATTEMPTS times; when the cause is gone the same task completes."""
        from prometheus_client import REGISTRY

        from app.core.outbox import STALLED_ATTEMPTS, RetryPolicy

        def stalled() -> float:
            labels = {"task_type": "t_must"}
            return REGISTRY.get_sample_value("superdl_outbox_stalled_total", labels) or 0.0

        broken = True

        async def handler(session, task) -> None:
            if broken:
                raise RuntimeError("storage down")

        policy = RetryPolicy(max_retries=None, backoff_base_seconds=30, backoff_max_seconds=120)
        monkeypatch.setitem(outbox._registry, "t_must", handler)
        monkeypatch.setitem(outbox._retry_policies, "t_must", policy)
        async with sm() as session:
            enqueue(session, "t_must", {})
            await session.commit()
        before = stalled()
        for attempt in range(1, STALLED_ATTEMPTS + 3):
            assert await outbox._process_one(sm) == "retry"
            async with sm() as session:
                task = (await session.execute(select(OutboxTask))).scalar_one()
                assert (task.status, task.retries) == ("pending", attempt)
                assert task.next_retry_at <= now_utc() + timedelta(seconds=121)
                task.next_retry_at = now_utc() - timedelta(seconds=1)
                await session.commit()
        assert stalled() - before == 3
        broken = False
        assert await outbox._process_one(sm) == "done"

    async def test_the_reaper_returns_a_task_that_must_complete(self, sm, monkeypatch):
        """A worker lost mid-run past any budget: the task still goes back to pending."""
        from app.core.outbox import RetryPolicy

        monkeypatch.setitem(outbox._retry_policies, "t_must", RetryPolicy(max_retries=None))
        async with sm() as session:
            session.add(
                OutboxTask(
                    type="t_must",
                    payload={},
                    status="running",
                    retries=50,
                    locked_by="dead-worker",
                    locked_at=now_utc() - timedelta(minutes=30),
                )
            )
            await session.commit()
        assert await reap_stuck_running(sm) == 1
        async with sm() as session:
            task = (await session.execute(select(OutboxTask))).scalar_one()
            assert (task.status, task.retries) == ("pending", 51)


class TestTaskTimeout:
    async def test_hung_handler_is_timed_out_and_retried(self, sm, monkeypatch):
        """A handler timeout backs off like a failure and does not block the queue head."""
        import asyncio

        from app.core import outbox as outbox_mod

        monkeypatch.setattr(outbox_mod, "TASK_TIMEOUT_SECONDS", 0.05)

        async def _hang(session, task):
            await asyncio.sleep(5)

        monkeypatch.setitem(outbox_mod._registry, "test.hang", _hang)

        async with sm() as session:
            enqueue(session, "test.hang", {})
            await session.commit()
        assert await process_one(sm) is True
        async with sm() as session:
            row = (
                await session.execute(select(OutboxTask).where(OutboxTask.type == "test.hang"))
            ).scalar_one()
        assert row.status == "pending"
        assert row.retries == 1
        assert "TimeoutError" in (row.last_error or "")


class TestClaimOrder:
    async def test_prefers_earliest_next_retry_at(
        self, sm: async_sessionmaker[AsyncSession], monkeypatch
    ):
        """Claims are ordered by (next_retry_at, id)."""
        calls: list[str] = []

        async def handler(_session: AsyncSession, task: OutboxTask) -> None:
            calls.append(task.payload["k"])

        monkeypatch.setitem(outbox._registry, "t_order", handler)

        async with sm() as session:
            session.add(OutboxTask(type="t_order", payload={"k": "late"}, next_retry_at=now_utc()))
            session.add(
                OutboxTask(
                    type="t_order",
                    payload={"k": "early"},
                    next_retry_at=now_utc() - timedelta(minutes=5),
                )
            )
            await session.commit()

        assert await process_one(sm) is True
        assert calls == ["early"]


class TestConcurrency:
    async def test_concurrent_workers_claim_distinct_tasks(
        self, sm: async_sessionmaker[AsyncSession], monkeypatch
    ):
        """Under SKIP LOCKED several claiming coroutines run different tasks concurrently."""
        import asyncio

        gate = asyncio.Barrier(3)
        started: list[str] = []

        async def gated_handler(_session: AsyncSession, task: OutboxTask) -> None:
            started.append(task.payload["k"])
            await gate.wait()

        monkeypatch.setitem(outbox._registry, "t_gated", gated_handler)

        async with sm() as session:
            enqueue(session, "t_gated", {"k": "a"})
            enqueue(session, "t_gated", {"k": "b"})
            await session.commit()

        r0, r1, _ = await asyncio.wait_for(
            asyncio.gather(process_one(sm, "w-0"), process_one(sm, "w-1"), gate.wait()),
            timeout=60,
        )
        assert (r0, r1) == (True, True)
        assert sorted(started) == ["a", "b"]

        async with sm() as session:
            rows = (await session.execute(select(OutboxTask))).scalars().all()
            assert {r.status for r in rows} == {"done"}


class TestTerminalWriteOwnership:
    async def test_ownership_lost_write_is_dropped(
        self, sm: async_sessionmaker[AsyncSession], monkeypatch
    ):
        """Reclaimed by the reaper mid-execution (lock changed hands) → the terminal write is
        abandoned."""
        from sqlalchemy import update

        async def handler(_session: AsyncSession, task: OutboxTask) -> None:
            async with sm() as s2:
                await s2.execute(
                    update(OutboxTask)
                    .where(OutboxTask.id == task.id)
                    .values(status="pending", locked_by=None, locked_at=None)
                )
                await s2.commit()

        monkeypatch.setitem(outbox._registry, "t_race", handler)

        async with sm() as session:
            enqueue(session, "t_race", {})
            await session.commit()

        assert await process_one(sm, "w-victim") is True
        async with sm() as session:
            row = (await session.execute(select(OutboxTask))).scalar_one()
            assert row.status == "pending"
            assert row.locked_by is None


class TestPendingMetrics:
    async def test_tracks_oldest_pending_age(self, sm: async_sessionmaker[AsyncSession]):
        """Backlog metric = age of the oldest pending task."""
        async with sm() as session:
            task = enqueue(session, "t_metric", {})
            await session.flush()
            await session.execute(
                update(OutboxTask)
                .where(OutboxTask.id == task.id)
                .values(created_at=now_utc() - timedelta(hours=2))
            )
            await session.commit()
        await report_pending_metrics(sm)
        assert OUTBOX_PENDING_OLDEST_AGE.labels(task_type="t_metric")._value.get() >= 7200
        assert OUTBOX_TASKS.labels(task_type="t_metric", status="pending")._value.get() == 1

    async def test_zero_when_no_pending(self, sm: async_sessionmaker[AsyncSession], monkeypatch):
        """A type with a handler and no rows reports zero: its gauge returns to zero once the
        queue drains instead of keeping the last value."""

        async def handler(_session: AsyncSession, _payload: dict) -> None:
            return None

        monkeypatch.setitem(outbox._registry, "t_drained", handler)
        OUTBOX_PENDING_OLDEST_AGE.labels(task_type="t_drained").set(999)
        OUTBOX_TASKS.labels(task_type="t_drained", status="pending").set(7)
        async with sm() as session:
            await session.execute(delete(OutboxTask))
            await session.commit()
        await report_pending_metrics(sm)
        assert OUTBOX_PENDING_OLDEST_AGE.labels(task_type="t_drained")._value.get() == 0
        assert OUTBOX_TASKS.labels(task_type="t_drained", status="pending")._value.get() == 0


class TestNotify:
    async def test_a_committed_task_reaches_the_listener(self, sm):
        """A worker waiting for work must hear of a task the moment its transaction commits, and
        not before; a rolled-back enqueue stays silent."""
        import asyncio
        import contextlib

        from app.core.outbox import enqueue, listen_for_tasks

        heard: asyncio.Queue[str] = asyncio.Queue()
        listener = asyncio.create_task(listen_for_tasks(heard.put_nowait))
        try:
            await asyncio.sleep(0.5)
            async with sm() as session:
                enqueue(session, "test.rolled_back", {})
                await session.flush()
                await session.rollback()
            async with sm() as session:
                enqueue(session, "test.committed", {})
                await session.flush()
                assert heard.empty()
                await session.commit()
            assert await asyncio.wait_for(heard.get(), timeout=5) == "test.committed"
            assert heard.empty()
        finally:
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener


class TestLogContext:
    async def test_a_running_task_logs_under_its_component(self, sm, monkeypatch):
        """The console narrows worker logs by component: a task's lines must carry the component
        that claims its type (in a process serving all of them too), and nothing after it."""
        import structlog

        from app.core import outbox
        from app.core.components import WorkerComponent

        seen: list[dict] = []

        async def handler(_session, _task) -> None:
            seen.append(dict(structlog.contextvars.get_contextvars()))

        monkeypatch.setitem(outbox._registry, "test.context", handler)
        monkeypatch.setitem(outbox._components, "test.context", WorkerComponent.NODE_MGR)
        async with sm() as session:
            outbox.enqueue(session, "test.context", {outbox.REQUEST_ID_KEY: "req-ctx"})
            await session.commit()
        assert await outbox.process_one(sm, "w-ctx", frozenset({"test.context"})) is True
        assert seen == [{"component": "node-mgr", "request_id": "req-ctx"}]
        assert "component" not in structlog.contextvars.get_contextvars()
