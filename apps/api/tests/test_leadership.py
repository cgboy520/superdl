"""Worker component leadership: one process at a time leads a component, a standby takes over when
the leader goes, and a scheduled job runs only on the leader."""

# pyright: reportPrivateUsage=false

import math

from prometheus_client import REGISTRY
from sqlalchemy import select

from app.core.components import SPLIT_COMPONENTS, WorkerComponent
from app.core.locks import Leadership, leader_key
from app.core.metrics import (
    INSTANCES,
    RECONCILE_STUCK_INSTANCES,
    SETTLEMENT_LAG,
    WALLET_NEGATIVE_COUNT,
)
from app.core.workerstate import ScheduledJobRun
from app.workers.main import _timed_job

CORE, CLUSTER = WorkerComponent.CORE, WorkerComponent.CLUSTER


class TestLeadership:
    async def test_one_process_leads_and_a_standby_takes_over(self, sm):
        """Two leaders of one component would run its settlement and patrols twice; no leader
        after the first one is gone would stop them for good."""
        first, second = Leadership((CORE, CLUSTER)), Leadership((CORE, CLUSTER))
        try:
            await first.campaign()
            await second.campaign()
            assert (await first.confirm(CORE), await first.confirm(CLUSTER)) == (True, True)
            assert (second.leads(CORE), await second.confirm(CLUSTER)) == (False, False)

            await first.resign()
            assert await first.confirm(CORE) is False
            await second.campaign()
            assert (await second.confirm(CORE), await second.confirm(CLUSTER)) == (True, True)
        finally:
            await first.resign()
            await second.resign()

    async def test_components_are_led_independently(self, sm):
        """Split deployments run one process per component: leading one must not hold the
        others."""
        core, tenant = Leadership((CORE,)), Leadership((CLUSTER,))
        try:
            await core.campaign()
            await tenant.campaign()
            assert await core.confirm(CORE) and await tenant.confirm(CLUSTER)
            assert not core.leads(CLUSTER)
        finally:
            await core.resign()
            await tenant.resign()
        assert len({leader_key(c) for c in SPLIT_COMPONENTS}) == len(SPLIT_COMPONENTS)

    async def test_a_lost_connection_ends_the_lead(self, sm):
        """The server releases the lock with the connection: a process that keeps believing it
        leads would run jobs next to the new leader."""
        leader = Leadership((CORE,))
        try:
            await leader.campaign()
            assert leader._connection is not None
            await leader._connection.invalidate()
            assert await leader.confirm(CORE) is False
            assert leader.leads(CORE) is False
            await leader.campaign()
            assert await leader.confirm(CORE) is True
        finally:
            await leader.resign()


class TestScheduledJobsFollowTheLead:
    async def test_a_job_runs_and_is_recorded_only_on_the_leader(self, sm):
        """The run record feeds the "job has not run" check: a standby that recorded its skipped
        rounds would hide a leader that stopped running the job."""
        ran: list[str] = []

        async def job(_sm) -> None:
            ran.append("ran")

        leader, standby = Leadership((CORE,)), Leadership((CORE,))
        try:
            await leader.campaign()
            await standby.campaign()

            async def leads_on_standby() -> bool:
                return await standby.confirm(CORE)

            async def leads_on_leader() -> bool:
                return await leader.confirm(CORE)

            common = {"component": "core", "worker_id": "w"}
            await _timed_job("t_lead", job, 60.0, leads=leads_on_standby, **common)(sm)
            async with sm() as session:
                assert await session.scalar(select(ScheduledJobRun.job_id)) is None
            assert ran == []
            await _timed_job("t_lead", job, 60.0, leads=leads_on_leader, **common)(sm)
            async with sm() as session:
                assert await session.scalar(select(ScheduledJobRun.job_id)) == "t_lead"
            assert ran == ["ran"]
        finally:
            await leader.resign()
            await standby.resign()


class TestGaugesOfASkippedRound:
    async def test_a_replica_that_does_not_lead_stops_exporting_the_jobs_gauges(self):
        """Two replicas schedule every job, the leader runs it. Broken = the other keeps exporting
        what it measured while it led, and an alert or a panel reading the highest series shows a
        level that is long gone."""

        def exported(name: str, **labels: str) -> float | None:
            return REGISTRY.get_sample_value(name, labels)

        ran: list[str] = []

        async def leading() -> bool:
            return True

        async def following() -> bool:
            return False

        def job(job_id: str, leads):
            async def body() -> None:
                ran.append(job_id)

            return _timed_job(job_id, body, 60, leads=leads)

        INSTANCES.labels(status="running").set(7)
        RECONCILE_STUCK_INSTANCES.labels(status="creating").set(3)
        SETTLEMENT_LAG.labels(kind="hourly").set(4)
        SETTLEMENT_LAG.labels(kind="daily_disk").set(1)
        WALLET_NEGATIVE_COUNT.set(2)
        await job("health_sweep", leading)()
        assert ran == ["health_sweep"], "the leader runs the job"
        assert exported("superdl_instances", status="running") == 7, "and keeps its values"
        for job_id in ("health_sweep", "hourly_settlement", "balance_patrol"):
            await job(job_id, following)()
        assert ran == ["health_sweep"], "a replica that does not lead skips the round"
        assert exported("superdl_instances", status="running") is None
        assert exported("superdl_settlement_lag_windows", kind="hourly") is None
        assert exported("superdl_settlement_lag_windows", kind="daily_disk") == 1
        negative = exported("superdl_wallet_negative_count")
        assert negative is not None and math.isnan(negative)
        # a job that was not skipped is untouched
        assert exported("superdl_reconcile_stuck_instances", status="creating") == 3
