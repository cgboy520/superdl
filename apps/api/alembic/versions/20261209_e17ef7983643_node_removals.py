"""Removed nodes stay out: node_removals lists the names the cluster refuses, the enrollment
carries the machine's guard token and the cause of a failure, the inventory marks nodes that run
the platform itself.

Data impact: node_removals is filled with the nodes removed so far (inventory rows marked removed,
and names whose enrollments were revoked by a removal, on which no later install command ran and
which are not in the inventory); failed enrollments get the cause their error text states.

Revision ID: e17ef7983643
Revises: 868660bb7dfd
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e17ef7983643"
down_revision: str | None = "868660bb7dfd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_removals",
        sa.Column("node_name", sa.String(length=253), nullable=False),
        sa.Column("removed_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("node_name", name=op.f("pk_node_removals")),
    )
    op.add_column(
        "node_enrollments", sa.Column("guard_token_hash", sa.String(length=64), nullable=True)
    )
    op.create_unique_constraint(
        op.f("uq_node_enrollments_guard_token_hash"), "node_enrollments", ["guard_token_hash"]
    )
    op.add_column("node_enrollments", sa.Column("error_code", sa.String(length=32), nullable=True))
    op.add_column(
        "node_specs", sa.Column("infra", sa.Boolean(), server_default="false", nullable=False)
    )
    for prefix, code in (
        ("step=", "step_failed"),
        ("install timed out", "timed_out"),
        ("hostname mismatch", "hostname_mismatch"),
    ):
        op.execute(
            f"UPDATE node_enrollments SET error_code = '{code}'"
            f" WHERE status = 'failed' AND error LIKE '{prefix}%'"
        )
    op.execute(
        "INSERT INTO node_removals (node_name, removed_at)"
        " SELECT node_name, removed_at FROM node_specs WHERE removed_at IS NOT NULL"
    )
    op.execute(
        "INSERT INTO node_removals (node_name, removed_at)"
        " SELECT g.node_name, g.removed_at FROM ("
        "   SELECT node_name, max(updated_at) AS removed_at FROM node_enrollments"
        "   WHERE node_name IS NOT NULL AND status = 'revoked' AND error = 'node decommissioned'"
        "   GROUP BY node_name) g"
        " WHERE NOT EXISTS (SELECT 1 FROM node_enrollments x"
        "   WHERE COALESCE(x.node_name, x.hostname) = g.node_name AND x.created_at > g.removed_at"
        "   AND x.last_report_at IS NOT NULL)"
        " AND NOT EXISTS (SELECT 1 FROM node_specs n WHERE n.node_name = g.node_name)"
        " ON CONFLICT (node_name) DO NOTHING"
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
