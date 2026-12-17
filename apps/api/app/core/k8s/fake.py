"""Dev and test cluster: the Orchestrator over an in-memory object store with the controllers a
real cluster runs (a kubelet that starts Pods, the Job controller), plus what tests drive and read.

Nodes, public IPs and the health probe are answered from simulated state instead of the store.
fail_next_volume, fail_next_logs and fail_next_netgw reset once consumed; fail_probe stays until
cleared explicitly.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from kubernetes_asyncio import client

from app.core.config import get_settings
from app.core.gpu_models import canonical_gpu_model, mig_profile
from app.core.k8s import health
from app.core.k8s.base import (
    CEPH_CSI_DRIVER,
    GPU_MODEL_NODE_LABEL,
    INSTANCE_LABEL,
    KATA_GPU_RESOURCE,
    MANAGED_LABEL,
    MIG_CONFIG_LABEL,
    MIG_RESOURCE_PREFIX,
    NETGW_LABEL,
    NETGW_NAMESPACE,
    POOL_NODE_LABEL,
    PUBIP_NAMESPACE,
    REMOVED_NODES_CONFIGMAP,
    WORKSPACE_CONTAINER,
    CephVolumeSpec,
    ClusterProbe,
    ComponentDetail,
    ComponentFact,
    ComponentObject,
    FabricNetwork,
    InstancePodSpec,
    NetgwSpec,
    NodeInfo,
    PublicIpNode,
    PublicIpObserved,
    PublicIpSpec,
    derive_distro,
    instance_env_secret_name,
    kata_runtime_classes,
    netgw_object_name,
)
from app.core.k8s.health import (
    CsiDriverRow,
    ListenerRow,
    NodeRow,
    RuntimeClassRow,
    WorkloadRow,
)
from app.core.k8s.kube import (
    CONFIG_MAP,
    DEPLOYMENT,
    HTTP_ROUTE,
    JOB,
    NAMESPACE,
    PERSISTENT_VOLUME_CLAIM,
    POD,
    SECRET,
    SERVICE,
    Kind,
    deleting,
    name_of,
    namespace_of,
)
from app.core.k8s.kube_memory import MemoryKube
from app.core.k8s.orchestrator import Orchestrator
from app.core.registry import PULL_SECRET_FINGERPRINT_ANNOTATION, PULL_SECRET_NAME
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
_FAKE_NODE = "fake-node-1"
_FAKE_POD_IP = "10.42.0.10"
_FAKE_LOG = (
    "2026-08-23T03:14:01Z [entrypoint] instance {name} booting",
    "2026-08-23T03:14:01Z [entrypoint] mounting instance disk at /root",
    "2026-08-23T03:14:02Z [entrypoint] starting sshd on :22",
    "2026-08-23T03:14:02Z [sshd] Server listening on 0.0.0.0 port 22",
    "2026-08-23T03:14:03Z [entrypoint] starting jupyter…",
    "2026-08-23T03:14:03Z [jupyter] Jupyter Server 2.16.0 is running at http://0.0.0.0:8888/lab",
    "2026-08-23T03:14:04Z [jupyter] incoming websocket from console ({name})",
    "2026-08-23T03:14:05Z [entrypoint] bootstrap done, workspace ready",
)


def _fake_ds(name: str, ready: int, desired: int, image: str = "") -> WorkloadRow:
    return WorkloadRow(name, "gpu-operator", ready, desired, image)


def _config_profile(config: str | None) -> str | None:
    """MIG profile of an nvidia.com/mig.config value (all-<profile>); None for all-disabled."""
    if not config or not config.startswith("all-") or config == "all-disabled":
        return None
    return config.removeprefix("all-")


def _pod_state(*, ready: bool, phase: str, started_at: datetime | None) -> "client.V1PodStatus":
    statuses = None
    if started_at is not None:
        statuses = [
            client.V1ContainerStatus(
                name=WORKSPACE_CONTAINER,
                ready=ready,
                restart_count=0,
                image="",
                image_id="",
                state=client.V1ContainerState(
                    running=client.V1ContainerStateRunning(started_at=started_at)
                ),
            )
        ]
    return client.V1PodStatus(
        phase=phase,
        pod_ip=_FAKE_POD_IP,
        conditions=[client.V1PodCondition(type="Ready", status="True" if ready else "False")],
        container_statuses=statuses,
    )


class FakeCluster(MemoryKube):
    """The object store plus a kubelet (a created instance Pod lands on the fake node, running
    and ready when auto_ready and nothing keeps it pending) and the Job controller (a created
    Job succeeds at once with auto_complete_jobs)."""

    def __init__(self, *, auto_ready: bool) -> None:
        super().__init__()
        self.git_version = _FAKE_K8S_VERSION
        self.auto_ready = auto_ready
        self.auto_complete_jobs = True
        #: Asked for every created instance Pod when auto_ready; False keeps it Pending.
        self.schedulable: Callable[[Any], bool] = lambda _pod: True
        self.removed_claims: list[tuple[str, str]] = []
        self.fail_next_logs = False
        self.log_calls: list[tuple[str, str, int]] = []
        settings = get_settings()
        for namespace in ("kube-system", settings.k8s_platform_namespace, NETGW_NAMESPACE):
            self.put(NAMESPACE, client.V1Namespace(metadata=client.V1ObjectMeta(name=namespace)))
        self.put(NAMESPACE, client.V1Namespace(metadata=client.V1ObjectMeta(name=PUBIP_NAMESPACE)))
        self.put(
            CONFIG_MAP,
            client.V1ConfigMap(
                metadata=client.V1ObjectMeta(
                    name=REMOVED_NODES_CONFIGMAP, namespace=settings.k8s_platform_namespace
                )
            ),
        )

    def _admitted(self, kind: Kind, obj: Any, previous: Any | None) -> None:
        if previous is not None:
            return
        if kind == POD and INSTANCE_LABEL in (obj.metadata.labels or {}):
            ready = self.auto_ready and self.schedulable(obj)
            obj.spec.node_name = _FAKE_NODE
            obj.status = _pod_state(
                ready=ready,
                phase="Running" if ready else "Pending",
                started_at=now_utc() if ready else None,
            )
        elif kind == JOB and self.auto_complete_jobs:
            obj.status = client.V1JobStatus(succeeded=1)

    def _terminating(self, kind: Kind, obj: Any) -> None:
        if kind == POD and obj.status is not None:
            for condition in obj.status.conditions or []:
                if condition.type == "Ready":
                    condition.status = "False"

    def _removed(self, kind: Kind, obj: Any) -> None:
        if kind == PERSISTENT_VOLUME_CLAIM:
            self.removed_claims.append((obj.metadata.namespace, obj.metadata.name))

    async def pod_log(
        self,
        namespace: str,
        name: str,
        *,
        container: str | None = None,
        tail_lines: int,
        timestamps: bool = False,
    ) -> str:
        """A few fixed timestamped lines whatever the Pod, unless pod_logs holds a text for it."""
        del container, timestamps
        if self.fail_next_logs:
            self.fail_next_logs = False
            raise RuntimeError("fake: pod_log failed (injected)")
        self.log_calls.append((namespace, name, tail_lines))
        text = self.pod_logs.get((namespace, name))
        lines = (
            text.splitlines()
            if text is not None
            else [line.format(name=name) for line in _FAKE_LOG]
        )
        return "\n".join(lines[-tail_lines:])


class _PodView:
    """An instance Pod as tests read and drive it: the spec it was created from and its live
    state in the store."""

    def __init__(self, cluster: FakeCluster, namespace: str, name: str, spec: InstancePodSpec):
        self._cluster = cluster
        self._key = (namespace, name)
        self.spec = spec

    @property
    def _pod(self) -> Any:
        return self._cluster.peek(POD, self._key[1], self._key[0])

    @property
    def ready(self) -> bool:
        return any(c.type == "Ready" and c.status == "True" for c in self._pod.status.conditions)

    @property
    def phase(self) -> str:
        return self._pod.status.phase

    @property
    def node_name(self) -> str:
        return self._pod.spec.node_name

    @property
    def deleting(self) -> bool:
        return deleting(self._pod)

    @property
    def labels(self) -> dict[str, str]:
        return dict(self._pod.metadata.labels or {})

    @property
    def pod_ip(self) -> str:
        return self._pod.status.pod_ip

    @pod_ip.setter
    def pod_ip(self, value: str) -> None:
        pod = self._pod
        pod.status.pod_ip = value
        self._cluster.touch(POD, pod)


class FakeOrchestrator(Orchestrator):
    def __init__(self, auto_ready: bool = True) -> None:
        self.cluster = FakeCluster(auto_ready=auto_ready)
        super().__init__(self.cluster)
        self.cluster.schedulable = self._mig_schedulable
        self.pool_capacity: dict[str, int] = {"kata": 16, "hami": 32, "mig": 16, "cpu": 0}
        self._pod_views: dict[str, _PodView] = {}
        self._pod_specs: dict[tuple[str, str], InstancePodSpec] = {}
        self._volume_specs: dict[tuple[str, str], CephVolumeSpec] = {}
        self._netgw_specs: dict[str, NetgwSpec] = {}
        #: (namespace, NetworkAttachmentDefinition name) → network
        self.fabric_networks: dict[tuple[str, str], FabricNetwork] = {}
        self.fail_next_volume = False
        self.fail_next_netgw = False
        self.netgw_deleted: list[str] = []
        self.netgw_logs: dict[str, str] = {}
        self.extra_nodes: list[NodeInfo] = []
        self.unlabeled_nodes: list[NodeInfo] = []
        self.node_labels: dict[str, dict[str, str]] = {}
        self.cordoned_nodes: set[str] = set()
        self.deleted_nodes: set[str] = set()
        self.barred_node_names: set[str] = set()
        self.probe_hami_ready = True
        self.probe_gpu_operand_ready: int | None = None
        self.probe_unprogrammed_listeners: tuple[str, ...] = ()
        self.probe_ceph_csi_ready = True
        self.detail_pods: dict[str, tuple[ComponentObject, ...]] = {}
        self.detail_events: dict[str, tuple[ComponentObject, ...]] = {}
        self.probe_k8s_version = _FAKE_K8S_VERSION
        self.fail_probe = False
        # Public IPs: public_ips are the Service + NetworkPolicy pairs, public_ip_egress the egress
        # policies as (spec, node, boot id), public_ip_table the `desired` table. The node agents
        # confirm the table at once unless public_ip_agent is off; public_ip_boot overrides a
        # node's boot id.
        self.public_ips: dict[str, PublicIpSpec] = {}
        self.public_ip_egress: dict[str, tuple[PublicIpSpec, str, str]] = {}
        self.public_ip_table: dict[str, tuple[str, ...]] = {}
        self.public_ip_boot: dict[str, str] = {}
        self.public_ip_agent = True
        self.public_ip_log: list[tuple[str, str]] = []
        self.node_arch = "amd64"
        # MIG: a written nvidia.com/mig.config is pending until mig-manager settles it. auto_mig
        # settles on the next node read (failed with fail_mig or a profile the model lacks);
        # finish_mig settles by hand. mig_applied is the layout a node advertises; the synthesised
        # mig node starts cut into 1g.10gb.
        self.auto_mig = True
        self.fail_mig = False
        self.mig_states: dict[str, str] = {"fake-mig-node-1": "success"}
        self.mig_applied: dict[str, str] = {"fake-mig-node-1": "all-1g.10gb"}

    # --- switches living in the cluster -------------------------------------------------------

    @property
    def auto_ready(self) -> bool:
        return self.cluster.auto_ready

    @auto_ready.setter
    def auto_ready(self, value: bool) -> None:
        self.cluster.auto_ready = value

    @property
    def auto_prewarm(self) -> bool:
        return self.cluster.auto_complete_jobs

    @auto_prewarm.setter
    def auto_prewarm(self, value: bool) -> None:
        self.cluster.auto_complete_jobs = value

    @property
    def graceful_delete(self) -> bool:
        return self.cluster.pod_termination == "manual"

    @graceful_delete.setter
    def graceful_delete(self, value: bool) -> None:
        self.cluster.pod_termination = "manual" if value else "instant"

    @property
    def fail_next_logs(self) -> bool:
        return self.cluster.fail_next_logs

    @fail_next_logs.setter
    def fail_next_logs(self, value: bool) -> None:
        self.cluster.fail_next_logs = value

    @property
    def log_calls(self) -> list[tuple[str, str, int]]:
        return self.cluster.log_calls

    # --- views of the store -------------------------------------------------------------------

    @property
    def pods(self) -> dict[tuple[str, str], _PodView]:
        """Instance Pods by (namespace, name); a view object lives as long as its Pod."""
        out: dict[tuple[str, str], _PodView] = {}
        views: dict[str, _PodView] = {}
        for pod in self.cluster.objects(POD):
            key = (pod.metadata.namespace, pod.metadata.name)
            spec = self._pod_specs.get(key)
            if spec is None:
                continue
            uid = pod.metadata.uid
            views[uid] = out[key] = self._pod_views.get(uid) or _PodView(self.cluster, *key, spec)
        self._pod_views = views
        return out

    @property
    def namespaces(self) -> set[str]:
        return {ns.metadata.name for ns in self.cluster.objects(NAMESPACE)}

    @property
    def pull_secrets(self) -> dict[str, str]:
        """namespace → fingerprint of its pull Secret."""
        return {
            s.metadata.namespace: (s.metadata.annotations or {}).get(
                PULL_SECRET_FINGERPRINT_ANNOTATION, ""
            )
            for s in self.cluster.objects(SECRET)
            if s.metadata.name == PULL_SECRET_NAME
        }

    @property
    def instance_secrets(self) -> dict[tuple[str, str], dict[str, str]]:
        """(namespace, instance) → the sensitive environment of its Secret."""
        out: dict[tuple[str, str], dict[str, str]] = {}
        for namespace, name in self._pod_specs:
            secret = self.cluster.peek(SECRET, instance_env_secret_name(name), namespace)
            if secret is not None:
                out[(namespace, name)] = dict(secret.string_data or {})
        return out

    @property
    def endpoints(self) -> set[tuple[str, str]]:
        """(namespace, instance) of every managed Service and route."""
        out: set[tuple[str, str]] = set()
        for svc in self.cluster.objects(SERVICE):
            if MANAGED_LABEL in (svc.metadata.labels or {}):
                name = svc.metadata.name
                for suffix in ("-jupyter", "-svc"):
                    name = name.removesuffix(suffix)
                out.add((svc.metadata.namespace, name))
        for route in self.cluster.objects(HTTP_ROUTE):
            out.add((namespace_of(route) or "", name_of(route)))
        return out

    def _claims(self, *, terminating: bool) -> dict[tuple[str, str], CephVolumeSpec]:
        out: dict[tuple[str, str], CephVolumeSpec] = {}
        for key, spec in self._volume_specs.items():
            pvc = self.cluster.peek(PERSISTENT_VOLUME_CLAIM, key[1], key[0])
            if pvc is not None and deleting(pvc) == terminating:
                out[key] = spec
        return out

    @property
    def ceph_volumes(self) -> dict[tuple[str, str], CephVolumeSpec]:
        """(namespace, claim) → spec of the bound volumes."""
        return self._claims(terminating=False)

    @property
    def terminating_volumes(self) -> dict[tuple[str, str], CephVolumeSpec]:
        return self._claims(terminating=True)

    @property
    def deleted_ceph_volumes(self) -> list[tuple[str, str]]:
        return self.cluster.removed_claims

    @property
    def prewarm_jobs(self) -> dict[tuple[str, str], str]:
        """(node, image) → running / succeeded / failed."""
        out: dict[tuple[str, str], str] = {}
        for job in self.cluster.objects(JOB):
            status = job.status
            state = "running"
            if status is not None and (status.succeeded or 0) >= 1:
                state = "succeeded"
            elif status is not None and (status.failed or 0) >= 1:
                state = "failed"
            out[self._job_key(job)] = state
        return out

    @property
    def prewarm_pull_secrets(self) -> dict[tuple[str, str], str | None]:
        out: dict[tuple[str, str], str | None] = {}
        for job in self.cluster.objects(JOB):
            secrets = job.spec.template.spec.image_pull_secrets or []
            out[self._job_key(job)] = secrets[0].name if secrets else None
        return out

    @staticmethod
    def _job_key(job: Any) -> tuple[str, str]:
        annotations = job.metadata.annotations or {}
        return annotations.get("superdl.io/node", ""), annotations.get("superdl.io/image", "")

    @property
    def netgw(self) -> dict[str, NetgwSpec]:
        """gateway uuid → the spec its objects were last applied from."""
        return {
            uuid: spec
            for uuid, spec in self._netgw_specs.items()
            if self.cluster.peek(DEPLOYMENT, netgw_object_name(uuid), NETGW_NAMESPACE) is not None
        }

    # --- recorded calls -----------------------------------------------------------------------

    async def ensure_fabric_network(self, network: FabricNetwork) -> None:
        await super().ensure_fabric_network(network)
        self.fabric_networks[(network.namespace, network.nad_name)] = network

    async def ensure_ceph_volume(self, spec: CephVolumeSpec) -> None:
        if self.fail_next_volume:
            self.fail_next_volume = False
            raise RuntimeError("fake: ensure_ceph_volume failed (injected)")
        await super().ensure_ceph_volume(spec)
        self._volume_specs[(spec.namespace, spec.pvc_name)] = spec

    async def create_instance(self, spec: InstancePodSpec) -> None:
        missing = [
            claim
            for claim in (spec.system_disk_pvc, *(m.pvc_name for m in spec.extra_mounts))
            if (spec.namespace, claim) not in self.ceph_volumes
        ]
        if missing:
            raise RuntimeError(f"fake: pod {spec.name} references missing claims {missing}")
        key = (spec.namespace, spec.name)
        existed = self.cluster.peek(POD, spec.name, spec.namespace) is not None
        await super().create_instance(spec)
        if not existed:
            self._pod_specs[key] = spec

    def _mig_schedulable(self, pod: Any) -> bool:
        """A Pod requesting MIG slices stays Pending until a node advertises its profile."""
        wanted = {
            key.removeprefix(MIG_RESOURCE_PREFIX)
            for container in pod.spec.containers
            for key in (container.resources.limits or {})
            if key.startswith(MIG_RESOURCE_PREFIX)
        }
        advertised = {_config_profile(c) for c in self.mig_applied.values()}
        return wanted <= advertised

    async def apply_netgw(self, spec: NetgwSpec) -> None:
        if self.fail_next_netgw:
            self.fail_next_netgw = False
            raise RuntimeError("fake: apply_netgw failed")
        await super().apply_netgw(spec)
        self._netgw_specs[spec.uuid] = spec

    async def delete_netgw(self, gateway_uuid: str) -> None:
        await super().delete_netgw(gateway_uuid)
        self.cluster.drop(POD, f"{netgw_object_name(gateway_uuid)}-0", NETGW_NAMESPACE)
        self._netgw_specs.pop(gateway_uuid, None)
        self.netgw_deleted.append(gateway_uuid)

    async def read_netgw_logs(self, gateway_uuid: str, *, tail_lines: int) -> str:
        lines = self.netgw_logs.get(gateway_uuid, "").splitlines()
        return "\n".join(lines[-tail_lines:])

    # --- what tests drive ---------------------------------------------------------------------

    def _set_pod(self, namespace: str, name: str, *, ready: bool, started_at: datetime | None):
        pod = self.cluster.peek(POD, name, namespace)
        if pod is None:
            raise KeyError((namespace, name))
        pod_ip = pod.status.pod_ip
        pod.status = _pod_state(ready=ready, phase="Running", started_at=started_at)
        pod.status.pod_ip = pod_ip
        self.cluster.touch(POD, pod)

    @staticmethod
    def _started_at(pod: Any) -> datetime | None:
        for status in pod.status.container_statuses or []:
            if status.state is not None and status.state.running is not None:
                return status.state.running.started_at
        return None

    def mark_ready(self, namespace: str, name: str) -> None:
        pod = self.cluster.peek(POD, name, namespace)
        started = self._started_at(pod) if pod is not None else None
        self._set_pod(namespace, name, ready=True, started_at=started or now_utc())

    def mark_unready(self, namespace: str, name: str) -> None:
        """Simulate node loss: kubelet unreachable, Ready turns False while the phase stays Running
        and the object remains."""
        pod = self.cluster.peek(POD, name, namespace)
        started = self._started_at(pod) if pod is not None else None
        self._set_pod(namespace, name, ready=False, started_at=started)

    def mark_started(self, namespace: str, name: str, *, started_at: datetime) -> None:
        """Simulate a running container whose probe has not passed: phase Running, Ready False,
        container start recorded."""
        self._set_pod(namespace, name, ready=False, started_at=started_at)

    def kill_pod(self, namespace: str, name: str) -> None:
        """Simulate a Pod vanishing unexpectedly (node failure)."""
        self.cluster.drop(POD, name, namespace)

    def finish_delete(self, namespace: str, name: str) -> None:
        """Let a terminating Pod go; its Services, route and volumes are kept."""
        self.cluster.finish_pod_delete(namespace, name)

    def inject_leaked_pod(self, namespace: str, name: str, spec: InstancePodSpec) -> None:
        """Simulate a leaked Pod: released in the DB but still present in K8s."""
        self.cluster.put(
            NAMESPACE, client.V1Namespace(metadata=client.V1ObjectMeta(name=namespace))
        )
        self.cluster.put(
            POD,
            client.V1Pod(
                metadata=client.V1ObjectMeta(
                    name=name,
                    namespace=namespace,
                    labels={INSTANCE_LABEL: name, MANAGED_LABEL: "true"},
                ),
                spec=client.V1PodSpec(
                    node_name=_FAKE_NODE,
                    containers=[client.V1Container(name=WORKSPACE_CONTAINER, image=spec.image)],
                ),
                status=_pod_state(ready=True, phase="Running", started_at=now_utc()),
            ),
        )
        self._pod_specs[(namespace, name)] = spec

    def inject_external_port(self, port: int) -> None:
        """A non-platform object in the cluster holds this NodePort."""
        self.cluster.put(
            SERVICE,
            client.V1Service(
                metadata=client.V1ObjectMeta(name=f"external-{port}", namespace="kube-system"),
                spec=client.V1ServiceSpec(
                    type="NodePort", ports=[client.V1ServicePort(port=80, node_port=port)]
                ),
            ),
        )

    def set_prewarm_state(self, node_name: str, image_ref: str, state: str) -> None:
        """Set the prewarm Job status directly (running / succeeded / failed), creating the Job
        when the platform has not."""
        namespace = self.settings.k8s_platform_namespace
        name = self._prewarm_job_name(node_name, image_ref)
        job = self.cluster.peek(JOB, name, namespace)
        if job is None:
            job = self.cluster.put(
                JOB,
                client.V1Job(
                    metadata=client.V1ObjectMeta(
                        name=name,
                        namespace=namespace,
                        annotations={"superdl.io/node": node_name, "superdl.io/image": image_ref},
                    ),
                    spec=client.V1JobSpec(
                        template=client.V1PodTemplateSpec(spec=client.V1PodSpec(containers=[]))
                    ),
                ),
            )
        job.status = client.V1JobStatus(
            succeeded=1 if state == "succeeded" else None, failed=1 if state == "failed" else None
        )
        self.cluster.touch(JOB, job)
        if state == "failed":
            waiting = client.V1ContainerStateWaiting(reason="ErrImagePull", message="fake")
            self.cluster.put(
                POD,
                client.V1Pod(
                    metadata=client.V1ObjectMeta(
                        name=f"{name}-0", namespace=namespace, labels={"job-name": name}
                    ),
                    spec=client.V1PodSpec(containers=[]),
                    status=client.V1PodStatus(
                        phase="Pending",
                        container_statuses=[
                            client.V1ContainerStatus(
                                name="prewarm",
                                ready=False,
                                restart_count=0,
                                image=image_ref,
                                image_id="",
                                state=client.V1ContainerState(waiting=waiting),
                            )
                        ],
                    ),
                ),
            )

    def clear_prewarm_jobs(self) -> None:
        """The Jobs are gone, as after their TTL."""
        for job in self.cluster.objects(JOB):
            self.cluster.drop(JOB, job.metadata.name, job.metadata.namespace)

    def set_netgw_ready(self, gateway_uuid: str, ready: bool) -> None:
        """The gateway's Pod as its Deployment would run it, ready or not."""
        self.cluster.put(
            POD,
            client.V1Pod(
                metadata=client.V1ObjectMeta(
                    name=f"{netgw_object_name(gateway_uuid)}-0",
                    namespace=NETGW_NAMESPACE,
                    labels={NETGW_LABEL: gateway_uuid},
                    creation_timestamp=now_utc(),
                ),
                spec=client.V1PodSpec(containers=[]),
                status=_pod_state(ready=ready, phase="Running", started_at=None),
            ),
        )

    # --- health probe (synthetic) -------------------------------------------------------------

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

    # --- nodes (simulated state) --------------------------------------------------------------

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

    # --- public IPs (simulated state) ---------------------------------------------------------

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
