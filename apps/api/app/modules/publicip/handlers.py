"""Outbox tasks of public IPs: publicip.converge carries out what a binding's row and its
instance call for, publicip.pool keeps an address pool in step with its pool row. One task per
binding at a time; the binding row stays unlocked while the cluster is written, so requests never
wait for it."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.components import WorkerComponent
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.k8s import get_orchestrator
from app.core.locks import LockKey
from app.core.logging import get_logger
from app.core.outbox import OutboxTask, RetryPolicy, outbox_handler
from app.core.timeutil import now_utc
from app.modules.orchestrator import (
    queries as orchestrator_queries,
    statemachine as sm_def,
    transitions as orchestrator_transitions,
)
from app.modules.publicip import service
from app.modules.publicip.models import BINDING_ACTIVE, BINDING_RELEASED, PublicIpBinding

logger = get_logger(__name__)

_RETRY = RetryPolicy(max_retries=None, backoff_base_seconds=10, backoff_max_seconds=300)
RESTART_CAUSE = "public_ip_released"


async def _binding(session: AsyncSession, binding_id: int) -> PublicIpBinding | None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:space, :id)"),
        {"space": int(LockKey.PUBLIC_IP_BINDING), "id": binding_id},
    )
    return await session.get(PublicIpBinding, binding_id)


async def sync_addresses() -> None:
    """Rewrite ConfigMap `desired` from the committed rows, one writer at a time across workers:
    a table read earlier never overwrites one read later."""
    async with get_sessionmaker()() as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": int(LockKey.PUBLIC_IP_ADDRESS_TABLE)},
        )
        table = await service.address_table(session)
        await get_orchestrator().write_public_ip_addresses(table)


async def _apply(binding: PublicIpBinding, instance: Any) -> None:
    """The address pool and the policy are in place before the instance's next Pod asks for the
    address; the node answers for it from the moment that Pod is created."""
    spec = service.k8s_spec(binding, instance)
    orch = get_orchestrator()
    await orch.ensure_namespace(spec.namespace)
    await orch.apply_public_ip(spec, get_settings().parsed_public_ip_blocked_ports())
    await sync_addresses()
    logger.info("public_ip_applied", binding_uuid=binding.uuid, address=binding.address)


async def _release(session: AsyncSession, binding: PublicIpBinding, instance: Any) -> None:
    """The address returns to the pool once the instance's Pod no longer has it. A release that
    is due restarts a running instance; otherwise the instance's next transition brings the task
    back."""
    if service.holds(binding, instance):
        if instance.status == sm_def.RUNNING and service.release_due(binding, now_utc()):
            await orchestrator_transitions.system_restart(session, instance, cause=RESTART_CAUSE)
            await session.commit()
            logger.info("public_ip_restart", binding_uuid=binding.uuid, instance=instance.uuid)
        return
    await get_orchestrator().delete_public_ip(instance.k8s_namespace, instance.uuid)
    await sync_addresses()
    await service.record_released(session, binding.id)
    logger.info("public_ip_released", binding_uuid=binding.uuid, address=binding.address)


@outbox_handler(service.CONVERGE_TASK, component=WorkerComponent.CLUSTER, retry=_RETRY)
async def handle_converge(session: AsyncSession, task: OutboxTask) -> None:
    """Works on the rows as they are now, not as they were at enqueue time; a binding whose
    instance is released goes with it. The task must complete."""
    binding = await _binding(session, task.payload["binding_id"])
    if binding is None or binding.status == BINDING_RELEASED:
        return
    instance = await orchestrator_queries.instance_by_id(session, binding.instance_id)
    gone = instance.status in (sm_def.RELEASING, sm_def.RELEASED)
    if binding.status == BINDING_ACTIVE and not gone:
        await _apply(binding, instance)
    else:
        await _release(session, binding, instance)


@outbox_handler(service.POOL_TASK, component=WorkerComponent.CLUSTER, retry=_RETRY)
async def handle_pool(session: AsyncSession, task: OutboxTask) -> None:
    """The address pool is there while a pool row or an unreleased binding names the address,
    gone otherwise. The task must complete."""
    address = task.payload["bind_address"]
    orch = get_orchestrator()
    if await service.address_pooled(session, address):
        await orch.apply_public_ip_pool(address)
    else:
        await orch.delete_public_ip_pool(address)
