"""Migration rehearsal on a scratch database: every node keeps the pool it was pinned to when
the three pool columns become one."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
BEFORE_NODE_POOL = "74b98dc66132"
SCRATCH_DB = "node_pool_migration_scratch"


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


def _spec(name: str, label: str | None, desired: str | None) -> str:
    def lit(v: str | None) -> str:
        return f"'{v}'" if v is not None else "NULL"

    return (
        f"('{name}', {lit(label)}, {str(label is None).lower()}, true, {lit(desired)}, 4, 24, 64,"
        " 256, 1000, 'Ready', now())"
    )


def _enrollment(token: str, node: str, status: str, pool: str | None) -> str:
    on = f"'{pool}'" if pool else "NULL"
    return (
        f"('{token}', 'shared', '{status}', now() + interval '1 hour', 1, '{node}', '{node}', {on})"
    )


async def test_every_node_keeps_the_pool_it_was_pinned_to(scratch_url: str) -> None:
    """A failure moves a node to another pool at the upgrade (its labels would be rewritten
    under running instances) or leaves a node the platform labelled without a pool."""
    up = _alembic(scratch_url, "upgrade", BEFORE_NODE_POOL)
    assert up.returncode == 0, up.stderr
    engine = create_async_engine(scratch_url)
    statements = (
        "INSERT INTO node_specs (node_name, pool_label, unlabeled, label_synced, desired_pool,"
        " gpu_count, vram_gb, vcpu, mem_gb, disk_gb, status, last_seen) VALUES "
        + ", ".join(
            [
                _spec("switching", "hami", "kata"),
                _spec("switched-after-join", "kata", "kata"),
                _spec("joined", "hami", None),
                _spec("reinstalled", "hami", None),
                _spec("failed-late", "mig", None),
                _spec("label-lost", None, None),
                _spec("labelled-by-hand", "cpu", None),
                _spec("never-enrolled", None, None),
                _spec("not-a-pool", "something-else", None),
            ]
        ),
        "INSERT INTO node_enrollments (token_hash, tier, status, expires_at, created_by,"
        " hostname, node_name, pool) VALUES "
        + ", ".join(
            [
                _enrollment("a", "switched-after-join", "joined", "hami"),
                _enrollment("b", "joined", "joined", "hami"),
                _enrollment("c", "reinstalled", "joined", "hami"),
                _enrollment("d", "reinstalled", "joined", "kata"),
                _enrollment("e", "reinstalled", "pending", None),
                _enrollment("f", "failed-late", "failed", "mig"),
                _enrollment("g", "label-lost", "joined", "kata"),
                _enrollment("h", "never-enrolled", "revoked", "hami"),
            ]
        ),
    )
    async with engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT node_name, pool FROM node_specs"))).all()
        columns = set(
            (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'node_specs'"
                    )
                )
            ).scalars()
        )
        applied = set((await conn.execute(text("SELECT labels_applied FROM node_specs"))).scalars())
    await engine.dispose()

    assert {row.node_name: row.pool for row in rows} == {
        "switching": "kata",
        "switched-after-join": "kata",
        "joined": "hami",
        "reinstalled": "kata",
        "failed-late": "mig",
        "label-lost": "kata",
        "labelled-by-hand": "cpu",
        "never-enrolled": None,
        "not-a-pool": None,
    }
    assert not columns & {"pool_label", "desired_pool", "unlabeled", "label_synced"}
    assert applied == {False}
