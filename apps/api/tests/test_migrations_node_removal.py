"""Migration rehearsal on a scratch database: inventory rows of nodes the operator removed are
deleted and every other row stays; the nodes removed so far are listed for refusal and no other
name is; `alembic check` is clean."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

API_DIR = Path(__file__).resolve().parent.parent
BEFORE_REMOVED_AT = "b41f6c2d8e57"
BEFORE_REMOVALS = "868660bb7dfd"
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
    yield pg_url.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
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
    up = _alembic(scratch_url, "upgrade", BEFORE_REMOVED_AT)
    assert up.returncode == 0, up.stderr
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


def _dated_enrollment(
    seed: str,
    status: str,
    *,
    hostname: str,
    node_name: str | None,
    error: str | None,
    at: str,
    ran: bool = False,
) -> str:
    """ran: the machine started this install command (it reported at least once)."""
    mark = f"'{error}'" if error else "NULL"
    node = f"'{node_name}'" if node_name else "NULL"
    reported = f"'{at}'" if ran else "NULL"
    return (
        f"(repeat('{seed}', 64), 'shared', '{status}', now(), 1, '{hostname}', {node}, {mark},"
        f" '{at}', '{at}', {reported})"
    )


async def test_migration_lists_the_nodes_removed_so_far_for_refusal(scratch_url: str) -> None:
    """A failure either lets a machine removed before the upgrade register again, or refuses a
    node that is being installed again or is still in the inventory."""
    up = _alembic(scratch_url, "upgrade", BEFORE_REMOVALS)
    assert up.returncode == 0, up.stderr
    removed, later = "2026-11-01T00:00:00+00", "2026-11-02T00:00:00+00"
    earlier = "2026-10-01T00:00:00+00"
    decommissioned = "node decommissioned"
    engine = create_async_engine(scratch_url)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO node_specs (node_name, unlabeled, label_synced, gpu_count, gpu_used,"
                " vram_gb, vcpu, mem_gb, disk_gb, status, last_seen, removed_at) VALUES"
                f" ('removed-still-listed', false, false, 0, 0, 0, 0, 0, 0, 'Ready', now(),"
                f" '{removed}'),"
                " ('removed-but-back', false, false, 0, 0, 0, 0, 0, 0, 'Ready', now(), NULL)"
            )
        )
        await conn.execute(
            text(
                "INSERT INTO node_enrollments (token_hash, tier, status, expires_at, created_by,"
                " hostname, node_name, error, created_at, updated_at, last_report_at) VALUES "
                + ", ".join(
                    [
                        _dated_enrollment(
                            "a",
                            "revoked",
                            hostname="removed-gone",
                            node_name="removed-gone",
                            error=decommissioned,
                            at=removed,
                        ),
                        _dated_enrollment(
                            "b",
                            "revoked",
                            hostname="installing-again",
                            node_name="installing-again",
                            error=decommissioned,
                            at=removed,
                        ),
                        _dated_enrollment(
                            "c",
                            "installing",
                            hostname="installing-again",
                            node_name=None,
                            error=None,
                            at=later,
                            ran=True,
                        ),
                        _dated_enrollment(
                            "j",
                            "revoked",
                            hostname="removed-with-new-command",
                            node_name="removed-with-new-command",
                            error=decommissioned,
                            at=removed,
                        ),
                        _dated_enrollment(
                            "k",
                            "pending",
                            hostname="removed-with-new-command",
                            node_name=None,
                            error=None,
                            at=later,
                        ),
                        _dated_enrollment(
                            "d",
                            "revoked",
                            hostname="removed-with-stale-command",
                            node_name="removed-with-stale-command",
                            error=decommissioned,
                            at=removed,
                        ),
                        _dated_enrollment(
                            "e",
                            "expired",
                            hostname="removed-with-stale-command",
                            node_name=None,
                            error=None,
                            at=earlier,
                        ),
                        _dated_enrollment(
                            "f",
                            "revoked",
                            hostname="removed-but-back",
                            node_name="removed-but-back",
                            error=decommissioned,
                            at=removed,
                        ),
                        _dated_enrollment(
                            "g",
                            "revoked",
                            hostname="command-revoked-by-hand",
                            node_name="command-revoked-by-hand",
                            error=None,
                            at=removed,
                        ),
                        _dated_enrollment(
                            "h",
                            "failed",
                            hostname="failed-at-driver",
                            node_name="failed-at-driver",
                            error="step=driver; log tail: E: Unable to locate package",
                            at=later,
                        ),
                        _dated_enrollment(
                            "i",
                            "failed",
                            hostname="failed-unclassified",
                            node_name="failed-unclassified",
                            error="cards cannot serve the type",
                            at=later,
                        ),
                    ]
                )
            )
        )

    head = _alembic(scratch_url, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    async with engine.connect() as conn:
        barred = set((await conn.execute(text("SELECT node_name FROM node_removals"))).scalars())
        causes = dict(
            (
                await conn.execute(
                    text(
                        "SELECT hostname, error_code FROM node_enrollments WHERE status = 'failed'"
                    )
                )
            ).all()
        )
    await engine.dispose()
    assert barred == {
        "removed-still-listed",
        "removed-gone",
        "removed-with-stale-command",
        "removed-with-new-command",
    }
    assert causes == {"failed-at-driver": "step_failed", "failed-unclassified": None}

    check = _alembic(scratch_url, "check")
    assert check.returncode == 0, check.stdout + check.stderr
