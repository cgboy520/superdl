"""Tenant invitations by email or phone: org_invitations.email becomes org_invitations.handle (the
invited email or E.164 phone) and its pending-lookup index follows. No data impact: existing rows
keep their email as the handle.

Revision ID: 7c3e5a1d9b42
Revises: 4a49488cfc4f
"""

from collections.abc import Sequence

from alembic import op

revision: str = "7c3e5a1d9b42"
down_revision: str | None = "4a49488cfc4f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("org_invitations", "email", new_column_name="handle")
    op.execute(
        "ALTER INDEX ix_org_invitations_email_pending RENAME TO ix_org_invitations_handle_pending"
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
