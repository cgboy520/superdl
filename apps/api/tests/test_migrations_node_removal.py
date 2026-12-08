"""Migration rehearsal on a scratch database: inventory rows of nodes the operator removed are
deleted, every other row stays, and `alembic check` is clean."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
PREVIOUS_HEAD = "b41f6c2d8e57"
SCRATCH_DB = "node_removal_migration_scratch"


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


def _spec(name: str, status: str) -> str:
    return f"('{name}', false, false, 0, 0, 0, 0, 0, 0, '{status}', now())"


def _enrollment(seed: str, name: str, status: str, error: str | None) -> str:
    mark = f"'{error}'" if error else "NULL"
    return f"(repeat('{seed}', 64), 'shared', '{status}', now(), 1, '{name}', {mark})"


async def test_migration_deletes_the_rows_of_removed_nodes_only(scratch_url: str) -> None:
    """A failure either keeps removed nodes listed as lost or drops a node that is merely lost."""
    engine = create_async_engine(scratch_url)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO node_specs (node_name, unlabeled, label_synced, gpu_count, gpu_used,"
                " vram_gb, vcpu, mem_gb, disk_gb, status, last_seen) VALUES "
                + ", ".join(
                    [
                        _spec("removed", "Missing"),
                        _spec("lost-never-enrolled", "Missing"),
                        _spec("lost-after-rejoin", "Missing"),
                        _spec("removed-but-back", "Ready"),
                        _spec("lost-token-revoked", "Missing"),
                    ]
                )
            )
        )
        await conn.execute(
            text(
                "INSERT INTO node_enrollments (token_hash, tier, status, expires_at, created_by,"
                " node_name, error) VALUES "
                + ", ".join(
                    [
                        _enrollment("a", "removed", "revoked", "node decommissioned"),
                        _enrollment("b", "lost-after-rejoin", "revoked", "node decommissioned"),
                        _enrollment("c", "lost-after-rejoin", "joined", None),
                        _enrollment("d", "removed-but-back", "revoked", "node decommissioned"),
                        _enrollment("e", "lost-token-revoked", "revoked", None),
                    ]
                )
            )
        )

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT node_name, removed_at FROM node_specs"))).all()
    await engine.dispose()
    assert {name for name, _ in rows} == {
        "lost-never-enrolled",
        "lost-after-rejoin",
        "removed-but-back",
        "lost-token-revoked",
    }
    assert all(removed_at is None for _, removed_at in rows)

    check = _alembic(scratch_url, "check")
    assert check.returncode == 0, check.stdout + check.stderr
