"""K8s orchestration implementation; async entry points call the official sync client on a
dedicated executor.

Instance Pod, SSH Service and HTTPRoute use the instance name; the Jupyter and service endpoint
Services carry suffixes.
"""

import asyncio
import hashlib
import math
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, cast

from kubernetes import client, config

from app.core.config import get_settings
from app.core.k8s import health
from app.core.k8s.base import (
    CEPH_CSI_DRIVER,
    CEPH_CSI_NODEPLUGIN_SUFFIX,
    EGRESS_BLOCKED_TCP_PORTS,
    EGRESS_POLICY_GROUP,
    EGRESS_POLICY_PLURAL,
    EGRESS_POLICY_VERSION,
    FABRIC_INTERFACE,
    FABRIC_SETUP_CONTAINER,
    GATEWAY_API_GROUP,
    GATEWAY_API_VERSION,
    GATEWAY_APP_LISTENER,
    GATEWAY_NAME,
    GATEWAY_NAMESPACE,
    GATEWAY_PLURAL,
    GATEWAY_SVC_LISTENER,
    GPU_DEPLOY_DEVICE_PLUGIN_LABEL,
    GPU_MODEL_NODE_LABEL,
    HTTPROUTE_PLURAL,
    INFRA_NODE_LABEL,
    INFRA_ROLE_LABELS,
    INSTANCE_LABEL,
    KATA_GPU_RESOURCE,
    MANAGED_LABEL,
    MIG_CONFIG_LABEL,
    MIG_CONFIG_STATE_LABEL,
    MIG_RESOURCE_PREFIX,
    NAD_GROUP,
    NAD_PLURAL,
    NAD_VERSION,
    NETGW_CONTAINER,
    NETGW_L3_LABEL,
    NETGW_LABEL,
    NETGW_NAMESPACE,
    NETGW_TENANT_LABEL,
    ORG_MOUNT_LABEL,
    ORG_MOUNT_REV_LABEL,
    POOL_NODE_LABEL,
    PRIVATE_CIDRS,
    PUBIP_APPLIED_CONFIGMAP,
    PUBIP_BOOT_ANNOTATION,
    PUBIP_DESIRED_CONFIGMAP,
    PUBIP_LABEL,
    PUBIP_NAMESPACE,
    REMOVED_NODES_CONFIGMAP,
    STARTUP_PROBE_PERIOD_SECONDS,
    TENANT_CAPABILITIES,
    WORKSPACE_CONTAINER,
    CephVolumeSpec,
    ClusterProbe,
    ComponentDetail,
    ComponentFact,
    ComponentObject,
    FabricNetwork,
    FabricSetup,
    InstancePodSpec,
    NetgwSpec,
    NetgwStatus,
    NodeInfo,
    NodePortTaken,
    PodStatus,
    PrewarmJobStatus,
    PublicIpNode,
    PublicIpObserved,
    PublicIpSpec,
    derive_distro,
    fabric_nad_body,
    instance_env_secret_name,
    jupyter_service_name,
    kata_runtime_classes,
    netgw_attach_secret_name,
    netgw_l3_service_name,
    netgw_object_name,
    pubip_egress_policy_name,
    pubip_object_name,
    service_endpoint_service_name,
)
from app.core.k8s.health import (
    CsiDriverRow,
    ListenerRow,
    NodeRow,
    RuntimeClassRow,
    WorkloadRow,
)
from app.core.k8s.netgw import (
    attach_init_container,
    attach_volume,
    build_attach_secret,
    build_l3_service,
    build_netgw_deployment,
    build_netgw_netpol,
    build_netgw_secret,
    build_netgw_services,
    build_netgw_tenant_netpol,
    build_tenant_services,
    service_shape,
)
from app.core.k8s.publicip import (
    HOSTNAME_LABEL,
    build_egress_policy,
    build_public_ip_netpol,
    build_public_ip_service,
    parse_report,
    public_ip_status,
    render_addresses,
)
from app.core.logging import get_logger
from app.core.registry import PULL_SECRET_FINGERPRINT_ANNOTATION, PULL_SECRET_NAME

PREWARM_LABEL = "superdl.io/prewarm"
# JSON merge patch: lists are replaced whole, and custom resources accept it.
MERGE_PATCH = "application/merge-patch+json"
GATEWAY_DATAPLANE_NAMESPACE = "envoy-gateway-system"


# Enforcement is the tenant Pod baseline admission policy (PSA baseline with a fixed capability
# list, plus the platform's netgw-attach init container and the privileged workspace of a Kata
# Pod); PSA only audits / warns.
TENANT_NS_PSA_LABELS = {
    "pod-security.kubernetes.io/enforce": "privileged",
    "pod-security.kubernetes.io/audit": "restricted",
    "pod-security.kubernetes.io/warn": "restricted",
}


def tenant_security_context(*, guest_privileged: bool = False) -> "client.V1SecurityContext":
    """Workspace container context: TENANT_CAPABILITIES only, RuntimeDefault seccomp;
    guest_privileged (a Kata Pod, whose boundary is the VM) = privileged inside the guest."""
    if guest_privileged:
        return client.V1SecurityContext(privileged=True)
    return client.V1SecurityContext(
        capabilities=client.V1Capabilities(drop=["ALL"], add=list(TENANT_CAPABILITIES)),
        seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault"),
    )


#: Guest-side setup of a Kata Pod's fabric VF (R9): the only mlx5 netdev of the guest is the
#: cold-plugged VF; it is renamed FABRIC_INTERFACE and gets the instance address and the fabric MTU.
#: Waits up to 60 s for the guest driver to bind the VF.
FABRIC_SETUP_SCRIPT = f"""set -eu
dev=""; i=0
while [ -z "$dev" ] && [ "$i" -lt 60 ]; do
  for d in /sys/class/net/*; do
    drv="$(readlink "$d/device/driver" 2>/dev/null || true)"
    case "$drv" in */mlx5_core) dev="${{d##*/}}"; break;; esac
  done
  [ -n "$dev" ] || {{ i=$((i+1)); sleep 1; }}
done
[ -n "$dev" ] || {{ echo "fabric-setup: no mlx5 VF in the guest" >&2; exit 1; }}
ip link set dev "$dev" down
[ "$dev" = {FABRIC_INTERFACE} ] || ip link set dev "$dev" name {FABRIC_INTERFACE}
ip link set dev {FABRIC_INTERFACE} mtu "$FABRIC_MTU"
ip addr replace "$FABRIC_ADDRESS" dev {FABRIC_INTERFACE}
ip link set dev {FABRIC_INTERFACE} up
echo "fabric-setup: $dev -> {FABRIC_INTERFACE} $FABRIC_ADDRESS mtu $FABRIC_MTU"
"""


def fabric_setup_init_container(setup: FabricSetup) -> "client.V1Container":
    """Runs once inside a Kata guest before the workspace: NET_ADMIN only (inside the VM), read-only
    root, no mounts, the address and MTU as its only environment; image = the digest-pinned
    superdl-netgw image (iproute2)."""
    return client.V1Container(
        name=FABRIC_SETUP_CONTAINER,
        image=setup.image,
        command=["/bin/sh", "-c", FABRIC_SETUP_SCRIPT],
        env=[
            client.V1EnvVar(name="FABRIC_ADDRESS", value=setup.address),
            client.V1EnvVar(name="FABRIC_MTU", value=str(setup.mtu)),
        ],
        resources=client.V1ResourceRequirements(
            requests={"cpu": "10m", "memory": "16Mi", "ephemeral-storage": "1Mi"},
            limits={"cpu": "500m", "memory": "64Mi", "ephemeral-storage": "16Mi"},
        ),
        security_context=client.V1SecurityContext(
            run_as_user=0,
            allow_privilege_escalation=False,
            read_only_root_filesystem=True,
            capabilities=client.V1Capabilities(drop=["ALL"], add=["NET_ADMIN"]),
            seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault"),
        ),
    )


def platform_job_security_context() -> "client.V1SecurityContext":
    """Non-root context of platform Jobs: UID/GID 65534, no privilege escalation, zero capabilities,
    RuntimeDefault seccomp."""
    return client.V1SecurityContext(
        run_as_non_root=True,
        run_as_user=65534,
        run_as_group=65534,
        allow_privilege_escalation=False,
        capabilities=client.V1Capabilities(drop=["ALL"]),
        seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault"),
    )


def _is_conflict(exc: client.ApiException) -> bool:
    return exc.status == 409


def _ignore(fn: Callable[[], Any], *statuses: int) -> Any:
    """Run one K8s call, swallow ApiException with the given HTTP statuses and return None, re-raise
    the rest."""
    try:
        return fn()
    except client.ApiException as exc:
        if exc.status not in statuses:
            raise
        return None


def _create_or_patch(create: Callable[[], Any], patch: Callable[[], Any]) -> None:
    """Idempotent apply: create hitting 409 patches the existing object into shape."""
    try:
        create()
    except client.ApiException as exc:
        if not _is_conflict(exc):
            raise
        patch()


def _ready_condition(obj: Any) -> bool:
    """Whether Ready is True in the status.conditions of a Pod / Node."""
    return any(c.type == "Ready" and c.status == "True" for c in (obj.status.conditions or []))


def _container_started_at(pod: Any) -> Any:
    """Earliest running / terminated startedAt of the workspace container (still the first one after
    restarts); None if never started."""
    starts: list[Any] = []
    for cs in pod.status.container_statuses or []:
        if cs.name != WORKSPACE_CONTAINER:
            continue
        for state in (cs.state, cs.last_state):
            if state is None:
                continue
            if state.running is not None and state.running.started_at is not None:
                starts.append(state.running.started_at)
            if state.terminated is not None and state.terminated.started_at is not None:
                starts.append(state.terminated.started_at)
    return min(starts) if starts else None


def _label_int(value: str | None) -> int:
    """A node label holding a non-negative integer; anything else is 0."""
    return int(value) if value and value.isdigit() else 0


def _node_is_infra(labels: dict[str, str]) -> bool:
    """infra node when the platform placement label or a control-plane role label is present."""
    return INFRA_NODE_LABEL in labels or any(k in labels for k in INFRA_ROLE_LABELS)


def _is_node_port_taken(exc: client.ApiException) -> bool:
    """Shape of the apiserver rejecting an explicit nodePort: 422 + "provided port is already
    allocated";
    an idempotent replay of the same-named Service hits it too, whether the holder is us needs a
    read."""
    return exc.status == 422 and "already allocated" in str(exc.body or "")


TENANT_QUOTA = {
    "pods": "64",
    "services": "64",
    "persistentvolumeclaims": "128",
    "requests.cpu": "256",
    "requests.memory": "1Ti",
    "requests.ephemeral-storage": "500Gi",
    "limits.cpu": "256",
    "limits.memory": "1Ti",
    "limits.ephemeral-storage": "500Gi",
}
TENANT_LIMIT_DEFAULT_REQUEST = {"cpu": "100m", "memory": "256Mi", "ephemeral-storage": "1Gi"}
TENANT_LIMIT_DEFAULT = {"cpu": "8", "memory": "32Gi", "ephemeral-storage": "64Gi"}
TENANT_MGR_ROLE_NAME = "superdl-tenant-mgr-secrets"
TENANT_SECRETS_CLUSTER_ROLE = "superdl-tenant-secrets"
TENANT_MGR_SA_NAME = "superdl-tenant-mgr"

WIPE_IMAGE = "busybox:1.37@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
TENANT_EPHEMERAL_REQUEST = "10Gi"
TENANT_EPHEMERAL_LIMIT = "64Gi"


def _container_ports(spec: InstancePodSpec) -> list["client.V1ContainerPort"]:
    """Container port declarations (Service targetPort refers by name): dev 22+8888; service the
    user
    port (+ 22 when SSH is on)."""
    ports: list[client.V1ContainerPort] = []
    if spec.with_ssh:
        ports.append(client.V1ContainerPort(container_port=22, name="ssh"))
    if spec.service_port is not None:
        ports.append(client.V1ContainerPort(container_port=spec.service_port, name="svc"))
    else:
        ports.append(client.V1ContainerPort(container_port=8888, name="jupyter"))
    return ports


def _health_probe(spec: InstancePodSpec, *, failure_threshold: int) -> "client.V1Probe | None":
    """httpGet probe when health_path is set (startup and readiness share the shape, only the
    threshold differs); dev instances have no probe.
    The startup threshold comes from spec.startup_failure_threshold; the total must stay below the
    platform creating timeout."""
    if not spec.health_path or spec.service_port is None:
        return None
    return client.V1Probe(
        http_get=client.V1HTTPGetAction(path=spec.health_path, port=spec.service_port),
        period_seconds=STARTUP_PROBE_PERIOD_SECONDS,
        timeout_seconds=3,
        failure_threshold=failure_threshold,
    )


