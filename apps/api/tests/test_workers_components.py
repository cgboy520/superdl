"""Worker component split: every outbox handler and scheduled job belongs to exactly one component;
a component process claims only its own tasks."""

# pyright: reportPrivateUsage=false

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.components import WorkerComponent, current_component
from app.core.config import get_settings
from app.core.outbox import component_of, registered_task_types, task_types_for
from app.workers.jobs import JOBS, scheduled_jobs_for

_SHARDED = [c for c in WorkerComponent if c is not WorkerComponent.ALL]


class TestPartition:
    def test_every_task_type_is_claimed_by_exactly_one_component(self):
        """A task type no component claims would wait forever in a split deployment; one claimed
        twice would run on a process without its permissions."""
        claimed = [task_types_for(component) or frozenset() for component in _SHARDED]
        assert sum(len(types) for types in claimed) == len(registered_task_types())
        assert frozenset().union(*claimed) == registered_task_types()
        assert task_types_for(WorkerComponent.ALL) is None
        assert component_of("instance.converge") is WorkerComponent.CLUSTER
        assert component_of("no.such_type") is None

    async def test_scheduled_jobs_table_matches_scheduler(self, pg_url):
        """Component jobs are disjoint and cover JOBS completely; the scheduler id set equals
        JOBS."""
        from apscheduler.schedulers.asyncio import AsyncIOScheduler

        from app.workers.main import register_scheduled_jobs

        assert all(job.component is not WorkerComponent.ALL for job in JOBS)
        by_component = [{j.id for j in scheduled_jobs_for(c)} for c in _SHARDED]
        assert sum(len(s) for s in by_component) == len(JOBS)
        assert set().union(*by_component) == {j.id for j in JOBS}
        scheduler = AsyncIOScheduler(timezone="UTC")
        register_scheduled_jobs(scheduler)
        scheduler.start(paused=True)
        try:
            registered = {job.id for job in scheduler.get_jobs()}
        finally:
            scheduler.shutdown(wait=False)
        assert registered == {j.id for j in JOBS}


class TestComponentEnv:
    def test_invalid_component_fails_closed(self, monkeypatch):
        monkeypatch.setattr(get_settings(), "worker_component", "typo-worker")
        with pytest.raises(RuntimeError, match="SUPERDL_WORKER_COMPONENT"):
            current_component()


class TestClaimFilter:
    async def test_component_only_claims_own_types(self, sm: async_sessionmaker[AsyncSession]):
        """image-ops claims neither; the cluster worker takes instance.converge,
        orgs.invite_notify is left to core."""
        from sqlalchemy import select

        from app.core.outbox import OutboxTask, enqueue, process_one
        from app.wiring import wire_modules

        wire_modules()
        async with sm() as session:
            enqueue(session, "instance.converge", {"instance_id": 99999999})
            enqueue(session, "orgs.invite_notify", {"invitation_id": 99999999})
            await session.commit()

        assert await process_one(sm, "w-image", task_types_for(WorkerComponent.IMAGE_OPS)) is False
        assert await process_one(sm, "w-cluster", task_types_for(WorkerComponent.CLUSTER)) is True
        assert await process_one(sm, "w-cluster", task_types_for(WorkerComponent.CLUSTER)) is False
        assert await process_one(sm, "w-core", task_types_for(WorkerComponent.CORE)) is True
        async with sm() as session:
            rows = (await session.execute(select(OutboxTask))).scalars().all()
            assert {r.type for r in rows} == {"instance.converge", "orgs.invite_notify"}
            assert all(r.status == "done" for r in rows)


class TestScheduledJobFilter:
    async def test_component_registers_only_own_jobs(self, monkeypatch, pg_url):
        from apscheduler.schedulers.asyncio import AsyncIOScheduler

        from app.workers.main import register_scheduled_jobs

        monkeypatch.setattr(get_settings(), "worker_component", "image-ops")
        scheduler = AsyncIOScheduler(timezone="UTC")
        register_scheduled_jobs(scheduler)
        scheduler.start(paused=True)
        try:
            ids = {job.id for job in scheduler.get_jobs()}
        finally:
            scheduler.shutdown(wait=False)
        assert ids == {"custom_image_patrol", "image_size_patrol"}
