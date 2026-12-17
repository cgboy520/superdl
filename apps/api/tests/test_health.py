"""Platform health: the check catalogue (pure), the stored snapshot and its transitions, the
sale gates shared with the dispatch path, and the admin routes."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select, update

from app.core.errors import AppError
from app.core.outbox import TaskTypeStats
from app.core.platform_config import compute_config_warnings, get_runtime_config
from app.core.timeutil import now_utc
from app.core.workerstate import (
    ComponentLiveness,
    ScheduledJobRun,
    ServiceHeartbeat,
    write_heartbeats,
)
from app.modules.billing import service as billing_service
from app.modules.health import checks, service as health_service
from app.modules.health.causes import CAUSES
from app.modules.health.models import HealthCheck, HealthTransition
from app.modules.nodes import service as nodes_service
from app.modules.nodes.models import ClusterStatus
from tests.helpers import (
    admin_headers,
    prom_mock,
    seed_instance,
    seed_node_spec,
    set_platform_setting,
)

APP = Path(__file__).resolve().parents[1] / "app"
NOW = now_utc()
ALIVE = {"tenant-mgr": ComponentLiveness(alive=1, last_seen_at=NOW)}
ALL_CLEAR: dict[str, str | None] = dict.fromkeys(("kata", "hami", "mig", "cpu", "storage"))


def _sale(pools: tuple[str, ...], **over) -> checks.TierSale:
    base = {"on_sale": True, "pools": pools, "nodes_total": 2, "nodes_ready": 2, "stock": 4}
    return checks.TierSale(**{**base, **over})


def _facts(**over) -> checks.Facts:
    base = {"now": NOW, "gates": ALL_CLEAR, "liveness": ALIVE, "signals": {}}
    return checks.Facts(**{**base, **over})


def _sell(facts: checks.Facts, tier: str) -> checks.CheckResult:
    return next(r for r in checks.sale_checks(facts) if r.key == f"sell.{tier}")


def _codes(result: checks.CheckResult) -> list[tuple[str, str]]:
    return [(c.code, c.level) for c in result.causes]


class TestSaleChecks:
    def test_healthy_tier_is_ok(self):
        result = _sell(_facts(tiers={"dedicated": _sale(("kata",))}), "dedicated")
        assert (result.state, result.causes) == ("ok", ())

    def test_gate_on_the_only_pool_takes_the_tier_down(self):
        gates = {**ALL_CLEAR, "kata": "kata_runtimeclass_missing"}
        result = _sell(_facts(gates=gates, tiers={"dedicated": _sale(("kata",))}), "dedicated")
        assert result.state == "down"
        assert _codes(result) == [("gate.kata_runtimeclass_missing", "down")]

    def test_gate_on_one_of_two_pools_only_degrades(self):
        """The shared type still sells through its other pool."""
        gates = {**ALL_CLEAR, "mig": "gpu_operator_missing"}
        result = _sell(_facts(gates=gates, tiers={"shared": _sale(("hami", "mig"))}), "shared")
        assert result.state == "degraded"
        assert _codes(result) == [("gate.gpu_operator_missing", "degraded")]

    def test_storage_gate_takes_every_selling_tier_down(self):
        gates = {**ALL_CLEAR, "storage": "ceph_unreachable"}
        facts = _facts(
            gates=gates, tiers={"dedicated": _sale(("kata",)), "shared": _sale(("hami",))}
        )
        for tier in ("dedicated", "shared"):
            assert _codes(_sell(facts, tier)) == [("gate.ceph_unreachable", "down")]

    @pytest.mark.parametrize(
        ("over", "code"),
        [
            (
                {"tiers": {"shared": _sale(("hami",), nodes_ready=0, nodes_offline=2)}},
                "sell.no_ready_node",
            ),
            ({"tiers": {"shared": _sale(("hami",))}, "liveness": {}}, "sell.worker_down"),
            (
                {
                    "tiers": {"shared": _sale(("hami",))},
                    "queue": {
                        "instance.converge": TaskTypeStats(
                            type="instance.converge", pending=3, oldest_pending_age_seconds=1200
                        )
                    },
                },
                "sell.queue_stuck",
            ),
        ],
    )
    def test_hard_blockers_take_the_tier_down(self, over, code):
        result = _sell(_facts(**over), "shared")
        assert result.state == "down" and [c.code for c in result.causes] == [code]

    def test_offline_nodes_and_sold_out_only_degrade(self):
        sale = _sale(("hami",), nodes_total=3, nodes_ready=1, nodes_offline=2, stock=0)
        result = _sell(_facts(tiers={"shared": sale}), "shared")
        assert result.state == "degraded"
        assert _codes(result) == [("sell.nodes_offline", "degraded"), ("sell.sold_out", "degraded")]
        assert result.causes[0].params == {"offline": 2, "total": 3}

    def test_nodes_the_operator_stopped_selling_are_not_offline(self):
        """Stopping sales on a node is the operator's doing; a failure reports it as an outage."""
        some = _sale(("hami",), nodes_total=3, nodes_ready=2)
        assert _sell(_facts(tiers={"shared": some}), "shared").state == "ok"
        every = _sale(("hami",), nodes_total=3, nodes_ready=0, stock=0)
        result = _sell(_facts(tiers={"shared": every}), "shared")
        assert _codes(result) == [("sell.nodes_paused", "degraded")]

    def test_tier_without_on_sale_sku_is_disabled_and_never_weighs(self):
        """A type nobody sells is not a problem even with every gate closed."""
        gates = dict.fromkeys(ALL_CLEAR, "no_probe")
        facts = _facts(gates=gates, tiers={"dedicated": _sale(("kata",), on_sale=False)})
        result = _sell(facts, "dedicated")
        assert result.state == "disabled"
        assert _codes(result) == [("sell.not_on_sale", "info")]
        assert checks.worst([result.state, "ok"]) == "ok"


