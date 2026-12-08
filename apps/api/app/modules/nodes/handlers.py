"""outbox task handlers of the nodes module. K8s side effects happen here, all idempotent."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.gpu_adapter import POOL_MIG
from app.core.k8s import get_orchestrator
from app.core.logging import get_logger
from app.core.outbox import OutboxTask, RetryPolicy, outbox_handler
from app.modules.nodes.labels import apply_label_step, plan_label_steps
from app.modules.nodes.models import NodeSpec

logger = get_logger(__name__)


@outbox_handler("node.cordon", retry=RetryPolicy(timeout_seconds=120))
async def handle_node_cordon(session: AsyncSession, task: OutboxTask) -> None:
    """Converge cordon from the inventory's desired_unschedulable; return without a desired state.
    A node absent from the cluster has nothing to cordon: the patrol applies the desired state when
    it is back."""
    node_name = task.payload["node_name"]
    row = (
        await session.execute(select(NodeSpec).where(NodeSpec.node_name == node_name))
    ).scalar_one_or_none()
    if row is None or row.desired_unschedulable is None:
        logger.warning("node_cordon_no_desired_state", node=node_name, task_id=task.id)
        return
    await get_orchestrator().set_node_unschedulable(node_name, row.desired_unschedulable)
    logger.info(
        "node_cordon_applied",
        node=node_name,
        unschedulable=row.desired_unschedulable,
        reason=task.payload.get("reason"),
    )


async def _converge_labels(session: AsyncSession, node_names: frozenset[str]) -> int:
    """Write the next label step of the named nodes from the live node view; later steps (a
    two-step move out of the mig pool, a layout still being applied) are the patrol's."""
    orch = get_orchestrator()
    nodes = await orch.list_nodes(include_unlabeled=True, gpu_usage=False)
    written = 0
    for step in await plan_label_steps(session, nodes, only=node_names):
        written += await apply_label_step(orch, step)
    return written


@outbox_handler("node.switch_pool", retry=RetryPolicy(timeout_seconds=120))
async def handle_node_switch_pool(session: AsyncSession, task: OutboxTask) -> None:
    """From the inventory's desired_pool: stop scheduling first, then write the first label step
    towards the pool; return without a desired state."""
    node_name = task.payload["node_name"]
    row = (
        await session.execute(select(NodeSpec).where(NodeSpec.node_name == node_name))
    ).scalar_one_or_none()
    if row is None or not row.desired_pool:
        logger.warning("node_switch_pool_no_desired_state", node=node_name, task_id=task.id)
        return
    await get_orchestrator().set_node_unschedulable(node_name, True)
    await _converge_labels(session, frozenset({node_name}))
    logger.warning("node_switch_pool_applied", node=node_name, to_pool=row.desired_pool)


@outbox_handler("node.mig_layout", retry=RetryPolicy(timeout_seconds=120))
async def handle_node_mig_layout(session: AsyncSession, task: OutboxTask) -> None:
    """Write the model's MIG layout to its mig nodes (empty nodes only)."""
    gpu_model = task.payload["gpu_model"]
    rows = (
        await session.execute(select(NodeSpec).where(NodeSpec.gpu_model == gpu_model))
    ).scalars()
    names = frozenset(r.node_name for r in rows if POOL_MIG in (r.desired_pool, r.pool_label))
    written = await _converge_labels(session, names) if names else 0
    logger.warning(
        "node_mig_layout_applied", gpu_model=gpu_model, nodes=len(names), written=written
    )


@outbox_handler("node.decommission")
async def handle_node_decommission(session: AsyncSession, task: OutboxTask) -> None:  # noqa: ARG001
    """K8s side of node decommissioning: cordon, then delete the Node object (delete_node); reads
    the payload (one-way terminal state);
    a node already gone from the cluster counts as success."""
    node_name = task.payload["node_name"]
    await get_orchestrator().delete_node(node_name)
    logger.warning("node_decommission_applied", node=node_name)
