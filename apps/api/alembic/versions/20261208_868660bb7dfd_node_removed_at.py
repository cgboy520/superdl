"""Removed nodes leave the inventory: node_specs.removed_at marks a node the operator removed.

Data impact: inventory rows in status Missing whose node was removed (every enrollment of the node
is revoked and one carries the decommission mark) are deleted.

Revision ID: 868660bb7dfd
Revises: b41f6c2d8e57
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "868660bb7dfd"
down_revision: str | None = "b41f6c2d8e57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("node_specs", sa.Column("removed_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.execute(
        "DELETE FROM node_specs n WHERE n.status = 'Missing'"
        " AND EXISTS (SELECT 1 FROM node_enrollments e WHERE e.node_name = n.node_name"
        " AND e.status = 'revoked' AND e.error = 'node decommissioned')"
        " AND NOT EXISTS (SELECT 1 FROM node_enrollments e WHERE e.node_name = n.node_name"
        " AND e.status <> 'revoked')"
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
