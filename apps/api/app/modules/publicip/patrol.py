"""Public IP patrols. Convergence (30 s): a binding whose cluster state differs from what its
instance calls for is applied again, the address table is rewritten when it drifted, objects
without a binding are deleted. Renewal (30 min): periods that ended are charged or released."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.k8s import get_orchestrator
from app.core.k8s.base import PublicIpNode, PublicIpObserved
from app.core.locks import LockKey, advisory_lock
from app.core.logging import get_logger
from app.core.outbox import enqueue
from app.modules.orchestrator import queries as orchestrator_queries, statemachine as sm_def
from app.modules.publicip import service
from app.modules.publicip.handlers import sync_addresses
from app.modules.publicip.models import (
    BINDING_ACTIVE,
    BINDING_RELEASED,
    BINDING_RELEASING,
    PublicIpBinding,
)

logger = get_logger(__name__)


def _drifted(
    binding: PublicIpBinding,
    node: str | None,
    seen: PublicIpObserved | None,
    nodes: dict[str, PublicIpNode],
) -> bool:
    """A node that rebooted has a new boot id: its egress policy is written again even though
    nothing else changed, since Cilium may have read it before the address was back."""
    if seen is None or seen.namespace is None or binding.applied_node != node:
        return True
    if node is None:
        return seen.egress_node is not None
    report = nodes.get(node)
    return (
        report is None
        or binding.bind_address not in report.addresses
        or seen.egress_node != node
        or seen.egress_boot != report.boot_id
    )


async def _converge(
    session: AsyncSession, observed: dict[str, PublicIpObserved], nodes: dict[str, PublicIpNode]
) -> list[PublicIpObserved]:
    """Enqueue what no task is already working on; returns the objects without a binding."""
    in_flight = await service.tasks_in_flight(session)
    rows = list(
        await session.scalars(
            select(PublicIpBinding)
            .where(PublicIpBinding.status != BINDING_RELEASED)
            .with_for_update(skip_locked=True)
        )
    )
    live = set(
        await session.scalars(
            select(PublicIpBinding.instance_id).where(PublicIpBinding.status != BINDING_RELEASED)
        )
    )
    instances = {i.id: i for i in await orchestrator_queries.instances_by_ids(session, live)}
    for binding in rows:
        if binding.id in in_flight:
            continue
        instance = instances[binding.instance_id]
        if binding.status == BINDING_RELEASING:
            enqueue(session, service.RELEASE_TASK, {"binding_id": binding.id})
            continue
        gone = instance.status in (sm_def.RELEASING, sm_def.RELEASED)
        pending = binding.applied_generation < binding.generation
        if (
            gone
            or pending
            or _drifted(binding, service.wanted_node(instance), observed.get(instance.uuid), nodes)
        ):
            if binding.status == BINDING_ACTIVE and not pending:
                binding.generation += 1
            enqueue(session, service.APPLY_TASK, {"binding_id": binding.id})
            logger.info("public_ip_reapplied", binding_uuid=binding.uuid, address=binding.address)
    await session.commit()
    known = {i.uuid for i in instances.values()}
    return [o for uuid, o in observed.items() if uuid not in known]


async def public_ip_patrol(sm: async_sessionmaker[AsyncSession]) -> None:
    async with advisory_lock(sm, LockKey.PUBLIC_IP_PATROL) as got:
        if not got:
            return
        async with sm() as session:
            if not await service.in_use(session):
                return
        orch = get_orchestrator()
        try:
            observed = {o.instance: o for o in await orch.list_public_ips()}
            nodes = await orch.public_ip_nodes()
        except Exception:
            logger.exception("public_ip_patrol_list_failed")
            return
        async with sm() as session:
            orphans = await _converge(session, observed, nodes)
        await sync_addresses()
        for orphan in orphans:
            logger.error("public_ip_orphan_reclaimed", instance=orphan.instance)
            await orch.delete_public_ip_egress(orphan.instance)
            if orphan.namespace is not None:
                await orch.delete_public_ip(orphan.namespace, orphan.instance)


async def public_ip_renewal_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    counts = {"warned": 0, "renewed": 0, "released": 0}
    async with advisory_lock(sm, LockKey.PUBLIC_IP_RENEWAL) as got:
        if not got:
            return counts
        counts = await service.renew_due(sm)
    logger.info("public_ip_renewal_done", **counts)
    return counts
