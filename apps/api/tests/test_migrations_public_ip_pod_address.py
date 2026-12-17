"""Migration rehearsal on a scratch database: `db34821d6756` drops the port lists and convergence
counters of public IP bindings and hands every unreleased binding and pool row to its new task."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
BEFORE = "d3806e718fc8"
SCRATCH_DB = "public_ip_pod_address_migration_scratch"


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


def _binding(n: int, status: str) -> str:
    return (
        f"('b{n}', '203.0.113.{n}', '10.24.2.{n}', {n}, 1, '[]'::jsonb, '{status}',"
        " now() + interval '30 days')"
    )


async def test_bindings_and_pool_rows_get_their_new_tasks(scratch_url: str) -> None:
    """A failure leaves an unreleased binding without its address pool and policy after the
    upgrade, or keeps tasks no handler takes."""
    up = _alembic(scratch_url, "upgrade", BEFORE)
    assert up.returncode == 0, up.stderr
    engine = create_async_engine(scratch_url)
    statements = (
        "INSERT INTO public_ips (address, bind_address, status)"
        " VALUES ('203.0.113.1', '10.24.2.1', 'available'),"
        " ('203.0.113.9', '10.24.2.9', 'disabled')",
        "INSERT INTO public_ip_bindings (uuid, address, bind_address, instance_id, user_id,"
        " ports, status, paid_through) VALUES "
        + ", ".join((_binding(1, "active"), _binding(2, "releasing"), _binding(3, "released"))),
        "INSERT INTO outbox_tasks (type, payload, status, retries) VALUES"
        " ('publicip.apply', '{\"binding_id\": 1}', 'pending', 0),"
        " ('publicip.release', '{\"binding_id\": 3}', 'done', 0),"
        " ('instance.converge', '{\"instance_id\": 1}', 'pending', 0)",
    )
    async with engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
    await engine.dispose()

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    engine = create_async_engine(scratch_url)
    async with engine.begin() as conn:
        tasks = (
            await conn.execute(text("SELECT type, payload FROM outbox_tasks ORDER BY id"))
        ).all()
        columns = (
            (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'public_ip_bindings'"
                    )
                )
            )
            .scalars()
            .all()
        )
    await engine.dispose()

    assert [(kind, payload) for kind, payload in tasks] == [
        ("instance.converge", {"instance_id": 1}),
        ("publicip.converge", {"binding_id": 1}),
        ("publicip.converge", {"binding_id": 2}),
        ("publicip.pool", {"bind_address": "10.24.2.1"}),
        ("publicip.pool", {"bind_address": "10.24.2.9"}),
    ]
    assert not {"ports", "generation", "applied_generation", "applied_node"} & set(columns)
