"""Notification mails: what the console changed about each kind (switch, copy per locale).

Data impact: none; the table starts empty and every kind uses its built-in switch and copy.

Revision ID: c4a8f1d36e92
Revises: 5b1e7c9d2a46
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4a8f1d36e92"
down_revision: str | None = "5b1e7c9d2a46"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mail_templates",
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "copies",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("kind", name=op.f("pk_mail_templates")),
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
