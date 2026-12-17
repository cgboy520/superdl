"""Migration rehearsal on a scratch database: the allocation ledger is filled from the instances
that hold capacity at the upgrade, and from no other."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
BEFORE_LEDGER = "3e7a5c90b1d4"
SCRATCH_DB = "allocation_ledger_migration_scratch"

_SHARED = '{"pool_label": "hami", "gpu_cores_pct": 50, "vram_gb": 8, "vcpu": 8, "mem_gb": 32}'
_DEDICATED = '{"pool_label": "kata", "gpu_cores_pct": 100, "vram_gb": 24, "vcpu": 16, "mem_gb": 64}'
_CPU = '{"pool_label": "cpu", "vcpu": 4, "mem_gb": 8}'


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


def _instance(name: str, status: str, spec: str, gpus: int, node: str | None) -> str:
    on = f"'{node}'" if node else "NULL"
    return (
        f"('{name}', 1, '{name}', 1, '{spec}'::jsonb, 1.0000, {gpus}, 'img:x', '{status}', 0,"
        f" 'tenant-1', 't', '[]'::jsonb, {on})"
    )


_INSTANCES = [
    _instance("shared-running", "running", _SHARED, 1, "s-1"),
    _instance("dedicated-two-cards", "starting", _DEDICATED, 2, "d-1"),
    _instance("cpu-on-shared-node", "running", _CPU, 0, "s-1"),
    _instance("stopped-subscribed", "stopped", _SHARED, 1, "s-1"),
    _instance("stopped-expired", "frozen", _SHARED, 1, "s-1"),
    _instance("stopped-on-demand", "stopped", _SHARED, 1, "s-1"),
    _instance("released", "released", _SHARED, 1, "s-1"),
    _instance("creating-no-node", "creating", _SHARED, 1, None),
    _instance("running-on-a-lost-node", "running", _SHARED, 1, "gone-1"),
]


async def test_backfill_gives_a_row_to_every_instance_that_holds_capacity(scratch_url: str) -> None:
    """A failure sells the cards of running instances or of paid stopped ones a second time, or
    keeps capacity for instances that hold none."""
    up = _alembic(scratch_url, "upgrade", BEFORE_LEDGER)
    assert up.returncode == 0, up.stderr
    engine = create_async_engine(scratch_url)
    statements = (
        "INSERT INTO users (status, low_balance_warn_hours, token_version, kyc_status)"
        " VALUES ('active', 24, 0, 'unverified')",
        "INSERT INTO skus (gpu_model, tier, gpu_cores_pct, vram_gb, oversell_cores, vcpu, mem_gb,"
        " disk_gb, price_hourly, max_gpus_per_instance, status)"
        " VALUES ('RTX4090', 'shared', 50, 8, 1.50, 8, 32, 100, 1.0000, 4, 'on')",
        "INSERT INTO node_specs (node_name, pool_label, unlabeled, label_synced, gpu_count,"
        " gpu_used, vram_gb, vcpu, mem_gb, disk_gb, status, last_seen) VALUES"
        " ('s-1', 'hami', false, true, 4, 2, 24, 64, 256, 1000, 'Ready', now()),"
        " ('d-1', 'kata', false, true, 4, 2, 24, 64, 256, 1000, 'Ready', now())",
        "INSERT INTO instances (uuid, user_id, name, sku_id, spec, price_hourly, gpu_count,"
        " image_ref, status, version, k8s_namespace, jupyter_token, authorized_keys, node_name)"
        " VALUES " + ", ".join(_INSTANCES),
        "INSERT INTO subscriptions (user_id, instance_id, sku_id, period, period_count,"
        " unit_price, amount_paid, started_at, expires_at, status)"
        " SELECT 1, id, 1, 'month', 1, 100, 100, now() - interval '1 day',"
        " now() + CASE WHEN name = 'stopped-expired' THEN - interval '1 hour'"
        " ELSE interval '29 days' END, 'active'"
        " FROM instances WHERE name IN ('stopped-subscribed', 'stopped-expired')",
    )
    async with engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT i.name, a.node_name, a.pool, a.gpus, a.gpu_cores_pct, a.vram_mb,"
                    " a.cards::text, a.cpu_m, a.mem_mi, a.fabric_vf FROM node_allocations a"
                    " JOIN instances i ON i.id = a.instance_id ORDER BY i.id"
                )
            )
        ).all()
    await engine.dispose()
    assert [tuple(row) for row in rows] == [
        ("shared-running", "s-1", "hami", 1, 50, 8192, "[]", 8000, 32768, False),
        ("dedicated-two-cards", "d-1", "kata", 2, 100, 0, "[]", 32000, 131072, False),
        ("cpu-on-shared-node", "s-1", "hami", 0, 100, 0, "[]", 4000, 8192, False),
        ("stopped-subscribed", "s-1", "hami", 1, 50, 8192, "[]", 8000, 32768, False),
    ]
    check = _alembic(scratch_url, "check")
    assert check.returncode == 0, check.stdout + check.stderr
