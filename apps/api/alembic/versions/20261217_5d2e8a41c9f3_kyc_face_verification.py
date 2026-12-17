"""Financial-grade face verification: the started-but-unconfirmed attempt lives on the account.

Data impact: five new nullable users columns (kyc_pending_*); a stored kyc_provider override of
aliyun_mobile3 becomes aliyun_face. Verified accounts are unchanged.

Revision ID: 5d2e8a41c9f3
Revises: 474c8d2c4007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "5d2e8a41c9f3"
down_revision: str | None = "474c8d2c4007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("kyc_pending_ref", sa.String(length=128), nullable=True))
    op.add_column("users", sa.Column("kyc_pending_name", sa.String(length=128), nullable=True))
    op.add_column(
        "users", sa.Column("kyc_pending_identity_masked", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "users", sa.Column("kyc_pending_identity_hmac", sa.String(length=64), nullable=True)
    )
    op.add_column("users", sa.Column("kyc_pending_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.execute(
        "UPDATE platform_settings SET value = 'aliyun_face' "
        "WHERE key = 'kyc_provider' AND value = 'aliyun_mobile3'"
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
