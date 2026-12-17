"""Public IPs as Pod addresses: bindings lose their port lists and convergence counters.

Data impact: public_ip_bindings.ports (the opened ports of every binding, live or past),
generation, applied_generation and applied_node are dropped; every outbox_tasks row of type
publicip.apply or publicip.release is deleted, and every unreleased binding and every pool row
gets its new task (publicip.converge / publicip.pool), so the worker writes the address pools and
policies. An active binding takes effect when its instance next starts.

Revision ID: db34821d6756
Revises: d3806e718fc8
"""

from collections.abc import Sequence

from alembic import op

revision: str = "db34821d6756"
down_revision: str | None = "d3806e718fc8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONVERGE = """
INSERT INTO outbox_tasks (type, payload, status, retries)
SELECT 'publicip.converge', jsonb_build_object('binding_id', id), 'pending', 0
FROM public_ip_bindings
WHERE status <> 'released'
"""

_POOLS = """
INSERT INTO outbox_tasks (type, payload, status, retries)
SELECT 'publicip.pool', jsonb_build_object('bind_address', bind_address), 'pending', 0
FROM public_ips
"""


def upgrade() -> None:
    op.execute("DELETE FROM outbox_tasks WHERE type IN ('publicip.apply', 'publicip.release')")
    op.execute(_CONVERGE)
    op.execute(_POOLS)
    for column in ("ports", "generation", "applied_generation", "applied_node"):
        op.drop_column("public_ip_bindings", column)


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
