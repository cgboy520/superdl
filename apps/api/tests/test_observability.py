"""Observability and operational robustness: request-id end to end, business metrics, exception
fallback, health probes, data cleanup."""

import math
import re
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import REGISTRY
from sqlalchemy import select, text, update

from app.core.observability import request_id_from_header
from app.core.timeutil import now_utc

_HEX16 = re.compile(r"^[0-9a-f]{16}$")


class TestRequestId:
    async def test_generated_and_echoed(self, client: AsyncClient):
        resp = await client.get("/healthz")
        assert len(resp.headers["x-request-id"]) >= 8

    async def test_wellformed_inbound_id_reused(self, client: AsyncClient):
        resp = await client.get("/healthz", headers={"X-Request-ID": "gw-1.a_B"})
        assert resp.headers["x-request-id"] == "gw-1.a_B"

    @pytest.mark.parametrize("bad", ["has space", "a" * 65, "x\ty", "<script>", ""])
    async def test_malformed_inbound_id_replaced(self, client: AsyncClient, bad: str):
        """A malformed X-Request-ID is not kept: response header and error body carry the
        server-generated 16 hex digits."""
        resp = await client.get("/api/v1/no-such-route", headers={"X-Request-ID": bad})
        rid = resp.headers["x-request-id"]
        assert _HEX16.match(rid) and rid != bad
        assert resp.json()["request_id"] == rid

    def test_request_id_from_header_rules(self):
        assert request_id_from_header("abc-123_x.y") == "abc-123_x.y"
        assert request_id_from_header("a" * 64) == "a" * 64
        assert _HEX16.match(request_id_from_header("a" * 65))
        assert _HEX16.match(request_id_from_header(None))
        assert _HEX16.match(request_id_from_header("bad id"))

    async def test_error_body_carries_request_id(self, client: AsyncClient):
        """Error response bodies carry request_id."""
        resp = await client.get("/api/v1/no-such-route", headers={"X-Request-ID": "gw-err-1"})
        assert resp.status_code == 404
        assert resp.json()["request_id"] == "gw-err-1"


class TestHealthEndpoints:
    async def test_ready_when_db_up(self, client: AsyncClient):
        resp = await client.get("/readyz")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ready"

    async def test_schema_mismatch_not_ready(self, client: AsyncClient, sm):
        """DB version ≠ code head: 503."""
        from app.core.db import code_schema_head

        async with sm() as session:
            await session.execute(text("UPDATE alembic_version SET version_num = '000000000000'"))
            await session.commit()
        try:
            resp = await client.get("/readyz")
            assert resp.status_code == 503
            assert resp.json()["status"] == "schema_mismatch"
        finally:
            async with sm() as session:
                await session.execute(
                    text("UPDATE alembic_version SET version_num = :v"),
                    {"v": code_schema_head()},
                )
                await session.commit()


class TestBusinessMetrics:
    async def test_http_histogram_uses_route_template(self, client: AsyncClient):
        await client.get("/api/v1/skus")
        body = (await client.get("/metrics/")).text
        assert 'route="/api/v1/skus"' in body


class TestGaugesOfASkippedRound:
    async def test_a_replica_that_loses_the_lock_stops_exporting_the_jobs_gauges(self, sm):
        """Two replicas run every scheduled job, one wins the round. Broken = the loser keeps
        exporting what it measured the last time it won, and an alert or a panel reading the
        highest series shows a level that is long gone."""
        from app.core.locks import LockKey, advisory_lock
        from app.core.metrics import (
            INSTANCES,
            SETTLEMENT_LAG,
            SSH_PORT_POOL,
            WALLET_NEGATIVE_COUNT,
        )

        def exported(name: str, **labels: str) -> float | None:
            return REGISTRY.get_sample_value(name, labels)

        INSTANCES.labels(status="running").set(7)
        SSH_PORT_POOL.labels(state="free").set(3)
        SETTLEMENT_LAG.labels(kind="hourly").set(4)
        SETTLEMENT_LAG.labels(kind="daily_disk").set(1)
        WALLET_NEGATIVE_COUNT.set(2)
        held = (LockKey.HEALTH_SWEEP, LockKey.HOURLY_SETTLEMENT, LockKey.BALANCE_PATROL)
        async with (
            advisory_lock(sm, held[0]) as first,
            advisory_lock(sm, held[1]) as second,
            advisory_lock(sm, held[2]) as third,
        ):
            assert (first, second, third) == (True, True, True)
            # the winner keeps its values
            assert exported("superdl_instances", status="running") == 7
            for key in held:
                async with advisory_lock(sm, key) as got:
                    assert got is False
        assert exported("superdl_instances", status="running") is None
        assert exported("superdl_settlement_lag_windows", kind="hourly") is None
        assert exported("superdl_settlement_lag_windows", kind="daily_disk") == 1
        negative = exported("superdl_wallet_negative_count")
        assert negative is not None and math.isnan(negative)
        # a job that was not skipped is untouched
        assert exported("superdl_ssh_port_pool_ports", state="free") == 3


