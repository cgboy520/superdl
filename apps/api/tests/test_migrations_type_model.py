"""Type-model migration rehearsal on a scratch database: upgrade to the previous head, seed
pool-era SKUs and enrollments, upgrade to head, then assert the type backfill, the delisted SKUs,
the abort on a business-key collision and a clean `alembic check`."""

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
