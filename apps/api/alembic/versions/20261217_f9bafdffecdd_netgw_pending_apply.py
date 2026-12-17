"""Private-network gateways lose their convergence counters.

Data impact: net_gateways.generation and applied_generation are dropped (a gateway is `applying`
while a netgw.apply task is pending or running); every gateway that is not being deleted gets one
netgw.apply task, so the worker renders it again whatever became of its earlier tasks.

Revision ID: f9bafdffecdd
Revises: db34821d6756
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f9bafdffecdd"
down_revision: str | None = "db34821d6756"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPLY = """
INSERT INTO outbox_tasks (type, payload, status, retries)
SELECT 'netgw.apply', jsonb_build_object('gateway_id', id), 'pending', 0
FROM net_gateways
WHERE status <> 'deleting'
"""


def upgrade() -> None:
    op.execute(_APPLY)
    for column in ("generation", "applied_generation"):
        op.drop_column("net_gateways", column)


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
