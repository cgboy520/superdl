"""Allocation ledger: admission places an instance on a node; overselling is gone.

Data impact: skus.oversell_cores is dropped (every shared card now sells exactly its 100% of
compute); node_specs.gpu_used and node_specs.mig_slices_used are dropped (usage is read from the
ledger). node_allocations is filled for every instance that has a Pod, and for stopped or frozen
instances with an active subscription, on the node they last ran on; shared-pool rows start
without cards and get them on the worker's first reconcile round, from their Pod or, without a
Pod, from the free cards. An instance whose node is unknown (it was being created during the
upgrade) or no longer in the inventory gets no row: the first fails at its creation timeout,
the second is placed again at its next start. The node budgets (cards, CPU, memory, disk, VFs)
start empty: nothing is admitted until the worker's first node patrol has written them.

Revision ID: 74b98dc66132
Revises: 3e7a5c90b1d4
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "74b98dc66132"
down_revision: str | None = "3e7a5c90b1d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BACKFILL = """
INSERT INTO node_allocations
    (instance_id, node_name, pool, gpus, gpu_cores_pct, vram_mb, cards, cpu_m, mem_mi, fabric_vf)
SELECT
    i.id,
    i.node_name,
    CASE WHEN i.gpu_count = 0 THEN n.pool_label ELSE i.spec->>'pool_label' END,
    i.gpu_count,
    COALESCE((i.spec->>'gpu_cores_pct')::int, 100),
    CASE WHEN i.spec->>'pool_label' = 'hami'
         THEN COALESCE((i.spec->>'vram_gb')::int, 0) * 1024 ELSE 0 END,
    '[]'::jsonb,
    (i.spec->>'vcpu')::int * GREATEST(i.gpu_count, 1) * 1000,
    (i.spec->>'mem_gb')::int * GREATEST(i.gpu_count, 1) * 1024,
    false
FROM instances i
JOIN node_specs n ON n.node_name = i.node_name AND n.pool_label IS NOT NULL
WHERE i.status IN ('creating', 'starting', 'running', 'stopping', 'releasing')
   OR (
        i.status IN ('stopped', 'frozen')
        AND EXISTS (
            SELECT 1 FROM subscriptions s
            WHERE s.instance_id = i.id AND s.status = 'active' AND s.expires_at > now()
        )
   )
"""


def upgrade() -> None:
    op.create_table(
        "node_allocations",
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("node_name", sa.String(length=253), nullable=False),
        sa.Column("pool", sa.String(length=8), nullable=False),
        sa.Column("gpus", sa.Integer(), nullable=False),
        sa.Column("gpu_cores_pct", sa.Integer(), nullable=False),
        sa.Column("vram_mb", sa.Integer(), nullable=False),
        sa.Column("cards", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cpu_m", sa.Integer(), nullable=False),
        sa.Column("mem_mi", sa.Integer(), nullable=False),
        sa.Column("fabric_vf", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["instance_id"],
            ["instances.id"],
            name=op.f("fk_node_allocations_instance_id_instances"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("instance_id", name=op.f("pk_node_allocations")),
    )
    op.create_index(
        op.f("ix_node_allocations_node_name"), "node_allocations", ["node_name"], unique=False
    )
    op.add_column(
        "cluster_status",
        sa.Column("runtime_overheads", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "node_specs",
        sa.Column(
            "gpu_cards",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    for column in ("tenant_cpu_m", "tenant_mem_mi", "tenant_disk_gi", "fabric_vfs"):
        op.add_column(
            "node_specs", sa.Column(column, sa.Integer(), server_default="0", nullable=False)
        )
    op.drop_column("node_specs", "mig_slices_used")
    op.drop_column("node_specs", "gpu_used")
    op.drop_column("skus", "oversell_cores")
    op.execute(_BACKFILL)


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
