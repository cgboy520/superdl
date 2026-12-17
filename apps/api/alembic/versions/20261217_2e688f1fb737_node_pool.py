"""Node pool: one column holds a node's pool.

Data impact: node_specs.pool is filled from the type switch on record (desired_pool), else the
pool of the node's newest joined or failed install, else the pool label last observed on the
node; a value that is no pool leaves it empty. node_specs.pool_label, desired_pool, unlabeled and
label_synced are dropped. labels_applied starts false and is written by the worker's first node
pass.

Revision ID: 2e688f1fb737
Revises: 74b98dc66132
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2e688f1fb737"
down_revision: str | None = "74b98dc66132"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BACKFILL = """
UPDATE node_specs n
SET pool = v.pool
FROM (
    SELECT
        s.id,
        COALESCE(
            NULLIF(s.desired_pool, ''),
            (
                SELECT e.pool
                FROM node_enrollments e
                WHERE e.node_name = s.node_name
                  AND e.status IN ('joined', 'failed')
                  AND e.pool IS NOT NULL AND e.pool <> ''
                ORDER BY e.id DESC
                LIMIT 1
            ),
            s.pool_label
        ) AS pool
    FROM node_specs s
) v
WHERE v.id = n.id AND v.pool IN ('kata', 'hami', 'mig', 'cpu')
"""


def upgrade() -> None:
    op.add_column("node_specs", sa.Column("pool", sa.String(length=8), nullable=True))
    op.add_column(
        "node_specs",
        sa.Column("labels_applied", sa.Boolean(), server_default="false", nullable=False),
    )
    op.execute(_BACKFILL)
    op.drop_column("node_specs", "desired_pool")
    op.drop_column("node_specs", "label_synced")
    op.drop_column("node_specs", "unlabeled")
    op.drop_column("node_specs", "pool_label")


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