class TestOtherChecks:
    def test_firing_alerts_degrade_their_journey_and_never_down_it(self):
        """Fails when an alert storm alone paints a journey as down, or when a rule outside the
        catalogue weighs on a journey."""
        facts = _facts(firing_rules={"CephUnreachable": 40, "SomeUnknownRule": 9})
        by_key = {r.key: r for r in checks.alert_checks(facts)}
        create = by_key["alerts.instance_create"]
        assert create.state == "degraded"
        assert create.causes[0].params == {"count": 40, "rules": ["CephUnreachable"]}
        assert all(r.state == "ok" for k, r in by_key.items() if k != "alerts.instance_create")

    def test_alert_delivery_reads_the_heartbeat_age(self):
        def state(**over) -> tuple[str, str | None]:
            result = checks.observability_checks(_facts(**over))[1]
            return result.state, (result.causes[0].code if result.causes else None)

        assert state(alert_last_seen=NOW - timedelta(minutes=5)) == ("ok", None)
        assert state(alert_last_seen=NOW - timedelta(minutes=16)) == (
            "down",
            "obs.alert_delivery_silent",
        )
        assert state(alert_last_seen=None) == ("unknown", "obs.alert_never_seen")
        assert state(alertmanager_token_set=False) == ("down", "obs.alertmanager_token_missing")

    def test_prometheus_down_blinds_metric_checks_instead_of_passing_them(self):
        facts = _facts(signals=None, loki_url="http://loki:3100")
        assert checks.signup_checks(facts) == []
        assert checks.observability_checks(facts)[0].state == "down"
        assert checks.logging_check(facts).state == "unknown"
        assert {r.state for r in checks.certs_checks(facts)} == {"disabled"}

    def test_job_states(self):
        def run(**over) -> ScheduledJobRun:
            base = {"job_id": "hourly_settlement", "component": "core", "period_seconds": 60}
            return ScheduledJobRun(**{**base, **over})

        ago = lambda seconds: NOW - timedelta(seconds=seconds)  # noqa: E731
        jobs = {
            "hourly_settlement": run(
                last_finished_at=ago(10), last_error_at=ago(10), last_success_at=ago(300)
            ),
            "daily_disk_settlement": run(last_finished_at=ago(400), last_success_at=ago(400)),
            "balance_patrol": run(last_finished_at=ago(30), last_success_at=ago(30)),
        }
        result = next(r for r in checks.job_checks(_facts(jobs=jobs)) if r.key == "jobs.billing")
        found = {(c.code, c.params["job"]) for c in result.causes}
        assert ("job.failing", "hourly_settlement") in found
        assert ("job.overdue", "daily_disk_settlement") in found
        assert ("job.never_ran", "usage_aggregation") in found
        assert not any(job == "balance_patrol" for _code, job in found)
        assert result.state == "degraded", "a job that never ran is information, not a fault"

    def test_dead_and_stuck_queue_name_the_task_type(self):
        queue = {
            "instance.converge": TaskTypeStats(
                type="instance.converge", pending=2, dead=1, oldest_pending_age_seconds=900
            )
        }
        by_key = {r.key: r for r in checks.worker_checks(_facts(queue=queue))}
        causes = by_key["queue.tenant-mgr"].causes
        assert [(c.code, c.params["task_type"]) for c in causes] == [
            ("queue.stuck", "instance.converge"),
            ("queue.dead", "instance.converge"),
        ]
        assert by_key["queue.core"].state == "ok"

    def test_worker_never_seen_is_unknown_and_gone_is_down(self):
        liveness = {"core": ComponentLiveness(alive=0, last_seen_at=NOW - timedelta(minutes=5))}
        by_key = {r.key: r for r in checks.worker_checks(_facts(liveness=liveness))}
        assert (by_key["worker.core"].state, by_key["worker.core"].causes[0].code) == (
            "down",
            "worker.down",
        )
        assert by_key["worker.prewarm"].state == "unknown"
        assert by_key["api"].causes[0].code == "api.never_seen"


