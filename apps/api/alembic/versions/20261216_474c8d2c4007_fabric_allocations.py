"""R9 fabric allocations: one VLAN + /24 per account, one address per instance.

Data impact: none; two new empty tables, filled when an instance of an enabled account first gets a
Pod on the fabric (fabric_enabled stays off by default).

Revision ID: 474c8d2c4007
Revises: 62bc0bf1116a
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "474c8d2c4007"
down_revision: str | None = "62bc0bf1116a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fabric_accounts",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("vlan", sa.Integer(), nullable=False),
        sa.Column("subnet", sa.String(length=18), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_fabric_accounts")),
        sa.UniqueConstraint("subnet", name=op.f("uq_fabric_accounts_subnet")),
        sa.UniqueConstraint("vlan", name=op.f("uq_fabric_accounts_vlan")),
    )
    op.create_table(
        "fabric_addresses",
        sa.Column("instance_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("instance_id", name=op.f("pk_fabric_addresses")),
        sa.UniqueConstraint("user_id", "address", name=op.f("uq_fabric_addresses_user_id_address")),
    )
    op.create_index(
        op.f("ix_fabric_addresses_user_id"), "fabric_addresses", ["user_id"], unique=False
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
