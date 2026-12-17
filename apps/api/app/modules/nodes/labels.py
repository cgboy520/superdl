"""Labels of nodes: every label the platform writes on a node is planned and written here.

The pool comes from the inventory row, the MIG layout from the node's model, the model label from
the canonical model. A label another writer changed is written again. The node pass runs the
planner for every node, the node.switch_pool and node.mig_layout tasks for theirs.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.gpu_adapter import POOL_MIG, plan_node_labels
from app.core.k8s import Orchestrator
from app.core.k8s.base import GPU_MODEL_NODE_LABEL, POOL_NODE_LABEL, NodeInfo
from app.core.logging import get_logger
from app.modules.nodes.models import MigLayout, NodeSpec
from app.modules.orchestrator import queries as orchestrator_queries

logger = get_logger(__name__)


@dataclass(frozen=True)
class LabelStep:
    """The next label write of one node. applied: the node carries its pool's label and its
    model label (the MIG layout has its own state); blocked: the MIG layout must change but
    instances still run there. observed is the pool label the node carries now."""

    node: str
    pool: str
    observed: str
    labels: dict[str, str | None] = field(default_factory=dict)
    applied: bool = True
    blocked: bool = False

    @property
    def writes_pool(self) -> bool:
        return self.labels.get(POOL_NODE_LABEL) == self.pool != ""


def plan_step(row: NodeSpec, n: NodeInfo, *, wanted_profile: str | None, busy: int) -> LabelStep:
    """The labels row's node lacks: the pool's set and MIG layout, and the model label."""
    labels: dict[str, str | None] = {}
    blocked = False
    if row.pool:
        plan = plan_node_labels(
            observed_pool=n.pool_label or None,
            wanted_pool=row.pool,
            mig_config=n.mig_config or None,
            mig_state=n.mig_state or None,
            wanted_profile=wanted_profile if row.pool == POOL_MIG else None,
            node_empty=busy == 0,
        )
        labels.update(plan.labels)
        blocked = plan.blocked
    model_current = not row.gpu_model or n.model_label_current == row.gpu_model
    if not model_current:
        labels[GPU_MODEL_NODE_LABEL] = row.gpu_model
    applied = n.pool_label == (row.pool or "") and model_current
    return LabelStep(n.name, row.pool or "", n.pool_label, labels, applied, blocked)


async def plan_label_steps(
    session: AsyncSession, nodes: Iterable[NodeInfo], *, only: frozenset[str] | None = None
) -> list[LabelStep]:
    """One step per observed node that has an inventory row, from the rows as the session sees
    them; `only` restricts the nodes."""
    rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
    layouts = {r.gpu_model: r.profile for r in (await session.execute(select(MigLayout))).scalars()}
    busy = await orchestrator_queries.count_active_instances_by_node(session)
    steps: list[LabelStep] = []
    for n in nodes:
        row = rows.get(n.name)
        if row is None or (only is not None and n.name not in only):
            continue
        steps.append(
            plan_step(
                row, n, wanted_profile=layouts.get(row.gpu_model or ""), busy=busy.get(n.name, 0)
            )
        )
    return steps


async def apply_label_step(orch: Orchestrator, step: LabelStep) -> bool:
    """Write the step's labels; False when there is nothing to write or the write failed. A
    blocked step (the layout must change under running instances) is only logged."""
    if step.blocked:
        logger.error(
            "node_mig_layout_blocked",
            node=step.node,
            pool=step.pool,
            hint="the node's MIG layout differs from its model's and instances still run there;"
            " it converges once they are released",
        )
    if not step.labels:
        return False
    try:
        await orch.set_node_labels(step.node, step.labels)
    except Exception:
        logger.warning("node_label_write_failed", node=step.node, pool=step.pool)
        return False
    logger.info(
        "node_labels_written",
        node=step.node,
        pool=step.pool,
        observed=step.observed,
        keys=sorted(step.labels),
    )
    return True