class TestCauseRegistry:
    """Every code a check can emit has a sentence: a missing one shows a raw key in the console."""

    def test_literal_codes_of_the_catalogue_are_registered(self):
        source = (APP / "modules/health/checks.py").read_text()
        literal = set(re.findall(r'Cause\(\s*"([a-z_.]+)"', source))
        assert len(literal) > 25
        assert literal - set(CAUSES) == set()

    def test_derived_codes_are_registered(self):
        derived = {f"component.{s}" for s in ("down", "degraded", "unknown", "disabled")}
        derived |= {f"{p}.{s}" for p in ("api", "worker") for s in ("down", "never_seen")}
        derived |= {"env.cluster_config_missing", "health.snapshot_stale"}
        gate_source = (APP / "modules/nodes/service.py").read_text()
        start = gate_source.index("def probe_gate_reason")
        end = gate_source.index("async def sale_gate_reasons")
        reasons = set(re.findall(r'"([a-z_]+)"', gate_source[start:end]))
        assert reasons == {
            "no_probe",
            "probe_stale",
            "hami_not_ready",
            "kata_runtimeclass_missing",
            "gpu_operator_missing",
            "ceph_csi_missing",
            "ceph_unreachable",
        }
        derived |= {f"gate.{r}" for r in reasons}
        assert derived - set(CAUSES) == set()

    async def test_every_config_warning_carries_a_registered_code(self, sm):
        """Config findings reach the status page by code; one without a code cannot be shown."""
        for key in ("captcha_enabled", "real_name_enabled"):
            await set_platform_setting(sm, key, "true")
        async with sm() as session:
            cfg = await get_runtime_config(session)
        warnings = [
            *compute_config_warnings(cfg, "prod"),
            *compute_config_warnings(cfg, "dev"),
            *billing_service.payment_config_warnings(cfg, "prod"),
        ]
        assert len(warnings) >= 3
        assert [w for w in warnings if not w.code or w.code not in CAUSES] == []
        literal = set()
        for path in ("core/platform_config.py", "modules/billing/payment_service.py"):
            literal |= set(re.findall(r'"(config\.[a-z_]+)"', (APP / path).read_text()))
        assert literal and literal - set(CAUSES) == set()


