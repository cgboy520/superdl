"""Identity verification by QR handoff: the attempt's state and the nonce its QR token carries.

Data impact: two new nullable users columns (kyc_pending_state, kyc_pending_nonce); an attempt
started under the previous release (kyc_pending_ref set, no state) is dropped.

Revision ID: 8b3f61d0a2c7
Revises: 5d2e8a41c9f3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "8b3f61d0a2c7"
down_revision: str | None = "5d2e8a41c9f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("kyc_pending_state", sa.String(length=16), nullable=True))
    op.add_column("users", sa.Column("kyc_pending_nonce", sa.String(length=32), nullable=True))
    op.execute(
        "UPDATE users SET kyc_pending_ref = NULL, kyc_pending_name = NULL, "
        "kyc_pending_identity_masked = NULL, kyc_pending_identity_hmac = NULL, "
        "kyc_pending_at = NULL WHERE kyc_pending_ref IS NOT NULL"
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
