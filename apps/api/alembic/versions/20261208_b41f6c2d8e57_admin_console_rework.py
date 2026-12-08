"""Type model: operators pick a type, the platform derives the mechanism.

Data impact:
- skus.pool_label and skus.name are dropped (the pool is computed from tier + model, the label is
  composed by the consoles); the business key becomes (gpu_model, tier, mig_profile,
  gpu_cores_pct, vcpu, mem_gb).
- SKUs whose mechanism changes are taken off sale: every SKU of the mig pool, and shared SKUs sold
  through hami on a model that now shares through MIG. They are listed again from the console.
- The upgrade aborts, naming the ids, when two SKUs collide on the new business key (CPU SKUs
  that differed only by pool); remove one of each group and run it again.
- node_enrollments gains tier (kata → dedicated, cpu → cpu, anything else → shared); pool becomes
  nullable and is cleared on pending rows, which derive it at bootstrap.
- node_specs gains the observed MIG layout columns; mig_layouts is created empty.

Revision ID: b41f6c2d8e57
Revises: 7c3e5a1d9b42
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b41f6c2d8e57"
down_revision: str | None = "7c3e5a1d9b42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Families with a row in core/gpu_models.MIG_PROFILES at this revision; GA100 must not match A100.
_MIG_MODEL_RE = "(^|[^A-Z0-9])(A30|A100|H100|H200|B200|GB200)([^0-9]|$)"


def _retype_skus() -> None:
    op.execute("UPDATE skus SET status = 'off' WHERE pool_label = 'mig'")
    op.execute(
        "UPDATE skus SET status = 'off' WHERE tier = 'shared' AND pool_label = 'hami'"
        f" AND upper(gpu_model) ~ '{_MIG_MODEL_RE}'"
    )
    collisions = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT string_agg(id::text, ',' ORDER BY id) FROM skus"
                " GROUP BY gpu_model, tier, mig_profile, gpu_cores_pct, vcpu, mem_gb"
                " HAVING count(*) > 1"
            )
        )
        .scalars()
        .all()
    )
    if collisions:
        raise RuntimeError(
            "SKUs collide on the new business key (gpu_model, tier, mig_profile, gpu_cores_pct,"
            f" vcpu, mem_gb): ids {' | '.join(collisions)}; delete one of each group and retry"
        )
    op.drop_index("uq_skus_business_key", table_name="skus")
    op.drop_column("skus", "pool_label")
    op.drop_column("skus", "name")
    op.create_index(
        "uq_skus_business_key",
        "skus",
        ["gpu_model", "tier", "mig_profile", "gpu_cores_pct", "vcpu", "mem_gb"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def _retype_nodes() -> None:
    op.add_column("node_enrollments", sa.Column("tier", sa.String(16), nullable=True))
    op.execute(
        "UPDATE node_enrollments SET tier = CASE pool WHEN 'kata' THEN 'dedicated'"
        " WHEN 'cpu' THEN 'cpu' ELSE 'shared' END"
    )
    op.alter_column("node_enrollments", "tier", nullable=False)
    op.alter_column("node_enrollments", "pool", existing_type=sa.String(8), nullable=True)
    op.execute("UPDATE node_enrollments SET pool = NULL WHERE status = 'pending'")
    op.add_column("node_specs", sa.Column("mig_profile", sa.String(16), nullable=True))
    op.add_column(
        "node_specs", sa.Column("mig_slices", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "node_specs",
        sa.Column("mig_slices_used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("node_specs", sa.Column("mig_state", sa.String(16), nullable=True))
    op.create_table(
        "mig_layouts",
        sa.Column("gpu_model", sa.String(32), primary_key=True),
        sa.Column("profile", sa.String(16), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def upgrade() -> None:
    _retype_skus()
    _retype_nodes()


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
