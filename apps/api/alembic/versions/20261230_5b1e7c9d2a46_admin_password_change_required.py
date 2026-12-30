"""Admin accounts carry whether the password was set by another admin and has to be changed.

Data impact: none; existing admins keep their passwords (`password_change_required` = false).

Revision ID: 5b1e7c9d2a46
Revises: 266690ab988a
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b1e7c9d2a46"
down_revision: str | None = "266690ab988a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "admin_users",
        sa.Column("password_change_required", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
