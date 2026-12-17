"""SMS carries verification codes only: drop the notification SMS settings and tasks.

Data impact: platform_settings rows sms_template_notice and oncall_phone are deleted; every
outbox_tasks row of type notify.sms (pending, failed or done) is deleted.

Revision ID: 3e7a5c90b1d4
Revises: 8b3f61d0a2c7
"""

from collections.abc import Sequence

from alembic import op


revision: str = "3e7a5c90b1d4"
down_revision: str | None = "8b3f61d0a2c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM platform_settings WHERE key IN ('sms_template_notice', 'oncall_phone')")
    op.execute("DELETE FROM outbox_tasks WHERE type = 'notify.sms'")


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
