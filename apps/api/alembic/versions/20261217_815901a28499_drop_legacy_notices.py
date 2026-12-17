"""Notices without a rule of the alert catalogue are deleted.

Data impact: every admin_alerts row of rule `legacy` is deleted, acknowledged or not.

Revision ID: 815901a28499
Revises: f9bafdffecdd
"""

from collections.abc import Sequence

from alembic import op

revision: str = "815901a28499"
down_revision: str | None = "f9bafdffecdd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM admin_alerts WHERE rule = 'legacy'")


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
