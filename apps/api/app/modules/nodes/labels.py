"""Label convergence of nodes: the pinned pool and the model's MIG layout.

One planner (core/gpu_adapter.plan_node_labels) decides the next write per node; the patrol runs
it for every node each round, the node.switch_pool and node.mig_layout tasks run it for theirs.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.gpu_adapter import POOL_MIG, LabelPlan, plan_node_labels
from app.core.k8s import K8sOrchestrator
from app.core.k8s.base import NodeInfo
from app.core.logging import get_logger
from app.modules.nodes.models import MigLayout, NodeEnrollment, NodeSpec
from app.modules.orchestrator import queries as orchestrator_queries

logger = get_logger(__name__)

POOL_AUTHORITY_STATUSES = ("joined", "failed")


@dataclass(frozen=True)
class LabelStep:
    """The next label write of one node. tampered: the node carries another pool label that no
    switch explains."""

    node: str
    wanted_pool: str
    observed_pool: str
    plan: LabelPlan
    tampered: bool = False


async def enrolled_pools(session: AsyncSession) -> dict[str, str]:
    """Node name → enrolled pool (source of truth for pool label reconciliation), covering joined
    and failed rows that resolved one; with several rows per hostname the largest id wins."""
    rows = (
        await session.execute(
            select(NodeEnrollment)
            .where(NodeEnrollment.status.in_(POOL_AUTHORITY_STATUSES))
            .order_by(NodeEnrollment.id)
        )
    ).scalars()
    return {r.node_name: r.pool for r in rows if r.node_name and r.pool}


def _observed(pool_label: str | None) -> str:
    return "" if pool_label in (None, "", "unknown") else str(pool_label)


async def plan_label_steps(
    session: AsyncSession, nodes: Iterable[NodeInfo], *, only: frozenset[str] | None = None
) -> list[LabelStep]:
    """One step per observed node that has a pinned pool (desired pool, else enrollment), from the
    inventory rows as the session sees them; `only` restricts the nodes."""
    rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
    enrolled = await enrolled_pools(session)
    layouts = {r.gpu_model: r.profile for r in (await session.execute(select(MigLayout))).scalars()}
    busy = await orchestrator_queries.count_active_instances_by_node(session)
    steps: list[LabelStep] = []
    for n in nodes:
        if only is not None and n.name not in only:
            continue
        row = rows.get(n.name)
        wanted = (row.desired_pool if row else None) or enrolled.get(n.name)
        if not wanted:
            continue
        observed = _observed(n.pool_label)
        plan = plan_node_labels(
            observed_pool=observed or None,
            wanted_pool=wanted,
            mig_config=n.mig_config or None,
            mig_state=n.mig_state or None,
            wanted_profile=layouts.get(row.gpu_model or "") if row and wanted == POOL_MIG else None,
            node_empty=busy.get(n.name, 0) == 0,
        )
        tampered = bool(
            observed
            and observed != wanted
            and (row is None or row.desired_unschedulable is not True)
        )
        steps.append(LabelStep(n.name, wanted, observed, plan, tampered))
    return steps


async def apply_label_step(orch: K8sOrchestrator, step: LabelStep) -> bool:
    """Write the step's labels; False when there is nothing to write or the write failed. A
    blocked step (the layout must change under running instances) is only logged."""
    if step.plan.blocked:
        logger.error(
            "node_mig_layout_blocked",
            node=step.node,
            pool=step.wanted_pool,
            hint="the node's MIG layout differs from its model's and instances still run there;"
            " it converges once they are released",
        )
    if not step.plan.labels:
        return False
    try:
        await orch.set_node_labels(step.node, step.plan.labels)
    except Exception:
        logger.warning("node_label_write_failed", node=step.node, pool=step.wanted_pool)
        return False
    return True