def _allowed_tcp_port_ranges() -> list["client.V1NetworkPolicyPort"]:
    """Allowed range (endPort) of 1-65535 minus the blocked ports."""
    ports: list[client.V1NetworkPolicyPort] = []
    lo = 1
    for blocked in sorted(EGRESS_BLOCKED_TCP_PORTS):
        if lo < blocked:
            ports.append(client.V1NetworkPolicyPort(protocol="TCP", port=lo, end_port=blocked - 1))
        lo = blocked + 1
    ports.append(client.V1NetworkPolicyPort(protocol="TCP", port=lo, end_port=65535))
    return ports


class _TimeoutApi:
    """Inject `_request_timeout` into every call of the official sync client."""

    def __init__(self, api: Any, timeout: tuple[float, float]) -> None:
        self._api = api
        self._timeout = timeout

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._api, name)
        if not callable(attr):
            return attr

        def call(*args: Any, **kwargs: Any) -> Any:
            kwargs.setdefault("_request_timeout", self._timeout)
            return attr(*args, **kwargs)

        return call


logger = get_logger(__name__)


def _pvc_volume(name: str, claim: str, *, read_only: bool = False) -> "client.V1Volume":
    return client.V1Volume(
        name=name,
        persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
            claim_name=claim, read_only=read_only or None
        ),
    )


def _pod_volumes(
    spec: InstancePodSpec,
) -> tuple[list["client.V1Volume"], list["client.V1VolumeMount"]]:
    """System disk at /root, then data disks and organization storage at their own paths; every
    claim is a static CephFS PVC in the tenant namespace. /dev/shm is memory-backed, sized to the
    instance memory and charged to it."""
    volumes = [
        _pvc_volume("system-disk", spec.system_disk_pvc),
        client.V1Volume(
            name="shm",
            empty_dir=client.V1EmptyDirVolumeSource(medium="Memory", size_limit=f"{spec.mem_gb}Gi"),
        ),
    ]
    mounts = [
        client.V1VolumeMount(name="system-disk", mount_path="/root"),
        client.V1VolumeMount(name="shm", mount_path="/dev/shm"),
    ]
    for i, extra in enumerate(spec.extra_mounts):
        name = f"mount-{i}"
        volumes.append(_pvc_volume(name, extra.pvc_name, read_only=extra.read_only))
        mounts.append(
            client.V1VolumeMount(
                name=name, mount_path=extra.mount_path, read_only=extra.read_only or None
            )
        )
    return volumes, mounts


def _ceph_labels(spec: CephVolumeSpec) -> dict[str, str]:
    return {MANAGED_LABEL: "true", **spec.labels}


def build_ceph_secret(spec: CephVolumeSpec) -> "client.V1Secret":
    """Node-stage Secret of a static CephFS volume: ceph-csi reads userID / userKey."""
    return client.V1Secret(
        metadata=client.V1ObjectMeta(
            name=spec.secret_name, namespace=spec.namespace, labels=_ceph_labels(spec)
        ),
        type="Opaque",
        string_data={"userID": spec.client_id, "userKey": spec.client_key},
    )


def _ceph_access_modes(spec: CephVolumeSpec) -> list[str]:
    return ["ReadOnlyMany" if spec.read_only else "ReadWriteMany"]


def build_ceph_pv(spec: CephVolumeSpec) -> "client.V1PersistentVolume":
    """Static PV (kernel mounter, Retain, no StorageClass) pre-bound to its PVC; volumeHandle =
    PV name, unique per PV."""
    attributes = {
        "clusterID": spec.cluster_id,
        "fsName": spec.fs_name,
        "staticVolume": "true",
        "rootPath": spec.root_path,
        "mounter": "kernel",
    }
    if spec.mount_options:
        attributes["kernelMountOptions"] = spec.mount_options
    return client.V1PersistentVolume(
        metadata=client.V1ObjectMeta(name=spec.pv_name, labels=_ceph_labels(spec)),
        spec=client.V1PersistentVolumeSpec(
            access_modes=_ceph_access_modes(spec),
            capacity={"storage": f"{spec.size_gb}Gi"},
            csi=client.V1CSIPersistentVolumeSource(
                driver=CEPH_CSI_DRIVER,
                volume_handle=spec.pv_name,
                node_stage_secret_ref=client.V1SecretReference(
                    name=spec.secret_name, namespace=spec.namespace
                ),
                volume_attributes=attributes,
                read_only=spec.read_only or None,
            ),
            persistent_volume_reclaim_policy="Retain",
            storage_class_name="",
            volume_mode="Filesystem",
            claim_ref=client.V1ObjectReference(namespace=spec.namespace, name=spec.pvc_name),
        ),
    )


def build_ceph_pvc(spec: CephVolumeSpec) -> "client.V1PersistentVolumeClaim":
    return client.V1PersistentVolumeClaim(
        metadata=client.V1ObjectMeta(
            name=spec.pvc_name, namespace=spec.namespace, labels=_ceph_labels(spec)
        ),
        spec=client.V1PersistentVolumeClaimSpec(
            access_modes=_ceph_access_modes(spec),
            storage_class_name="",
            volume_name=spec.pv_name,
            resources=client.V1VolumeResourceRequirements(
                requests={"storage": f"{spec.size_gb}Gi"}
            ),
        ),
    )


def _terminating(obj: Any) -> bool:
    return obj is not None and obj.metadata.deletion_timestamp is not None


def _pool_affinity(pools: tuple[str, ...]) -> "client.V1Affinity":
    """Required: the node's pool is one of pools; preferred: the first of them."""

    def term(values: list[str]) -> "client.V1NodeSelectorTerm":
        return client.V1NodeSelectorTerm(
            match_expressions=[
                client.V1NodeSelectorRequirement(key=POOL_NODE_LABEL, operator="In", values=values)
            ]
        )

    return client.V1Affinity(
        node_affinity=client.V1NodeAffinity(
            required_during_scheduling_ignored_during_execution=client.V1NodeSelector(
                node_selector_terms=[term(list(pools))]
            ),
            preferred_during_scheduling_ignored_during_execution=[
                client.V1PreferredSchedulingTerm(weight=100, preference=term([pools[0]]))
            ],
        )
    )


def build_instance_pod(spec: InstancePodSpec) -> "client.V1Pod":
    """Build the instance Pod without calling the API; secret_env is injected via Secret
    references."""
    requests = {
        "cpu": str(spec.vcpu),
        "memory": f"{spec.mem_gb}Gi",
        "ephemeral-storage": TENANT_EPHEMERAL_REQUEST,
        **spec.gpu_resources,
    }
    limits = {**requests, "ephemeral-storage": TENANT_EPHEMERAL_LIMIT}
    env = [client.V1EnvVar(name=k, value=v) for k, v in spec.env.items()]
    secret_name = instance_env_secret_name(spec.name)
    env.extend(
        client.V1EnvVar(
            name=key,
            value_from=client.V1EnvVarSource(
                secret_key_ref=client.V1SecretKeySelector(name=secret_name, key=key)
            ),
        )
        for key in spec.secret_env
    )
    env.append(client.V1EnvVar(name="AUTHORIZED_KEYS", value="\n".join(spec.authorized_keys)))
    if not spec.gpu_resources:
        # Overrides an image's own value where the NVIDIA runtime is the node default.
        env.append(client.V1EnvVar(name="NVIDIA_VISIBLE_DEVICES", value="void"))
    volumes, mounts = _pod_volumes(spec)
    labels = {INSTANCE_LABEL: spec.name, MANAGED_LABEL: "true"}
    attach = spec.netgw
    if attach is not None:
        labels[NETGW_L3_LABEL] = attach.gateway_uuid
        volumes.append(attach_volume(spec.name))
    return client.V1Pod(
        metadata=client.V1ObjectMeta(
            name=spec.name,
            namespace=spec.namespace,
            labels=labels,
            annotations=spec.annotations or None,
        ),
        spec=client.V1PodSpec(
            hostname=spec.name if attach is not None else None,
            subdomain=netgw_l3_service_name(attach.gateway_uuid) if attach is not None else None,
            init_containers=([attach_init_container(attach)] if attach is not None else [])
            + ([fabric_setup_init_container(spec.fabric_setup)] if spec.fabric_setup else [])
            or None,
            runtime_class_name=spec.runtime_class,
            scheduler_name=spec.scheduler_name,
            host_users=False if spec.host_users is False else None,
            restart_policy=spec.restart_policy,
            node_selector=spec.node_selector or None,
            affinity=_pool_affinity(spec.node_pools) if spec.node_pools else None,
            termination_grace_period_seconds=30,
            automount_service_account_token=False,
            enable_service_links=False,
            image_pull_secrets=(
                [client.V1LocalObjectReference(name=spec.image_pull_secret)]
                if spec.image_pull_secret
                else None
            ),
            containers=[
                client.V1Container(
                    name=WORKSPACE_CONTAINER,
                    image=spec.image,
                    resources=client.V1ResourceRequirements(limits=limits, requests=requests),
                    env=env,
                    command=list(spec.command) if spec.command else None,
                    args=list(spec.args) if spec.args else None,
                    ports=_container_ports(spec),
                    volume_mounts=mounts,
                    security_context=tenant_security_context(
                        guest_privileged=spec.runtime_class in kata_runtime_classes()
                    ),
                    startup_probe=_health_probe(
                        spec, failure_threshold=spec.startup_failure_threshold
                    ),
                    readiness_probe=_health_probe(spec, failure_threshold=3),
                )
            ],
            volumes=volumes,
        ),
    )


_HAMI_SCHEDULER = "hami-scheduler"
_HAMI_DEVICE_PLUGIN = "hami-device-plugin"
_CERT_MANAGER_DEPLOYS = ("cert-manager", "cert-manager-webhook", "cert-manager-cainjector")
_GPU_ALLOCATABLE = "nvidia.com/gpu"
_DRIVER_LABEL = "nvidia.com/cuda.driver-version.full"


@dataclass
class _Workloads:
    """Readiness facts of the platform workloads grouped by health-check item."""

    hami_scheduler: WorkloadRow = field(default_factory=lambda: WorkloadRow(_HAMI_SCHEDULER))
    hami_device_plugin: WorkloadRow = field(
        default_factory=lambda: WorkloadRow(_HAMI_DEVICE_PLUGIN)
    )
    gpu_operator_ns: str = ""
    gpu_operands: list[WorkloadRow] = field(default_factory=list)
    dcgm: list[WorkloadRow] = field(default_factory=list)
    cert_manager: list[WorkloadRow] = field(default_factory=list)
    kata_deploy: WorkloadRow = field(default_factory=lambda: WorkloadRow("kata-deploy"))
    ceph_nodeplugin: WorkloadRow = field(
        default_factory=lambda: WorkloadRow("ceph-csi-cephfs-nodeplugin")
    )
    prometheus: WorkloadRow = field(default_factory=lambda: WorkloadRow("prometheus"))
    alertmanager: WorkloadRow = field(default_factory=lambda: WorkloadRow("alertmanager"))
    gpu_operator_present: bool = False
    kps_present: bool = False


def _safe_int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _first_image(template: Any) -> str:
    containers = getattr(getattr(template, "spec", None), "containers", None) or []
    return str(getattr(containers[0], "image", "") or "") if containers else ""


def _condition_reason(conditions: Any) -> str:
    """First non-empty reason among the non-True conditions, else the empty string."""
    for c in conditions or []:
        if getattr(c, "status", "") != "True":
            reason = str(getattr(c, "reason", "") or "")
            if reason:
                return reason
    return ""


def _deploy_row(d: Any) -> WorkloadRow:
    return WorkloadRow(
        name=str(d.metadata.name or ""),
        namespace=str(d.metadata.namespace or ""),
        ready=_safe_int(d.status.ready_replicas),
        desired=_safe_int(d.spec.replicas),
        image=_first_image(d.spec.template),
        reason=_condition_reason(d.status.conditions),
    )


def _ds_row(ds: Any) -> WorkloadRow:
    return WorkloadRow(
        name=str(ds.metadata.name or ""),
        namespace=str(ds.metadata.namespace or ""),
        ready=_safe_int(ds.status.number_ready),
        desired=_safe_int(ds.status.desired_number_scheduled),
        image=_first_image(ds.spec.template),
    )


def _sts_row(st: Any) -> WorkloadRow:
    return WorkloadRow(
        name=str(st.metadata.name or ""),
        namespace=str(st.metadata.namespace or ""),
        ready=_safe_int(st.status.ready_replicas),
        desired=_safe_int(st.spec.replicas),
        image=_first_image(st.spec.template),
    )


