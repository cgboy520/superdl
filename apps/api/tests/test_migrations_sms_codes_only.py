"""Migration rehearsal on a scratch database: `3e7a5c90b1d4` drops the notification SMS settings
(sms_template_notice, oncall_phone) and every notify.sms outbox task whatever its status, and keeps
other settings and tasks."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
BEFORE = "8b3f61d0a2c7"
SCRATCH_DB = "sms_codes_only_migration_scratch"
STATUSES = ("pending", "running", "done", "dead", "discarded")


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
    yield pg_url.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    admin = create_async_engine(pg_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'))
    await admin.dispose()


async def test_drops_notification_sms_settings_and_tasks_only(scratch_url: str) -> None:
    """A failure leaves dead notification SMS config or tasks behind, or deletes unrelated rows."""
    up = _alembic(scratch_url, "upgrade", BEFORE)
    assert up.returncode == 0, up.stderr
    engine = create_async_engine(scratch_url)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO platform_settings (key, value, updated_at) VALUES"
                " ('sms_template_notice', 'SMS_1', now()),"
                " ('oncall_phone', '+8613900001111', now()),"
                " ('sms_template_verify', 'SMS_2', now()),"
                " ('grafana_url', 'https://g.test', now())"
            )
        )
        for status in STATUSES:
            for type_ in ("notify.sms", "orgs.invite_notify"):
                await conn.execute(
                    text(
                        "INSERT INTO outbox_tasks (type, payload, status, retries, next_retry_at,"
                        " created_at) VALUES (:t, '{}', :s, 0, now(), now())"
                    ),
                    {"t": type_, "s": status},
                )
    await engine.dispose()

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    engine = create_async_engine(scratch_url)
    async with engine.begin() as conn:
        keys = (
            (await conn.execute(text("SELECT key FROM platform_settings ORDER BY key")))
            .scalars()
            .all()
        )
        assert keys == ["grafana_url", "sms_template_verify"]
        tasks = (
            await conn.execute(text("SELECT type, status FROM outbox_tasks ORDER BY status"))
        ).all()
        assert [t.type for t in tasks] == ["orgs.invite_notify"] * len(STATUSES)
        assert sorted(t.status for t in tasks) == sorted(STATUSES)
    await engine.dispose()
