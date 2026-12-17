"""Runtime logs (server-built Loki queries, masking, availability) and the monitoring panels."""

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from httpx import AsyncClient
from prometheus_client import REGISTRY
from sqlalchemy import select

from app.core import loki
from app.core.audit import AuditLog
from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.adminapi import logs
from app.modules.metering import prom, service as metering_service
from tests.helpers import admin_headers, create_user_with_key, seed_instance, seed_node_spec

pytestmark = pytest.mark.usefixtures("fake")

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _platform(**over) -> logs.LogQuery:
    return logs.build_platform_query(**{"source": "api", "now": NOW, **over})


class TestQueryBuilder:
    @pytest.mark.parametrize(
        ("over", "logql"),
        [
            ({}, '{namespace="superdl", container="api"}'),
            ({"source": "worker"}, '{namespace="superdl", container="worker"}'),
            (
                {"source": "worker", "component": "core"},
                '{namespace="superdl", container="worker"}'
                ' | json component="component" | component="core"',
            ),
            (
                {"source": "worker", "component": "image-ops", "level": "error"},
                '{namespace="superdl", container="worker"}'
                ' | json component="component" | component="image-ops"'
                ' | json level="level" | level="error"',
            ),
            ({"source": "api", "component": "core"}, '{namespace="superdl", container="api"}'),
            ({"source": "gateway"}, '{namespace="envoy-gateway-system"}'),
            ({"source": "events"}, '{job="kubernetes-events"}'),
            (
                {"level": "error", "request_id": "req-1.a_b"},
                '{namespace="superdl", container="api"} |= "req-1.a_b"'
                ' | json level="level" | level="error"',
            ),
        ],
    )
    def test_only_catalogue_selectors(self, over, logql):
        query = _platform(**over)
        assert (query.logql, query.org) == (logql, "platform")

    @pytest.mark.parametrize(
        ("over", "stage"),
        [
            (
                {"source": "gateway", "level": "error"},
                ' | json level="level", response_code="response_code"'
                ' | level="error" or response_code=~"5.."',
            ),
            (
                {"source": "gateway", "level": "warning"},
                ' | json level="level", response_code="response_code"'
                ' | level="warning" or response_code=~"4..|0"',
            ),
            (
                {"source": "events", "level": "warning"},
                ' | json level="level", type="type" | level="warning" or type="Warning"',
            ),
            (
                {"source": "events", "level": "info"},
                ' | json level="level", type="type" | level="info" or type="Normal"',
            ),
            ({"source": "gateway", "level": "debug"}, ' | json level="level" | level="debug"'),
        ],
    )
    def test_level_filter_follows_the_level_each_line_is_shown_at(self, over, stage):
        """Access lines carry a status and cluster events a type, not a level: filtering by level
        keeps the lines the console shows at that level. Broken = the level filter does nothing,
        or hides every line, for the gateway and for cluster events."""
        assert _platform(**over).logql.endswith(stage)

    def test_keyword_cannot_leave_its_string(self):
        """A quote or backslash in the keyword stays inside the line filter: otherwise the caller
        could append a selector and read tenant logs."""
        query = _platform(q='x"} | {namespace="tenant-7"} |= "\\')
        assert query.logql == (
            '{namespace="superdl", container="api"}'
            ' |= "x\\"} | {namespace=\\"tenant-7\\"} |= \\"\\\\"'
        )
        body = query.logql.removeprefix('{namespace="superdl", container="api"} |= ')
        assert re.fullmatch(r'"(?:[^"\\]|\\.)*"', body), "the filter is one closed string"

    @pytest.mark.parametrize(
        "over",
        [
            {"q": "line\nbreak"},
            {"q": "nul\x00"},
            {"q": "x" * 201},
            {"request_id": 'a"b'},
            {"request_id": "has space"},
            {"source": "tenant"},
            {"source": "worker", "component": "nope"},
            {"since": NOW - timedelta(hours=25)},
            {"since": NOW, "until": NOW - timedelta(minutes=1)},
            {"request_id": "req-1", "since": NOW - timedelta(days=8)},
        ],
    )
    def test_refused_inputs(self, over):
        with pytest.raises(AppError) as exc:
            _platform(**over)
        assert exc.value.code == "VALIDATION_ERROR"

    def test_window_and_limit_bounds(self):
        default = _platform()
        assert (default.start, default.end) == (NOW - timedelta(hours=1), NOW)
        assert _platform(until=NOW + timedelta(hours=3)).end == NOW
        assert _platform(limit=5000).limit == 500 and _platform(limit=0).limit == 1
        week = _platform(request_id="req-1", since=NOW - timedelta(days=7))
        assert week.end - week.start == timedelta(days=7)

    def test_instance_query_is_pinned_to_one_tenant_workspace(self):
        query = logs.build_instance_query(namespace="tenant-7", pod="abc-123", q="OOM", now=NOW)
        assert query.org == "tenant"
        assert query.logql == (
            '{namespace="tenant-7", pod="abc-123", container="workspace"} |= "OOM"'
        )
        with pytest.raises(AppError):
            logs.build_instance_query(namespace="superdl", pod="api-1", now=NOW)