class TestUnhandledException:
    async def test_500_keeps_security_headers_and_request_id(self, sm):
        """Uncaught exception → unified 500 error body, security headers and x-request-id still
        present (Uniform500)."""
        from app.main import create_app

        app = create_app()

        @app.get("/boom2", include_in_schema=False)
        async def boom2() -> dict:
            raise RuntimeError("kaboom")

        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get("/boom2", headers={"X-Request-ID": "gw-boom-1"})
        assert resp.status_code == 500
        assert resp.json()["code"] == "INTERNAL"
        assert "kaboom" not in resp.text
        assert resp.headers["x-request-id"] == "gw-boom-1"
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.json()["request_id"] == "gw-boom-1"


class TestCleanup:
    async def test_expired_rows_removed(self, client: AsyncClient, sm):
        from app.modules.account.models import UsedRefreshToken, VerificationCode
        from app.workers.cleanup import cleanup_expired_rows

        async with sm() as session:
            session.add(
                VerificationCode(
                    channel="email",
                    target="u13800000150@test.local",
                    code_hash="0" * 64,
                    purpose="register",
                    expires_at=now_utc() - timedelta(days=8),
                )
            )
            session.add(
                UsedRefreshToken(jti="deadbeef" * 4, expires_at=now_utc() - timedelta(hours=1))
            )
            await session.commit()
            await session.execute(
                update(VerificationCode)
                .where(VerificationCode.target == "u13800000150@test.local")
                .values(created_at=now_utc() - timedelta(days=9))
            )
            await session.commit()

        counts = await cleanup_expired_rows(sm)
        assert counts["verification_codes"] >= 1
        assert counts["used_refresh_tokens"] >= 1

        async with sm() as session:
            left = (
                await session.execute(
                    select(VerificationCode).where(
                        VerificationCode.target == "u13800000150@test.local"
                    )
                )
            ).scalar_one_or_none()
            assert left is None
            assert (
                await session.execute(text("SELECT count(*) FROM used_refresh_tokens"))
            ).scalar_one() == 0

    async def test_last_heartbeat_of_a_component_is_kept(self, sm):
        """A component whose processes all stopped keeps its newest heartbeat row, older rows of
        gone processes go. Broken = a worker dead for a day reads "never seen" instead of down."""
        from app.core.workerstate import ServiceHeartbeat, component_liveness
        from app.workers.cleanup import cleanup_expired_rows

        now = now_utc()
        async with sm() as session:
            for instance_id, component, age in (
                ("gone-old", "prewarm", timedelta(days=3)),
                ("gone-last", "prewarm", timedelta(days=2)),
                ("gone-core", "core", timedelta(days=2)),
                ("live-core", "core", timedelta(seconds=5)),
            ):
                session.add(
                    ServiceHeartbeat(
                        instance_id=instance_id,
                        component=component,
                        role="worker",
                        started_at=now - timedelta(days=4),
                        last_seen_at=now - age,
                    )
                )
            await session.commit()

        counts = await cleanup_expired_rows(sm)
        assert counts["service_heartbeats"] == 2

        async with sm() as session:
            left = set(
                (await session.execute(select(ServiceHeartbeat.instance_id))).scalars().all()
            )
            liveness = await component_liveness(session, now)
        assert left == {"gone-last", "live-core"}
        assert liveness["prewarm"].alive == 0
        assert liveness["prewarm"].last_seen_at is not None
