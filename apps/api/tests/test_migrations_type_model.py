"""Migration rehearsal on a scratch database: upgrade to the previous head, seed rows of the old
shape, upgrade to head, then assert the type backfill, the delisted SKUs, the abort on a
business-key collision, the alert move, the audit categories, the adjustment clean-up and a clean
`alembic check`."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
PREVIOUS_HEAD = "7c3e5a1d9b42"
SCRATCH_DB = "type_model_migration_scratch"

_SKU_INSERT = (
    "INSERT INTO skus (name, gpu_model, tier, pool_label, mig_profile, gpu_cores_pct, vram_gb,"
    " oversell_cores, vcpu, mem_gb, disk_gb, price_hourly, max_gpus_per_instance, status) VALUES "
)


def _sku(name: str, model: str, tier: str, pool: str, *, mig: str | None = None, vcpu: int = 8):
    profile = f"'{mig}'" if mig else "NULL"
    cores = 0 if tier == "cpu" else 50
    return (
        f"('{name}', '{model}', '{tier}', '{pool}', {profile}, {cores}, 8, 1.00, {vcpu}, 32, 100,"
        " 1.0000, 1, 'on')"
    )


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "SUPERDL_DATABASE_URL": url}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
async def scratch_url(pg_url: str) -> AsyncIterator[str]:
    admin = create_async_engine(pg_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{SCRATCH_DB}"'))
    await admin.dispose()
    url = pg_url.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    up = _alembic(url, "upgrade", PREVIOUS_HEAD)
    assert up.returncode == 0, up.stderr
    yield url
    admin = create_async_engine(pg_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))
    await admin.dispose()


async def _seed(url: str, *statements: str) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
    await engine.dispose()


async def test_type_model_migration_retypes_skus_and_enrollments(scratch_url: str) -> None:
    await _seed(
        scratch_url,
        _SKU_INSERT
        + ", ".join(
            [
                _sku("V100 dedicated", "V100-32G", "dedicated", "kata"),
                _sku("4090 shared", "RTX4090", "shared", "hami"),
                _sku("GA100 shared", "GA100-64G", "shared", "hami"),
                _sku("A100 soft share", "A100-80G", "shared", "hami"),
                _sku("H100 slice", "H100", "shared", "mig", mig="1g.10gb"),
                _sku("CPU 8C", "", "cpu", "cpu"),
            ]
        ),
        "INSERT INTO node_enrollments (token_hash, pool, status, expires_at, created_by) VALUES"
        " (repeat('a', 64), 'kata', 'joined', now(), 1),"
        " (repeat('b', 64), 'hami', 'joined', now(), 1),"
        " (repeat('c', 64), 'mig', 'installing', now(), 1),"
        " (repeat('d', 64), 'cpu', 'failed', now(), 1),"
        " (repeat('e', 64), 'hami', 'pending', now(), 1)",
    )

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    engine = create_async_engine(scratch_url)
    async with engine.connect() as conn:
        skus = {
            r.gpu_model: r.status
            for r in (await conn.execute(text("SELECT gpu_model, status FROM skus"))).all()
        }
        assert skus == {
            "V100-32G": "on",
            "RTX4090": "on",
            "GA100-64G": "on",
            "A100-80G": "off",
            "H100": "off",
            "": "on",
        }
        columns = {
            r[0]
            for r in (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'skus'"
                    )
                )
            ).all()
        }
        assert not {"pool_label", "name"} & columns
        enrollments = (
            await conn.execute(text("SELECT tier, pool, status FROM node_enrollments ORDER BY id"))
        ).all()
        assert [tuple(r) for r in enrollments] == [
            ("dedicated", "kata", "joined"),
            ("shared", "hami", "joined"),
            ("shared", "mig", "installing"),
            ("cpu", "cpu", "failed"),
            ("shared", None, "pending"),
        ]
        assert (await conn.execute(text("SELECT count(*) FROM mig_layouts"))).scalar() == 0
    await engine.dispose()

    check = _alembic(scratch_url, "check")
    assert check.returncode == 0, check.stdout + check.stderr


async def test_type_model_migration_aborts_on_a_business_key_collision(scratch_url: str) -> None:
    """Two CPU SKUs that differed only by pool collide once the pool column goes: the upgrade
    stops before any DDL and names both ids."""
    await _seed(
        scratch_url,
        _SKU_INSERT
        + ", ".join(
            [
                _sku("CPU on cpu nodes", "", "cpu", "cpu"),
                _sku("CPU on gpu nodes", "", "cpu", "hami"),
                _sku("4090 shared", "RTX4090", "shared", "hami"),
            ]
        ),
    )

    head = _alembic(scratch_url, "upgrade", "head")

    assert head.returncode != 0
    assert "ids 1,2;" in head.stderr
    current = _alembic(scratch_url, "current")
    assert PREVIOUS_HEAD in current.stdout
    engine = create_async_engine(scratch_url)
    async with engine.connect() as conn:
        pools = (await conn.execute(text("SELECT pool_label FROM skus ORDER BY id"))).scalars()
        assert list(pools) == ["cpu", "hami", "hami"]
    await engine.dispose()


async def _columns(conn, table: str) -> set[str]:
    rows = await conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
        {"t": table},
    )
    return {r[0] for r in rows.all()}


_NOTIFICATIONS = (
    "INSERT INTO notifications (user_id, type, title, content, severity, dedup_key, target_id,"
    " target_kind, acked_by, acked_at, created_at) VALUES"
    " (NULL, 'admin_alert', 'KubeDaemonSetRolloutStuck', 'DaemonSet rollout is stuck.',"
    " 'warning', 'am:abc123', NULL, NULL, NULL, NULL, now()),"
    " (NULL, 'admin_alert', 'Ticket waiting', 'T20261201-01 waits', 'warning', 'ticket-stale:5',"
    " '5', 'ticket', NULL, NULL, '2026-12-01T08:00:00Z'),"
    " (NULL, 'admin_alert', 'Price changed sharply', '10 to 16', 'critical', NULL, NULL, NULL, 1,"
    " '2026-12-02T09:00:00Z', '2026-12-02T08:00:00Z'),"
    " (NULL, 'admin_alert', 'Odd severity', 'x', 'error', 'odd:1', NULL, NULL, NULL, NULL, now()),"
    " (7, 'announcement', 'Maintenance', 'tonight', 'info', NULL, NULL, NULL, NULL, NULL, now())"
)
_AUDIT_ACTIONS = {
    "audit.recovery_probe": ("system", "system"),
    "admin.POST /api/admin/v1/auth/login": ("anonymous", "auth"),
    "admin.POST /api/admin/v1/auth/refresh": ("anonymous", "system"),
    "admin.PUT /api/admin/v1/me/password": ("admin", "auth"),
    "admin.POST /api/admin/v1/me/mfa/recovery-codes": ("admin", "auth"),
    "admin.POST /api/admin/v1/admins/3/mfa/reset": ("admin", "operator"),
    "admin.POST /api/admin/v1/tenants/1/freeze": ("admin", "operator"),
    "admin.GET /api/admin/v1/tenants": ("admin", "operator"),
    "POST /api/v1/auth/login": ("anonymous", "auth"),
    "POST /api/v1/auth/refresh": ("anonymous", "system"),
    "PUT /api/v1/me/password": ("user", "auth"),
    "POST /api/v1/instances": ("user", "tenant"),
    "POST /api/v1/webhooks/alipay": ("anonymous", "system"),
    "POST /api/v1/node-enroll/progress": ("anonymous", "system"),
}
_ADJUSTMENTS = (
    "INSERT INTO admin_adjustments (user_id, amount, reason, status, created_by, reviewed_by,"
    " review_comment, reviewed_at) VALUES"
    " (1, 25.50, 'applied', 'approved', 1, 2, 'ok', now()),"
    " (1, 10.00, 'never reviewed', 'pending', 1, NULL, NULL, NULL),"
    " (2, -5.00, 'turned down', 'rejected', 1, 2, 'no', now())"
)


async def test_migration_moves_alerts_files_audit_rows_and_drops_reviews(scratch_url: str) -> None:
    """Fails when the upgrade loses a platform notice or an applied adjustment, keeps a
    stateless Alertmanager row, leaves an old audit row without a category, or leaves a column or
    constraint of the dropped review flow behind."""
    audit_values = ", ".join(
        f"('{actor}', '{action}', 200)" for action, (actor, _category) in _AUDIT_ACTIONS.items()
    )
    await _seed(
        scratch_url,
        _NOTIFICATIONS,
        f"INSERT INTO audit_log (actor_type, action, result) VALUES {audit_values}",
        _ADJUSTMENTS,
        "INSERT INTO announcements (title, content, status, reached, created_by, revoked_by,"
        " revoked_at, revoke_reason) VALUES ('t', 'c', 'revoked', 3, 1, 1, now(), 'typo')",
    )

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    engine = create_async_engine(scratch_url)
    async with engine.connect() as conn:
        left = (await conn.execute(text("SELECT type, title FROM notifications"))).all()
        assert [tuple(r) for r in left] == [("announcement", "Maintenance")]
        assert not {"acked_by", "acked_at"} & await _columns(conn, "notifications")

        alerts = (
            await conn.execute(
                text(
                    "SELECT source, kind, rule, dedup_key, severity, state, title, summary,"
                    " target_kind, target_id, resolved_reason, acked_by, occurrences,"
                    " to_char(first_seen_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'),"
                    " to_char(resolved_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI')"
                    " FROM admin_alerts ORDER BY id"
                )
            )
        ).all()
        assert [tuple(r) for r in alerts] == [
            (
                "platform",
                "notice",
                "legacy",
                "legacy:2",
                "warning",
                "firing",
                "Ticket waiting",
                "T20261201-01 waits",
                "ticket",
                "5",
                None,
                None,
                1,
                "2026-12-01 08:00",
                None,
            ),
            (
                "platform",
                "notice",
                "legacy",
                "legacy:3",
                "critical",
                "resolved",
                "Price changed sharply",
                "10 to 16",
                None,
                None,
                "acked",
                1,
                1,
                "2026-12-02 08:00",
                "2026-12-02 09:00",
            ),
            (
                "platform",
                "notice",
                "legacy",
                "legacy:4",
                "info",
                "firing",
                "Odd severity",
                "x",
                None,
                None,
                None,
                None,
                1,
                alerts[2][13],
                None,
            ),
        ]

        filed = (
            await conn.execute(text("SELECT action, category, action_key FROM audit_log"))
        ).all()
        assert {r[0]: r[1] for r in filed} == {
            action: category for action, (_actor, category) in _AUDIT_ACTIONS.items()
        }
        assert {r[2] for r in filed} == {None}

        adjustments = (
            await conn.execute(text("SELECT user_id, amount::text, reason FROM admin_adjustments"))
        ).all()
        assert [tuple(r) for r in adjustments] == [(1, "25.50", "applied")]
        assert not {"status", "reviewed_by", "review_comment", "reviewed_at"} & await _columns(
            conn, "admin_adjustments"
        )
        checks = (
            await conn.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'c'"
                    " AND conrelid = 'admin_adjustments'::regclass"
                )
            )
        ).scalars()
        assert list(checks) == ["ck_admin_adjustments_amount_nonzero"]
        assert "revoke_reason" not in await _columns(conn, "announcements")
        for table in (
            "service_heartbeats",
            "scheduled_job_runs",
            "health_checks",
            "health_transitions",
        ):
            assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar() == 0
    await engine.dispose()

    check = _alembic(scratch_url, "check")
    assert check.returncode == 0, check.stdout + check.stderr