class TestGatesMatchTheDispatchPath:
    """The status page and the create path read the same predicate: a tier shown as blocked is
    refused for the same reason, and the other way round."""

    async def _assert_pool(self, session, pool: str, expected: str) -> None:
        reasons = await nodes_service.sale_gate_reasons(session)
        with pytest.raises(AppError) as exc:
            await nodes_service.require_pool_runtime(session, pool)
        assert exc.value.detail == {"reason": expected}
        assert reasons[pool] == expected and f"gate.{expected}" in CAUSES

    @pytest.mark.parametrize(
        ("pool", "column", "expected"),
        [
            ("kata", "kata_runtimeclass", "kata_runtimeclass_missing"),
            ("hami", "hami_ready", "hami_not_ready"),
            ("mig", "gpu_operator_present", "gpu_operator_missing"),
        ],
    )
    async def test_runtime_gate(self, sm, pool, column, expected):
        async with sm() as session:
            await session.execute(update(ClusterStatus).values({column: False}))
            await session.commit()
            await self._assert_pool(session, pool, expected)

    async def test_storage_gate(self, sm):
        async with sm() as session:
            assert (await nodes_service.sale_gate_reasons(session))["storage"] is None
            await nodes_service.require_storage_ready(session)
            await session.execute(update(ClusterStatus).values(ceph_csi_ready=False))
            await session.commit()
            with pytest.raises(AppError) as exc:
                await nodes_service.require_storage_ready(session)
            reasons = await nodes_service.sale_gate_reasons(session)
        assert exc.value.detail == {"reason": "ceph_csi_missing"} == {"reason": reasons["storage"]}

    async def test_stale_and_missing_probe_close_every_gate(self, sm):
        async with sm() as session:
            await session.execute(
                update(ClusterStatus).values(probed_at=now_utc() - timedelta(minutes=11))
            )
            await session.commit()
            await self._assert_pool(session, "kata", "probe_stale")
            assert set((await nodes_service.sale_gate_reasons(session)).values()) == {"probe_stale"}
            await session.execute(delete(ClusterStatus))
            await session.commit()
            await self._assert_pool(session, "hami", "no_probe")


def _result(key: str, state: str, code: str | None = None, **params) -> checks.CheckResult:
    level = state if state in ("down", "degraded", "unknown") else "info"
    return checks.CheckResult(
        key=key,
        section="journey",
        journeys=("instance_create",),
        state=state,  # type: ignore[arg-type]
        source="database",
        observed_at=NOW,
        causes=(checks.Cause(code, level, params),) if code else (),
    )


