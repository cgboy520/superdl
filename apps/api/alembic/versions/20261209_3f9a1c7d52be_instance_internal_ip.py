"""Instances record the address the account's other instances reach them at.

Data impact: none; instances.internal_ip is a new nullable column, filled the next time the
reconciler sees the running Pod.

Revision ID: 3f9a1c7d52be
Revises: e17ef7983643
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3f9a1c7d52be"
down_revision: str | None = "e17ef7983643"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("instances", sa.Column("internal_ip", sa.String(length=45), nullable=True))


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