class TestEntries:
    def test_structured_line_is_split_into_level_event_and_fields(self):
        """The console renders level, event and request id from their own fields; the rest of the
        line is shown as written (masking is the writer's and the collector's job)."""
        line = json.dumps(
            {
                "event": "payment_failed",
                "level": "ERROR",
                "request_id": "req-9",
                "timestamp": "2026-12-08T12:00:00Z",
                "component": "core",
                "amount": 12,
            }
        )
        entry = logs.parse_entry(1_765_195_200_000_000_000, line, {"pod": "api-1"})
        assert (entry["level"], entry["event"], entry["request_id"]) == (
            "error",
            "payment_failed",
            "req-9",
        )
        assert entry["fields"] == {"component": "core", "amount": 12}
        assert entry["line"] == line
        assert entry["pod"] == "api-1" and entry["ts_ns"] == "1765195200000000000"

    def test_cluster_event_reads_as_one_line_with_its_level(self):
        line = json.dumps(
            {
                "count": 100,
                "kind": "Pod",
                "msg": "Readiness probe failed",
                "name": "hami-device-plugin-txww7",
                "reason": "Unhealthy",
                "sourcehost": "node-13",
                "type": "Warning",
            }
        )
        labels = {"job": logs.EVENTS_JOB, "namespace": "kube-system"}
        entry = logs.parse_entry(1, line, labels)
        assert entry["level"] == "warning"
        assert entry["event"] == "Unhealthy · Pod/hami-device-plugin-txww7: Readiness probe failed"
        assert entry["fields"] == {
            "count": 100,
            "sourcehost": "node-13",
            "namespace": "kube-system",
        }

        normal = json.dumps(
            {"kind": "Pod", "msg": "Container started", "name": "p", "reason": "Started"}
        )
        assert logs.parse_entry(1, normal, labels)["level"] == "info"

    def test_gateway_access_line_reads_as_one_line_with_a_level_from_its_status(self):
        """Broken = the gateway log shows raw JSON, or a 5xx at the edge reads as a normal line."""
        labels = {"namespace": logs.GATEWAY_NAMESPACE, "pod": "envoy-1", "container": "envoy"}

        def access(code: int, **over) -> dict:
            line = {
                "start_time": "2026-12-08T12:00:00.000Z",
                "method": "GET",
                "x-envoy-origin-path": "/api/admin/v1/tenants?limit=50",
                "protocol": "HTTP/2",
                "response_code": code,
                "response_flags": "-",
                "duration": 12,
                "x-request-id": "req-gw-1",
                ":authority": "admin.example.test",
                "upstream_host": None,
                **over,
            }
            return logs.parse_entry(1, json.dumps(line), labels)

        ok = access(200)
        assert (ok["level"], ok["event"], ok["request_id"]) == (
            "info",
            "GET /api/admin/v1/tenants?limit=50 200 12 ms",
            "req-gw-1",
        )
        assert ok["fields"] == {
            "protocol": "HTTP/2",
            ":authority": "admin.example.test",
        }
        assert [access(code)["level"] for code in (301, 404, 429, 502, 0)] == [
            "info",
            "warning",
            "warning",
            "error",
            "warning",
        ]
        controller = json.dumps({"level": "error", "msg": "failed to reconcile", "logger": "x"})
        entry = logs.parse_entry(1, controller, labels)
        assert (entry["level"], entry["event"]) == ("error", "failed to reconcile")
        outside = logs.parse_entry(1, json.dumps({"method": "GET", "response_code": 200}), {})
        assert (outside["level"], outside["event"]) == (None, None)

    def test_event_shaped_line_outside_the_event_stream_is_left_alone(self):
        line = json.dumps({"kind": "Pod", "msg": "hello", "reason": "x", "level": "error"})
        entry = logs.parse_entry(1, line, {"pod": "api-1"})
        assert (entry["level"], entry["event"]) == ("error", None)
        assert entry["fields"] == {"kind": "Pod", "msg": "hello", "reason": "x"}

    def test_plain_line_keeps_its_text_up_to_the_length_cap(self):
        entry = logs.parse_entry(1, "boot ok " + "x" * 5000, {})
        assert entry["line"].startswith("boot ok ") and len(entry["line"]) == 4000
        assert (entry["level"], entry["event"], entry["fields"]) == (None, None, {})