def _listener_rows(gw: dict[str, Any]) -> list[ListenerRow]:
    """status.listeners aligned with spec.listeners by name: port and protocol in spec, attached
    count and conditions in status."""
    status: dict[str, Any] = gw.get("status") or {}
    spec_by_name = {
        str(lis.get("name", "")): lis for lis in ((gw.get("spec") or {}).get("listeners") or [])
    }
    rows: list[ListenerRow] = []
    for lis in status.get("listeners") or []:
        name = str(lis.get("name", ""))
        spec_lis: dict[str, Any] = spec_by_name.get(name) or {}
        conds = lis.get("conditions") or []
        rows.append(
            ListenerRow(
                name=name,
                port=_safe_int(spec_lis.get("port")),
                protocol=str(spec_lis.get("protocol") or ""),
                attached=_safe_int(lis.get("attachedRoutes")),
                programmed=any(
                    c.get("type") == "Programmed" and c.get("status") == "True" for c in conds
                ),
                reason=next(
                    (str(c.get("reason") or "") for c in conds if c.get("status") != "True"), ""
                ),
            )
        )
    return rows


@dataclass
class _GatewayProbe:
    """Probe result of the Gateway object. programmed is the overall condition, listeners are judged
    individually."""

    programmed: bool = False
    address: str = ""
    listeners: list[ListenerRow] = field(default_factory=list)
    reason: str = "NotFound"


@dataclass
class _NodeProbe:
    """Node probe result. pools / pools_ready derive from the rows, not probed separately."""

    rows: list[NodeRow] = field(default_factory=list)
    allocatable_gpu: int = 0
    driver_version: str = ""


_DETAIL_POD_PATTERNS: dict[str, tuple[str, ...]] = {
    "hami": ("hami-",),
    "gpu_operator": ("nvidia-", "gpu-feature-discovery", "node-feature-discovery"),
    "dcgm": ("dcgm",),
    "kata_runtimeclass": ("kata-deploy",),
    "storage": ("ceph-csi", "csi-cephfs"),
    "gateway": ("envoy-",),
    "cert_manager": ("cert-manager",),
    "monitoring": ("prometheus-", "alertmanager-"),
}
_DETAIL_MAX_ROWS = 20
_CERT_MANAGER_GROUP = "cert-manager.io"
_CERT_MANAGER_VERSION = "v1"
_CERTIFICATES_PLURAL = "certificates"


def _pod_not_ready_reason(pod: Any) -> str:
    """First non-Completed waiting/terminated reason of the containers, else the unscheduled
    reason."""
    for cs in (pod.status.container_statuses or []) + (pod.status.init_container_statuses or []):
        state = cs.state
        for sub in (getattr(state, "waiting", None), getattr(state, "terminated", None)):
            reason = str(getattr(sub, "reason", "") or "")
            if reason and reason != "Completed":
                return reason
    for c in pod.status.conditions or []:
        if c.type == "PodScheduled" and c.status != "True":
            return str(getattr(c, "reason", "") or "")
    return ""


def _pod_ready(pod: Any) -> bool:
    return any(c.type == "Ready" and c.status == "True" for c in (pod.status.conditions or []))


def _selector_text(rc: Any) -> str:
    selector = getattr(getattr(rc, "scheduling", None), "node_selector", None) or {}
    return ", ".join(f"{k}={v}" for k, v in sorted(selector.items()))


def _node_not_ready_reason(node: Any) -> str:
    """Reason of a non-True Ready condition (KubeletNotReady etc.); empty when Ready."""
    for c in node.status.conditions or []:
        if c.type == "Ready" and c.status != "True":
            return str(getattr(c, "reason", "") or "")
    return ""


def _index_deployment(out: "_Workloads", d: Any) -> None:
    name = str(d.metadata.name or "")
    if name == _HAMI_SCHEDULER:
        out.hami_scheduler = _deploy_row(d)
    if "gpu-operator" in name:
        out.gpu_operator_present = True
        out.gpu_operator_ns = str(d.metadata.namespace or "")
    if "kube-prometheus-stack" in name:
        out.kps_present = True
    if name in _CERT_MANAGER_DEPLOYS:
        out.cert_manager.append(_deploy_row(d))


def _index_daemonset(out: "_Workloads", ds: Any) -> None:
    name = str(ds.metadata.name or "")
    row = _ds_row(ds)
    if name == _HAMI_DEVICE_PLUGIN:
        out.hami_device_plugin = row
    if "dcgm" in name:
        out.dcgm.append(row)
    if "kata-deploy" in name:
        out.kata_deploy = row
    if name.endswith(CEPH_CSI_NODEPLUGIN_SUFFIX):
        out.ceph_nodeplugin = row
    if out.gpu_operator_ns and row.namespace == out.gpu_operator_ns:
        out.gpu_operands.append(row)


def _index_statefulset(out: "_Workloads", st: Any) -> None:
    name = str(st.metadata.name or "")
    if name.startswith("prometheus-"):
        out.kps_present = True
        out.prometheus = _sts_row(st)
    elif name.startswith("alertmanager-"):
        out.alertmanager = _sts_row(st)


def _assemble_probe(
    git_version: str | None,
    w: "_Workloads",
    gw: "_GatewayProbe",
    rcs: list[RuntimeClassRow],
    drivers: list[CsiDriverRow],
    nodes: "_NodeProbe",
    *,
    error: str | None,
) -> ClusterProbe:
    """Convert probe rows into the capability snapshot and component facts."""
    pools, pools_ready = health.pool_counts(nodes.rows)
    nodes_ready = sum(pools_ready.values())
    rc_names = {r.name for r in rcs}
    facts = health.build_facts(
        health.ProbeRows(
            nodes=nodes.rows,
            hami_scheduler=w.hami_scheduler,
            hami_device_plugin=w.hami_device_plugin,
            gpu_operands=w.gpu_operands,
            dcgm=w.dcgm,
            cert_manager=w.cert_manager,
            kata_deploy=w.kata_deploy,
            prometheus=w.prometheus,
            alertmanager=w.alertmanager,
            runtime_classes=rcs,
            csi_drivers=drivers,
            ceph_nodeplugin=w.ceph_nodeplugin,
            gateway_programmed=gw.programmed,
            gateway_address=gw.address,
            listeners=gw.listeners,
            gateway_reason=gw.reason,
            allocatable_gpu=nodes.allocatable_gpu,
            driver_version=nodes.driver_version,
        ),
        csi_driver=CEPH_CSI_DRIVER,
    )
    return ClusterProbe(
        api_reachable=True,
        k8s_version=git_version,
        distro=derive_distro(git_version),
        hami_ready=w.hami_scheduler.ready > 0,
        dcgm_present=bool(w.dcgm),
        kps_present=w.kps_present,
        gpu_operator_present=w.gpu_operator_present,
        kata_runtimeclass=health.kata_runtime_bound(rcs),
        nvidia_runtimeclass="nvidia" in rc_names,
        gateway_ready=gw.programmed,
        cert_manager_ready=any(d.name == "cert-manager" and d.ready > 0 for d in w.cert_manager),
        nodes_ready=nodes_ready,
        nodes_total=len(nodes.rows),
        ceph_csi_ready=any(d.name == CEPH_CSI_DRIVER for d in drivers)
        and w.ceph_nodeplugin.ready > 0,
        pools=pools,
        pools_ready=pools_ready,
        component_facts=facts,
        error=error,
    )


