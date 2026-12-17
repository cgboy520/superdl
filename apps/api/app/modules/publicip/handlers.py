"""Outbox tasks of public IPs: converge one binding (publicip.apply) and take it down
(publicip.release). One task per binding at a time; the binding row stays unlocked while the
cluster is written, so requests never wait for it."""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.components import WorkerComponent
from app.core.db import get_sessionmaker
from app.core.k8s import Orchestrator, get_orchestrator
from app.core.locks import LockKey
from app.core.logging import get_logger
from app.core.outbox import OutboxTask, RetryPolicy, outbox_handler
from app.modules.orchestrator import queries as orchestrator_queries, statemachine as sm_def
from app.modules.publicip import service
from app.modules.publicip.models import BINDING_ACTIVE, BINDING_RELEASED, PublicIpBinding

logger = get_logger(__name__)

_RETRY = RetryPolicy(max_retries=20, backoff_base_seconds=10, backoff_max_seconds=300)
# A live agent puts an address on its node within seconds: waiting that long saves a retry.
CONFIRM_ATTEMPTS = 5
CONFIRM_INTERVAL_SECONDS = 1.0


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


async def _confirmed(orch: Orchestrator, node: str, address: str) -> str:
    """Boot id of the node once its agent reports the address. Without a report from the node's
    current boot there is nothing to wait for."""
    for attempt in range(CONFIRM_ATTEMPTS):
        report = (await orch.public_ip_nodes()).get(node)
        if report is None:
            break
        if address in report.addresses:
            return report.boot_id
        if attempt + 1 < CONFIRM_ATTEMPTS:
            await asyncio.sleep(CONFIRM_INTERVAL_SECONDS)
    raise RuntimeError(f"node {node} has not confirmed {address}")


async def _release(session: AsyncSession, binding: PublicIpBinding) -> None:
    """Egress first, so the instance falls back to its node's address instead of losing its
    way out; then the address leaves the node, then the inbound objects."""
    instance = await orchestrator_queries.instance_by_id(session, binding.instance_id)
    orch = get_orchestrator()
    await orch.delete_public_ip_egress(instance.uuid)
    await sync_addresses()
    await orch.delete_public_ip(instance.k8s_namespace, instance.uuid)
    await service.record_released(session, binding.id)
    logger.info("public_ip_released", binding_uuid=binding.uuid, address=binding.address)


@outbox_handler(service.APPLY_TASK, component=WorkerComponent.TENANT_MGR, retry=_RETRY)
async def handle_apply(session: AsyncSession, task: OutboxTask) -> None:
    """Render the current rows (not those at enqueue time). The egress policy is written only
    after the node confirmed the address, and removed before the address moves or leaves; a
    binding whose instance is released goes with it."""
    binding = await _binding(session, task.payload["binding_id"])
    if binding is None or binding.status != BINDING_ACTIVE:
        return
    instance = await orchestrator_queries.instance_by_id(session, binding.instance_id)
    if instance.status in (sm_def.RELEASING, sm_def.RELEASED):
        await _release(session, binding)
        return
    generation = binding.generation
    spec = service.k8s_spec(binding, instance)
    node = service.wanted_node(instance)
    orch = get_orchestrator()
    if binding.applied_node != node:
        await orch.delete_public_ip_egress(spec.instance)
    await sync_addresses()
    await orch.ensure_namespace(spec.namespace)
    await orch.apply_public_ip(spec)
    if node is not None:
        boot_id = await _confirmed(orch, node, spec.bind_address)
        await orch.apply_public_ip_egress(spec, node=node, boot_id=boot_id)
    await service.record_applied(session, binding.id, generation, node)
    logger.info("public_ip_applied", binding_uuid=binding.uuid, address=binding.address, node=node)


@outbox_handler(service.RELEASE_TASK, component=WorkerComponent.TENANT_MGR, retry=_RETRY)
async def handle_release(session: AsyncSession, task: OutboxTask) -> None:
    binding = await _binding(session, task.payload["binding_id"])
    if binding is None or binding.status == BINDING_RELEASED:
        return
    await _release(session, binding)
