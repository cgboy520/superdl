"""Mapped ports: an instance's ports and their node ports live on the instance.

Data impact: instances.node_ports is filled with the SSH node port of every unreleased instance
(key "22"), so its Service keeps the port, and every running, stopped or frozen one of them gets
an instance.converge task, so the worker writes the policy that opens the port;
instances.ssh_port and the table port_allocations are dropped, with the record of which ports were
blocked.

Revision ID: d3806e718fc8
Revises: 2e688f1fb737
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d3806e718fc8"
down_revision: str | None = "2e688f1fb737"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BACKFILL = """
UPDATE instances
SET node_ports = jsonb_build_object('22', ssh_port)
WHERE ssh_port IS NOT NULL AND with_ssh AND status <> 'released'
"""

_CONVERGE = """
INSERT INTO outbox_tasks (type, payload, status, retries)
SELECT 'instance.converge', jsonb_build_object('instance_id', id), 'pending', 0
FROM instances
WHERE node_ports <> '{}'::jsonb AND status IN ('running', 'stopped', 'frozen')
"""


def upgrade() -> None:
    op.add_column(
        "instances",
        sa.Column(
            "ports", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
    )
    op.add_column(
        "instances",
        sa.Column(
            "node_ports",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.execute(_BACKFILL)
    op.execute(_CONVERGE)
    op.drop_column("instances", "ssh_port")
    op.drop_table("port_allocations")


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
