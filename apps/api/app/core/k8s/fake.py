"""In-memory K8s backend; supports Pods, CephFS volume objects, nodes, prewarming and fault
injection.

fail_next_volume and fail_next_logs reset once consumed; fail_probe stays until cleared explicitly.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from app.core.gpu_models import canonical_gpu_model, mig_profile
from app.core.k8s import health
from app.core.k8s.base import (
    CEPH_CSI_DRIVER,
    GPU_MODEL_NODE_LABEL,
    KATA_GPU_RESOURCE,
    MANAGED_LABEL,
    MIG_CONFIG_LABEL,
    MIG_RESOURCE_PREFIX,
    ORG_MOUNT_LABEL,
    ORG_MOUNT_REV_LABEL,
    POOL_NODE_LABEL,
    CephVolumeSpec,
    ClusterProbe,
    ComponentDetail,
    ComponentFact,
    ComponentObject,
    FabricNetwork,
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
    kata_runtime_classes,
)
from app.core.k8s.health import (
    CsiDriverRow,
    ListenerRow,
    NodeRow,
    RuntimeClassRow,
    WorkloadRow,
)
from app.core.timeutil import now_utc

_FAKE_K8S_VERSION = "v1.36.2+rke2r1"
_DETAIL_CAPABLE = frozenset(
    {
        "hami",
        "gpu_operator",
        "dcgm",
        "kata_runtimeclass",
        "storage",
        "gateway",
        "cert_manager",
        "monitoring",
    }
)
_FAKE_LISTENERS = (
    ("http", 80, "HTTP"),
    ("api-https", 443, "HTTPS"),
    ("console-https", 443, "HTTPS"),
    ("admin-https", 443, "HTTPS"),
    ("app-https", 443, "HTTPS"),
    ("svc-https", 443, "HTTPS"),
)


def _fake_ds(name: str, ready: int, desired: int, image: str = "") -> WorkloadRow:
    return WorkloadRow(name, "gpu-operator", ready, desired, image)


def _config_profile(config: str | None) -> str | None:
    """MIG profile of an nvidia.com/mig.config value (all-<profile>); None for all-disabled."""
    if not config or not config.startswith("all-") or config == "all-disabled":
        return None
    return config.removeprefix("all-")


@dataclass
class _FakePod:
    spec: InstancePodSpec
    ready: bool
    phase: str = "Running"
    node_name: str = "fake-node-1"
    deleting: bool = False
    labels: dict[str, str] = field(default_factory=lambda: {MANAGED_LABEL: "true"})
    started_at: datetime | None = None
    pod_ip: str = "10.42.0.10"


@dataclass
class FakeOrchestrator:
    auto_ready: bool = True
    graceful_delete: bool = False
    pool_capacity: dict[str, int] = field(
        default_factory=lambda: {"kata": 16, "hami": 32, "mig": 16, "cpu": 0}
    )
    pods: dict[tuple[str, str], _FakePod] = field(default_factory=dict)
    namespaces: set[str] = field(default_factory=set)
    #: (namespace, NetworkAttachmentDefinition name) → network
    fabric_networks: dict[tuple[str, str], FabricNetwork] = field(default_factory=dict)
    ceph_volumes: dict[tuple[str, str], CephVolumeSpec] = field(default_factory=dict)
    terminating_volumes: dict[tuple[str, str], CephVolumeSpec] = field(default_factory=dict)
    deleted_ceph_volumes: list[tuple[str, str]] = field(default_factory=list)
    fail_next_volume: bool = False
    job_pods: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    prewarm_jobs: dict[tuple[str, str], str] = field(default_factory=dict)
    prewarm_pull_secrets: dict[tuple[str, str], str | None] = field(default_factory=dict)
    pull_secrets: dict[str, str] = field(default_factory=dict)
    auto_prewarm: bool = True
    extra_nodes: list = field(default_factory=list)
    unlabeled_nodes: list = field(default_factory=list)
    node_labels: dict[str, dict[str, str]] = field(default_factory=dict)
    cordoned_nodes: set[str] = field(default_factory=set)
    deleted_nodes: set[str] = field(default_factory=set)
    barred_node_names: set[str] = field(default_factory=set)
    endpoints: set[tuple[str, str]] = field(default_factory=set)
    external_node_ports: set[int] = field(default_factory=set)
    instance_secrets: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    probe_hami_ready: bool = True
    probe_gpu_operand_ready: int | None = None
    probe_unprogrammed_listeners: tuple[str, ...] = ()
    probe_ceph_csi_ready: bool = True
    detail_pods: dict[str, tuple[ComponentObject, ...]] = field(default_factory=dict)
    detail_events: dict[str, tuple[ComponentObject, ...]] = field(default_factory=dict)
    probe_k8s_version: str = _FAKE_K8S_VERSION
    fail_probe: bool = False
    fail_next_logs: bool = False
    log_calls: list[tuple[str, str, int]] = field(default_factory=list)
    netgw: dict[str, NetgwSpec] = field(default_factory=dict)
    netgw_ready: dict[str, bool] = field(default_factory=dict)
    netgw_deleted: list[str] = field(default_factory=list)
    netgw_logs: dict[str, str] = field(default_factory=dict)
    fail_next_netgw: bool = False
    # Public IPs: public_ips are the Service + NetworkPolicy pairs, public_ip_egress the egress
    # policies as (spec, node, boot id), public_ip_table the `desired` table. The node agents
    # confirm the table at once unless public_ip_agent is off; public_ip_boot overrides a node's
    # boot id.
    public_ips: dict[str, PublicIpSpec] = field(default_factory=dict)
    public_ip_egress: dict[str, tuple[PublicIpSpec, str, str]] = field(default_factory=dict)
    public_ip_table: dict[str, tuple[str, ...]] = field(default_factory=dict)
    public_ip_boot: dict[str, str] = field(default_factory=dict)
    public_ip_agent: bool = True
    public_ip_log: list[tuple[str, str]] = field(default_factory=list)
    node_arch: str = "amd64"
    # MIG: a written nvidia.com/mig.config is pending until mig-manager settles it. auto_mig
    # settles on the next node read (failed with fail_mig or a profile the model lacks);
    # finish_mig settles by hand. mig_applied is the layout a node advertises; the synthesised mig
    # node starts cut into 1g.10gb.
    auto_mig: bool = True
    fail_mig: bool = False
    mig_states: dict[str, str] = field(default_factory=lambda: {"fake-mig-node-1": "success"})
    mig_applied: dict[str, str] = field(default_factory=lambda: {"fake-mig-node-1": "all-1g.10gb"})

    async def ensure_namespace(self, namespace: str) -> None:
        self.namespaces.add(namespace)

    async def ensure_fabric_network(self, network: FabricNetwork) -> None:
        self.fabric_networks[(network.namespace, network.nad_name)] = network

    async def ensure_pull_secret(
        self,
        namespace: str,
        dockerconfigjson: str,  # noqa: ARG002
        fingerprint: str,
    ) -> None:
        self.pull_secrets[namespace] = fingerprint

    async def probe_cluster(self) -> ClusterProbe:
        if self.fail_probe:
            return ClusterProbe(api_reachable=False, error="fake: connection refused")
        rows = await self._fake_probe_rows()
        pools, pools_ready = health.pool_counts(rows.nodes)
        return ClusterProbe(
            api_reachable=True,
            k8s_version=self.probe_k8s_version,
            distro=derive_distro(self.probe_k8s_version),
            hami_ready=self.probe_hami_ready,
            dcgm_present=bool(rows.dcgm),
            kps_present=True,
            gpu_operator_present=True,
            kata_runtimeclass=True,
            nvidia_runtimeclass=True,
            gateway_ready=rows.gateway_programmed,
            cert_manager_ready=True,
            nodes_ready=sum(pools_ready.values()),
            nodes_total=len(rows.nodes),
            ceph_csi_ready=self.probe_ceph_csi_ready,
            pools=pools,
            pools_ready=pools_ready,
            component_facts=health.build_facts(rows, csi_driver=CEPH_CSI_DRIVER),
            error=None,
        )

    async def probe_component_detail(self, key: str) -> ComponentDetail:
        """Synthetic deep-probe result: everything ready by default (empty tables); raises with
        fail_probe for the 503 degradation path."""
        if self.fail_probe:
            raise RuntimeError("fake: connection refused")
        rows = await self._fake_probe_rows()
        pods = self.detail_pods.get(key, ())
        if key == "nodes":
            return ComponentDetail(
                facts=(ComponentFact(key="nodesWithPressure", value=str(len(pods))),),
                pods=pods,
            )
        if key not in _DETAIL_CAPABLE:
            return ComponentDetail()
        total = len(rows.nodes) if key != "cert_manager" else 3
        return ComponentDetail(
            facts=(
                ComponentFact(key="podsTotal", value=str(total)),
                ComponentFact(
                    key="podsNotReady", value=str(len(pods)), tone="bad" if pods else "normal"
                ),
            ),
            pods=pods,
            events=self.detail_events.get(key, ()),
        )

    async def _fake_probe_rows(self) -> health.ProbeRows:
        """Synthetic probe rows with the same shape as real: nodes derived from pool_capacity,
        workloads spread over the node count."""
        nodes = [
            NodeRow(
                name=n.name,
                pool=n.pool_label if n.pool_label not in ("", "unknown") else "unlabeled",
                ready=n.status != "NotReady",
                schedulable=n.status != "Cordoned",
                kubelet=self.probe_k8s_version,
                reason="" if n.status == "Ready" else n.status,
            )
            for n in await self.list_nodes(include_unlabeled=True)
        ]
        _, pools_ready = health.pool_counts(nodes)
        gpu_nodes = sum(v for k, v in pools_ready.items() if k in ("hami", "kata", "mig"))
        operand_ready = (
            gpu_nodes if self.probe_gpu_operand_ready is None else self.probe_gpu_operand_ready
        )
        dcgm = [_fake_ds("nvidia-dcgm-exporter", operand_ready, gpu_nodes, "dcgm-exporter:4.8.3")]
        operands = [
            _fake_ds(name, operand_ready, gpu_nodes, "gpu-operator:25.3.0")
            for name in ("gpu-feature-discovery", "nvidia-device-plugin-daemonset")
        ] + dcgm
        return health.ProbeRows(
            nodes=nodes,
            hami_scheduler=WorkloadRow(
                "hami-scheduler", "kube-system", int(self.probe_hami_ready), 1, "hami:2.9"
            ),
            hami_device_plugin=_fake_ds(
                "hami-device-plugin", pools_ready.get("hami", 0), pools_ready.get("hami", 0)
            ),
            gpu_operands=operands,
            dcgm=dcgm,
            cert_manager=[
                WorkloadRow(name, "cert-manager", 1, 1, "cert-manager:v1.19.1")
                for name in ("cert-manager", "cert-manager-webhook", "cert-manager-cainjector")
            ],
            kata_deploy=_fake_ds(
                "kata-deploy", pools_ready.get("kata", 0), pools_ready.get("kata", 0)
            ),
            prometheus=WorkloadRow("prometheus-kps", "monitoring", 1, 1),
            alertmanager=WorkloadRow("alertmanager-kps", "monitoring", 1, 1),
            runtime_classes=[
                RuntimeClassRow("nvidia", "nvidia"),
                *(RuntimeClassRow(name, name) for name in kata_runtime_classes()),
            ],
            csi_drivers=[CsiDriverRow(CEPH_CSI_DRIVER)] if self.probe_ceph_csi_ready else [],
            ceph_nodeplugin=WorkloadRow(
                "ceph-csi-cephfs-nodeplugin",
                "ceph-csi-cephfs",
                len(nodes) if self.probe_ceph_csi_ready else 0,
                len(nodes),
                "cephcsi:v3.15.0",
            ),
            gateway_programmed=True,
            gateway_address="10.0.0.1",
            listeners=[
                ListenerRow(
                    name=name,
                    port=port,
                    protocol=proto,
                    attached=1,
                    programmed=name not in self.probe_unprogrammed_listeners,
                    reason="" if name not in self.probe_unprogrammed_listeners else "Invalid",
                )
                for name, port, proto in _FAKE_LISTENERS
            ],
            gateway_reason="",
            allocatable_gpu=sum(self.pool_capacity.values()),
            driver_version="580.173.02",
        )

    async def ensure_ceph_volume(self, spec: CephVolumeSpec) -> None:
        if self.fail_next_volume:
            self.fail_next_volume = False
            raise RuntimeError("fake: ensure_ceph_volume failed (injected)")
        key = (spec.namespace, spec.pvc_name)
        if key in self.terminating_volumes:
            raise RuntimeError(f"fake: pvc {key} is terminating")
        self.ceph_volumes[key] = spec

    def _claims_of(self, spec: InstancePodSpec) -> list[str]:
        return [spec.system_disk_pvc, *(m.pvc_name for m in spec.extra_mounts)]

    def _claim_in_use(self, namespace: str, pvc_name: str) -> bool:
        return any(
            ns == namespace and pvc_name in self._claims_of(pod.spec)
            for (ns, _name), pod in self.pods.items()
        )

    def _reap_terminating(self) -> None:
        """pvc-protection: a deleted claim disappears once no Pod mounts it."""
        for key in list(self.terminating_volumes):
            if not self._claim_in_use(*key):
                del self.terminating_volumes[key]
                self.deleted_ceph_volumes.append(key)

    async def pvc_exists(self, namespace: str, name: str) -> bool:
        key = (namespace, name)
        return key in self.ceph_volumes or key in self.terminating_volumes

    async def delete_org_mount_volumes(
        self,
        *,
        namespace: str | None = None,
        mount_uuid: str | None = None,
        keep_revision: int | None = None,
    ) -> int:
        doomed = [
            (ns, pvc)
            for (ns, pvc), spec in self.ceph_volumes.items()
            if ORG_MOUNT_LABEL in spec.labels
            and (namespace is None or ns == namespace)
            and (mount_uuid is None or spec.labels[ORG_MOUNT_LABEL] == mount_uuid)
            and (
                keep_revision is None or spec.labels.get(ORG_MOUNT_REV_LABEL) != str(keep_revision)
            )
        ]
        for ns, pvc in doomed:
            await self.delete_ceph_volume(ns, pvc_name=pvc, pv_name="", secret_name=pvc)
        return len(doomed)

    async def delete_ceph_volume(
        self,
        namespace: str,
        *,
        pvc_name: str,
        pv_name: str,  # noqa: ARG002
        secret_name: str,  # noqa: ARG002
    ) -> None:
        key = (namespace, pvc_name)
        spec = self.ceph_volumes.pop(key, None)
        if spec is None:
            return
        if self._claim_in_use(namespace, pvc_name):
            self.terminating_volumes[key] = spec
            return
        self.deleted_ceph_volumes.append(key)

    def _require_claims(self, spec: InstancePodSpec) -> None:
        missing = [c for c in self._claims_of(spec) if (spec.namespace, c) not in self.ceph_volumes]
        if missing:
            raise RuntimeError(f"fake: pod {spec.name} references missing claims {missing}")

    async def create_instance(self, spec: InstancePodSpec) -> None:
        if spec.with_ssh and spec.ssh_node_port is None:
            raise RuntimeError(f"fake: instance {spec.name} wants ssh but has no node port")
        if spec.service_port is not None and not spec.service_host:
            raise RuntimeError(f"fake: instance {spec.name} has service_port but no service_host")
        if spec.ssh_node_port is not None and spec.ssh_node_port in self.external_node_ports:
            raise NodePortTaken(spec.ssh_node_port)
        self._require_claims(spec)
        key = (spec.namespace, spec.name)
        if spec.secret_env:
            self.instance_secrets[key] = dict(spec.secret_env)
        existing = self.pods.get(key)
        if existing is not None:
            if existing.deleting:
                raise RuntimeError(f"fake: pod {spec.name} is terminating, create must wait")
            return
        ready = self.auto_ready and self._mig_schedulable(spec)
        self.pods[key] = _FakePod(
            spec=spec,
            ready=ready,
            phase="Running" if ready else "Pending",
            started_at=now_utc() if ready else None,
        )
        self.endpoints.add(key)

    def _mig_schedulable(self, spec: InstancePodSpec) -> bool:
        """A Pod requesting MIG slices stays Pending until a node advertises its profile."""
        wanted = {
            k.removeprefix(MIG_RESOURCE_PREFIX)
            for k in spec.gpu_resources
            if k.startswith(MIG_RESOURCE_PREFIX)
        }
        advertised = {_config_profile(c) for c in self.mig_applied.values()}
        return wanted <= advertised

    async def delete_instance(self, namespace: str, name: str, *, force: bool = False) -> None:
        if self.graceful_delete and not force:
            pod = self.pods.get((namespace, name))
            if pod is not None:
                pod.deleting = True
                pod.ready = False
            return
        self.pods.pop((namespace, name), None)
        self.instance_secrets.pop((namespace, name), None)
        self.endpoints.discard((namespace, name))
        self._reap_terminating()

    def finish_delete(self, namespace: str, name: str) -> None:
        """Remove the in-memory Pod; endpoints, Secret and volume records are kept."""
        self.pods.pop((namespace, name), None)
        self._reap_terminating()

    async def list_instance_endpoints(self) -> list[tuple[str, str]]:
        return sorted(self.endpoints)

    async def used_node_ports(self) -> set[int]:
        return {
            p.spec.ssh_node_port for p in self.pods.values() if p.spec.ssh_node_port is not None
        } | set(self.external_node_ports)

    def inject_external_port(self, port: int) -> None:
        """Test injection: a non-platform object in the cluster holds this NodePort."""
        self.external_node_ports.add(port)

    async def get_status(self, namespace: str, name: str) -> PodStatus:
        pod = self.pods.get((namespace, name))
        if pod is None:
            return PodStatus(exists=False)
        return PodStatus(
            exists=True,
            ready=pod.ready,
            phase=pod.phase,
            node_name=pod.node_name,
            deleting=pod.deleting,
            namespace=namespace,
            name=name,
            started_at=pod.started_at,
            pod_ip=pod.pod_ip,
        )

    async def read_instance_logs(self, namespace: str, name: str, *, tail_lines: int) -> str:
        """Synthetic log (a few fixed timestamped lines), no error by Pod existence; the failure
        path
        is injected via fail_next_logs."""
        if self.fail_next_logs:
            self.fail_next_logs = False
            raise RuntimeError("fake: read_instance_logs failed (injected)")
        self.log_calls.append((namespace, name, tail_lines))
        lines = [
            f"2026-08-23T03:14:01Z [entrypoint] instance {name} booting",
            "2026-08-23T03:14:01Z [entrypoint] mounting instance disk at /root",
            "2026-08-23T03:14:02Z [entrypoint] starting sshd on :22",
            "2026-08-23T03:14:02Z [sshd] Server listening on 0.0.0.0 port 22",
            "2026-08-23T03:14:03Z [entrypoint] starting jupyter…",
            "2026-08-23T03:14:03Z [jupyter] Jupyter Server 2.16.0 is running at http://0.0.0.0:8888/lab",
            f"2026-08-23T03:14:04Z [jupyter] incoming websocket from console ({name})",
            "2026-08-23T03:14:05Z [entrypoint] bootstrap done, workspace ready",
        ]
        return "\n".join(lines[-tail_lines:])

    async def list_instance_pods(self) -> list[PodStatus]:
        entries = [
            PodStatus(
                exists=True,
                ready=pod.ready,
                phase=pod.phase,
                node_name=pod.node_name,
                deleting=pod.deleting,
                namespace=ns,
                name=name,
                labels=dict(pod.labels),
                started_at=pod.started_at,
                pod_ip=pod.pod_ip,
            )
            for (ns, name), pod in self.pods.items()
        ]
        entries.extend(
            PodStatus(
                exists=True,
                phase="Running",
                node_name="fake-node-1",
                namespace=ns,
                name=name,
                labels=dict(labels),
            )
            for (ns, name), labels in self.job_pods.items()
        )
        return entries

    async def prewarm_image(
        self, node_name: str, image_ref: str, *, image_pull_secret: str | None = None
    ) -> None:
        self.prewarm_pull_secrets[(node_name, image_ref)] = image_pull_secret
        self.prewarm_jobs.setdefault(
            (node_name, image_ref), "succeeded" if self.auto_prewarm else "running"
        )

    async def get_prewarm_status(self, node_name: str, image_ref: str) -> PrewarmJobStatus:
        state = self.prewarm_jobs.get((node_name, image_ref))
        if state is None:
            return PrewarmJobStatus(state="absent")
        message = "fake: ErrImagePull" if state == "failed" else None
        return PrewarmJobStatus(state=state, message=message)

    async def delete_prewarm_job(self, node_name: str, image_ref: str) -> None:
        self.prewarm_jobs.pop((node_name, image_ref), None)

    def set_prewarm_state(self, node_name: str, image_ref: str, state: str) -> None:
        """Test injection: set the Job status directly (running/succeeded/failed)."""
        self.prewarm_jobs[(node_name, image_ref)] = state

    def kill_pod(self, namespace: str, name: str) -> None:
        """Simulate a Pod vanishing unexpectedly (node failure)."""
        self.pods.pop((namespace, name), None)
        self._reap_terminating()

    def mark_unready(self, namespace: str, name: str) -> None:
        """Simulate node loss: kubelet unreachable, Ready turns False while the phase stays Running
        and
        the object remains."""
        pod = self.pods[(namespace, name)]
        pod.ready = False
        pod.phase = "Running"

    def mark_ready(self, namespace: str, name: str) -> None:
        pod = self.pods[(namespace, name)]
        pod.ready = True
        pod.phase = "Running"
        if pod.started_at is None:
            pod.started_at = now_utc()

    def mark_started(self, namespace: str, name: str, *, started_at: datetime) -> None:
        """Simulate a running container whose probe has not passed: phase Running, Ready False,
        container start recorded."""
        pod = self.pods[(namespace, name)]
        pod.ready = False
        pod.phase = "Running"
        pod.started_at = started_at

    def inject_leaked_pod(self, namespace: str, name: str, spec: InstancePodSpec) -> None:
        """Simulate a leaked Pod: released in the DB but still present in K8s."""
        self.pods[(namespace, name)] = _FakePod(spec=spec, ready=True)

    async def list_nodes(
        self, include_unlabeled: bool = False, *, gpu_usage: bool = True
    ) -> list[NodeInfo]:
        """Node view (Fake: nodes synthesised per pool; include_unlabeled adds unlabeled nodes;
        gpu_usage=False reports gpu_used 0 like Real). A pool label written through
        set_node_labels replaces the node's own; a mig node with an applied layout advertises
        slices instead of whole cards."""
        models = {"kata": "RTX4090", "hami": "RTX4090", "mig": "H100-80G"}
        nodes = []
        for pool, cap in self.pool_capacity.items():
            used = min(
                cap,
                sum(
                    int(p.spec.gpu_resources.get("nvidia.com/gpu", "0"))
                    + int(p.spec.gpu_resources.get(KATA_GPU_RESOURCE, "0"))
                    for p in self.pods.values()
                    if gpu_usage and p.spec.node_selector.get(POOL_NODE_LABEL) == pool
                ),
            )
            nodes.append(
                NodeInfo(
                    name=f"fake-{pool}-node-1",
                    pool_label=pool,
                    gpu_total=cap,
                    gpu_used=used,
                    status="Ready",
                    vcpu=64,
                    mem_gb=512,
                    disk_gb=2048,
                    gpu_model_label=models.get(pool, ""),
                    arch=self.node_arch,
                )
            )
        if include_unlabeled:
            nodes.extend(self.unlabeled_nodes)
        nodes.extend(self.extra_nodes)
        demand = self._mig_demand() if gpu_usage else {}
        return [self._observe(n, demand) for n in nodes if n.name not in self.deleted_nodes]

    def _mig_demand(self) -> dict[tuple[str, str], int]:
        """(pinned model or "", MIG profile) → slices requested by the Pods."""
        demand: dict[tuple[str, str], int] = {}
        for pod in self.pods.values():
            model = pod.spec.node_selector.get(GPU_MODEL_NODE_LABEL, "")
            for key, value in pod.spec.gpu_resources.items():
                if key.startswith(MIG_RESOURCE_PREFIX):
                    slot = (model, key.removeprefix(MIG_RESOURCE_PREFIX))
                    demand[slot] = demand.get(slot, 0) + int(value)
        return demand

    def _observe(self, n: NodeInfo, demand: dict[tuple[str, str], int]) -> NodeInfo:
        """The node as the cluster reports it: written labels, cordon and MIG layout applied;
        demand is consumed by the slices this node serves (its own model, then unpinned Pods)."""
        labels = self.node_labels.get(n.name, {})
        pool = labels.get(POOL_NODE_LABEL) or n.pool_label
        self._settle_mig(n.name, n.gpu_model_label)
        model = canonical_gpu_model(n.gpu_model_label)
        profile = _config_profile(self.mig_applied.get(n.name)) if pool == "mig" else None
        found = mig_profile(model, profile) if profile else None
        slices: dict[str, int] = {}
        used: dict[str, int] = {}
        if profile and found:
            slices = {profile: n.gpu_total * found.slices_per_gpu}
            taken = 0
            for slot in dict.fromkeys(((model or "", profile), ("", profile))):
                take = min(slices[profile] - taken, demand.get(slot, 0))
                demand[slot] = demand.get(slot, 0) - take
                taken += take
            if taken:
                used = {profile: taken}
        return replace(
            n,
            pool_label=pool,
            gpu_total=0 if slices else n.gpu_total,
            gpu_used=0 if slices else n.gpu_used,
            status="Cordoned" if n.name in self.cordoned_nodes else n.status,
            model_label_current=n.model_label_current or labels.get(GPU_MODEL_NODE_LABEL, ""),
            arch=n.arch or self.node_arch,
            mig_config=labels.get(MIG_CONFIG_LABEL) or self.mig_applied.get(n.name, ""),
            mig_state=self.mig_states.get(n.name, ""),
            mig_slices=slices,
            mig_slices_used=used,
        )

    def _settle_mig(self, node_name: str, model_label: str) -> None:
        if not self.auto_mig or self.mig_states.get(node_name) != "pending":
            return
        profile = _config_profile(self.node_labels.get(node_name, {}).get(MIG_CONFIG_LABEL))
        known = profile is None or (
            mig_profile(canonical_gpu_model(model_label), profile) is not None
        )
        self.finish_mig(node_name, ok=known and not self.fail_mig)

    def finish_mig(self, node_name: str, *, ok: bool = True) -> None:
        """Settle a pending MIG layout as mig-manager would: success advertises it, failure
        leaves the previous one."""
        config = self.node_labels.get(node_name, {}).get(MIG_CONFIG_LABEL)
        if config is None or self.mig_states.get(node_name) != "pending":
            return
        self.mig_states[node_name] = "success" if ok else "failed"
        if ok:
            self.mig_applied[node_name] = config

    def inject_node(self, node) -> None:
        """Simulate a new GPU node joining the cluster. Pass a NodeInfo."""
        self.extra_nodes.append(node)

    async def set_node_labels(self, node_name: str, labels: dict[str, str | None]) -> None:
        current = self.node_labels.setdefault(node_name, {})
        mig_before = current.get(MIG_CONFIG_LABEL)
        for key, value in labels.items():
            if value is None:
                current.pop(key, None)
            else:
                current[key] = value
        if current.get(MIG_CONFIG_LABEL) not in (None, mig_before):
            self.mig_states[node_name] = "pending"

    async def set_node_unschedulable(self, node_name: str, unschedulable: bool) -> None:
        if unschedulable:
            self.cordoned_nodes.add(node_name)
        else:
            self.cordoned_nodes.discard(node_name)

    async def delete_node(self, node_name: str) -> None:
        """Decommission: cordon, then drop from the node view. Idempotent - replaying on a deleted
        node does not raise."""
        self.cordoned_nodes.add(node_name)
        self.deleted_nodes.add(node_name)

    async def set_node_barred(self, node_name: str, barred: bool) -> None:
        if barred:
            self.barred_node_names.add(node_name)
        else:
            self.barred_node_names.discard(node_name)

    async def barred_nodes(self) -> set[str]:
        return set(self.barred_node_names)

    async def cluster_dns_ip(self) -> str:
        return "10.43.0.10"

    async def apply_netgw(self, spec: NetgwSpec) -> None:
        if self.fail_next_netgw:
            self.fail_next_netgw = False
            raise RuntimeError("fake: apply_netgw failed")
        if spec.tenant_namespace is not None:
            self.namespaces.add(spec.tenant_namespace)
        self.netgw[spec.uuid] = spec

    async def delete_netgw(self, gateway_uuid: str) -> None:
        self.netgw.pop(gateway_uuid, None)
        self.netgw_ready.pop(gateway_uuid, None)
        self.netgw_deleted.append(gateway_uuid)

    async def list_netgw(self) -> list[NetgwStatus]:
        return [
            NetgwStatus(
                uuid=uuid,
                image=spec.image,
                ready=self.netgw_ready.get(uuid, False),
                phase="Running",
            )
            for uuid, spec in self.netgw.items()
        ]

    async def apply_public_ip(self, spec: PublicIpSpec) -> None:
        self.public_ips[spec.instance] = spec
        self.public_ip_log.append(("apply", spec.instance))

    async def apply_public_ip_egress(self, spec: PublicIpSpec, *, node: str, boot_id: str) -> None:
        self.public_ip_egress[spec.instance] = (spec, node, boot_id)
        self.public_ip_log.append(("egress", spec.instance))

    async def delete_public_ip_egress(self, instance: str) -> None:
        if self.public_ip_egress.pop(instance, None) is not None:
            self.public_ip_log.append(("egress-delete", instance))

    async def delete_public_ip(self, namespace: str, instance: str) -> None:
        spec = self.public_ips.get(instance)
        if spec is not None and spec.namespace == namespace:
            del self.public_ips[instance]
            self.public_ip_log.append(("delete", instance))

    async def write_public_ip_addresses(self, table: Mapping[str, Sequence[str]]) -> None:
        self.public_ip_table = {node: tuple(sorted(held)) for node, held in table.items() if held}

    async def public_ip_nodes(self) -> dict[str, PublicIpNode]:
        if not self.public_ip_agent:
            return {}
        return {
            node: PublicIpNode(
                boot_id=self.public_ip_boot.get(node, "boot-1"), addresses=frozenset(held)
            )
            for node, held in self.public_ip_table.items()
        }

    async def list_public_ips(self) -> list[PublicIpObserved]:
        out: list[PublicIpObserved] = []
        for instance in sorted(self.public_ips.keys() | self.public_ip_egress.keys()):
            spec = self.public_ips.get(instance)
            _spec, node, boot = self.public_ip_egress.get(instance, (None, None, None))
            out.append(
                PublicIpObserved(
                    instance=instance,
                    namespace=spec.namespace if spec is not None else None,
                    egress_node=node,
                    egress_boot=boot,
                )
            )
        return out

    async def read_netgw_logs(self, gateway_uuid: str, *, tail_lines: int) -> str:
        lines = self.netgw_logs.get(gateway_uuid, "").splitlines()
        return "\n".join(lines[-tail_lines:])

    def set_netgw_ready(self, gateway_uuid: str, ready: bool) -> None:
        self.netgw_ready[gateway_uuid] = ready