class TestSnapshot:
    async def _store(self, sm, results, at) -> int:
        async with sm() as session:
            written = await health_service.store_results(session, results, at)
            await session.commit()
            return written

    async def _transitions(self, sm) -> list[tuple[str | None, str, str | None]]:
        async with sm() as session:
            rows = await session.execute(select(HealthTransition).order_by(HealthTransition.id))
            return [(t.from_state, t.to_state, t.cause_code) for t in rows.scalars()]

    async def test_transition_only_when_state_or_primary_cause_changes(self, sm):
        """History stays readable: a sweep that finds the same thing writes nothing; changed
        numbers inside the same cause write nothing either."""
        t0 = now_utc()
        down = _result("sell.shared", "down", "sell.queue_stuck", minutes=11)
        assert await self._store(sm, [down], t0) == 1
        same = _result("sell.shared", "down", "sell.queue_stuck", minutes=12)
        assert await self._store(sm, [same], t0 + timedelta(minutes=1)) == 0
        other = _result("sell.shared", "down", "sell.worker_down")
        assert await self._store(sm, [other], t0 + timedelta(minutes=2)) == 1
        ok = _result("sell.shared", "ok")
        assert await self._store(sm, [ok], t0 + timedelta(minutes=3)) == 1
        assert await self._transitions(sm) == [
            (None, "down", "sell.queue_stuck"),
            ("down", "down", "sell.worker_down"),
            ("down", "ok", None),
        ]
        async with sm() as session:
            row = await session.get(HealthCheck, "sell.shared")
            assert row is not None
            assert row.since == t0 + timedelta(minutes=3)
            assert row.evaluated_at == t0 + timedelta(minutes=3)

    async def test_first_sweep_records_only_what_needs_a_look(self, sm):
        """A fresh install or a new check would otherwise fill the history with "healthy" rows."""
        t0 = now_utc()
        first = [
            _result("ports.ssh", "ok"),
            _result("component.logging", "disabled", "component.not_enabled"),
            _result("sell.shared", "degraded", "sell.queue_stuck", minutes=11),
        ]
        assert await self._store(sm, first, t0) == 1
        assert await self._transitions(sm) == [(None, "degraded", "sell.queue_stuck")]
        later = [_result("ports.ssh", "down", "ports.exhausted")]
        assert await self._store(sm, later, t0 + timedelta(minutes=1)) == 1
        assert (await self._transitions(sm))[-1] == ("ok", "down", "ports.exhausted")

    async def test_since_survives_an_unchanged_sweep_and_dropped_checks_disappear(self, sm):
        t0 = now_utc()
        await self._store(
            sm, [_result("sell.shared", "down", "sell.worker_down"), _result("ports.ssh", "ok")], t0
        )
        await self._store(
            sm, [_result("sell.shared", "down", "sell.worker_down")], t0 + timedelta(minutes=1)
        )
        async with sm() as session:
            rows = {r.key: r for r in (await session.execute(select(HealthCheck))).scalars()}
        assert set(rows) == {"sell.shared"}
        assert rows["sell.shared"].since == t0

    async def test_no_snapshot_and_a_stale_one_read_unknown_never_ok(self, sm):
        """Fails when a dead sweep leaves the page green."""
        async with sm() as session:
            empty = await health_service.read_health(session)
        assert (empty.state, empty.stale, empty.journeys) == ("unknown", True, [])

        await self._store(sm, [_result("sell.shared", "ok")], now_utc() - timedelta(minutes=4))
        async with sm() as session:
            stale = await health_service.read_health(session)
        assert (stale.state, stale.stale) == ("unknown", True)
        assert {j.state for j in stale.journeys} == {"unknown"}

        await self._store(sm, [_result("sell.shared", "ok")], now_utc())
        async with sm() as session:
            fresh = await health_service.read_health(session)
        assert (fresh.state, fresh.stale, fresh.attention) == ("ok", False, 0)

    async def test_dead_process_shows_at_read_time_without_waiting_for_a_sweep(self, sm):
        """The sweep itself runs in a worker: when that worker dies the stored verdict stays ok,
        so liveness is read live."""
        now = now_utc()
        facts = checks.Facts(now=now, liveness={"core": ComponentLiveness(1, now)})
        await self._store(sm, checks.worker_checks(facts), now)
        async with sm() as session:
            session.add(
                ServiceHeartbeat(
                    instance_id="w-1",
                    component="core",
                    role="worker",
                    started_at=now - timedelta(hours=1),
                    last_seen_at=now - timedelta(minutes=3),
                    startup_warnings=[],
                )
            )
            await session.commit()
            out = await health_service.read_health(session)
        core = next(c for c in out.background if c.key == "worker.core")
        assert (core.state, core.causes[0].code) == ("down", "worker.down")
        billing = next(j for j in out.journeys if j.key == "billing_settlement")
        assert billing.state == "down" and out.state == "down"


class TestClusterAccessFinding:
    async def test_cause_follows_the_settings_not_the_start_up_finding(self, sm, monkeypatch):
        """The API reports missing cluster access once at start-up; a failure keeps instance
        creation degraded after the operator entered it, until the API restarts."""
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "environment", "prod")
        stale = {"code": "cluster_config_missing", "params": {"keys": ["cluster_server_url"]}}
        await write_heartbeats(
            sm,
            instance_id="api-1",
            role="api",
            components=("api",),
            started_at=now_utc(),
            startup_warnings=[stale, {"code": "alertmanager_token_missing", "params": {}}],
        )

        async def codes() -> list[str]:
            async with sm() as session:
                facts = await health_service.gather_facts(session)
            return [w["code"] for w in facts.api_warnings]

        assert sorted(await codes()) == ["alertmanager_token_missing", "cluster_config_missing"]
        await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
        await set_platform_setting(sm, "cluster_join_token", "agent-fixture-0123456789-secrettoken")
        assert await codes() == ["alertmanager_token_missing"]


