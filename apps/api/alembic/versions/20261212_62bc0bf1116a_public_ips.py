"""Public IPs for dedicated instances: the address pool, bindings and their monthly bills.

Data impact: none; new tables public_ips, public_ip_bindings and bills_public_ip;
balance_ledger.ref_type admits bill_public_ip.

Revision ID: 62bc0bf1116a
Revises: 3f9a1c7d52be
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "62bc0bf1116a"
down_revision: str | None = "3f9a1c7d52be"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bills_public_ip",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("binding_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("period_end", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_bills_public_ip_amount_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bills_public_ip")),
        sa.UniqueConstraint(
            "binding_id", "period_start", name=op.f("uq_bills_public_ip_binding_id_period_start")
        ),
    )
    op.create_index(
        op.f("ix_bills_public_ip_created_at"), "bills_public_ip", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_bills_public_ip_user_id"), "bills_public_ip", ["user_id"], unique=False
    )
    op.create_table(
        "public_ips",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("bind_address", sa.String(length=15), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('available', 'disabled')", name=op.f("ck_public_ips_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_public_ips")),
        sa.UniqueConstraint("address", name=op.f("uq_public_ips_address")),
        sa.UniqueConstraint("bind_address", name=op.f("uq_public_ips_bind_address")),
    )
    op.create_table(
        "public_ip_bindings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("public_ip_id", sa.Integer(), nullable=True),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("bind_address", sa.String(length=15), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("ports", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("generation", sa.Integer(), server_default="1", nullable=False),
        sa.Column("applied_generation", sa.Integer(), server_default="0", nullable=False),
        sa.Column("applied_node", sa.String(length=253), nullable=True),
        sa.Column("paid_through", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("warned_for", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("release_reason", sa.String(length=24), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'releasing', 'released')",
            name=op.f("ck_public_ip_bindings_status"),
        ),
        sa.ForeignKeyConstraint(
            ["public_ip_id"],
            ["public_ips.id"],
            name=op.f("fk_public_ip_bindings_public_ip_id_public_ips"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_public_ip_bindings")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_public_ip_bindings_user_id_idempotency_key")
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_public_ip_bindings_uuid")),
    )
    op.create_index(
        op.f("ix_public_ip_bindings_address"), "public_ip_bindings", ["address"], unique=False
    )
    op.create_index(
        op.f("ix_public_ip_bindings_instance_id"),
        "public_ip_bindings",
        ["instance_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_public_ip_bindings_status"), "public_ip_bindings", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_public_ip_bindings_user_id"), "public_ip_bindings", ["user_id"], unique=False
    )
    op.create_index(
        "uq_public_ip_bindings_live_instance",
        "public_ip_bindings",
        ["instance_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'released'"),
    )
    op.create_index(
        "uq_public_ip_bindings_live_public_ip",
        "public_ip_bindings",
        ["public_ip_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'released'"),
    )

    op.drop_constraint(op.f("ck_balance_ledger_ref_type"), "balance_ledger", type_="check")
    op.create_check_constraint(
        op.f("ck_balance_ledger_ref_type"),
        "balance_ledger",
        "ref_type IS NULL OR ref_type IN ('bill_hourly', 'bill_daily_disk', 'order', "
        "'adjustment', 'refund_request', 'subscription', 'org_transfer', 'bill_public_ip')",
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