class RealOrchestrator:
    def __init__(self) -> None:
        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()
        self.settings = get_settings()
        timeout = (
            self.settings.k8s_connect_timeout_seconds,
            self.settings.k8s_read_timeout_seconds,
        )
        self._timeout = timeout
        self.core = cast(client.CoreV1Api, _TimeoutApi(client.CoreV1Api(), timeout))
        self.net = cast(client.NetworkingV1Api, _TimeoutApi(client.NetworkingV1Api(), timeout))
        self.batch = cast(client.BatchV1Api, _TimeoutApi(client.BatchV1Api(), timeout))
        self.rbac = cast(
            client.RbacAuthorizationV1Api,
            _TimeoutApi(client.RbacAuthorizationV1Api(), timeout),
        )
        self.custom = cast(client.CustomObjectsApi, _TimeoutApi(client.CustomObjectsApi(), timeout))
        self.apps = cast(client.AppsV1Api, _TimeoutApi(client.AppsV1Api(), timeout))
        probe_client = client.ApiClient()
        self._version = cast(
            client.VersionApi, _TimeoutApi(client.VersionApi(probe_client), timeout)
        )
        self._apps = cast(client.AppsV1Api, _TimeoutApi(client.AppsV1Api(probe_client), timeout))
        self._node = cast(client.NodeV1Api, _TimeoutApi(client.NodeV1Api(probe_client), timeout))
        self._storage = cast(
            client.StorageV1Api, _TimeoutApi(client.StorageV1Api(probe_client), timeout)
        )
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="k8s")

    async def _run(self, fn: Any, *args: Any) -> Any:
        """Run a sync call on the dedicated thread pool; contextvars are not propagated."""
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn, *args)

    async def ensure_namespace(self, namespace: str) -> None:
        await self._run(self._ensure_namespace_sync, namespace)

    async def ensure_fabric_network(self, network: FabricNetwork) -> None:
        await self._run(self._ensure_fabric_network_sync, network)

    def _ensure_fabric_network_sync(self, network: FabricNetwork) -> None:
        body = fabric_nad_body(network)
        _create_or_patch(
            lambda: self.custom.create_namespaced_custom_object(
                NAD_GROUP, NAD_VERSION, network.namespace, NAD_PLURAL, body
            ),
            lambda: self.custom.patch_namespaced_custom_object(
                NAD_GROUP,
                NAD_VERSION,
                network.namespace,
                NAD_PLURAL,
                body["metadata"]["name"],
                {
                    "metadata": {"annotations": body["metadata"]["annotations"]},
                    "spec": body["spec"],
                },
            ),
        )

    def _ensure_namespace_sync(self, namespace: str) -> None:
        labels = {MANAGED_LABEL: "true", **TENANT_NS_PSA_LABELS}
        ns = client.V1Namespace(metadata=client.V1ObjectMeta(name=namespace, labels=labels))
        _create_or_patch(
            lambda: self.core.create_namespace(ns),
            lambda: self.core.patch_namespace(namespace, {"metadata": {"labels": labels}}),
        )
        self._ensure_tenant_rbac_sync(namespace)
        self._ensure_default_netpol_sync(namespace)
        self._ensure_quota_sync(namespace)
        self._ensure_limit_range_sync(namespace)

    def _ensure_tenant_rbac_sync(self, namespace: str) -> None:
        """Bind the pre-created ClusterRole superdl-tenant-secrets (01-rbac.yaml, no cluster-level
        binding) to tenant-mgr via a RoleBinding in the tenant ns; no Role is written live.
        A binding still pointing at the old namespaced Role (roleRef is immutable) is deleted and
        recreated,
        and the old Role removed (404 tolerated)."""
        binding = client.V1RoleBinding(
            metadata=client.V1ObjectMeta(
                name=TENANT_MGR_ROLE_NAME, namespace=namespace, labels={MANAGED_LABEL: "true"}
            ),
            role_ref=client.V1RoleRef(
                api_group="rbac.authorization.k8s.io",
                kind="ClusterRole",
                name=TENANT_SECRETS_CLUSTER_ROLE,
            ),
            subjects=[
                client.RbacV1Subject(
                    kind="ServiceAccount",
                    name=TENANT_MGR_SA_NAME,
                    namespace=self.settings.k8s_platform_namespace,
                )
            ],
        )

        def _patch_subjects() -> None:
            self.rbac.patch_namespaced_role_binding(
                TENANT_MGR_ROLE_NAME, namespace, {"subjects": binding.subjects}
            )

        def _converge_existing() -> None:
            existing: Any = self.rbac.read_namespaced_role_binding(TENANT_MGR_ROLE_NAME, namespace)
            ref = existing.role_ref
            if ref.kind == "ClusterRole" and ref.name == TENANT_SECRETS_CLUSTER_ROLE:
                _patch_subjects()
                return
            _ignore(
                lambda: self.rbac.delete_namespaced_role_binding(TENANT_MGR_ROLE_NAME, namespace),
                404,
            )
            _create_or_patch(
                lambda: self.rbac.create_namespaced_role_binding(namespace, binding),
                _patch_subjects,
            )
            _ignore(lambda: self.rbac.delete_namespaced_role(TENANT_MGR_ROLE_NAME, namespace), 404)

        _create_or_patch(
            lambda: self.rbac.create_namespaced_role_binding(namespace, binding),
            _converge_existing,
        )

    def _ensure_limit_range_sync(self, namespace: str) -> None:
        limits = client.V1LimitRange(
            metadata=client.V1ObjectMeta(
                name="tenant-defaults", namespace=namespace, labels={MANAGED_LABEL: "true"}
            ),
            spec=client.V1LimitRangeSpec(
                limits=[
                    client.V1LimitRangeItem(
                        type="Container",
                        default=TENANT_LIMIT_DEFAULT,
                        default_request=TENANT_LIMIT_DEFAULT_REQUEST,
                    )
                ]
            ),
        )
        _create_or_patch(
            lambda: self.core.create_namespaced_limit_range(namespace, limits),
            lambda: self.core.patch_namespaced_limit_range("tenant-defaults", namespace, limits),
        )

    def _tenant_netpol(self, namespace: str) -> "client.V1NetworkPolicy":
        """Tenant NetworkPolicy. Ingress: other namespaces denied by default, the gateway data
        plane (any port) and SSH 22 allowed (from excludes the Pod range, not private ranges);
        egress: the internet minus private / metadata ranges, TCP minus the blocklist, every UDP
        port, + CoreDNS. Both directions also admit this tenant's own private-network gateways
        (label set by the platform only; matches nothing without a gateway) and every Pod of the
        namespace, which holds one account's instances.
        """
        same_account = client.V1NetworkPolicyPeer(pod_selector=client.V1LabelSelector())
        netgw = client.V1NetworkPolicyPeer(
            namespace_selector=client.V1LabelSelector(
                match_labels={"kubernetes.io/metadata.name": NETGW_NAMESPACE}
            ),
            pod_selector=client.V1LabelSelector(match_labels={NETGW_TENANT_LABEL: namespace}),
        )
        return client.V1NetworkPolicy(
            metadata=client.V1ObjectMeta(name="tenant-default", namespace=namespace),
            spec=client.V1NetworkPolicySpec(
                pod_selector=client.V1LabelSelector(),
                policy_types=["Ingress", "Egress"],
                ingress=[
                    client.V1NetworkPolicyIngressRule(
                        _from=[
                            client.V1NetworkPolicyPeer(
                                namespace_selector=client.V1LabelSelector(
                                    match_labels={
                                        "kubernetes.io/metadata.name": GATEWAY_DATAPLANE_NAMESPACE
                                    }
                                )
                            )
                        ],
                    ),
                    client.V1NetworkPolicyIngressRule(
                        _from=self._ssh_ingress_peers(),
                        ports=[client.V1NetworkPolicyPort(protocol="TCP", port=22)],
                    ),
                    client.V1NetworkPolicyIngressRule(_from=[netgw]),
                    client.V1NetworkPolicyIngressRule(_from=[same_account]),
                ],
                egress=[
                    client.V1NetworkPolicyEgressRule(
                        to=[
                            client.V1NetworkPolicyPeer(
                                namespace_selector=client.V1LabelSelector(
                                    match_labels={"kubernetes.io/metadata.name": "kube-system"}
                                ),
                                pod_selector=client.V1LabelSelector(
                                    match_labels={"k8s-app": "kube-dns"}
                                ),
                            )
                        ],
                        ports=[
                            client.V1NetworkPolicyPort(protocol="UDP", port=53),
                            client.V1NetworkPolicyPort(protocol="TCP", port=53),
                        ],
                    ),
                    client.V1NetworkPolicyEgressRule(
                        to=[
                            client.V1NetworkPolicyPeer(
                                ip_block=client.V1IPBlock(cidr="0.0.0.0/0", _except=PRIVATE_CIDRS)
                            )
                        ],
                        ports=_allowed_tcp_port_ranges(),
                    ),
                    client.V1NetworkPolicyEgressRule(
                        to=[
                            client.V1NetworkPolicyPeer(
                                ip_block=client.V1IPBlock(cidr="0.0.0.0/0", _except=PRIVATE_CIDRS)
                            )
                        ],
                        ports=[client.V1NetworkPolicyPort(protocol="UDP", port=1, end_port=65535)],
                    ),
                    client.V1NetworkPolicyEgressRule(to=[netgw]),
                    client.V1NetworkPolicyEgressRule(to=[same_account]),
                ],
            ),
        )

    def _ssh_ingress_peers(self) -> list[Any]:
        """Allow IPv4 SSH sources except the configured Pod range; no except with an empty
        config."""
        cidr = (self.settings.tenant_pod_cidr or "").strip()
        return [
            client.V1NetworkPolicyPeer(
                ip_block=client.V1IPBlock(cidr="0.0.0.0/0", _except=[cidr] if cidr else None)
            )
        ]

    def _ensure_default_netpol_sync(self, namespace: str) -> None:
        policy = self._tenant_netpol(namespace)
        _create_or_patch(
            lambda: self.net.create_namespaced_network_policy(namespace, policy),
            lambda: self.net.patch_namespaced_network_policy("tenant-default", namespace, policy),
        )

    def _ensure_quota_sync(self, namespace: str) -> None:
        quota = client.V1ResourceQuota(
            metadata=client.V1ObjectMeta(name="tenant-quota", namespace=namespace),
            spec=client.V1ResourceQuotaSpec(hard=dict(TENANT_QUOTA)),
        )
        _create_or_patch(
            lambda: self.core.create_namespaced_resource_quota(namespace, quota),
            lambda: self.core.patch_namespaced_resource_quota("tenant-quota", namespace, quota),
        )

    async def create_instance(self, spec: InstancePodSpec) -> None:
        await self._run(self._create_instance_sync, spec)

    def _create_instance_sync(self, spec: InstancePodSpec) -> None:
        self._ensure_instance_secret_sync(spec)
        self._ensure_netgw_attach_secret_sync(spec)
        self._create_pod_sync(spec)
        self._create_service_sync(spec)
        self._create_httproute_sync(spec)

    async def ensure_pull_secret(
        self, namespace: str, dockerconfigjson: str, fingerprint: str
    ) -> None:
        await self._run(self._ensure_pull_secret_sync, namespace, dockerconfigjson, fingerprint)

    def _ensure_pull_secret_sync(
        self, namespace: str, dockerconfigjson: str, fingerprint: str
    ) -> None:
        """superdl-registry-pull: skipped when the annotation fingerprint matches, otherwise
        create/patch overwrites."""
        existing = _ignore(
            lambda: self.core.read_namespaced_secret(PULL_SECRET_NAME, namespace), 404
        )
        if existing is not None:
            annotations = existing.metadata.annotations or {}
            if annotations.get(PULL_SECRET_FINGERPRINT_ANNOTATION) == fingerprint:
                return
        secret = client.V1Secret(
            metadata=client.V1ObjectMeta(
                name=PULL_SECRET_NAME,
                namespace=namespace,
                labels={MANAGED_LABEL: "true"},
                annotations={PULL_SECRET_FINGERPRINT_ANNOTATION: fingerprint},
            ),
            type="kubernetes.io/dockerconfigjson",
            string_data={".dockerconfigjson": dockerconfigjson},
        )
        _create_or_patch(
            lambda: self.core.create_namespaced_secret(namespace, secret),
            lambda: self.core.patch_namespaced_secret(
                PULL_SECRET_NAME,
                namespace,
                {
                    "metadata": {"annotations": {PULL_SECRET_FINGERPRINT_ANNOTATION: fingerprint}},
                    "stringData": {".dockerconfigjson": dockerconfigjson},
                },
            ),
        )

    def _ensure_instance_secret_sync(self, spec: InstancePodSpec) -> None:
        """Per-instance Secret for sensitive env (JUPYTER_TOKEN etc.); patched when present, deleted
        with the instance."""
        if not spec.secret_env:
            return
        name = instance_env_secret_name(spec.name)
        secret = client.V1Secret(
            metadata=client.V1ObjectMeta(
                name=name,
                namespace=spec.namespace,
                labels={INSTANCE_LABEL: spec.name, MANAGED_LABEL: "true"},
            ),
            string_data=spec.secret_env,
        )
        _create_or_patch(
            lambda: self.core.create_namespaced_secret(spec.namespace, secret),
            lambda: self.core.patch_namespaced_secret(
                name, spec.namespace, {"stringData": spec.secret_env}
            ),
        )

    def _ensure_netgw_attach_secret_sync(self, spec: InstancePodSpec) -> None:
        if spec.netgw is None:
            return
        secret = build_attach_secret(spec, spec.netgw)
        _create_or_patch(
            lambda: self.core.create_namespaced_secret(spec.namespace, secret),
            lambda: self.core.patch_namespaced_secret(
                netgw_attach_secret_name(spec.name),
                spec.namespace,
                {"stringData": secret.string_data},
            ),
        )

    def _create_pod_sync(self, spec: InstancePodSpec) -> None:
        pod = build_instance_pod(spec)
        try:
            self.core.create_namespaced_pod(spec.namespace, pod)
        except client.ApiException as exc:
            if not _is_conflict(exc):
                raise
            existing: Any = self.core.read_namespaced_pod(spec.name, spec.namespace)
            if existing.metadata.deletion_timestamp is not None:
                raise RuntimeError(
                    f"pod {spec.name} is terminating; create must wait for it to disappear"
                ) from exc

    def _create_service_sync(self, spec: InstancePodSpec) -> None:
        """SSH uses a NodePort (explicit port), Jupyter / service endpoints use ClusterIP, split
        into
        several Services.
        dev creates SSH + Jupyter; service creates (optional SSH) + <name>-svc."""
        if spec.service_port is not None:
            self._create_endpoint_service_sync(spec)
        if not spec.with_ssh:
            return
        if spec.ssh_node_port is None:
            raise RuntimeError(f"instance {spec.name} wants ssh but has no allocated node port")
        svc = client.V1Service(
            metadata=client.V1ObjectMeta(
                name=spec.name,
                namespace=spec.namespace,
                labels={INSTANCE_LABEL: spec.name, MANAGED_LABEL: "true"},
            ),
            spec=client.V1ServiceSpec(
                type="NodePort",
                selector={INSTANCE_LABEL: spec.name},
                ports=[
                    client.V1ServicePort(
                        name="ssh", port=22, target_port=22, node_port=spec.ssh_node_port
                    )
                ],
            ),
        )
        jupyter_svc = client.V1Service(
            metadata=client.V1ObjectMeta(
                name=jupyter_service_name(spec.name),
                namespace=spec.namespace,
                labels={INSTANCE_LABEL: spec.name, MANAGED_LABEL: "true"},
            ),
            spec=client.V1ServiceSpec(
                type="ClusterIP",
                selector={INSTANCE_LABEL: spec.name},
                ports=[client.V1ServicePort(name="jupyter", port=8888, target_port=8888)],
            ),
        )
        try:
            self.core.create_namespaced_service(spec.namespace, svc)
        except client.ApiException as exc:
            if not (_is_conflict(exc) or _is_node_port_taken(exc)):
                raise
            self._reconcile_ssh_service_conflict_sync(spec, exc)
        if spec.service_port is None:
            _ignore(lambda: self.core.create_namespaced_service(spec.namespace, jupyter_svc), 409)

    def _create_endpoint_service_sync(self, spec: InstancePodSpec) -> None:
        """ClusterIP Service of the service endpoint; the port is the user-declared container
        port."""
        if spec.service_port is None:
            raise ValueError("an endpoint service needs the declared service port")
        svc = client.V1Service(
            metadata=client.V1ObjectMeta(
                name=service_endpoint_service_name(spec.name),
                namespace=spec.namespace,
                labels={INSTANCE_LABEL: spec.name, MANAGED_LABEL: "true"},
            ),
            spec=client.V1ServiceSpec(
                type="ClusterIP",
                selector={INSTANCE_LABEL: spec.name},
                ports=[
                    client.V1ServicePort(
                        name="svc", port=spec.service_port, target_port=spec.service_port
                    )
                ],
            ),
        )
        _ignore(lambda: self.core.create_namespaced_service(spec.namespace, svc), 409)

    def _reconcile_ssh_service_conflict_sync(
        self, spec: InstancePodSpec, create_exc: "client.ApiException"
    ) -> None:
        """Check the conflicting SSH Service; same port = skip, drift = patch, deleting = raise.

        Raises NodePortTaken on an allocation conflict without a same-named object, or when the
        patch hits an allocation conflict.
        """
        port = spec.ssh_node_port
        if port is None:
            raise RuntimeError(f"instance {spec.name} ssh service conflict without a node port")
        try:
            existing: Any = self.core.read_namespaced_service(spec.name, spec.namespace)
        except client.ApiException as read_exc:
            if read_exc.status == 404 and _is_node_port_taken(create_exc):
                raise NodePortTaken(port) from create_exc
            raise
        if existing.metadata.deletion_timestamp is not None:
            raise RuntimeError(
                f"service {spec.name} is terminating; create must wait for it to disappear"
            ) from create_exc
        ports = (existing.spec and existing.spec.ports) or []
        current = ports[0].node_port if ports else None
        if current == spec.ssh_node_port:
            return
        try:
            self.core.patch_namespaced_service(
                spec.name,
                spec.namespace,
                {
                    "spec": {
                        "ports": [
                            {
                                "name": "ssh",
                                "port": 22,
                                "targetPort": 22,
                                "nodePort": spec.ssh_node_port,
                            }
                        ]
                    }
                },
            )
        except client.ApiException as patch_exc:
            if _is_node_port_taken(patch_exc):
                raise NodePortTaken(port) from patch_exc
            raise

    def _httproute_body(self, spec: InstancePodSpec) -> dict[str, Any]:
        """Tenant instance HTTPRoute: dev points at Jupyter, service at the user container port.
        The route lives in the tenant ns, the Gateway in the platform ns, authorised by the listener
        allowedRoutes Selector; sectionName is mandatory
        and service routes must attach to GATEWAY_SVC_LISTENER (the only one with extAuth)."""
        if spec.service_port is not None:
            if not spec.service_host:
                raise RuntimeError(f"instance {spec.name} has service_port but no service_host")
            listener, hostname, backend, port = (
                GATEWAY_SVC_LISTENER,
                spec.service_host,
                service_endpoint_service_name(spec.name),
                spec.service_port,
            )
        else:
            listener, hostname, backend, port = (
                GATEWAY_APP_LISTENER,
                spec.jupyter_host,
                jupyter_service_name(spec.name),
                8888,
            )
        return {
            "apiVersion": f"{GATEWAY_API_GROUP}/{GATEWAY_API_VERSION}",
            "kind": "HTTPRoute",
            "metadata": {
                "name": spec.name,
                "namespace": spec.namespace,
                "labels": {INSTANCE_LABEL: spec.name, MANAGED_LABEL: "true"},
            },
            "spec": {
                "parentRefs": [
                    {
                        "group": GATEWAY_API_GROUP,
                        "kind": "Gateway",
                        "name": GATEWAY_NAME,
                        "namespace": GATEWAY_NAMESPACE,
                        "sectionName": listener,
                    }
                ],
                "hostnames": [hostname],
                "rules": [
                    {
                        "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                        "backendRefs": [{"name": backend, "port": port}],
                    }
                ],
            },
        }

    def _create_httproute_sync(self, spec: InstancePodSpec) -> None:
        _ignore(
            lambda: self.custom.create_namespaced_custom_object(
                GATEWAY_API_GROUP,
                GATEWAY_API_VERSION,
                spec.namespace,
                HTTPROUTE_PLURAL,
                self._httproute_body(spec),
            ),
            409,
        )

    async def delete_instance(self, namespace: str, name: str, *, force: bool = False) -> None:
        await self._run(self._delete_instance_sync, namespace, name, force)

    def _delete_instance_sync(self, namespace: str, name: str, force: bool = False) -> None:
        grace = 0 if force else None
        for deleter in (
            lambda: self.core.delete_namespaced_pod(name, namespace, grace_period_seconds=grace),
            lambda: self.core.delete_namespaced_service(name, namespace),
            lambda: self.core.delete_namespaced_service(jupyter_service_name(name), namespace),
            lambda: self.core.delete_namespaced_service(
                service_endpoint_service_name(name), namespace
            ),
            lambda: self.core.delete_namespaced_secret(instance_env_secret_name(name), namespace),
            lambda: self.core.delete_namespaced_secret(netgw_attach_secret_name(name), namespace),
            lambda: self.custom.delete_namespaced_custom_object(
                GATEWAY_API_GROUP, GATEWAY_API_VERSION, namespace, HTTPROUTE_PLURAL, name
            ),
        ):
            _ignore(deleter, 404)

    async def get_status(self, namespace: str, name: str) -> PodStatus:
        return await self._run(self._get_status_sync, namespace, name)

    def _get_status_sync(self, namespace: str, name: str) -> PodStatus:
        pod: Any = _ignore(lambda: self.core.read_namespaced_pod(name, namespace), 404)
        if pod is None:
            return PodStatus(exists=False)
        return self._pod_status(pod)

    @staticmethod
    def _pod_status(pod: Any) -> PodStatus:
        return PodStatus(
            exists=True,
            ready=_ready_condition(pod),
            phase=pod.status.phase or "Unknown",
            node_name=pod.spec.node_name,
            deleting=pod.metadata.deletion_timestamp is not None,
            namespace=pod.metadata.namespace,
            name=pod.metadata.name,
            labels=dict(pod.metadata.labels or {}),
            started_at=_container_started_at(pod),
            pod_ip=pod.status.pod_ip,
        )

    async def read_instance_logs(self, namespace: str, name: str, *, tail_lines: int) -> str:
        return await self._run(self._read_instance_logs_sync, namespace, name, tail_lines)

    def _read_instance_logs_sync(self, namespace: str, name: str, tail_lines: int) -> str:
        return cast(
            str,
            self.core.read_namespaced_pod_log(
                name,
                namespace,
                container=WORKSPACE_CONTAINER,
                tail_lines=tail_lines,
                timestamps=True,
                _request_timeout=(5.0, 5.0),
            ),
        )

    async def list_instance_pods(self) -> list[PodStatus]:
        return await self._run(self._list_instance_pods_sync)

    def _list_instance_pods_sync(self) -> list[PodStatus]:
        pods = self._list_all(self.core.list_pod_for_all_namespaces, label_selector=MANAGED_LABEL)
        prefix = self.settings.k8s_namespace_prefix
        return [self._pod_status(p) for p in pods if p.metadata.namespace.startswith(prefix)]

    async def list_instance_endpoints(self) -> list[tuple[str, str]]:
        return await self._run(self._list_instance_endpoints_sync)

    def _list_instance_endpoints_sync(self) -> list[tuple[str, str]]:
        prefix = self.settings.k8s_namespace_prefix
        out: set[tuple[str, str]] = set()
        for svc in self._list_all(
            self.core.list_service_for_all_namespaces, label_selector=MANAGED_LABEL
        ):
            ns = svc.metadata.namespace
            if not ns.startswith(prefix):
                continue
            name = svc.metadata.name
            for suffix in ("-jupyter", "-svc"):
                if name.endswith(suffix):
                    name = name[: -len(suffix)]
                    break
            out.add((ns, name))
        for route in self._list_all_custom(
            self.custom.list_cluster_custom_object,
            GATEWAY_API_GROUP,
            GATEWAY_API_VERSION,
            HTTPROUTE_PLURAL,
            label_selector=MANAGED_LABEL,
        ):
            meta = route.get("metadata") or {}
            ns = meta.get("namespace") or ""
            if ns.startswith(prefix):
                out.add((ns, meta.get("name") or ""))
        return sorted(out)

    async def used_node_ports(self) -> set[int]:
        return await self._run(self._used_node_ports_sync)

    def _used_node_ports_sync(self) -> set[int]:
        ports: set[int] = set()
        for svc in self._list_all(self.core.list_service_for_all_namespaces):
            for p in svc.spec.ports or []:
                if p.node_port:
                    ports.add(p.node_port)
            if svc.spec.health_check_node_port:
                ports.add(svc.spec.health_check_node_port)
        return ports

    @staticmethod
    def batch_container(name: str, image: str, command: list[str], env: list[Any]) -> Any:
        """Build a one-off Job container with resource requests / limits and the non-root security
        context."""
        return client.V1Container(
            name=name,
            image=image,
            command=command,
            env=env,
            resources=client.V1ResourceRequirements(
                requests={"cpu": "10m", "memory": "16Mi", "ephemeral-storage": "16Mi"},
                limits={"cpu": "100m", "memory": "64Mi", "ephemeral-storage": "64Mi"},
            ),
            security_context=platform_job_security_context(),
        )

    async def ensure_ceph_volume(self, spec: CephVolumeSpec) -> None:
        await self._run(self._ensure_ceph_volume_sync, spec)

    def _ensure_ceph_volume_sync(self, spec: CephVolumeSpec) -> None:
        """Secret is created or overwritten; PV and PVC are created when missing. A PV or PVC of
        the same name that is still terminating raises, the outbox retries."""
        secret = build_ceph_secret(spec)
        _create_or_patch(
            lambda: self.core.create_namespaced_secret(spec.namespace, secret),
            lambda: self.core.patch_namespaced_secret(
                spec.secret_name, spec.namespace, {"stringData": secret.string_data}
            ),
        )
        pv: Any = _ignore(lambda: self.core.read_persistent_volume(spec.pv_name), 404)
        if _terminating(pv):
            raise RuntimeError(f"pv {spec.pv_name} is terminating; volume ensure resumes on retry")
        if pv is None:
            _ignore(lambda: self.core.create_persistent_volume(build_ceph_pv(spec)), 409)
        pvc: Any = _ignore(
            lambda: self.core.read_namespaced_persistent_volume_claim(
                spec.pvc_name, spec.namespace
            ),
            404,
        )
        if _terminating(pvc):
            raise RuntimeError(
                f"pvc {spec.namespace}/{spec.pvc_name} is terminating;"
                " volume ensure resumes on retry"
            )
        if pvc is None:
            _ignore(
                lambda: self.core.create_namespaced_persistent_volume_claim(
                    spec.namespace, build_ceph_pvc(spec)
                ),
                409,
            )

    async def delete_ceph_volume(
        self, namespace: str, *, pvc_name: str, pv_name: str, secret_name: str
    ) -> None:
        await self._run(self._delete_ceph_volume_sync, namespace, pvc_name, pv_name, secret_name)

    def _delete_ceph_volume_sync(
        self, namespace: str, pvc_name: str, pv_name: str, secret_name: str
    ) -> None:
        _ignore(
            lambda: self.core.delete_namespaced_persistent_volume_claim(pvc_name, namespace), 404
        )
        _ignore(lambda: self.core.delete_persistent_volume(pv_name), 404)
        _ignore(lambda: self.core.delete_namespaced_secret(secret_name, namespace), 404)

    async def pvc_exists(self, namespace: str, name: str) -> bool:
        return await self._run(self._pvc_exists_sync, namespace, name)

    def _pvc_exists_sync(self, namespace: str, name: str) -> bool:
        pvc = _ignore(
            lambda: self.core.read_namespaced_persistent_volume_claim(name, namespace), 404
        )
        return pvc is not None

    async def delete_org_mount_volumes(
        self,
        *,
        namespace: str | None = None,
        mount_uuid: str | None = None,
        keep_revision: int | None = None,
    ) -> int:
        return await self._run(
            self._delete_org_mount_volumes_sync, namespace, mount_uuid, keep_revision
        )

    def _delete_org_mount_volumes_sync(
        self, namespace: str | None, mount_uuid: str | None, keep_revision: int | None
    ) -> int:
        selector = f"{ORG_MOUNT_LABEL}={mount_uuid}" if mount_uuid else ORG_MOUNT_LABEL
        if keep_revision is not None:
            selector += f",{ORG_MOUNT_REV_LABEL}!={keep_revision}"
        if namespace is None:
            claims = self._list_all(
                self.core.list_persistent_volume_claim_for_all_namespaces, label_selector=selector
            )
        else:
            claims = self._list_all(
                self.core.list_namespaced_persistent_volume_claim,
                namespace=namespace,
                label_selector=selector,
            )
        for pvc in claims:
            self._delete_claim_and_secret_sync(pvc.metadata.namespace, pvc.metadata.name)
        for pv in self._list_all(self.core.list_persistent_volume, label_selector=selector):
            claim_ns = getattr(getattr(pv.spec, "claim_ref", None), "namespace", None)
            if namespace is None or claim_ns == namespace:
                self._delete_pv_sync(str(pv.metadata.name))
        return len(claims)

    def _delete_claim_and_secret_sync(self, namespace: str, name: str) -> None:
        _ignore(lambda: self.core.delete_namespaced_persistent_volume_claim(name, namespace), 404)
        _ignore(lambda: self.core.delete_namespaced_secret(name, namespace), 404)

    def _delete_pv_sync(self, name: str) -> None:
        _ignore(lambda: self.core.delete_persistent_volume(name), 404)

    @staticmethod
    def _gpu_amount(resources: dict[str, Any] | None) -> int:
        """Whole cards: nvidia.com/gpu and kata passthrough cards KATA_GPU_RESOURCE (in the hami
        pool nvidia.com/gpu is the virtualised share). MIG slices are counted by _mig_amounts."""
        total = 0
        for key, value in (resources or {}).items():
            if key in ("nvidia.com/gpu", KATA_GPU_RESOURCE):
                total += int(value)
        return total

    @staticmethod
    def _mig_amounts(resources: dict[str, Any] | None) -> dict[str, int]:
        """MIG profile → slice count of the nvidia.com/mig-<profile> entries; zero counts are
        dropped."""
        out: dict[str, int] = {}
        for key, value in (resources or {}).items():
            if key.startswith(MIG_RESOURCE_PREFIX) and str(value).isdigit() and int(value) > 0:
                out[key.removeprefix(MIG_RESOURCE_PREFIX)] = int(value)
        return out

    @staticmethod
    def _physical_gpu_amount(node: Any) -> int:
        """Take the GFD count when it is a positive integer below allocatable; otherwise a HAMi node
        with quota logs an error and counts 0.

        A HAMi node with deviceSplitCount 1 (one share per card) advertises exactly as many
        shares as it has cards: the GFD count is taken there too when the NVIDIA device plugin is
        switched off on the node (nvidia.com/gpu.deploy.device-plugin=false), so the shares can
        only come from HAMi. With that plugin enabled, allocatable == cards is the plugin
        advertising whole cards next to HAMi and the node stays at 0.

        Every other case returns the allocatable whole-card count.
        """
        labels = node.metadata.labels or {}
        gfd = labels.get("nvidia.com/gpu.count")
        allocatable = RealOrchestrator._gpu_amount(node.status.allocatable)
        if gfd and str(gfd).isdigit():
            physical = int(gfd)
            if 0 < physical < allocatable:
                return physical
            if (
                0 < physical == allocatable
                and labels.get(POOL_NODE_LABEL) == "hami"
                and labels.get(GPU_DEPLOY_DEVICE_PLUGIN_LABEL) == "false"
            ):
                return physical
        if labels.get(POOL_NODE_LABEL) == "hami" and allocatable > 0:
            logger.error(
                "hami_node_missing_gfd_label",
                node=node.metadata.name,
                allocatable=allocatable,
                hint="hami node lacks a usable nvidia.com/gpu.count: managed as 0 against"
                " overselling; check GFD, and with one share per card the node label"
                " nvidia.com/gpu.deploy.device-plugin=false (the NVIDIA device plugin must not"
                " advertise next to HAMi)",
            )
            return 0
        return allocatable

    @staticmethod
    def _pod_gpu_occupancy(limits: dict[str, Any]) -> float:
        """Physical card equivalent held by a Pod: HAMi converts by gpucores (N virtual cards × X% =
        N·X/100); whole cards count 1 each; MIG slices are not cards."""
        whole = RealOrchestrator._gpu_amount(limits)
        cores = limits.get("nvidia.com/gpucores")
        if cores is not None and str(cores).isdigit() and whole > 0:
            return whole * int(cores) / 100.0
        return float(whole)

    @staticmethod
    def _list_all(list_fn: Any, **kwargs: Any) -> list[Any]:
        """Fetch everything through pagination."""
        items: list[Any] = []
        kwargs["limit"] = 500
        cont: str | None = None
        while True:
            if cont:
                kwargs["_continue"] = cont
            page: Any = list_fn(**kwargs)
            items.extend(page.items)
            cont = getattr(page.metadata, "_continue", None)
            if not cont:
                return items

    @staticmethod
    def _list_all_custom(list_fn: Any, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """CustomObjectsApi variant of _list_all (raw dicts, cursor in `metadata.continue`)."""
        items: list[dict[str, Any]] = []
        kwargs["limit"] = 500
        cont: str | None = None
        while True:
            if cont:
                kwargs["_continue"] = cont
            page: Any = list_fn(*args, **kwargs)
            items.extend(page.get("items") or [])
            cont = (page.get("metadata") or {}).get("continue")
            if not cont:
                return items

    def _used_gpus_by_node(self) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
        """Per node, over non-Failed managed Pods (unscheduled ones skipped): the GPU card
        equivalents rounded up, and the MIG slices requested per profile."""
        pods = self._list_all(
            self.core.list_pod_for_all_namespaces,
            label_selector=MANAGED_LABEL,
            field_selector="status.phase!=Failed",
        )
        used: dict[str, float] = {}
        mig: dict[str, dict[str, int]] = {}
        for pod in pods:
            node = pod.spec.node_name
            if not node:
                continue
            for c in pod.spec.containers:
                limits = (c.resources and c.resources.limits) or {}
                used[node] = used.get(node, 0.0) + self._pod_gpu_occupancy(limits)
                for profile, count in self._mig_amounts(limits).items():
                    by_profile = mig.setdefault(node, {})
                    by_profile[profile] = by_profile.get(profile, 0) + count
        return {node: math.ceil(v) for node, v in used.items()}, mig

    async def list_nodes(
        self, include_unlabeled: bool = False, *, gpu_usage: bool = True
    ) -> list[NodeInfo]:
        return await self._run(self._list_nodes_sync, include_unlabeled, gpu_usage)

    async def set_node_labels(self, node_name: str, labels: dict[str, str | None]) -> None:
        await self._run(self.core.patch_node, node_name, {"metadata": {"labels": labels}})

    @staticmethod
    def _qty_to_bytes(q: str | None) -> int:
        """K8s quantity (e.g. 49192080Ki / 200Gi / 500M) to bytes. Unparseable returns 0."""
        if not q:
            return 0
        units = {
            "Ki": 1024,
            "Mi": 1024**2,
            "Gi": 1024**3,
            "Ti": 1024**4,
            "G": 1000**3,
            "M": 1000**2,
        }
        for suf in sorted(units, key=len, reverse=True):
            if q.endswith(suf):
                try:
                    return int(float(q[: -len(suf)]) * units[suf])
                except ValueError:
                    return 0
        try:
            return int(float(q))
        except ValueError:
            return 0

    @staticmethod
    def _cpu_cores(q: str | None) -> int:
        """CPU quantity (cores "4" or millicores "3920m") to whole cores."""
        if not q:
            return 0
        try:
            return max(1, round(int(q[:-1]) / 1000)) if q.endswith("m") else int(float(q))
        except ValueError:
            return 0

    @staticmethod
    def _gfd_version(labels: dict[str, str], kind: str) -> str:
        """GFD version label: <kind>-version.full first, falling back to major/minor(/revision)
        joined."""
        full = labels.get(f"nvidia.com/cuda.{kind}-version.full")
        if full:
            return full
        parts = [
            labels.get(f"nvidia.com/cuda.{kind}-version.{k}")
            for k in ("major", "minor", "revision")
        ]
        return ".".join(p for p in parts if p)

    def _list_nodes_sync(
        self, include_unlabeled: bool = False, gpu_usage: bool = True
    ) -> list[NodeInfo]:
        selector = None if include_unlabeled else POOL_NODE_LABEL
        nodes = self._list_all(self.core.list_node, label_selector=selector)
        used_by_node, mig_used_by_node = self._used_gpus_by_node() if gpu_usage else ({}, {})
        out: list[NodeInfo] = []
        for node in nodes:
            labels = node.metadata.labels or {}
            ready = _ready_condition(node)
            cordoned = bool(node.spec.unschedulable)
            total = self._physical_gpu_amount(node)
            cap = node.status.capacity or {}
            out.append(
                NodeInfo(
                    name=node.metadata.name,
                    pool_label=labels.get(POOL_NODE_LABEL, "unknown"),
                    gpu_total=total,
                    gpu_used=min(total, used_by_node.get(node.metadata.name, 0)),
                    status="Cordoned" if cordoned else ("Ready" if ready else "NotReady"),
                    vcpu=self._cpu_cores(cap.get("cpu")),
                    mem_gb=self._qty_to_bytes(cap.get("memory")) // 1024**3,
                    disk_gb=self._qty_to_bytes(cap.get("ephemeral-storage")) // 1024**3,
                    gpu_model_label=labels.get("nvidia.com/gpu.product", ""),
                    model_label_current=labels.get(GPU_MODEL_NODE_LABEL, ""),
                    driver_version_label=self._gfd_version(labels, "driver")[:32],
                    cuda_version_label=self._gfd_version(labels, "runtime")[:16],
                    infra=_node_is_infra(labels),
                    arch=labels.get("kubernetes.io/arch", "")[:16],
                    gpu_memory_mib=_label_int(labels.get("nvidia.com/gpu.memory")),
                    mig_config=labels.get(MIG_CONFIG_LABEL, ""),
                    mig_state=labels.get(MIG_CONFIG_STATE_LABEL, ""),
                    mig_slices=self._mig_amounts(node.status.allocatable),
                    mig_slices_used=mig_used_by_node.get(node.metadata.name, {}),
                )
            )
        return out

    async def probe_component_detail(self, key: str) -> ComponentDetail:
        return await self._run(self._probe_component_detail_sync, key)

    def _probe_component_detail_sync(self, key: str) -> ComponentDetail:
        if key == "nodes":
            return self._detail_nodes_sync()
        if key == "cert_manager":
            return health.merge_details(
                self._detail_pods_sync(_DETAIL_POD_PATTERNS[key]), self._detail_certificates_sync()
            )
        patterns = _DETAIL_POD_PATTERNS.get(key)
        return self._detail_pods_sync(patterns) if patterns else ComponentDetail()

    def _detail_pods_sync(self, patterns: tuple[str, ...]) -> ComponentDetail:
        """Live state of the matching Pods + their recent Warning events. Unready first."""
        pods = [
            p
            for p in self._list_all(self.core.list_pod_for_all_namespaces)
            if any(pat in (p.metadata.name or "") for pat in patterns)
        ]
        not_ready = [p for p in pods if not _pod_ready(p)]
        shown = (not_ready + [p for p in pods if _pod_ready(p)])[:_DETAIL_MAX_ROWS]
        return ComponentDetail(
            facts=(
                ComponentFact(key="podsTotal", value=str(len(pods))),
                ComponentFact(
                    key="podsNotReady",
                    value=str(len(not_ready)),
                    tone="bad" if not_ready else "normal",
                ),
            ),
            pods=tuple(
                ComponentObject(
                    name=str(p.metadata.name or ""),
                    fields={
                        "namespace": str(p.metadata.namespace or ""),
                        "phase": str(p.status.phase or ""),
                        "node": str(p.spec.node_name or ""),
                        "reason": _pod_not_ready_reason(p),
                        "restarts": str(
                            sum(
                                _safe_int(cs.restart_count)
                                for cs in (p.status.container_statuses or [])
                            )
                        ),
                    },
                )
                for p in shown
            ),
            events=self._detail_events_sync({str(p.metadata.name or "") for p in not_ready}),
        )

    def _detail_events_sync(self, object_names: set[str]) -> tuple[ComponentObject, ...]:
        """Warning events of unready objects. Needs the ClusterRole events read
        (deploy/app/k8s/01-rbac.yaml)."""
        if not object_names:
            return ()
        events = self._list_all(
            self.core.list_event_for_all_namespaces, field_selector="type=Warning"
        )
        rows = [e for e in events if str(e.involved_object.name or "") in object_names]
        rows.sort(key=lambda e: str(e.last_timestamp or ""), reverse=True)
        return tuple(
            ComponentObject(
                name=str(e.involved_object.name or ""),
                fields={
                    "reason": str(e.reason or ""),
                    "message": str(e.message or "")[:200],
                    "count": str(_safe_int(e.count)),
                    "lastSeen": str(e.last_timestamp or ""),
                },
            )
            for e in rows[:_DETAIL_MAX_ROWS]
        )

    def _detail_nodes_sync(self) -> ComponentDetail:
        """List nodes with a true non-Ready condition or taints, details truncated at the cap."""
        rows: list[ComponentObject] = []
        for node in self._list_all(self.core.list_node):
            pressure = [
                str(c.type)
                for c in (node.status.conditions or [])
                if c.type != "Ready" and c.status == "True"
            ]
            taints = [str(t.key) for t in (node.spec.taints or [])]
            if not pressure and not taints:
                continue
            rows.append(
                ComponentObject(
                    name=str(node.metadata.name or ""),
                    fields={
                        "pressure": ", ".join(pressure),
                        "taints": ", ".join(taints),
                    },
                )
            )
        return ComponentDetail(
            facts=(ComponentFact(key="nodesWithPressure", value=str(len(rows))),),
            pods=tuple(rows[:_DETAIL_MAX_ROWS]),
        )

    def _detail_certificates_sync(self) -> ComponentDetail:
        """cert-manager certificate expiry dates. Needs the ClusterRole cert-manager.io/certificates
        read;
        CRD not installed (404) is treated as no certificates."""
        try:
            items = self._list_all_custom(
                self.custom.list_cluster_custom_object,
                _CERT_MANAGER_GROUP,
                _CERT_MANAGER_VERSION,
                _CERTIFICATES_PLURAL,
            )
        except client.ApiException as exc:
            if exc.status != 404:
                raise
            return ComponentDetail()
        rows: list[ComponentObject] = []
        soonest = ""
        for cert in items:
            status: dict[str, Any] = cert.get("status") or {}
            not_after = str(status.get("notAfter") or "")
            ready = next(
                (c for c in (status.get("conditions") or []) if c.get("type") == "Ready"), {}
            )
            rows.append(
                ComponentObject(
                    name=str((cert.get("metadata") or {}).get("name") or ""),
                    fields={
                        "namespace": str((cert.get("metadata") or {}).get("namespace") or ""),
                        "ready": str(ready.get("status") or ""),
                        "notAfter": not_after,
                        "reason": str(ready.get("reason") or ""),
                    },
                )
            )
            if not_after and (not soonest or not_after < soonest):
                soonest = not_after
        return ComponentDetail(
            facts=(
                ComponentFact(key="certificates", value=str(len(rows))),
                ComponentFact(key="soonestExpiry", value=soonest),
            ),
            pods=tuple(rows[:_DETAIL_MAX_ROWS]),
        )

    async def probe_cluster(self) -> ClusterProbe:
        return await self._run(self._probe_cluster_sync)

    def _probe_cluster_sync(self) -> ClusterProbe:
        try:
            version: Any = self._version.get_code()
            git_version = getattr(version, "git_version", None)
        except Exception as exc:
            return ClusterProbe(api_reachable=False, error=str(exc))
        errors: list[str] = []

        def step[T](
            label: str, fn: Callable[[], T], default: T, *, ignore: tuple[int, ...] = ()
        ) -> T:
            try:
                return fn()
            except client.ApiException as exc:
                if exc.status not in ignore:
                    errors.append(f"{label}: {exc.status}")
                return default

        workloads = step("apps", self._probe_workloads_sync, _Workloads())
        gateway = step("gateway", self._probe_gateway_sync, _GatewayProbe(), ignore=(404,))
        runtime_classes = step("runtimeclasses", self._runtime_class_rows_sync, [])
        csi_drivers = step("csidrivers", self._csi_driver_rows_sync, [])
        nodes = step("nodes", self._probe_nodes_sync, _NodeProbe())
        return _assemble_probe(
            git_version,
            workloads,
            gateway,
            runtime_classes,
            csi_drivers,
            nodes,
            error="; ".join(errors) or None,
        )

    def _probe_workloads_sync(self) -> "_Workloads":
        """List Deployments, DaemonSets and StatefulSets separately, grouped by health-check
        item."""
        out = _Workloads()
        deployments: Any = self._apps.list_deployment_for_all_namespaces()
        for d in deployments.items:
            _index_deployment(out, d)
        daemonsets: Any = self._apps.list_daemon_set_for_all_namespaces()
        for ds in daemonsets.items:
            _index_daemonset(out, ds)
        statefulsets: Any = self._apps.list_stateful_set_for_all_namespaces()
        for st in statefulsets.items:
            _index_statefulset(out, st)
        return out

    def _runtime_class_rows_sync(self) -> list[RuntimeClassRow]:
        rcs: Any = self._node.list_runtime_class()
        return [
            RuntimeClassRow(
                name=str(rc.metadata.name or ""),
                handler=str(getattr(rc, "handler", "") or ""),
                node_selector=_selector_text(rc),
            )
            for rc in rcs.items
        ]

    def _csi_driver_rows_sync(self) -> list[CsiDriverRow]:
        drivers: Any = self._storage.list_csi_driver()
        return [
            CsiDriverRow(
                name=str(d.metadata.name or ""),
                attach_required=bool(getattr(d.spec, "attach_required", False)),
            )
            for d in drivers.items
        ]

    def _probe_gateway_sync(self) -> "_GatewayProbe":
        gw: Any = self.custom.get_namespaced_custom_object(
            GATEWAY_API_GROUP,
            GATEWAY_API_VERSION,
            GATEWAY_NAMESPACE,
            GATEWAY_PLURAL,
            GATEWAY_NAME,
        )
        status: dict[str, Any] = gw.get("status") or {}
        conditions = status.get("conditions") or []
        programmed = any(
            c.get("type") == "Programmed" and c.get("status") == "True" for c in conditions
        )
        addresses = status.get("addresses") or []
        return _GatewayProbe(
            programmed=programmed,
            address=str((addresses[0] or {}).get("value", "")) if addresses else "",
            listeners=_listener_rows(gw),
            reason=next(
                (
                    str(c.get("reason") or "")
                    for c in conditions
                    if c.get("type") == "Programmed" and c.get("status") != "True"
                ),
                "",
            ),
        )

    def _probe_nodes_sync(self) -> "_NodeProbe":
        """Node rows + allocatable cards + driver version. Coarse grouping by pool label only, not
        through _list_nodes_sync."""
        out = _NodeProbe()
        for node in self._list_all(self.core.list_node):
            labels: dict[str, str] = node.metadata.labels or {}
            node_info = getattr(node.status, "node_info", None)
            out.rows.append(
                NodeRow(
                    name=str(node.metadata.name or ""),
                    pool=labels.get(POOL_NODE_LABEL, "unlabeled"),
                    ready=_ready_condition(node),
                    schedulable=not node.spec.unschedulable,
                    kubelet=str(getattr(node_info, "kubelet_version", "") or ""),
                    reason=_node_not_ready_reason(node),
                )
            )
            out.allocatable_gpu += _safe_int((node.status.allocatable or {}).get(_GPU_ALLOCATABLE))
            out.driver_version = out.driver_version or labels.get(_DRIVER_LABEL, "")
        return out

    async def set_node_unschedulable(self, node_name: str, unschedulable: bool) -> None:
        await self._run(self._set_node_unschedulable_sync, node_name, unschedulable)

    def _set_node_unschedulable_sync(self, node_name: str, unschedulable: bool) -> None:
        _ignore(
            lambda: self.core.patch_node(node_name, {"spec": {"unschedulable": unschedulable}}),
            404,
        )

    async def delete_node(self, node_name: str) -> None:
        await self._run(self._delete_node_sync, node_name)

    def _delete_node_sync(self, node_name: str) -> None:
        """cordon → delete the Node, both swallowing 404; needs the ClusterRole nodes patch + delete
        (01-rbac.yaml)."""
        _ignore(
            lambda: self.core.patch_node(node_name, {"spec": {"unschedulable": True}}),
            404,
        )
        _ignore(lambda: self.core.delete_node(node_name), 404)

    async def set_node_barred(self, node_name: str, barred: bool) -> None:
        """merge-patch one key of the ConfigMap (null deletes it); needs get + patch on that
        ConfigMap only (01-rbac.yaml)."""
        await self._run(
            self.core.patch_namespaced_config_map,
            REMOVED_NODES_CONFIGMAP,
            self.settings.k8s_platform_namespace,
            {"data": {node_name: "removed" if barred else None}},
        )

    async def barred_nodes(self) -> set[str]:
        cm: Any = await self._run(
            self.core.read_namespaced_config_map,
            REMOVED_NODES_CONFIGMAP,
            self.settings.k8s_platform_namespace,
        )
        return set(cm.data or {})

    async def cluster_dns_ip(self) -> str:
        return await self._run(self._cluster_dns_ip_sync)

    def _cluster_dns_ip_sync(self) -> str:
        svc: Any = self.core.read_namespaced_service("kube-dns", "kube-system")
        return str(svc.spec.cluster_ip)

    async def apply_netgw(self, spec: NetgwSpec) -> None:
        await self._run(self._apply_netgw_sync, spec)

    def _apply_netgw_sync(self, spec: NetgwSpec) -> None:
        """Secret and policy first, Deployment last: a new Pod never starts on a stale spec or
        without its egress rules."""
        name = netgw_object_name(spec.uuid)
        secret = build_netgw_secret(spec)
        _create_or_patch(
            lambda: self.core.create_namespaced_secret(NETGW_NAMESPACE, secret),
            lambda: self.core.patch_namespaced_secret(
                name, NETGW_NAMESPACE, {"stringData": secret.string_data}
            ),
        )
        policy = build_netgw_netpol(spec, except_cidrs=PRIVATE_CIDRS)
        _create_or_patch(
            lambda: self.net.create_namespaced_network_policy(NETGW_NAMESPACE, policy),
            lambda: self.net.patch_namespaced_network_policy(name, NETGW_NAMESPACE, policy),
        )
        self._sync_netgw_services_sync(NETGW_NAMESPACE, spec.uuid, build_netgw_services(spec))
        if spec.tenant_namespace is not None:
            wanted = {spec.tenant_namespace}
            self._sync_netgw_services_sync(
                spec.tenant_namespace, spec.uuid, build_tenant_services(spec)
            )
        else:
            wanted = set(spec.l3_namespaces)
            for ns in spec.l3_namespaces:
                self._sync_netgw_services_sync(ns, spec.uuid, [build_l3_service(spec, ns)])
                tenant_policy = build_netgw_tenant_netpol(spec, ns)
                _create_or_patch(
                    lambda ns=ns, p=tenant_policy: self.net.create_namespaced_network_policy(ns, p),
                    lambda ns=ns, p=tenant_policy: self.net.patch_namespaced_network_policy(
                        name, ns, p
                    ),
                )
        self._sweep_netgw_tenant_sync(spec.uuid, keep=wanted)
        deployment = build_netgw_deployment(spec)
        existing: Any = _ignore(
            lambda: self.apps.read_namespaced_deployment(name, NETGW_NAMESPACE), 404
        )
        if existing is None:
            self.apps.create_namespaced_deployment(NETGW_NAMESPACE, deployment)
            return
        meta = cast(client.V1ObjectMeta, deployment.metadata)
        meta.resource_version = existing.metadata.resource_version
        self.apps.replace_namespaced_deployment(name, NETGW_NAMESPACE, deployment)

    def _sync_netgw_services_sync(
        self, namespace: str, gateway_uuid: str, desired: list[Any]
    ) -> None:
        """Converge the gateway's Services in one namespace: same shape kept, different shape
        recreated, no longer wanted deleted."""
        current = {
            s.metadata.name: s
            for s in self._list_all(
                self.core.list_namespaced_service,
                namespace=namespace,
                label_selector=f"{NETGW_LABEL}={gateway_uuid}",
            )
        }
        wanted = {s.metadata.name: s for s in desired}
        for svc_name, svc in wanted.items():
            cur = current.get(svc_name)
            if cur is not None and service_shape(cur) == service_shape(svc):
                continue
            if cur is not None:
                _ignore(lambda n=svc_name: self.core.delete_namespaced_service(n, namespace), 404)
            self.core.create_namespaced_service(namespace, svc)
        for svc_name in current.keys() - wanted.keys():
            _ignore(lambda n=svc_name: self.core.delete_namespaced_service(n, namespace), 404)

    def _sweep_netgw_tenant_sync(self, gateway_uuid: str, *, keep: set[str]) -> None:
        """Remove the gateway's objects from tenant namespaces outside `keep`, found through its
        labelled Services (every such namespace holds one). The NetworkPolicy goes first, so a
        namespace never keeps an admission rule without the Service that marks it."""
        current = {
            s.metadata.namespace
            for s in self._list_all(
                self.core.list_service_for_all_namespaces,
                label_selector=f"{NETGW_LABEL}={gateway_uuid}",
            )
        }
        name = netgw_object_name(gateway_uuid)
        for ns in sorted(current - keep - {NETGW_NAMESPACE}):
            _ignore(lambda ns=ns: self.net.delete_namespaced_network_policy(name, ns), 404)
            self._sync_netgw_services_sync(ns, gateway_uuid, [])

    async def delete_netgw(self, gateway_uuid: str) -> None:
        await self._run(self._delete_netgw_sync, gateway_uuid)

    def _delete_netgw_sync(self, gateway_uuid: str) -> None:
        name = netgw_object_name(gateway_uuid)
        for deleter in (
            lambda: self.apps.delete_namespaced_deployment(
                name, NETGW_NAMESPACE, propagation_policy="Background"
            ),
            lambda: self.net.delete_namespaced_network_policy(name, NETGW_NAMESPACE),
            lambda: self.core.delete_namespaced_secret(name, NETGW_NAMESPACE),
        ):
            _ignore(deleter, 404)
        self._sync_netgw_services_sync(NETGW_NAMESPACE, gateway_uuid, [])
        self._sweep_netgw_tenant_sync(gateway_uuid, keep=set())

    async def apply_public_ip(self, spec: PublicIpSpec) -> None:
        await self._run(self._apply_public_ip_sync, spec)

    def _apply_public_ip_sync(self, spec: PublicIpSpec) -> None:
        """The Service is patched, not recreated: opening a port keeps the connections on the
        others."""
        name = pubip_object_name(spec.instance)
        service = build_public_ip_service(spec)
        body = cast(dict[str, Any], self.core.api_client.sanitize_for_serialization(service))
        _create_or_patch(
            lambda: self.core.create_namespaced_service(spec.namespace, service),
            lambda: self.core.patch_namespaced_service(
                name, spec.namespace, body, _content_type=MERGE_PATCH
            ),
        )
        self.core.patch_namespaced_service_status(
            name, spec.namespace, public_ip_status(spec), _content_type=MERGE_PATCH
        )
        policy = build_public_ip_netpol(spec)
        _create_or_patch(
            lambda: self.net.create_namespaced_network_policy(spec.namespace, policy),
            lambda: self.net.patch_namespaced_network_policy(name, spec.namespace, policy),
        )

    async def apply_public_ip_egress(self, spec: PublicIpSpec, *, node: str, boot_id: str) -> None:
        await self._run(self._apply_public_ip_egress_sync, spec, node, boot_id)

    def _apply_public_ip_egress_sync(self, spec: PublicIpSpec, node: str, boot_id: str) -> None:
        body = build_egress_policy(spec, node=node, boot_id=boot_id)
        _create_or_patch(
            lambda: self.custom.create_cluster_custom_object(
                EGRESS_POLICY_GROUP, EGRESS_POLICY_VERSION, EGRESS_POLICY_PLURAL, body
            ),
            lambda: self.custom.patch_cluster_custom_object(
                EGRESS_POLICY_GROUP,
                EGRESS_POLICY_VERSION,
                EGRESS_POLICY_PLURAL,
                pubip_egress_policy_name(spec.instance),
                body,
                _content_type=MERGE_PATCH,
            ),
        )

    async def delete_public_ip_egress(self, instance: str) -> None:
        await self._run(
            _ignore,
            lambda: self.custom.delete_cluster_custom_object(
                EGRESS_POLICY_GROUP,
                EGRESS_POLICY_VERSION,
                EGRESS_POLICY_PLURAL,
                pubip_egress_policy_name(instance),
            ),
            404,
        )

    async def delete_public_ip(self, namespace: str, instance: str) -> None:
        await self._run(self._delete_public_ip_sync, namespace, instance)

    def _delete_public_ip_sync(self, namespace: str, instance: str) -> None:
        name = pubip_object_name(instance)
        _ignore(lambda: self.core.delete_namespaced_service(name, namespace), 404)
        _ignore(lambda: self.net.delete_namespaced_network_policy(name, namespace), 404)

    async def write_public_ip_addresses(self, table: Mapping[str, Sequence[str]]) -> None:
        await self._run(self._write_public_ip_addresses_sync, table)

    def _write_public_ip_addresses_sync(self, table: Mapping[str, Sequence[str]]) -> None:
        """Needs get + patch on that ConfigMap only (deploy/pubip/agent.yaml); callers serialise
        their writes."""
        cm: Any = self.core.read_namespaced_config_map(PUBIP_DESIRED_CONFIGMAP, PUBIP_NAMESPACE)
        current: dict[str, str] = dict(cm.data or {})
        wanted = {node: render_addresses(held) for node, held in table.items() if held}
        patch: dict[str, str | None] = {k: v for k, v in wanted.items() if current.get(k) != v}
        patch.update(dict.fromkeys(current.keys() - wanted.keys()))
        if patch:
            self.core.patch_namespaced_config_map(
                PUBIP_DESIRED_CONFIGMAP,
                PUBIP_NAMESPACE,
                {"data": patch},
                _content_type=MERGE_PATCH,
            )

    async def public_ip_nodes(self) -> dict[str, PublicIpNode]:
        return await self._run(self._public_ip_nodes_sync)

    def _public_ip_nodes_sync(self) -> dict[str, PublicIpNode]:
        cm: Any = self.core.read_namespaced_config_map(PUBIP_APPLIED_CONFIGMAP, PUBIP_NAMESPACE)
        reports = {node: parse_report(value) for node, value in (cm.data or {}).items()}
        out: dict[str, PublicIpNode] = {}
        for node in self._list_all(self.core.list_node, label_selector=POOL_NODE_LABEL):
            report = reports.get(node.metadata.name)
            info = node.status.node_info if node.status else None
            if report is not None and info is not None and report[0] == info.boot_id:
                out[node.metadata.name] = PublicIpNode(boot_id=report[0], addresses=report[1])
        return out

    async def list_public_ips(self) -> list[PublicIpObserved]:
        return await self._run(self._list_public_ips_sync)

    def _list_public_ips_sync(self) -> list[PublicIpObserved]:
        found: dict[str, PublicIpObserved] = {}
        for svc in self._list_all(
            self.core.list_service_for_all_namespaces, label_selector=PUBIP_LABEL
        ):
            instance = svc.metadata.labels[PUBIP_LABEL]
            found[instance] = PublicIpObserved(instance=instance, namespace=svc.metadata.namespace)
        for policy in self._list_all_custom(
            self.custom.list_cluster_custom_object,
            EGRESS_POLICY_GROUP,
            EGRESS_POLICY_VERSION,
            EGRESS_POLICY_PLURAL,
            label_selector=PUBIP_LABEL,
        ):
            meta = policy.get("metadata") or {}
            instance = (meta.get("labels") or {}).get(PUBIP_LABEL, "")
            gateway = (policy.get("spec") or {}).get("egressGateway") or {}
            selector = (gateway.get("nodeSelector") or {}).get("matchLabels") or {}
            found[instance] = replace(
                found.get(instance) or PublicIpObserved(instance=instance),
                egress_node=selector.get(HOSTNAME_LABEL, ""),
                egress_boot=(meta.get("annotations") or {}).get(PUBIP_BOOT_ANNOTATION, ""),
            )
        return list(found.values())

    async def list_netgw(self) -> list[NetgwStatus]:
        return await self._run(self._list_netgw_sync)

    def _list_netgw_sync(self) -> list[NetgwStatus]:
        deployments = self._list_all(
            self.apps.list_namespaced_deployment,
            namespace=NETGW_NAMESPACE,
            label_selector=NETGW_LABEL,
        )
        pods: dict[str, Any] = {}
        for pod in self._list_all(
            self.core.list_namespaced_pod, namespace=NETGW_NAMESPACE, label_selector=NETGW_LABEL
        ):
            if pod.metadata.deletion_timestamp is None:
                pods[(pod.metadata.labels or {}).get(NETGW_LABEL, "")] = pod
        out: list[NetgwStatus] = []
        for d in deployments:
            labels = d.metadata.labels or {}
            gateway_uuid = labels.get(NETGW_LABEL, "")
            containers = d.spec.template.spec.containers or []
            pod = pods.get(gateway_uuid)
            out.append(
                NetgwStatus(
                    uuid=gateway_uuid,
                    image=containers[0].image if containers else "",
                    ready=pod is not None and _ready_condition(pod),
                    phase=(pod.status.phase or "Unknown") if pod is not None else "Missing",
                )
            )
        return out

    async def read_netgw_logs(self, gateway_uuid: str, *, tail_lines: int) -> str:
        return await self._run(self._read_netgw_logs_sync, gateway_uuid, tail_lines)

    def _read_netgw_logs_sync(self, gateway_uuid: str, tail_lines: int) -> str:
        pods: Any = self.core.list_namespaced_pod(
            NETGW_NAMESPACE,
            label_selector=f"{NETGW_LABEL}={gateway_uuid}",
            _request_timeout=(5.0, 5.0),
        )
        items = sorted(pods.items or [], key=lambda p: p.metadata.creation_timestamp)
        if not items:
            return ""
        return cast(
            str,
            self.core.read_namespaced_pod_log(
                items[-1].metadata.name,
                NETGW_NAMESPACE,
                container=NETGW_CONTAINER,
                tail_lines=tail_lines,
                timestamps=True,
                _request_timeout=(5.0, 5.0),
            ),
        )

    @staticmethod
    def _prewarm_job_name(node_name: str, image_ref: str) -> str:
        """Deterministic Job name (≤63 characters), idempotent per (node, image); SHA1 only as a
        compact fingerprint."""
        ref_hash = hashlib.sha1(image_ref.encode(), usedforsecurity=False).hexdigest()[:10]
        node_hash = hashlib.sha1(node_name.encode(), usedforsecurity=False).hexdigest()[:8]
        return f"prewarm-{ref_hash}-{node_hash}"

    async def prewarm_image(
        self, node_name: str, image_ref: str, *, image_pull_secret: str | None = None
    ) -> None:
        await self._run(self._prewarm_image_sync, node_name, image_ref, image_pull_secret)

    def _prewarm_image_sync(
        self, node_name: str, image_ref: str, image_pull_secret: str | None
    ) -> None:
        """Start a pull Job pinned by nodeName and return at once (completion is converged by
        prewarm_patrol via get_prewarm_status);
        skipped when the name exists."""
        job_name = self._prewarm_job_name(node_name, image_ref)
        if _ignore(
            lambda: self.batch.read_namespaced_job(job_name, self.settings.k8s_platform_namespace),
            404,
        ):
            return
        job = build_prewarm_job(
            self.settings.k8s_platform_namespace, job_name, node_name, image_ref, image_pull_secret
        )
        _ignore(
            lambda: self.batch.create_namespaced_job(self.settings.k8s_platform_namespace, job), 409
        )

    async def get_prewarm_status(self, node_name: str, image_ref: str) -> PrewarmJobStatus:
        return await self._run(self._get_prewarm_status_sync, node_name, image_ref)

    def _get_prewarm_status_sync(self, node_name: str, image_ref: str) -> PrewarmJobStatus:
        job_name = self._prewarm_job_name(node_name, image_ref)
        job: Any = _ignore(
            lambda: self.batch.read_namespaced_job(job_name, self.settings.k8s_platform_namespace),
            404,
        )
        if job is None:
            return PrewarmJobStatus(state="absent")
        if (job.status.succeeded or 0) >= 1:
            return PrewarmJobStatus(state="succeeded")
        if (job.status.failed or 0) >= 1:
            return PrewarmJobStatus(state="failed", message=self._prewarm_failure_sync(job_name))
        return PrewarmJobStatus(state="running")

    def _prewarm_failure_sync(self, job_name: str) -> str:
        """First waiting/terminated failure reason of the first Pod's containers; a fixed failure
        summary when unavailable."""
        try:
            pods: Any = self.core.list_namespaced_pod(
                self.settings.k8s_platform_namespace, label_selector=f"job-name={job_name}"
            )
            for pod in pods.items:
                for cs in pod.status.container_statuses or []:
                    waiting = cs.state and cs.state.waiting
                    if waiting and waiting.reason:
                        return f"{waiting.reason}: {waiting.message or ''}"[:500]
                    terminated = cs.state and cs.state.terminated
                    if terminated and terminated.reason and terminated.reason != "Completed":
                        return f"{terminated.reason}: {terminated.message or ''}"[:500]
        except client.ApiException:
            pass
        return "job failed (BackoffLimitExceeded/DeadlineExceeded)"

    async def delete_prewarm_job(self, node_name: str, image_ref: str) -> None:
        await self._run(self._delete_prewarm_job_sync, node_name, image_ref)

    def _delete_prewarm_job_sync(self, node_name: str, image_ref: str) -> None:
        job_name = self._prewarm_job_name(node_name, image_ref)
        _ignore(
            lambda: self.batch.delete_namespaced_job(
                job_name, self.settings.k8s_platform_namespace, propagation_policy="Background"
            ),
            404,
        )


def build_prewarm_job(
    platform_namespace: str,
    job_name: str,
    node_name: str,
    image_ref: str,
    image_pull_secret: str | None,
) -> "client.V1Job":
    """Prewarm Job object (pure construction): pinned by nodeName, pull-only trigger (command true),
    restricted non-root context;
    an image without sh is recorded failed by the patrol."""
    container = RealOrchestrator.batch_container(
        "prewarm", image_ref, ["/bin/sh", "-c", "true"], []
    )
    container.image_pull_policy = "IfNotPresent"
    return client.V1Job(
        metadata=client.V1ObjectMeta(
            name=job_name,
            namespace=platform_namespace,
            labels={PREWARM_LABEL: "true"},
            annotations={"superdl.io/node": node_name, "superdl.io/image": image_ref},
        ),
        spec=client.V1JobSpec(
            backoff_limit=0,
            ttl_seconds_after_finished=600,
            active_deadline_seconds=1800,
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels={PREWARM_LABEL: "true"}),
                spec=client.V1PodSpec(
                    node_name=node_name,
                    restart_policy="Never",
                    automount_service_account_token=False,
                    image_pull_secrets=(
                        [client.V1LocalObjectReference(name=image_pull_secret)]
                        if image_pull_secret
                        else None
                    ),
                    tolerations=[client.V1Toleration(operator="Exists")],
                    containers=[container],
                ),
            ),
        ),
    )
