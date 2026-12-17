"""Mapped ports of an instance: SSH and the TCP ports its owner mapped, each reachable on every
node at a node port the API server allocates. The owner edits `ports`; the cluster worker applies
them and records the allocation in `node_ports`; a recorded node port is asked for again on
every apply, so it stays with the port for as long as the port is mapped."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.core.k8s import get_orchestrator
from app.core.logging import get_logger
from app.modules.orchestrator import statemachine as sm_def
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.queries import get_instance, reject_service_instance
from app.modules.orchestrator.transitions import enqueue_converge

logger = get_logger(__name__)

SSH_PORT = 22
MAX_MAPPED_PORTS = 5
#: Statuses in which the mapping is applied by itself; creating and starting apply it with the
#: rest of the boot.
SETTLED = (sm_def.RUNNING, sm_def.STOPPED, sm_def.FROZEN)
_EDITABLE = (sm_def.CREATING, sm_def.STARTING, *SETTLED)


def mapped_ports(instance: Instance) -> list[int]:
    """Every port of the instance that has a node port: SSH first, then the owner's."""
    own = [port for port in instance.ports or [] if port != SSH_PORT]
    return [SSH_PORT, *own] if instance.with_ssh else own


def node_port(instance: Instance, port: int) -> int | None:
    return (instance.node_ports or {}).get(str(port))


async def set_ports(
    session: AsyncSession, user_id: int, uuid: str, ports: Sequence[int]
) -> Instance:
    """Replace the ports the owner mapped; the cluster follows through the instance's converge
    task. Ports that stay mapped keep their node port."""
    wanted = sorted(set(ports))
    if SSH_PORT in wanted:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.portReserved")
    if len(wanted) > MAX_MAPPED_PORTS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="orchestrator.portsTooMany",
            params={"max": MAX_MAPPED_PORTS},
        )
    owned = await get_instance(session, user_id, uuid)
    reject_service_instance(owned)
    instance = (
        await session.execute(select(Instance).where(Instance.id == owned.id).with_for_update())
    ).scalar_one()
    if instance.status not in _EDITABLE:
        raise AppError(ErrorCode.INSTANCE_INVALID_TRANSITION, key="orchestrator.portsNotNow")
    if wanted != sorted(instance.ports or []):
        instance.ports = wanted
        keep = {str(port) for port in mapped_ports(instance)}
        instance.node_ports = {k: v for k, v in (instance.node_ports or {}).items() if k in keep}
        enqueue_converge(session, instance)
    await session.commit()
    return instance


async def apply_ports(instance: Instance) -> None:
    """Write the instance's mapped ports to the cluster, each with the node port it holds, and
    record the node ports the cluster gave."""
    allocated = await get_orchestrator().apply_instance_ports(
        instance.k8s_namespace,
        instance.uuid,
        {port: node_port(instance, port) for port in mapped_ports(instance)},
    )
    node_ports = {str(port): node for port, node in sorted(allocated.items())}
    if node_ports != (instance.node_ports or {}):
        instance.node_ports = node_ports
        logger.info("instance_ports_mapped", instance_id=instance.id, node_ports=node_ports)
