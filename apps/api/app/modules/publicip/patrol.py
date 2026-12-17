"""Public IP patrols. Convergence (30 s): a binding whose cluster objects are missing is applied
again, a release whose time has come is carried out, the address table is rewritten when it
drifted, objects without a binding are deleted. Renewal (30 min): periods that ended are charged
or released."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.k8s import get_orchestrator
from app.core.k8s.base import PublicIpObserved
from app.core.logging import get_logger
from app.core.outbox import enqueue
from app.core.timeutil import now_utc
from app.modules.orchestrator import statemachine as sm_def
from app.modules.publicip import service
from app.modules.publicip.handlers import sync_addresses
from app.modules.publicip.models import BINDING_ACTIVE, PublicIpBinding

logger = get_logger(__name__)


def _needs_task(binding: PublicIpBinding, instance: Any, observed: PublicIpObserved) -> bool:
    """Whether a converge task would change anything now."""
    gone = instance.status in (sm_def.RELEASING, sm_def.RELEASED)
    if binding.status == BINDING_ACTIVE and not gone:
        return (
            observed.policies.get(instance.uuid) != instance.k8s_namespace
            or binding.bind_address not in observed.pools
        )
    if not service.holds(binding, instance):
        return True
    return instance.status == sm_def.RUNNING and service.release_due(binding, now_utc())


async def _converge(
    session: AsyncSession, observed: PublicIpObserved
) -> tuple[list[tuple[str, str]], list[str]]:
    """Enqueue what no task is already working on; returns the policies (namespace, instance)
    without a binding and the pooled addresses nothing refers to."""
    in_flight = await service.tasks_in_flight(session)
    live = await service.live_bindings(session)
    for binding, instance in live:
        if binding.id not in in_flight and _needs_task(binding, instance, observed):
            enqueue(session, service.CONVERGE_TASK, {"binding_id": binding.id})
            logger.info("public_ip_reconverged", binding_uuid=binding.uuid, address=binding.address)
    known = {instance.uuid for _binding, instance in live}
    addresses = {binding.bind_address for binding, _instance in live}
    addresses |= await service.pool_bind_addresses(session)
    await session.commit()
    return (
        [(ns, uuid) for uuid, ns in observed.policies.items() if uuid not in known],
        sorted(observed.pools - addresses),
    )


async def public_ip_patrol(sm: async_sessionmaker[AsyncSession]) -> None:
    async with sm() as session:
        if not await service.in_use(session):
            return
    orch = get_orchestrator()
    try:
        observed = await orch.list_public_ips()
    except Exception:
        logger.exception("public_ip_patrol_list_failed")
        return
    async with sm() as session:
        policies, pools = await _converge(session, observed)
    await sync_addresses()
    for namespace, instance in policies:
        logger.error("public_ip_orphan_reclaimed", instance=instance)
        await orch.delete_public_ip(namespace, instance)
    for address in pools:
        logger.info("public_ip_pool_removed", address=address)
        await orch.delete_public_ip_pool(address)


async def public_ip_renewal_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    counts = await service.renew_due(sm)
    logger.info("public_ip_renewal_done", **counts)
    return counts