class TestSweepAndRoutes:
    async def test_sweep_stores_a_verdict_for_every_journey(self, client: AsyncClient, sm, fake):
        """End to end on the fake cluster: one sweep fills the snapshot and records what needs a
        look, a second writes no transition, and the routes serve it."""
        from app.modules.metering import prom

        prom.set_client(prom_mock(fail=True))
        await seed_node_spec(sm, node_name="shared-1", pool_label="hami", gpu_count=8)
        await write_heartbeats(
            sm, instance_id="api-1", role="api", components=("api",), started_at=now_utc()
        )
        async with sm() as session:
            first = await health_service.run_sweep(session)
        async with sm() as session:
            second = await health_service.run_sweep(session)
        async with sm() as session:
            stored = list((await session.execute(select(HealthCheck))).scalars())
        needs_a_look = [r for r in stored if r.state not in ("ok", "disabled")]
        assert len(stored) > 20 and first == len(needs_a_look) > 0 and second == 0

        ro = await admin_headers(sm, client, role="readonly")
        body = (await client.get("/api/admin/v1/health", headers=ro)).json()
        assert body["stale"] is False
        assert [j["key"] for j in body["journeys"]] == [
            "signup_login",
            "payment",
            "instance_create",
            "billing_settlement",
            "observability",
            "certs_backups",
        ]
        observability = next(j for j in body["journeys"] if j["key"] == "observability")
        assert observability["state"] == "down"
        assert observability["checks"][0]["causes"][0]["code"] == "obs.prometheus_unreachable"
        assert {c["key"] for c in body["background"]} >= {"api", "worker.core", "queue.core"}
        emitted = {
            cause["code"]
            for group in (body["components"], body["background"])
            for check in group
            for cause in check["causes"]
        } | {
            cause["code"]
            for journey in body["journeys"]
            for check in journey["checks"]
            for cause in check["causes"]
        }
        assert emitted - set(CAUSES) == set()

        history = (
            await client.get(
                "/api/admin/v1/health/history", params={"check": "obs.prometheus"}, headers=ro
            )
        ).json()
        assert [(t["from_state"], t["to_state"]) for t in history["items"]] == [(None, "down")]
        assert history["items"][0]["cause"]["code"] == "obs.prometheus_unreachable"
        by_journey = (
            await client.get(
                "/api/admin/v1/health/history", params={"journey": "observability"}, headers=ro
            )
        ).json()["items"]
        assert by_journey and all("observability" in t["journeys"] for t in by_journey)

    async def test_overview_carries_inventory_and_sale_state_per_type(
        self, client: AsyncClient, sm, fake
    ):
        await seed_node_spec(sm, node_name="d-1", pool_label="kata", gpu_count=8)
        await seed_instance(
            sm,
            status="running",
            gpu_count=2,
            node_name="d-1",
            spec={"tier": "dedicated", "pool_label": "kata", "vcpu": 8, "mem_gb": 32},
        )
        await seed_node_spec(sm, node_name="s-1", pool_label="hami", gpu_count=8)
        await seed_node_spec(sm, node_name="s-2", pool_label="hami", gpu_count=8, status="NotReady")
        ops = await admin_headers(sm, client, role="ops")
        tiers = (await client.get("/api/admin/v1/overview", headers=ops)).json()["tiers"]
        by_tier = {t["tier"]: t for t in tiers}
        assert by_tier["dedicated"] | {"blocker": None} == {
            "tier": "dedicated",
            "state": "unknown",
            "blocker": None,
            "nodes_total": 1,
            "nodes_ready": 1,
            "gpu_total": 8,
            "gpu_ready": 8,
            "gpu_used": 2,
        }
        shared = by_tier["shared"]
        assert (shared["nodes_total"], shared["nodes_ready"]) == (2, 1)
        assert (shared["gpu_total"], shared["gpu_ready"]) == (16, 8)
