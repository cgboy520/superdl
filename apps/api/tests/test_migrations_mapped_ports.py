"""Migration rehearsal on a scratch database: `d3806e718fc8` moves the SSH node port of every
instance that still holds one into `instances.node_ports`, asks the worker to write their port
policy and drops the port pool."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
BEFORE = "2e688f1fb737"
SCRATCH_DB = "mapped_ports_migration_scratch"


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


def _instance(name: str, status: str, with_ssh: bool, ssh_port: int | None) -> str:
    port = "NULL" if ssh_port is None else str(ssh_port)
    return (
        f"('{name}', 1, '{name}', 1, '{{}}'::jsonb, 1.0000, 1, 'img:x', '{status}', 0,"
        f" 'tenant-1', 't', '[]'::jsonb, {str(with_ssh).lower()}, {port})"
    )


_INSTANCES = [
    _instance("running", "running", True, 30123),
    _instance("stopped", "stopped", True, 31999),
    _instance("creating-before-its-port", "creating", True, None),
    _instance("service-without-ssh", "running", False, None),
    _instance("released", "released", True, 30500),
]


async def test_ssh_ports_move_into_node_ports_and_the_pool_is_dropped(scratch_url: str) -> None:
    """A failure hands every instance a new SSH port on upgrade, keeps a released instance's
    port recorded as held, or leaves a running instance without the policy that opens its port."""
    up = _alembic(scratch_url, "upgrade", BEFORE)
    assert up.returncode == 0, up.stderr
    engine = create_async_engine(scratch_url)
    statements = (
        "INSERT INTO users (status, low_balance_warn_hours, token_version, kyc_status)"
        " VALUES ('active', 24, 0, 'unverified')",
        "INSERT INTO skus (gpu_model, tier, gpu_cores_pct, vram_gb, vcpu, mem_gb,"
        " disk_gb, price_hourly, max_gpus_per_instance, status)"
        " VALUES ('RTX4090', 'shared', 50, 8, 8, 32, 100, 1.0000, 4, 'on')",
        "INSERT INTO instances (uuid, user_id, name, sku_id, spec, price_hourly, gpu_count,"
        " image_ref, status, version, k8s_namespace, jupyter_token, authorized_keys, with_ssh,"
        " ssh_port) VALUES " + ", ".join(_INSTANCES),
        "UPDATE port_allocations SET instance_id = instances.id FROM instances"
        " WHERE port_allocations.port = instances.ssh_port",
    )
    async with engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
    await engine.dispose()

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    engine = create_async_engine(scratch_url)
    async with engine.begin() as conn:
        rows = (await conn.execute(text("SELECT name, ports, node_ports FROM instances"))).all()
        columns = (
            (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'instances'"
                    )
                )
            )
            .scalars()
            .all()
        )
        pool = (await conn.execute(text("SELECT to_regclass('port_allocations')"))).scalar_one()
        converging = (
            (
                await conn.execute(
                    text(
                        "SELECT i.name FROM outbox_tasks t JOIN instances i"
                        " ON i.id = (t.payload->>'instance_id')::int"
                        " WHERE t.type = 'instance.converge' AND t.status = 'pending'"
                    )
                )
            )
            .scalars()
            .all()
        )
    await engine.dispose()

    assert {name: node_ports for name, _ports, node_ports in rows} == {
        "running": {"22": 30123},
        "stopped": {"22": 31999},
        "creating-before-its-port": {},
        "service-without-ssh": {},
        "released": {},
    }
    assert all(ports == [] for _name, ports, _node_ports in rows)
    assert sorted(converging) == ["running", "stopped"]
    assert "ssh_port" not in columns
    assert pool is None
