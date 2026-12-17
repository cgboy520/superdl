"""outbox task handlers: the actual K8s side effects happen here. All idempotent
(at-least-once)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.components import WorkerComponent
from app.core.db import get_sessionmaker
from app.core.k8s import (
    NodePortTaken,
    ensure_registry_pull_secret,
    get_orchestrator,
)
from app.core.logging import get_logger
from app.core.outbox import OutboxTask, RetryPolicy, outbox_handler
from app.modules.fabric import service as fabric_service
from app.modules.orchestrator import statemachine as sm_def
from app.modules.orchestrator.models import DataDisk, Instance
from app.modules.orchestrator.ports import block_port, ensure_port
from app.modules.orchestrator.service import build_pod_spec_with_cluster, mounted_disks
from app.modules.orchestrator.storage import (
    ensure_data_volume,
    ensure_system_volume,
    release_data_volume,
    release_system_volume,
    tenant_namespace,
)
from app.modules.orchestrator.transitions import in_stop_grace

logger = get_logger(__name__)


async def _load(session: AsyncSession, task: OutboxTask) -> Instance | None:
    instance = await session.get(Instance, task.payload["instance_id"])
    if instance is None:
        logger.warning("outbox_instance_missing", task_id=task.id, payload=task.payload)
    return instance


async def _provision(session: AsyncSession, instance: Instance) -> None:
    """Objects of the instance's next boot: SSH port, namespace, pull credentials, instance disk,
    data disks created together with it, the fabric network, then the Pod, Services and route.
    When the NodePort is held by another cluster object the port is marked blocked and the task
    retried with a new one."""
    orch = get_orchestrator()
    if instance.with_ssh:
        instance.ssh_port = await ensure_port(session, instance)
    await orch.ensure_namespace(instance.k8s_namespace)
    pull_secret = await ensure_registry_pull_secret(session, instance.k8s_namespace)
    await ensure_system_volume(session, instance)
    for disk in await mounted_disks(session, instance):
        if disk.ceph_path is None:
            await ensure_data_volume(session, disk)
            disk.provisioned = True
    fabric = await fabric_service.instance_attach(session, instance)
    if fabric is not None:
        await orch.ensure_fabric_network(fabric.network)
    try:
        await orch.create_instance(
            await build_pod_spec_with_cluster(
                session, instance, image_pull_secret=pull_secret, fabric=fabric
            )
        )
    except NodePortTaken as exc:
        instance_id = instance.id
        await session.rollback()
        await block_port(
            get_sessionmaker(),
            exc.port,
            reason="node port taken by cluster object",
            expected_instance_id=instance_id,
        )
        raise


async def act(session: AsyncSession, instance: Instance) -> None:
    """Carry out what the instance's status asks of the cluster: its objects while creating /
    starting, the Pod deleted while stopping / releasing (a preempted instance keeps its Pod until
    the grace window ends). The status moves when the reconciler or the Pod watch sees the
    result."""
    match instance.status:
        case sm_def.CREATING | sm_def.STARTING:
            await _provision(session, instance)
        case sm_def.STOPPING | sm_def.RELEASING:
            if await in_stop_grace(session, instance):
                return
            await get_orchestrator().delete_instance(instance.k8s_namespace, instance.uuid)
        case _:
            pass


@outbox_handler(
    "instance.converge",
    component=WorkerComponent.TENANT_MGR,
    retry=RetryPolicy(max_retries=8, timeout_seconds=300),
)
async def handle_converge(session: AsyncSession, task: OutboxTask) -> None:
    instance = await _load(session, task)
    if instance is not None:
        await act(session, instance)


@outbox_handler(
    "instance.disk_cleanup",
    component=WorkerComponent.TENANT_MGR,
    retry=RetryPolicy(max_retries=12, backoff_base_seconds=30),
)
async def handle_instance_disk_cleanup(session: AsyncSession, task: OutboxTask) -> None:
    """Deferred wrap-up of a released instance (its remaining Services, Secrets and route, then
    the instance disk) and of a failed first boot (the instance disk only; started again later it
    gets a fresh one). Raises for retry while the Pod still exists; dead letters of released
    instances are re-dispatched by the reconciler."""
    instance = await _load(session, task)
    if instance is None or instance.status not in (sm_def.FAILED, sm_def.RELEASED):
        return
    orch = get_orchestrator()
    st = await orch.get_status(instance.k8s_namespace, instance.uuid)
    if st.exists:
        raise RuntimeError(f"pod {instance.uuid} still exists; disk cleanup resumes on retry")
    if instance.status == sm_def.RELEASED:
        await orch.delete_instance_objects(instance.k8s_namespace, instance.uuid)
    await release_system_volume(session, instance)


@outbox_handler(
    "disk.provision",
    component=WorkerComponent.TENANT_MGR,
    retry=RetryPolicy(max_retries=8, backoff_base_seconds=30),
)
async def handle_disk_provision(session: AsyncSession, task: OutboxTask) -> None:
    """Create the data disk's subvolume (quota = size, the hard limit) and bind it into the
    owner's namespace, or apply a grown size; mark provisioned on success. Dead letters are
    re-dispatched by the reconciler."""
    disk = await session.get(DataDisk, task.payload["disk_id"])
    if disk is None or disk.status in ("deleting", "deleted"):
        return
    await get_orchestrator().ensure_namespace(tenant_namespace(disk.user_id))
    await ensure_data_volume(session, disk)
    disk.provisioned = True
    logger.info("disk_provisioned", disk_id=disk.id, capacity_gb=disk.size_gb)


@outbox_handler(
    "disk.deprovision",
    component=WorkerComponent.TENANT_MGR,
    retry=RetryPolicy(max_retries=12, backoff_base_seconds=30, timeout_seconds=180),
)
async def handle_disk_deprovision(session: AsyncSession, task: OutboxTask) -> None:
    """Unbind the data disk and remove its subvolume with the data, then mark deleted."""
    disk = await session.get(DataDisk, task.payload["disk_id"])
    if disk is None or disk.status != "deleting":
        return
    await release_data_volume(session, disk)
    logger.info("disk_deprovisioned", disk_id=disk.id)
    disk.status = "deleted"
