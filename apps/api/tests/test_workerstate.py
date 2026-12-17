"""Process heartbeats, scheduled job run records, per-type queue levels and the failed-task
summary behind the admin status page."""

# pyright: reportPrivateUsage=false

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core import outbox
from app.core.components import SPLIT_COMPONENTS, WorkerComponent, served_components
from app.core.outbox import OutboxTask, enqueue, parse_task_error, process_one
from app.core.timeutil import now_utc
from app.core.workerstate import (
    ScheduledJobRun,
    ServiceHeartbeat,
    component_liveness,
    list_job_runs,
    record_job_run,
    write_heartbeats,
)
from app.modules.adminapi.router_ops import dead_task_out
from app.workers import main as workers_main
from tests.helpers import admin_headers


async def _job_row(sm, job_id: str) -> ScheduledJobRun:
    async with sm() as session:
        row = await session.get(ScheduledJobRun, job_id)
        assert row is not None
        return row


class TestJobRuns:
    async def test_wrapper_records_the_failure_and_still_raises(self, sm, monkeypatch):
        """The scheduler must keep seeing the exception (its own error log and metrics depend on
        it) while the run record names the error."""
        monkeypatch.setattr(workers_main, "get_sessionmaker", lambda: sm)
        calls = {"n": 0}

        async def flaky(_sm) -> int:
            calls["n"] += 1
            if calls["n"] <= 2:
                raise ValueError("ledger row missing " + "x" * 600)
            return 7

        job = workers_main._timed_job("t_job", flaky, 60.0, component="core", worker_id="w-1")
        for expected in (1, 2):
            with pytest.raises(ValueError, match="ledger row missing"):
                await job(sm)
            row = await _job_row(sm, "t_job")
            assert row.consecutive_failures == expected
            assert row.last_error_type == "ValueError" and row.last_success_at is None
            assert row.last_error is not None and len(row.last_error) == 500

        assert await job(sm) == 7
        row = await _job_row(sm, "t_job")
        assert row.consecutive_failures == 0 and row.last_success_at is not None
        assert (row.component, row.period_seconds, row.last_worker_id) == ("core", 60, "w-1")
        assert row.last_error_type == "ValueError", "the last error stays readable after recovery"

    async def test_a_job_logs_under_its_component(self, sm):
        """A process serving every component runs each job under the job's own component, so the
        console's component filter finds its lines."""
        import structlog

        seen: list[dict] = []

        async def job() -> None:
            seen.append(dict(structlog.contextvars.get_contextvars()))

        await workers_main._timed_job("reconciler", job, 30, component="tenant-mgr")()
        assert seen == [{"component": "tenant-mgr"}]
        assert "component" not in structlog.contextvars.get_contextvars()

    async def test_record_failure_does_not_break_the_job(self, sm, monkeypatch):
        """A database that refuses the run record must not turn a good run into a failed one."""

        async def boom(*_args, **_kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(workers_main, "record_job_run", boom)

        async def fine(_sm) -> str:
            return "ok"

        job = workers_main._timed_job("t_ok", fine, 60.0, component="core", worker_id="w-1")
        assert await job(sm) == "ok"

    async def test_success_after_error_keeps_error_fields_and_resets_the_count(self, sm):
        started = now_utc()
        common = {
            "job_id": "t_direct",
            "component": "core",
            "period_seconds": 30.0,
            "started_at": started,
            "duration_ms": 12,
            "worker_id": "w-9",
        }
        await record_job_run(sm, **common, error=TimeoutError("slow"))
        await record_job_run(sm, **common, error=None)
        row = await _job_row(sm, "t_direct")
        assert (row.consecutive_failures, row.last_error_type) == (0, "TimeoutError")
        assert row.last_success_at is not None and row.last_error_at is not None
        assert row.last_success_at >= row.last_error_at

    async def test_runs_of_jobs_the_code_no_longer_has_are_not_listed(self, sm):
        """A renamed or removed job stops running; a failure lists it as overdue for good."""
        common = {
            "component": "core",
            "period_seconds": 30.0,
            "started_at": now_utc(),
            "duration_ms": 1,
            "worker_id": "w-1",
            "error": None,
        }
        await record_job_run(sm, job_id="outbox_reaper", **common)
        await record_job_run(sm, job_id="job_of_an_older_release", **common)
        async with sm() as session:
            assert set(await list_job_runs(session)) == {"outbox_reaper"}


class TestHeartbeats:
    def test_all_in_one_worker_answers_for_every_component(self):
        """A single-process deployment must not read as five missing workers."""
        assert served_components(WorkerComponent.ALL) == tuple(c.value for c in SPLIT_COMPONENTS)
        assert served_components(WorkerComponent.CORE) == ("core",)

    async def test_database_failure_never_reaches_the_heartbeat_loop(self, monkeypatch):
        """The liveness probe file and metric must keep ticking while the database is away."""

        async def boom(*_args, **_kwargs):
            raise ConnectionError("db down")

        monkeypatch.setattr(workers_main, "write_heartbeats", boom)
        await workers_main._db_heartbeat("w-1", ("core",), now_utc())

    async def test_liveness_counts_fresh_rows_per_component(self, sm):
        now = now_utc()
        await write_heartbeats(
            sm, instance_id="w-1", role="worker", components=("core", "prewarm"), started_at=now
        )
        await write_heartbeats(
            sm, instance_id="w-2", role="worker", components=("core",), started_at=now
        )
        async with sm() as session:
            await session.execute(
                update(ServiceHeartbeat)
                .where(ServiceHeartbeat.instance_id == "w-1")
                .values(last_seen_at=now - timedelta(seconds=91))
            )
            await session.commit()
            liveness = await component_liveness(session, now)
        assert (liveness["core"].alive, liveness["prewarm"].alive) == (1, 0)
        assert "node-mgr" not in liveness

    async def test_repeat_heartbeat_updates_the_same_row(self, sm):
        started = now_utc()
        for _ in range(2):
            await write_heartbeats(
                sm, instance_id="w-1", role="worker", components=("core",), started_at=started
            )
        async with sm() as session:
            rows = (await session.execute(select(ServiceHeartbeat))).scalars().all()
        assert len(rows) == 1


class TestTaskErrors:
    def test_formats_written_by_the_worker(self):
        """The four shapes last_error takes; a shape the parser misses shows as a raw string."""
        lost = parse_task_error("reaped: running timeout (worker lost)")
        assert lost is not None and (lost.kind, lost.error_type) == ("worker_lost", None)
        assert lost.summary == "running timeout (worker lost)"
        slow = parse_task_error("TimeoutError: handler exceeded 300s")
        assert slow is not None and (slow.kind, slow.summary) == (
            "timeout",
            "handler exceeded 300s",
        )
        missing = parse_task_error("RuntimeError: no handler for outbox task type: x.y")
        assert missing is not None and missing.kind == "no_handler"
        raised = parse_task_error("ApiException: (409) Conflict\nReason: AlreadyExists")
        assert raised is not None
        assert (raised.kind, raised.error_type, raised.summary) == (
            "exception",
            "ApiException",
            "(409) Conflict",
        )
        bare = parse_task_error("pod schedule timeout")
        assert bare is not None
        assert (bare.kind, bare.error_type, bare.summary) == (
            "exception",
            None,
            "pod schedule timeout",
        )
        assert parse_task_error(None) is None and parse_task_error("") is None

    async def test_parser_reads_what_the_worker_really_writes(self, sm, monkeypatch):
        """Guards the pairing of the writer and the parser: a real failing handler and a real
        missing handler."""

        async def bad(_session, _payload) -> None:
            raise KeyError("instance_id")

        monkeypatch.setitem(outbox._registry, "t_raise", bad)
        async with sm() as session:
            enqueue(session, "t_raise", {})
            enqueue(session, "t_unregistered", {})
            await session.commit()
        while await process_one(sm, "w-1"):
            pass
        async with sm() as session:
            errors = {
                t.type: parse_task_error(t.last_error)
                for t in (await session.execute(select(OutboxTask))).scalars()
            }
        raised, missing = errors["t_raise"], errors["t_unregistered"]
        assert raised is not None and (raised.kind, raised.error_type) == ("exception", "KeyError")
        assert missing is not None and missing.kind == "no_handler"

    def test_dead_task_summary_names_component_subject_and_request(self):
        now = now_utc()
        task = OutboxTask(
            id=5,
            type="instance.converge",
            payload={"instance_id": 42, "user_id": 7, "_request_id": "req-abc"},
            status="dead",
            retries=5,
            last_error="TimeoutError: handler exceeded 300s",
            created_at=now,
            updated_at=now,
        )
        out = dead_task_out(task)
        assert out.component == "tenant-mgr"
        assert out.subject is not None and (out.subject.kind, out.subject.id) == ("instance", "42")
        assert (out.error_kind, out.error_summary) == ("timeout", "handler exceeded 300s")
        assert out.request_id == "req-abc"


class TestRoutes:
    async def test_workers_lists_every_component_with_its_state(self, client: AsyncClient, sm):
        now = now_utc()
        await write_heartbeats(
            sm,
            instance_id="api-1",
            role="api",
            components=("api",),
            started_at=now,
            startup_warnings=[{"code": "alertmanager_token_missing", "params": {}}],
        )
        await write_heartbeats(
            sm, instance_id="w-1", role="worker", components=("core", "prewarm"), started_at=now
        )
        async with sm() as session:
            await session.execute(
                update(ServiceHeartbeat)
                .where(ServiceHeartbeat.component == "prewarm")
                .values(last_seen_at=now - timedelta(minutes=5))
            )
            await session.commit()
        await record_job_run(
            sm,
            job_id="hourly_settlement",
            component="core",
            period_seconds=3600.0,
            started_at=now,
            duration_ms=40,
            worker_id="w-1",
            error=RuntimeError("boom"),
        )
        ro = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/workers", headers=ro)).json()
        states = {c["component"]: (c["state"], c["alive"]) for c in body["components"]}
        assert states == {
            "api": ("ok", 1),
            "core": ("ok", 1),
            "tenant-mgr": ("never_seen", 0),
            "node-mgr": ("never_seen", 0),
            "prewarm": ("down", 0),
            "image-ops": ("never_seen", 0),
        }
        api = next(c for c in body["components"] if c["component"] == "api")
        assert api["instances"][0]["startup_warnings"] == [
            {"code": "alertmanager_token_missing", "params": {}}
        ]
        (job,) = body["jobs"]
        assert (job["job_id"], job["state"], job["last_error_type"], job["last_error"]) == (
            "hourly_settlement",
            "failing",
            "RuntimeError",
            "boom",
        )
        finance = await admin_headers(sm, client, role="finance", username="fin-w")
        assert (await client.get("/api/admin/v1/workers", headers=finance)).status_code == 403

    async def test_queue_summary_per_type(self, client: AsyncClient, sm):
        async with sm() as session:
            waiting = enqueue(session, "instance.converge", {"instance_id": 1})
            enqueue(session, "instance.converge", {"instance_id": 2})
            session.add(OutboxTask(type="orgs.invite_notify", payload={}, status="dead", retries=5))
            await session.flush()
            await session.execute(
                update(OutboxTask)
                .where(OutboxTask.id == waiting.id)
                .values(created_at=now_utc() - timedelta(minutes=20))
            )
            await session.commit()
        ops = await admin_headers(sm, client, role="ops")
        body = (await client.get("/api/admin/v1/outbox/summary", headers=ops)).json()
        assert body["totals"] == {"pending": 2, "running": 0, "dead": 1}
        by_type = {t["type"]: t for t in body["types"]}
        create = by_type["instance.converge"]
        assert (create["component"], create["pending"], create["state"]) == (
            "tenant-mgr",
            2,
            "stuck",
        )
        assert create["oldest_pending_age_seconds"] >= 1200
        invite = by_type["orgs.invite_notify"]
        assert (invite["dead"], invite["state"]) == (1, "dead")
        idle = [
            t for t in body["types"] if t["type"] not in ("instance.converge", "orgs.invite_notify")
        ]
        assert idle and all(t["state"] == "ok" and t["pending"] == 0 for t in idle)
