"""Pod spec of an instance, built from the row and the rows it references without side effects."""

import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.gpu_adapter import POOL_CPU, spec_to_gpu_request
from app.core.k8s import InstancePodSpec
from app.core.k8s.base import (
    FABRIC_INTERFACE,
    FABRIC_NAD_NAME,
    FABRIC_VM_NAD_NAME,
    IP_POOL_ANNOTATION,
    POD_NETWORKS_ANNOTATION,
    STARTUP_PROBE_PERIOD_SECONDS,
    FabricAttach,
    FabricSetup,
    NetgwAttach,
    PodVolumeMount,
    data_disk_pvc_name,
    instance_disk_pvc_name,
    kata_runtime_classes,
)
from app.modules.netgw import service as netgw_service
from app.modules.nodes import service as nodes_service
from app.modules.orchestrator import disks as disks_service
from app.modules.orchestrator.access import (
    instance_env,
    jupyter_host,
    jupyter_origin,
    service_endpoint_host,
    token_plain,
)
from app.modules.orchestrator.models import DataDisk, Instance, NodeAllocation
from app.modules.orchestrator.schemas import WORKLOAD_SERVICE
from app.modules.orchestrator.storage import org_storage_mounts

ARCH_NODE_LABEL = "kubernetes.io/arch"


def bandwidth_annotations(settings: Settings) -> dict[str, str]:
    """Rate-limit annotation understood by the CNI bandwidth plugin (k3s flannel and Cilium
    bandwidthManager alike); 0 = none."""
    out: dict[str, str] = {}
    if settings.tenant_egress_bandwidth_mbps > 0:
        out["kubernetes.io/egress-bandwidth"] = f"{settings.tenant_egress_bandwidth_mbps}M"
    if settings.tenant_ingress_bandwidth_mbps > 0:
        out["kubernetes.io/ingress-bandwidth"] = f"{settings.tenant_ingress_bandwidth_mbps}M"
    return out


def build_pod_spec(
    instance: Instance,
    *,
    distro: str | None = None,
    mounts: tuple[PodVolumeMount, ...] = (),
    image_pull_secret: str | None = None,
    netgw: NetgwAttach | None = None,
    fabric: FabricAttach | None = None,
    place: NodeAllocation | None = None,
    ip_pool: str | None = None,
) -> InstancePodSpec:
    """Build the Pod spec. mounts (data disks, organization storage) are resolved by the caller;
    image_pull_secret is the pull-credential Secret name in that ns; the service form reads the
    snapshot columns of the instance row only. netgw (an L3 attachment) only lands on
    user-namespaced dev Pods. place is the instance's row of the allocation ledger: the Pod is
    bound to its node and, in the shared pool, its cards. fabric (R9) adds one VF of the
    account's fabric network at its static address, pins the Pod to fabric nodes and sets the
    NCCL defaults (the user's own environment wins); only on user-namespaced Pods. ip_pool is the
    address pool the Pod takes its address from (a bound public IP) instead of the cluster's.
    """
    settings = get_settings()
    gpu_req = spec_to_gpu_request(
        instance.spec,
        instance.gpu_count,
        hami_use_gputype=settings.hami_use_gputype,
        distro=distro,
        cpu_pool=place.pool if place is not None else POOL_CPU,
        gpu_uuids=tuple(place.cards or ()) if place is not None else (),
    )
    is_service = instance.workload_type == WORKLOAD_SERVICE
    if is_service and (instance.service_slug is None or instance.service_port is None):
        raise RuntimeError(f"service instance {instance.uuid} lacks service snapshot columns")
    plain_env, secret_env = instance_env(instance)
    if is_service:
        env = plain_env
        secrets_ = secret_env
    else:
        env = {
            "JUPYTER_ALLOW_ORIGIN": jupyter_origin(instance.uuid, settings),
        }
        secrets_ = {"JUPYTER_TOKEN": token_plain(instance)}
    spec_n = instance.gpu_count if instance.gpu_count > 0 else 1
    gpu_resources = dict(gpu_req.resources)
    node_selector = {
        **gpu_req.node_selector,
        **(
            {ARCH_NODE_LABEL: instance.spec["image_arch"]}
            if instance.spec.get("image_arch")
            else {}
        ),
    }
    annotations = {**gpu_req.annotations, **bandwidth_annotations(settings)}
    if ip_pool:
        annotations[IP_POOL_ANNOTATION] = ip_pool
    fabric_setup: FabricSetup | None = None
    if fabric is not None and not fabric.network.vm and gpu_req.host_users is False:
        gpu_resources[fabric.network.vf_resource] = "1"
        node_selector[fabric.node_label[0]] = fabric.node_label[1]
        annotations[POD_NETWORKS_ANNOTATION] = json.dumps(
            [{"name": FABRIC_NAD_NAME, "interface": FABRIC_INTERFACE, "ips": [fabric.address]}],
            separators=(",", ":"),
        )
        env = {**fabric.env, **env}
    elif (
        fabric is not None
        and fabric.network.vm
        and fabric.setup_image
        and gpu_req.runtime_class in kata_runtime_classes()
    ):
        # Kata: the VF is cold-plugged into the VM (vfio-pci); the CNI only programs the PF side
        # and the fabric-setup init container configures the VF inside the guest.
        gpu_resources[fabric.network.vf_resource] = "1"
        node_selector[fabric.node_label[0]] = fabric.node_label[1]
        annotations[POD_NETWORKS_ANNOTATION] = json.dumps(
            [{"name": FABRIC_VM_NAD_NAME}], separators=(",", ":")
        )
        env = {**fabric.env, **env}
        fabric_setup = FabricSetup(
            image=fabric.setup_image, address=fabric.address, mtu=fabric.network.mtu
        )
    return InstancePodSpec(
        namespace=instance.k8s_namespace,
        name=instance.uuid,
        image=instance.image_ref,
        gpu_resources=gpu_resources,
        runtime_class=gpu_req.runtime_class,
        host_users=gpu_req.host_users,
        vcpu=instance.spec["vcpu"] * spec_n,
        mem_gb=instance.spec["mem_gb"] * spec_n,
        system_disk_pvc=instance_disk_pvc_name(instance.uuid),
        jupyter_host=jupyter_host(instance.uuid, settings),
        env=env,
        secret_env=secrets_,
        authorized_keys=tuple(instance.authorized_keys),
        node_selector=node_selector,
        node_name=place.node_name if place is not None else None,
        extra_mounts=mounts,
        scheduler_name=gpu_req.scheduler_name,
        annotations=annotations,
        image_pull_secret=image_pull_secret,
        restart_policy="Always" if is_service else "Never",
        command=tuple(instance.container_command) if instance.container_command else None,
        args=tuple(instance.container_args) if instance.container_args else None,
        service_port=instance.service_port if is_service else None,
        service_host=(
            service_endpoint_host(instance.service_slug, settings)
            if is_service and instance.service_slug
            else None
        ),
        health_path=instance.health_path if is_service else None,
        with_ssh=instance.with_ssh,
        startup_failure_threshold=startup_failure_threshold(settings.creating_timeout_seconds),
        netgw=netgw if gpu_req.host_users is False and not is_service else None,
        fabric_setup=fabric_setup,
    )


