"""E-invoice provider calls record when they were sent and how often their outcome was asked for;
provider access tokens are kept in one table for every process.

Data impact: none; invoices get three columns (two empty, `provider_polls` 0), the token table
starts empty.

Revision ID: fea1304bd7d6
Revises: 7d6665b6a6a9
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fea1304bd7d6"
down_revision: str | None = "7d6665b6a6a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "invoice_provider_tokens",
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("provider", name=op.f("pk_invoice_provider_tokens")),
    )
    op.add_column(
        "invoices", sa.Column("provider_sent_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column(
        "invoices", sa.Column("provider_polled_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column(
        "invoices",
        sa.Column("provider_polls", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
