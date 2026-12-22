"""The cluster probe records the readiness of the TLS entry in place of cert-manager's.

Data impact: `cluster_status.cert_manager_ready` becomes `tls_edge_ready` and reads false until
the next probe round writes it.

Revision ID: 266690ab988a
Revises: fea1304bd7d6
"""

from collections.abc import Sequence

from alembic import op

revision: str = "266690ab988a"
down_revision: str | None = "fea1304bd7d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("cluster_status", "cert_manager_ready", new_column_name="tls_edge_ready")
    op.execute("UPDATE cluster_status SET tls_edge_ready = false")


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