async def mounted_disks(session: AsyncSession, instance: Instance) -> list[DataDisk]:
    """Data disks of the instance's snapshot that its next Pod mounts: the owner's, in a mounted
    status."""
    out: list[DataDisk] = []
    for disk_id in instance.data_disk_ids or ():
        disk = await session.get(DataDisk, disk_id)
        if (
            disk is not None
            and disk.user_id == instance.user_id
            and disk.status in disks_service.MOUNTED_STATUSES
        ):
            out.append(disk)
    return out


async def data_disk_mounts(session: AsyncSession, instance: Instance) -> tuple[PodVolumeMount, ...]:
    """Mounts of the instance's disk snapshot: a grace disk mounts read-only."""
    return tuple(
        PodVolumeMount(
            pvc_name=data_disk_pvc_name(disk.uuid),
            mount_path=disk.mount_path,
            read_only=disk.status == "grace",
        )
        for disk in await mounted_disks(session, instance)
    )


def startup_failure_threshold(creating_timeout_seconds: int) -> int:
    """startupProbe failure threshold: total (threshold × period) below the platform creating
    timeout, at least 3."""
    return max(3, creating_timeout_seconds // STARTUP_PROBE_PERIOD_SECONDS - 1)


async def build_pod_spec_with_cluster(
    session: AsyncSession,
    instance: Instance,
    *,
    image_pull_secret: str | None = None,
    fabric: FabricAttach | None = None,
    ip_pool: str | None = None,
) -> InstancePodSpec:
    """For the worker: the Pod spec with the cluster distribution, the data-disk and organization
    mounts of the instance's snapshot, its L3 attachment and its place on a node. Reads only;
    fabric is what fabric.instance_attach allocated for this boot, ip_pool the address pool of
    its public IP."""
    row = await nodes_service.get_cluster_status(session)
    place = await session.get(NodeAllocation, instance.id)
    if place is None:
        raise RuntimeError(f"instance {instance.uuid} has no place on a node")
    return build_pod_spec(
        instance,
        distro=row.distro if row else None,
        mounts=await data_disk_mounts(session, instance)
        + await org_storage_mounts(session, instance),
        image_pull_secret=image_pull_secret,
        netgw=await netgw_service.instance_attach(session, instance),
        fabric=fabric,
        place=place,
        ip_pool=ip_pool,
    )