@pytest.fixture
def loki_calls(monkeypatch) -> Iterator[list[httpx.Request]]:
    """A log service answering two entries; yields the requests it received."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        streams = [
            {
                "stream": {"pod": "superdl-api-1", "container": "api"},
                "values": [
                    ["1765195200000000001", '{"event": "a", "level": "info"}'],
                    ["1765195200000000009", '{"event": "b", "level": "error"}'],
                ],
            }
        ]
        return httpx.Response(200, json={"data": {"result": streams}})

    monkeypatch.setattr(get_settings(), "loki_url", "http://loki.test:3100")
    loki.set_client(
        httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://loki.test:3100")
    )
    yield calls
    loki.set_client(None)


class TestLogRoutes:
    async def test_not_connected_reads_unavailable_not_an_error(self, client: AsyncClient, sm):
        ops = await admin_headers(sm, client, role="ops")
        resp = await client.get("/api/admin/v1/logs", headers=ops)
        assert resp.status_code == 200
        assert resp.json() == {
            "available": False,
            "reason": "not_configured",
            "items": [],
            "next_cursor": None,
        }

    async def test_unreachable_reads_unavailable(self, client: AsyncClient, sm, monkeypatch):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        monkeypatch.setattr(get_settings(), "loki_url", "http://loki.test:3100")
        loki.set_client(
            httpx.AsyncClient(transport=httpx.MockTransport(refuse), base_url="http://loki.test")
        )
        try:
            ops = await admin_headers(sm, client, role="ops")
            body = (await client.get("/api/admin/v1/logs", headers=ops)).json()
        finally:
            loki.set_client(None)
        assert (body["available"], body["reason"], body["items"]) == (False, "unreachable", [])

    async def test_platform_logs_newest_first_in_the_platform_scope(
        self, client: AsyncClient, sm, loki_calls
    ):
        ro = await admin_headers(sm, client, role="readonly")
        resp = await client.get(
            "/api/admin/v1/logs",
            params={"source": "worker", "component": "core", "level": "error", "limit": 2},
            headers=ro,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert [i["event"] for i in body["items"]] == ["b", "a"]
        assert body["next_cursor"] == "1765195200000000001", "a full page offers the next one"
        (sent,) = loki_calls
        assert sent.headers["x-scope-orgid"] == "platform"
        assert sent.url.params["direction"] == "backward"
        assert sent.url.params["query"].startswith(
            '{namespace="superdl", container="worker"} | json component="component"'
        )

        bad = await client.get("/api/admin/v1/logs", params={"q": "a\x01b"}, headers=ro)
        assert bad.status_code in (400, 422) and len(loki_calls) == 1
        finance = await admin_headers(sm, client, role="finance", username="fin-logs")
        assert (await client.get("/api/admin/v1/logs", headers=finance)).status_code == 403

    async def test_instance_logs_are_recorded_and_ops_only(
        self, client: AsyncClient, sm, loki_calls
    ):
        """Reading a tenant's output leaves an operation record each time, in the tenant scope,
        and the read-only role cannot do it."""
        _headers, user_id, _ = await create_user_with_key(client, "u13800000501@test.local")
        _id, uuid = await seed_instance(sm, user_id, status="running", wallet_credit=False)
        ops = await admin_headers(sm, client, role="ops")
        path = f"/api/admin/v1/instances/{uuid}/logs"
        first = await client.get(path, headers=ops)
        second = await client.get(path, headers=ops)
        assert (first.status_code, second.status_code) == (200, 200), first.text
        assert second.json()["available"] is True
        sent = loki_calls[-1]
        assert sent.headers["x-scope-orgid"] == "tenant"
        assert sent.url.params["query"] == (
            f'{{namespace="tenant-{user_id}", pod="{uuid}", container="workspace"}}'
        )
        async with sm() as session:
            rows = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action_key == "admin_instance_logs")
                    )
                )
                .scalars()
                .all()
            )
        assert [(r.target, r.detail, r.category) for r in rows] == [
            (f"instance:{uuid}", {"action": "view_logs"}, "operator")
        ] * 2

        ro = await admin_headers(sm, client, role="readonly")
        denied = await client.get(f"/api/admin/v1/instances/{uuid}/logs", headers=ro)
        assert denied.status_code == 403 and len(loki_calls) == 2
        missing = await client.get("/api/admin/v1/instances/no-such-uuid/logs", headers=ops)
        assert missing.status_code == 404


def _prom(series_by_query: dict[str, list[dict]], seen: list[dict[str, str]]) -> httpx.AsyncClient:
    """Prometheus answering by a substring of the query; records the request parameters."""

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        seen.append(params)
        result = next((v for k, v in series_by_query.items() if k in params["query"]), [])
        return httpx.Response(200, json={"status": "success", "data": {"result": result}})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://prom")


def _series(labels: dict[str, str], *values: float) -> dict:
    return {"metric": labels, "values": [[1000.0 + 60 * i, str(v)] for i, v in enumerate(values)]}


class TestMonitoringPanels:
    async def test_unknown_panel_404_and_bad_range_422(self, client: AsyncClient, sm):
        ro = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/monitoring/panels/drop_tables", headers=ro)
        assert resp.status_code == 404
        assert resp.json()["message_key"] == "metering.unknownPanel"
        bad = await client.get(
            "/api/admin/v1/monitoring/panels/signups", params={"range": "30d"}, headers=ro
        )
        assert bad.status_code == 422

    async def test_source_down_reads_unavailable(self, client: AsyncClient, sm):
        from tests.helpers import prom_mock

        prom.set_client(prom_mock(fail=True))
        ro = await admin_headers(sm, client, role="readonly")
        body = (
            await client.get("/api/admin/v1/monitoring/panels/api_latency_p95", headers=ro)
        ).json()
        assert (body["available"], body["series"], body["unit"]) == (False, [], "seconds")

    async def test_range_sets_step_and_rate_window(self):
        """7 days at the 24-hour step would ask for 500+ points per series and time out."""
        seen: list[dict[str, str]] = []
        prom.set_client(_prom({}, seen))
        week = await metering_service.monitoring_panel("api_request_rate", "7d", tier_by_node={})
        assert week.step_seconds == 3600 and seen[-1]["step"] == "3600s"
        assert "[6h]" in seen[-1]["query"]
        assert float(seen[-1]["end"]) - float(seen[-1]["start"]) == pytest.approx(7 * 86400)

        hour = await metering_service.monitoring_panel("signups", "1h", tier_by_node={})
        assert hour.bucketed is True and hour.step_seconds == 300
        assert seen[-1]["step"] == "300s" and "[5m]" in seen[-1]["query"]

    async def test_per_node_series_fold_into_one_per_type(self, client: AsyncClient, sm):
        """Charts speak in types: nodes average per type, a node outside the inventory is left
        out, and a type whose nodes did not all report says so."""
        await seed_node_spec(sm, node_name="d-1", pool_label="kata", gpu_count=8)
        await seed_node_spec(sm, node_name="s-1", pool_label="hami", gpu_count=8)
        await seed_node_spec(sm, node_name="s-2", pool_label="hami", gpu_count=8)
        await seed_node_spec(sm, node_name="s-3", pool_label="mig", gpu_count=8)
        seen: list[dict[str, str]] = []
        prom.set_client(
            _prom(
                {
                    "DCGM_FI_DEV_GPU_UTIL": [
                        _series({"hostname": "d-1"}, 80, 90),
                        _series({"hostname": "s-1"}, 20, 40),
                        _series({"hostname": "s-2"}, 60, 80),
                        _series({"hostname": "ghost"}, 100, 100),
                    ]
                },
                seen,
            )
        )
        ro = await admin_headers(sm, client, role="readonly")
        body = (
            await client.get(
                "/api/admin/v1/monitoring/panels/gpu_util_by_tier",
                params={"range": "1h"},
                headers=ro,
            )
        ).json()
        assert body["available"] is True and body["unit"] == "percent"
        assert {s["key"]: [p[1] for p in s["points"]] for s in body["series"]} == {
            "dedicated": [80.0, 90.0],
            "shared": [40.0, 60.0],
        }
        assert body["coverage"] == {
            "dedicated": {"nodes_total": 1, "nodes_reporting": 1},
            "shared": {"nodes_total": 3, "nodes_reporting": 2},
        }

    async def test_top_panel_keeps_the_hottest_series(self):
        hot = [_series({"hostname": f"n-{i}", "gpu": "0"}, 40 + i) for i in range(8)]
        prom.set_client(_prom({"DCGM_FI_DEV_GPU_TEMP": hot}, []))
        out = await metering_service.monitoring_panel("gpu_temp_top", "1h", tier_by_node={})
        assert [s.key for s in out.series] == ["n-7/0", "n-6/0", "n-5/0", "n-4/0", "n-3/0"]

    async def test_every_panel_runs_with_plain_promql(self):
        """A template the window substitution cannot digest is a chart that answers 500."""
        seen: list[dict[str, str]] = []
        prom.set_client(_prom({}, seen))
        for name, spec in prom.PANELS.items():
            out = await metering_service.monitoring_panel(name, "24h", tier_by_node={})
            assert out.available is True, name
            assert len(seen) >= len(spec.queries), name
        queries = [call["query"] for call in seen]
        assert not [q for q in queries if "{window}" in q or "{{" in q or "}}" in q]
        assert 'sum(kube_node_status_condition{condition="Ready",status="true"})' in queries
        assert any('{status=~"5.."}[1h]' in q for q in queries)

    def test_panels_query_only_metrics_that_exist(self):
        """A panel over a metric nobody exports is an empty chart forever."""
        import app.main  # noqa: F401  (registers the HTTP metrics)

        exported: set[str] = set()
        for metric in REGISTRY.collect():
            exported |= {metric.name, *(s.name for s in metric.samples)}
            exported |= {metric.name + suffix for suffix in ("_total", "_count", "_bucket")}
        used: set[str] = set()
        for panel in prom.PANELS.values():
            for query in panel.queries.values():
                used |= set(re.findall(r"superdl_[a-z0-9_]+", query))
        assert len(prom.PANELS) >= 15 and len(used) >= 8
        assert used - exported == set()
