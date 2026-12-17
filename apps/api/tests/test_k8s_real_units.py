"""Orchestrator object specs, resource conversion and conflict handling."""

# pyright: reportPrivateUsage=false

import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml
from kubernetes_asyncio import client as k8s_client
from kubernetes_asyncio.client.exceptions import ApiException

from app.core.k8s.base import (
    EGRESS_BLOCKED_TCP_PORTS,
    GATEWAY_DATAPLANE_NAMESPACE,
    INFRA_NODE_LABEL,
    INSTANCE_LABEL,
    KATA_RUNTIME_CLASS,
    MANAGED_LABEL,
    NETGW_NAMESPACE,
    NETGW_TENANT_LABEL,
    POOL_NODE_LABEL,
    PRIVATE_CIDRS,
    TENANT_CAPABILITIES,
    WORKSPACE_CONTAINER,
    CephVolumeSpec,
    GpuCard,
    InstancePodSpec,
    PodStatus,
    PodVolumeMount,
)
from app.core.k8s.health import (
    RuntimeClassRow,
    WorkloadRow,
    kata_runtime_bound,
    kata_runtimeclass_facts,
)
from app.core.k8s.kube import (
    CILIUM_NETWORK_POLICY,
    CONFIG_MAP,
    NAMESPACE,
    NODE,
    PERSISTENT_VOLUME,
    PERSISTENT_VOLUME_CLAIM,
    POD,
    RESOURCE_QUOTA,
    ROLE,
    ROLE_BINDING,
    SECRET,
    SERVICE,
    KubeError,
)
from app.core.k8s.kube_memory import MemoryKube
from app.core.k8s.kube_real import RealKube
from app.core.k8s.orchestrator import (
    CLUSTER_WORKER_SA,
    TENANT_CLUSTER_ROLE,
    TENANT_ROLE_BINDING,
    Orchestrator,
    _node_is_infra,
    build_ceph_pv,
    build_ceph_pvc,
    build_ceph_secret,
    build_instance_pod,
    cpu_millis,
    parse_hami_allocation,
    parse_hami_devices,
    pod_requests,
    quantity_bytes,
)
from app.core.k8s.policy import build_port_policy, build_tenant_policy
from app.core.timeutil import now_utc


def _bare() -> Orchestrator:
    """An Orchestrator over an empty object store."""
    return Orchestrator(MemoryKube())


async def _tenant_orch(namespace: str = "tenant-1") -> tuple[Orchestrator, MemoryKube]:
    """An Orchestrator whose store holds the tenant namespace."""
    kube = MemoryKube()
    kube.put(NAMESPACE, k8s_client.V1Namespace(metadata=k8s_client.V1ObjectMeta(name=namespace)))
    return Orchestrator(kube), kube


class TestQtyToBytes:
    """Longer suffixes first ("Ki" before "K"), decimal units, fractional quantities, unparseable →
    0."""

    @pytest.mark.parametrize(
        ("q", "expected"),
        [
            ("500Ki", 500 * 1024),
            ("200G", 200 * 1000**3),
            ("1.5Gi", int(1.5 * 1024**3)),
            ("garbage", 0),
        ],
    )
    def test_parse(self, q: str | None, expected: int):
        assert quantity_bytes(q) == expected


class TestTenantPolicy:
    """The CiliumNetworkPolicy of a tenant namespace and the one opening an instance's ports."""

    def test_it_selects_every_pod_of_the_namespace(self):
        """A Pod without the instance label would run without any policy."""
        policy = build_tenant_policy("tenant-x")
        assert policy["kind"] == "CiliumNetworkPolicy"
        assert policy["metadata"] == {
            "name": "tenant-default",
            "namespace": "tenant-x",
            "labels": {MANAGED_LABEL: "true"},
        }
        assert policy["spec"]["endpointSelector"] == {}

    def test_ingress_is_the_account_the_gateway_and_its_private_gateways(self):
        """Fails when instances of one account cannot talk on every port (multi-node training),
        when the gateway cannot reach them, or when a rule reaches beyond those three peers."""
        ingress = build_tenant_policy("tenant-x")["spec"]["ingress"]
        assert ingress == [
            {"fromEndpoints": [{}]},
            {
                "fromEndpoints": [
                    {
                        "matchLabels": {
                            "k8s:io.kubernetes.pod.namespace": GATEWAY_DATAPLANE_NAMESPACE
                        }
                    }
                ]
            },
            {
                "fromEndpoints": [
                    {
                        "matchLabels": {
                            "k8s:io.kubernetes.pod.namespace": NETGW_NAMESPACE,
                            NETGW_TENANT_LABEL: "tenant-x",
                        }
                    }
                ]
            },
        ]

    def test_egress_reaches_the_internet_and_no_private_range(self):
        spec = build_tenant_policy("tenant-x")["spec"]
        account, netgw, dns, internet = spec["egress"]
        assert account == {"toEndpoints": [{}]}
        assert netgw["toEndpoints"][0]["matchLabels"][NETGW_TENANT_LABEL] == "tenant-x"
        assert dns["toEndpoints"] == [
            {
                "matchLabels": {
                    "k8s:io.kubernetes.pod.namespace": "kube-system",
                    "k8s-app": "kube-dns",
                }
            }
        ]
        assert dns["toPorts"] == [
            {"ports": [{"port": "53", "protocol": "UDP"}, {"port": "53", "protocol": "TCP"}]}
        ]
        assert internet == {"toCIDRSet": [{"cidr": "0.0.0.0/0", "except": list(PRIVATE_CIDRS)}]}

    def test_nodes_the_api_server_and_the_blocked_ports_are_denied(self):
        """A node on a public address matches the Internet rule: without the deny an instance
        reaches the kubelet and the API server."""
        nodes, ports = build_tenant_policy("tenant-x")["spec"]["egressDeny"]
        assert nodes == {"toEntities": ["host", "remote-node", "kube-apiserver"]}
        assert ports["toCIDRSet"] == [{"cidr": "0.0.0.0/0"}]
        assert ports["toPorts"] == [
            {"ports": [{"port": str(p), "protocol": "TCP"} for p in EGRESS_BLOCKED_TCP_PORTS]}
        ]

    def test_an_allowed_destination_is_opened_and_spared_by_the_node_deny(self):
        """The deny on nodes wins over every allow: when it keeps a listed port, a mirror on a
        node address is unreachable; when it drops more than the listed ports, an instance
        reaches the kubelet or the API server."""
        allow = (("10.0.0.5/32", 80), ("10.0.0.5/32", 443), ("10.9.0.0/24", 3128))
        spec = build_tenant_policy("tenant-x", allow)["spec"]
        assert spec["egress"][4:] == [
            {
                "toCIDR": ["10.0.0.5/32"],
                "toPorts": [
                    {
                        "ports": [
                            {"port": "80", "protocol": "TCP"},
                            {"port": "443", "protocol": "TCP"},
                        ]
                    }
                ],
            },
            {
                "toCIDR": ["10.9.0.0/24"],
                "toPorts": [{"ports": [{"port": "3128", "protocol": "TCP"}]}],
            },
        ]
        nodes = spec["egressDeny"][0]
        assert nodes["toEntities"] == ["host", "remote-node", "kube-apiserver"]
        assert nodes["toPorts"] == [
            {
                "ports": [
                    {"port": "1", "endPort": 79, "protocol": "TCP"},
                    {"port": "81", "endPort": 442, "protocol": "TCP"},
                    {"port": "444", "endPort": 3127, "protocol": "TCP"},
                    {"port": "3129", "endPort": 65535, "protocol": "TCP"},
                    {"port": "1", "endPort": 65535, "protocol": "UDP"},
                ]
            }
        ]

    def test_the_node_deny_closes_the_ports_around_adjacent_and_edge_ports(self):
        """Ports 1 and 65535 leave no range before or after them, and a single closed port
        between two open ones carries no end port."""
        allow = tuple(("10.0.0.5/32", port) for port in (1, 3, 4, 65535))
        closed = build_tenant_policy("tenant-x", allow)["spec"]["egressDeny"][0]["toPorts"]
        assert closed[0]["ports"][:-1] == [
            {"port": "2", "protocol": "TCP"},
            {"port": "5", "endPort": 65534, "protocol": "TCP"},
        ]

    def test_the_port_policy_opens_the_mapped_ports_of_one_instance(self):
        policy = build_port_policy("tenant-x", "inst-1", [22, 8080])
        assert policy["metadata"]["name"] == "inst-1"
        assert policy["metadata"]["namespace"] == "tenant-x"
        assert policy["spec"] == {
            "endpointSelector": {"matchLabels": {INSTANCE_LABEL: "inst-1"}},
            "ingress": [
                {
                    "fromEntities": ["world", "remote-node", "host"],
                    "toPorts": [
                        {
                            "ports": [
                                {"port": "22", "protocol": "TCP"},
                                {"port": "8080", "protocol": "TCP"},
                            ]
                        }
                    ],
                }
            ],
        }


class TestInstanceSecretHandling:
    """JUPYTER_TOKEN goes through the per-instance Secret + secretKeyRef, no plaintext in the Pod
    spec."""

    def _spec(self) -> InstancePodSpec:
        return InstancePodSpec(
            namespace="tenant-1",
            name="inst-1",
            image="img",
            gpu_resources={},
            runtime_class=None,
            host_users=True,
            vcpu=1,
            mem_gb=1,
            system_disk_pvc="inst-1-root",
            jupyter_host="inst-1.app.example.com",
            secret_env={"JUPYTER_TOKEN": "plain-token-1"},
        )

    async def test_secret_created_and_pod_references_it(self):
        orch, kube = await _tenant_orch()
        await orch.create_instance(self._spec())
        secret = await kube.get(SECRET, "jupyter-inst-1", "tenant-1")
        assert secret.string_data == {"JUPYTER_TOKEN": "plain-token-1"}
        assert secret.metadata.labels["superdl.io/managed"] == "true"

        pod = await kube.get(POD, "inst-1", "tenant-1")
        token_env = next(e for e in pod.spec.containers[0].env if e.name == "JUPYTER_TOKEN")
        assert token_env.value is None
        assert token_env.value_from.secret_key_ref.name == "jupyter-inst-1"
        assert token_env.value_from.secret_key_ref.key == "JUPYTER_TOKEN"

    async def test_replay_overwrites_the_secret_and_keeps_the_pod(self):
        """Idempotent replay: the Secret takes the new value, the running Pod is left alone."""
        orch, kube = await _tenant_orch()
        await orch.create_instance(self._spec())
        pod = await kube.get(POD, "inst-1", "tenant-1")
        await orch.create_instance(replace(self._spec(), secret_env={"JUPYTER_TOKEN": "rotated"}))
        secret = await kube.get(SECRET, "jupyter-inst-1", "tenant-1")
        assert secret.string_data == {"JUPYTER_TOKEN": "rotated"}
        assert (await kube.get(POD, "inst-1", "tenant-1")).metadata.uid == pod.metadata.uid

    async def test_a_terminating_pod_makes_create_wait(self):
        """Creating over a Pod that is still going away must fail for the retry, not adopt it."""
        orch, kube = await _tenant_orch()
        kube.pod_termination = "manual"
        await orch.create_instance(self._spec())
        await orch.delete_instance("tenant-1", "inst-1")
        with pytest.raises(RuntimeError, match="terminating"):
            await orch.create_instance(self._spec())


class TestPodStatus:
    """What the platform reads from a Pod the node could not run."""

    @staticmethod
    async def _status(pod_status: k8s_client.V1PodStatus) -> PodStatus:
        orch, kube = await _tenant_orch()
        kube.put(
            POD,
            k8s_client.V1Pod(
                metadata=k8s_client.V1ObjectMeta(
                    name="inst-1", namespace="tenant-1", creation_timestamp=now_utc()
                ),
                spec=k8s_client.V1PodSpec(containers=[], node_name="gpu-1"),
                status=pod_status,
            ),
        )
        return await orch.get_status("tenant-1", "inst-1")

    @staticmethod
    def _refused(name: str = WORKSPACE_CONTAINER) -> k8s_client.V1ContainerStatus:
        """A container the runtime could not start: the start time it reports is zero."""
        ended = k8s_client.V1ContainerStateTerminated(
            exit_code=128,
            reason="StartError",
            message="failed to create task:\n nvml error: unknown error",
            started_at=datetime.fromtimestamp(0, UTC),
            finished_at=now_utc(),
        )
        return k8s_client.V1ContainerStatus(
            name=name,
            ready=False,
            restart_count=3,
            image="",
            image_id="",
            state=k8s_client.V1ContainerState(
                waiting=k8s_client.V1ContainerStateWaiting(reason="CrashLoopBackOff")
            ),
            last_state=k8s_client.V1ContainerState(terminated=ended),
        )

    async def test_container_the_runtime_could_not_start_never_started(self):
        """Fails when the runtime's zero start time counts as a start: a service that could
        not start would be billed as occupied since 1970."""
        st = await self._status(
            k8s_client.V1PodStatus(phase="Running", container_statuses=[self._refused()])
        )
        assert st.started_at is None
        assert (st.ended, st.failure) == (False, None)

    async def test_ended_pod_says_which_container_failed_and_why(self):
        """Fails when the operators' notice about a node cannot say what the kubelet reported."""
        refused = self._refused()
        refused.state = refused.last_state
        st = await self._status(
            k8s_client.V1PodStatus(phase="Failed", container_statuses=[refused])
        )
        assert st.ended and st.started_at is None
        assert st.failure == (
            "workspace: StartError (exit 128) failed to create task: nvml error: unknown error"
        )

    async def test_reason_of_the_pod_itself_comes_first(self):
        """A Pod the kubelet refused (a device request it could not serve) has no container
        status at all."""
        st = await self._status(
            k8s_client.V1PodStatus(
                phase="Failed",
                reason="UnexpectedAdmissionError",
                message="Allocate failed due to no healthy devices present",
            )
        )
        assert st.failure == (
            "UnexpectedAdmissionError: Allocate failed due to no healthy devices present"
        )


def _ceph_spec(**over: Any) -> CephVolumeSpec:
    base: dict[str, Any] = {
        "namespace": "tenant-1",
        "pvc_name": "disk-abc",
        "pv_name": "superdl-u1-disk-abc",
        "secret_name": "ceph-u1-disk-abc",
        "cluster_id": "00000000-0000-4000-8000-0000000000c1",
        "fs_name": "cephfs",
        "root_path": "/volumes/cloud/u1-disk-abc/0f2c",
        "client_id": "cloud.u1-disk-abc",
        "client_key": "AQBkey==",
        "size_gb": 100,
        "mount_options": "ms_mode=prefer-crc",
    }
    base.update(over)
    return CephVolumeSpec(**base)


class TestCephVolumeObjects:
    """Static CephFS volume = Secret + Retain PV pre-bound to its PVC; ceph-csi reads the node
    stage Secret, the kernel mounter and the mount options from the PV."""

    def test_pv_is_static_kernel_mount_bound_to_pvc(self):
        pv = cast(Any, build_ceph_pv(_ceph_spec()))
        csi = pv.spec.csi
        assert csi.driver == "cephfs.csi.ceph.com"
        assert csi.volume_handle == "superdl-u1-disk-abc"
        assert csi.volume_attributes == {
            "clusterID": "00000000-0000-4000-8000-0000000000c1",
            "fsName": "cephfs",
            "staticVolume": "true",
            "rootPath": "/volumes/cloud/u1-disk-abc/0f2c",
            "mounter": "kernel",
            "kernelMountOptions": "ms_mode=prefer-crc",
        }
        assert (csi.node_stage_secret_ref.namespace, csi.node_stage_secret_ref.name) == (
            "tenant-1",
            "ceph-u1-disk-abc",
        )
        assert pv.spec.persistent_volume_reclaim_policy == "Retain"
        assert pv.spec.storage_class_name == ""
        assert (pv.spec.claim_ref.namespace, pv.spec.claim_ref.name) == ("tenant-1", "disk-abc")
        assert pv.spec.access_modes == ["ReadWriteMany"]

    def test_read_only_volume_is_read_only_many(self):
        spec = _ceph_spec(read_only=True, mount_options="")
        pv = cast(Any, build_ceph_pv(spec))
        assert pv.spec.access_modes == ["ReadOnlyMany"]
        assert pv.spec.csi.read_only is True
        assert "kernelMountOptions" not in pv.spec.csi.volume_attributes
        assert cast(Any, build_ceph_pvc(spec)).spec.access_modes == ["ReadOnlyMany"]

    def test_pvc_names_its_pv_and_secret_holds_the_key(self):
        pvc = cast(Any, build_ceph_pvc(_ceph_spec()))
        assert pvc.spec.volume_name == "superdl-u1-disk-abc"
        assert pvc.spec.storage_class_name == ""
        secret = cast(Any, build_ceph_secret(_ceph_spec()))
        assert secret.string_data == {"userID": "cloud.u1-disk-abc", "userKey": "AQBkey=="}

    async def test_creates_every_object_when_absent(self):
        orch, kube = await _tenant_orch()
        spec = _ceph_spec()
        await orch.ensure_ceph_volume(spec)
        assert await kube.get(SECRET, spec.secret_name, spec.namespace) is not None
        assert await kube.get(PERSISTENT_VOLUME, spec.pv_name) is not None
        assert await kube.get(PERSISTENT_VOLUME_CLAIM, spec.pvc_name, spec.namespace) is not None

    async def test_existing_objects_are_kept(self):
        """A replay must not recreate the volume or its claim."""
        orch, kube = await _tenant_orch()
        spec = _ceph_spec()
        await orch.ensure_ceph_volume(spec)
        pv = await kube.get(PERSISTENT_VOLUME, spec.pv_name)
        pvc = await kube.get(PERSISTENT_VOLUME_CLAIM, spec.pvc_name, spec.namespace)
        await orch.ensure_ceph_volume(spec)
        assert (await kube.get(PERSISTENT_VOLUME, spec.pv_name)).metadata.uid == pv.metadata.uid
        again = await kube.get(PERSISTENT_VOLUME_CLAIM, spec.pvc_name, spec.namespace)
        assert again.metadata.uid == pvc.metadata.uid

    async def test_terminating_volume_raises_for_retry(self):
        """A volume still held by a Pod after its deletion must not be reused."""
        orch, kube = await _tenant_orch()
        spec = _ceph_spec()
        await orch.ensure_ceph_volume(spec)
        claim = k8s_client.V1PersistentVolumeClaimVolumeSource(claim_name=spec.pvc_name)
        kube.put(
            POD,
            k8s_client.V1Pod(
                metadata=k8s_client.V1ObjectMeta(name="user", namespace=spec.namespace),
                spec=k8s_client.V1PodSpec(
                    containers=[],
                    volumes=[k8s_client.V1Volume(name="v", persistent_volume_claim=claim)],
                ),
            ),
        )
        await orch.delete_ceph_volume(
            spec.namespace,
            pvc_name=spec.pvc_name,
            pv_name=spec.pv_name,
            secret_name=spec.secret_name,
        )
        assert await orch.pvc_exists(spec.namespace, spec.pvc_name)
        with pytest.raises(RuntimeError, match="terminating"):
            await orch.ensure_ceph_volume(spec)


class _RefusingApi:
    """An API client that answers 403 inside a namespace, as the API server does for an account
    bound per namespace, and 404 or 200 for the namespace itself."""

    def __init__(self, *, namespace_exists: bool) -> None:
        self.namespace_exists = namespace_exists

    async def call_api(self, path: str, _method: str, **_kwargs: Any) -> Any:
        if re.fullmatch(r"/api/v1/namespaces/[^/]+", path):
            if self.namespace_exists:
                return {}
            raise ApiException(status=404, reason="Not Found")
        raise ApiException(status=403, reason="Forbidden")


class TestNamespaceThatDoesNotExist:
    """Sweeps reach accounts that never had an instance: their namespace was never created."""

    @staticmethod
    def _kube(monkeypatch: pytest.MonkeyPatch, *, namespace_exists: bool) -> RealKube:
        kube = RealKube(connect_timeout=1, read_timeout=1)
        api = _RefusingApi(namespace_exists=namespace_exists)

        async def client() -> Any:
            return api

        monkeypatch.setattr(kube, "_client", client)
        return kube

    async def test_reads_as_empty_and_absent(self, monkeypatch):
        """Fails when a refusal inside a missing namespace is reported as an error: clean-up
        tasks of an account without a namespace retry without end."""
        kube = self._kube(monkeypatch, namespace_exists=False)
        assert await kube.list(POD, namespace="tenant-none") == []
        assert await kube.get(SECRET, "x", "tenant-none") is None
        await kube.delete(SECRET, "x", "tenant-none")

    async def test_a_refusal_in_a_namespace_that_exists_stays_a_refusal(self, monkeypatch):
        """Fails when missing access is reported as "nothing there": a namespace without its
        binding would look empty and its instances would be judged gone."""
        kube = self._kube(monkeypatch, namespace_exists=True)
        with pytest.raises(KubeError) as raised:
            await kube.list(POD, namespace="tenant-1")
        assert raised.value.status == 403
        with pytest.raises(KubeError):
            await kube.get(SECRET, "x", "tenant-1")


async def test_list_follows_continue_tokens(monkeypatch):
    """A list longer than one page must return every item, not the first page."""
    kube = RealKube(connect_timeout=1, read_timeout=1)
    queries: list[list[tuple[str, str]]] = []

    async def call(method: str, path: str, *, query: Any = None, **_kwargs: Any) -> Any:
        queries.append(list(query))
        first = not any(key == "continue" for key, _value in query)
        return SimpleNamespace(
            items=["a", "b"] if first else ["c"],
            metadata=SimpleNamespace(_continue="tok-1" if first else None),
        )

    monkeypatch.setattr(kube, "_call", call)
    assert await kube.list(POD, labels="x=y") == ["a", "b", "c"]
    assert ("limit", "500") in queries[0] and ("labelSelector", "x=y") in queries[0]
    assert ("continue", "tok-1") in queries[1]


def _pod(
    name: str,
    node_name: str | None,
    *,
    requests: dict[str, str],
    init: dict[str, str] | None = None,
    overhead: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
    phase: str = "Running",
) -> Any:
    """A scheduled Pod with one container (and optionally one init container) of the requests."""

    def container(kind: str, amounts: dict[str, str]) -> Any:
        return k8s_client.V1Container(
            name=kind, resources=k8s_client.V1ResourceRequirements(requests=amounts)
        )

    return k8s_client.V1Pod(
        metadata=k8s_client.V1ObjectMeta(name=name, namespace="kube-system", labels=labels),
        spec=k8s_client.V1PodSpec(
            node_name=node_name,
            containers=[container("main", requests)],
            init_containers=[container("init", init)] if init else None,
            overhead=overhead,
        ),
        status=k8s_client.V1PodStatus(phase=phase),
    )


async def test_cordon_of_a_node_absent_from_the_cluster_succeeds() -> None:
    """A lost node the operator stops selling leaves a task that can never succeed when the 404 is
    raised; other errors still surface."""
    await _bare().set_node_unschedulable("gone", True)

    class Broken(MemoryKube):
        async def patch(self, *args: Any, **kwargs: Any) -> Any:
            raise KubeError(500, "InternalError")

    with pytest.raises(KubeError):
        await Orchestrator(Broken()).set_node_unschedulable("broken", True)


async def test_node_bar_is_one_key_of_the_refusal_list() -> None:
    """Fails when barring or admitting one node rewrites other entries of the refusal list, or
    writes outside the platform namespace: the admission policy would read the wrong names."""
    orch, kube = await _tenant_orch("superdl")
    kube.put(
        CONFIG_MAP,
        k8s_client.V1ConfigMap(
            metadata=k8s_client.V1ObjectMeta(name="superdl-removed-nodes", namespace="superdl"),
            data={"kept-node": "removed", "back-node": "removed"},
        ),
    )
    await orch.set_node_barred("gone-node", True)
    await orch.set_node_barred("back-node", False)
    assert await orch.barred_nodes() == {"kept-node", "gone-node"}
    await orch.set_node_barred("kept-node", False)
    await orch.set_node_barred("gone-node", False)
    assert await orch.barred_nodes() == set()


def _k8s_node(
    name: str,
    labels: dict[str, str],
    *,
    allocatable: dict[str, str] | None = None,
    annotations: dict[str, str] | None = None,
) -> Any:
    return k8s_client.V1Node(
        metadata=k8s_client.V1ObjectMeta(name=name, labels=labels, annotations=annotations),
        spec=k8s_client.V1NodeSpec(unschedulable=False),
        status=k8s_client.V1NodeStatus(
            conditions=[k8s_client.V1NodeCondition(type="Ready", status="True")],
            allocatable=allocatable or {"nvidia.com/gpu": "0"},
            capacity={"cpu": "8", "memory": "16Gi", "ephemeral-storage": "100Gi"},
        ),
    )


class TestListNodesInfra:
    """infra flag and pool label of the node view."""

    @pytest.mark.parametrize(
        ("labels", "expected"),
        [
            ({INFRA_NODE_LABEL: "true"}, True),
            ({"node-role.kubernetes.io/control-plane": "true"}, True),
            ({"node-role.kubernetes.io/master": ""}, True),
            ({"node-role.kubernetes.io/etcd": "true"}, True),
            ({POOL_NODE_LABEL: "hami"}, False),
            ({}, False),
        ],
    )
    def test_node_is_infra(self, labels, expected):
        assert _node_is_infra(labels) is expected

    async def test_list_nodes_reads_every_node_and_only_the_protected_pool_label(self):
        """Every node is listed; only the pool label key in the protected prefix names a pool;
        the infra flag follows the control-plane role / placement labels."""
        orch = _bare()
        for node in (
            _k8s_node("cp-1", {"node-role.kubernetes.io/control-plane": "true"}),
            _k8s_node("gpu-1", {POOL_NODE_LABEL: "hami"}),
            _k8s_node("rogue-1", {"superdl.io/pool": "hami"}),
        ):
            cast(MemoryKube, orch.kube).put(NODE, node)
        out = {n.name: n for n in await orch.list_nodes()}
        assert out["cp-1"].infra is True and out["cp-1"].pool_label == ""
        assert out["gpu-1"].infra is False and out["gpu-1"].pool_label == "hami"
        assert out["rogue-1"].infra is False and out["rogue-1"].pool_label == ""

    async def test_one_node_reads_the_same_alone_as_in_the_list(self):
        """The watch reduces each Node event with node_facts and compares it with the listed
        view: a difference would run the node pass on every heartbeat."""
        orch = _bare()
        node = _k8s_node(
            "gpu-1",
            {POOL_NODE_LABEL: "hami", "nvidia.com/gpu.product": "NVIDIA-GeForce-RTX-4090"},
            annotations={
                "hami.io/node-nvidia-register": "GPU-a,10,24564,100,NVIDIA-NVIDIA GeForce RTX"
                " 4090,0,true:"
            },
        )
        cast(MemoryKube, orch.kube).put(NODE, node)
        [listed] = await orch.list_nodes()
        assert orch.node_facts(node) == listed
        assert listed.gpu_cards

    async def test_list_nodes_reads_pods_only_for_capacity(self):
        """Fails when the plain node view lists Pods: only what a node offers instances needs
        the cluster-wide Pod list."""

        class NoPods(MemoryKube):
            async def list(self, kind: Any, **kwargs: Any) -> Any:
                assert kind != POD, "pods listed without capacity=True"
                return await super().list(kind, **kwargs)

        kube = NoPods()
        kube.put(NODE, _k8s_node("gpu-1", {POOL_NODE_LABEL: "hami"}))
        out = await Orchestrator(kube).list_nodes()
        assert [(n.name, n.tenant_cpu_m) for n in out] == [("gpu-1", 0)]


class TestNodeCapacity:
    """What a node offers instances: its cards by pool, and the kubelet's allocatable minus what
    the platform's own Pods request there."""

    _REGISTER = "hami.io/node-nvidia-register"

    async def _node(self, node: Any, *pods: Any) -> Any:
        orch = _bare()
        kube = cast(MemoryKube, orch.kube)
        kube.put(NODE, node)
        for pod in pods:
            kube.put(POD, pod)
        [out] = await orch.list_nodes(capacity=True)
        return out

    def test_registration_as_json_keeps_healthy_cards(self):
        raw = json.dumps(
            [
                {"id": "GPU-a", "count": 10, "devmem": 24564, "devcore": 100, "health": True},
                {"id": "GPU-b", "count": 10, "devmem": 24564, "devcore": 100, "health": False},
            ]
        )
        assert parse_hami_devices(raw) == (GpuCard("GPU-a", 24564, 10),)

    def test_registration_as_records_keeps_healthy_cards(self):
        raw = (
            "GPU-a,10,24564,100,NVIDIA-RTX 4090,0,true:GPU-b,10,24564,100,NVIDIA-RTX 4090,0,false:"
        )
        assert parse_hami_devices(raw) == (GpuCard("GPU-a", 24564, 10),)

    @pytest.mark.parametrize("raw", [None, "", "not json", "[1, 2]", "{}"])
    def test_unreadable_registration_is_no_cards(self, raw: str | None):
        assert parse_hami_devices(raw) == ()

    async def test_shared_node_sells_its_registered_cards(self):
        """Fails when a shared node counts cards from anything but the HAMi registration: the
        ledger would pin Pods to cards the scheduler does not know."""
        registered = _k8s_node(
            "hami-1",
            {POOL_NODE_LABEL: "hami", "nvidia.com/gpu.count": "8"},
            allocatable={"nvidia.com/gpu": "80"},
            annotations={self._REGISTER: "GPU-a,10,24564,100,NVIDIA,0,true:"},
        )
        out = await self._node(registered)
        assert (out.gpu_total, out.gpu_cards) == (1, (GpuCard("GPU-a", 24564, 10),))
        bare = _k8s_node("hami-2", {POOL_NODE_LABEL: "hami", "nvidia.com/gpu.count": "8"})
        assert (await self._node(bare)).gpu_total == 0

    async def test_dedicated_node_sells_its_passthrough_cards(self):
        node = _k8s_node("kata-1", {POOL_NODE_LABEL: "kata"}, allocatable={"nvidia.com/pgpu": "8"})
        assert (await self._node(node)).gpu_total == 8

    async def test_other_pools_count_discovered_or_advertised_cards(self):
        discovered = _k8s_node(
            "mig-1",
            {POOL_NODE_LABEL: "mig", "nvidia.com/gpu.count": "2"},
            allocatable={"nvidia.com/mig-1g.10gb": "14"},
        )
        out = await self._node(discovered)
        assert (out.gpu_total, out.mig_slices) == (2, {"1g.10gb": 14})
        advertised = _k8s_node("cpu-1", {POOL_NODE_LABEL: "cpu"})
        assert (await self._node(advertised)).gpu_total == 0

    async def test_tenant_budget_is_allocatable_minus_platform_requests(self):
        """Fails when the node's own Pods are sold to instances, or instances are subtracted
        twice (the ledger already counts them)."""
        node = _k8s_node(
            "n1",
            {POOL_NODE_LABEL: "cpu"},
            allocatable={"cpu": "7800m", "memory": "15Gi", "ephemeral-storage": "90Gi"},
        )
        pods = (
            _pod("agent", "n1", requests={"cpu": "300m", "memory": "512Mi"}),
            _pod(
                "csi",
                "n1",
                requests={"cpu": "100m", "memory": "256Mi", "ephemeral-storage": "2Gi"},
                init={"cpu": "1", "memory": "128Mi"},
            ),
            _pod("vm", "n1", requests={"cpu": "200m"}, overhead={"cpu": "250m", "memory": "1Gi"}),
            _pod(
                "tenant",
                "n1",
                requests={"cpu": "4", "memory": "8Gi"},
                labels={"superdl.io/instance": "abc"},
            ),
            _pod("done", "n1", requests={"cpu": "2"}, phase="Succeeded"),
            _pod("elsewhere", "n2", requests={"cpu": "2"}),
            _pod("pending", None, requests={"cpu": "2"}),
        )
        out = await self._node(node, *pods)
        assert out.tenant_cpu_m == 7800 - 300 - 1000 - 450
        assert out.tenant_mem_mi == 15 * 1024 - 512 - 256 - 1024
        assert out.tenant_disk_gi == 88

    def test_pod_requests_take_the_larger_of_containers_and_init(self):
        pod = _pod("p", "n1", requests={"cpu": "500m", "memory": "1Gi"}, init={"cpu": "2"})
        assert pod_requests(pod) == (2000, 1024**3, 0)

    @pytest.mark.parametrize(
        ("quantity", "millis"), [("4", 4000), ("0.5", 500), ("3920m", 3920), (None, 0), ("x", 0)]
    )
    def test_cpu_millis(self, quantity: str | None, millis: int):
        assert cpu_millis(quantity) == millis

    def test_allocation_annotation_lists_each_card_once(self):
        raw = "GPU-a,NVIDIA,8192,50:GPU-b,NVIDIA,8192,50:;GPU-a,NVIDIA,1024,10:;"
        assert parse_hami_allocation(raw) == ("GPU-a", "GPU-b")
        assert parse_hami_allocation(None) == ()

    def test_gfd_version_full_label(self):
        labels = {
            "nvidia.com/cuda.driver-version.full": "610.57.04",
            "nvidia.com/cuda.runtime-version.full": "13.3",
        }
        assert Orchestrator._gfd_version(labels, "driver") == "610.57.04"
        assert Orchestrator._gfd_version(labels, "runtime") == "13.3"

    def test_gfd_version_composed_from_parts(self):
        """When GFD only publishes major/minor(/revision) the full version is reassembled without
        empty segments."""
        labels = {
            "nvidia.com/cuda.driver-version.major": "610",
            "nvidia.com/cuda.driver-version.minor": "57",
            "nvidia.com/cuda.runtime-version.major": "13",
            "nvidia.com/cuda.runtime-version.minor": "3",
        }
        assert Orchestrator._gfd_version(labels, "driver") == "610.57"
        assert Orchestrator._gfd_version(labels, "runtime") == "13.3"
        assert Orchestrator._gfd_version({}, "driver") == ""

    def test_mig_slices_are_read_per_profile(self):
        limits = {"nvidia.com/mig-1g.10gb": "2", "nvidia.com/mig-3g.40gb": "0", "cpu": "8"}
        assert Orchestrator._mig_amounts(limits) == {"1g.10gb": 2}
        assert Orchestrator._mig_amounts(None) == {}


def _spec() -> InstancePodSpec:
    return InstancePodSpec(
        namespace="tenant-1",
        name="inst-1",
        image="img:1",
        gpu_resources={},
        runtime_class=None,
        host_users=True,
        vcpu=1,
        mem_gb=1,
        system_disk_pvc="inst-1-root",
        jupyter_host="x.app.example.com",
    )


class TestMappedPortObjects:
    """One NodePort Service and one policy per instance; the API server picks the node ports."""

    async def _ports(self, kube: MemoryKube) -> dict[int, int]:
        service = await kube.get(SERVICE, "inst-1", "tenant-1")
        return {p.port: p.node_port for p in service.spec.ports}

    async def test_the_api_server_allocates_and_the_answer_is_returned(self):
        orch, kube = await _tenant_orch()
        got = await orch.apply_instance_ports("tenant-1", "inst-1", {22: None, 8080: None})
        assert set(got) == {22, 8080} and len(set(got.values())) == 2
        assert await self._ports(kube) == got
        policy = await kube.get(CILIUM_NETWORK_POLICY, "inst-1", "tenant-1")
        assert [p["port"] for p in policy["spec"]["ingress"][0]["toPorts"][0]["ports"]] == [
            "22",
            "8080",
        ]

    async def test_a_held_node_port_is_kept_and_a_new_port_gets_its_own(self):
        """An apply moves the node port of a port that stays mapped."""
        orch, kube = await _tenant_orch()
        got = await orch.apply_instance_ports("tenant-1", "inst-1", {22: 31001, 8080: None})
        assert got[22] == 31001 and got[8080] != 31001
        again = await orch.apply_instance_ports("tenant-1", "inst-1", {22: 31001, 8080: got[8080]})
        assert again == got == await self._ports(kube)

    async def test_a_node_port_another_object_holds_is_replaced(self):
        orch, kube = await _tenant_orch()
        kube.put(
            SERVICE,
            k8s_client.V1Service(
                metadata=k8s_client.V1ObjectMeta(name="other", namespace="tenant-1"),
                spec=k8s_client.V1ServiceSpec(
                    type="NodePort", ports=[k8s_client.V1ServicePort(port=80, node_port=31001)]
                ),
            ),
        )
        got = await orch.apply_instance_ports("tenant-1", "inst-1", {22: 31001})
        assert got[22] != 31001 and await self._ports(kube) == got

    async def test_no_port_leaves_no_object(self):
        orch, kube = await _tenant_orch()
        await orch.apply_instance_ports("tenant-1", "inst-1", {22: None})
        assert await orch.apply_instance_ports("tenant-1", "inst-1", {}) == {}
        assert await kube.get(SERVICE, "inst-1", "tenant-1") is None
        assert await kube.get(CILIUM_NETWORK_POLICY, "inst-1", "tenant-1") is None


class TestTenantNamespace:
    """A tenant namespace is applied whole: quota, default limits, role binding, policy."""

    async def test_baseline_is_applied_once_and_again_when_it_changes(self, monkeypatch):
        """A namespace already at the current baseline costs one read; a changed baseline (new
        quota, new policy) reaches every existing namespace on its next use."""
        from app.core.k8s import orchestrator as orchestrator_mod

        orch, kube = await _tenant_orch()
        await orch.ensure_namespace("tenant-1")
        hard = (await kube.get(RESOURCE_QUOTA, "tenant-quota", "tenant-1")).spec.hard
        assert "requests.cpu" in hard and "limits.ephemeral-storage" in hard
        applied: list[str] = []
        original = kube.apply

        async def recording(kind: Any, obj: Any) -> Any:
            applied.append(kind.kind)
            return await original(kind, obj)

        monkeypatch.setattr(kube, "apply", recording)
        await orch.ensure_namespace("tenant-1")
        assert applied == []
        monkeypatch.setitem(orchestrator_mod.TENANT_QUOTA, "pods", "7")
        await orch.ensure_namespace("tenant-1")
        assert "ResourceQuota" in applied
        assert (await kube.get(RESOURCE_QUOTA, "tenant-quota", "tenant-1")).spec.hard["pods"] == "7"

    async def test_the_allowed_destinations_of_the_deployment_reach_the_policy(self, monkeypatch):
        """Without the setting in the written policy, instances lose the deployment's package
        mirror; a namespace written before the setting changed takes it on its next use."""
        orch, kube = await _tenant_orch()
        await orch.ensure_namespace("tenant-1")
        before = await kube.get(CILIUM_NETWORK_POLICY, "tenant-default", "tenant-1")
        assert all("toCIDR" not in rule for rule in before["spec"]["egress"])
        monkeypatch.setattr(orch.settings, "tenant_egress_allow", "10.0.0.5:80")
        await orch.ensure_namespace("tenant-1")
        after = await kube.get(CILIUM_NETWORK_POLICY, "tenant-default", "tenant-1")
        assert after["spec"]["egress"][-1] == {
            "toCIDR": ["10.0.0.5/32"],
            "toPorts": [{"ports": [{"port": "80", "protocol": "TCP"}]}],
        }

    async def test_role_binding_points_at_the_cluster_role_only(self):
        """The worker's access to a tenant namespace is one RoleBinding → ClusterRole
        superdl-tenant; no Role is written."""
        orch, kube = await _tenant_orch("tenant-a")
        await orch.ensure_namespace("tenant-a")
        binding = await kube.get(ROLE_BINDING, TENANT_ROLE_BINDING, "tenant-a")
        assert (binding.role_ref.kind, binding.role_ref.name) == (
            "ClusterRole",
            TENANT_CLUSTER_ROLE,
        )
        assert [(s.name, s.namespace) for s in binding.subjects] == [
            (CLUSTER_WORKER_SA, orch.settings.k8s_platform_namespace)
        ]
        assert kube.objects(ROLE) == []

    async def test_a_new_namespace_is_bound_before_anything_is_written_inside(self, monkeypatch):
        """The worker holds no verb inside a namespace until its binding exists: writing the
        policy or the quota first fails the first instance of every account with 403."""
        orch = Orchestrator(MemoryKube())
        kube = cast(MemoryKube, orch.kube)
        writes: list[tuple[str, str]] = []
        for verb in ("create", "apply"):
            original = getattr(kube, verb)

            def recording(original: Any = original, verb: str = verb) -> Any:
                async def call(kind: Any, obj: Any) -> Any:
                    writes.append((verb, kind.kind))
                    return await original(kind, obj)

                return call

            monkeypatch.setattr(kube, verb, recording())
        await orch.ensure_namespace("tenant-new")
        assert writes[:2] == [("create", "Namespace"), ("create", "RoleBinding")]
        assert writes[-1] == ("apply", "Namespace")
        assert {kind for _verb, kind in writes[2:-1]} == {
            "CiliumNetworkPolicy",
            "ResourceQuota",
            "LimitRange",
        }

    async def test_writes_wait_until_the_new_binding_is_in_force(self, monkeypatch):
        """The API server refuses for a moment after the binding is written; that refusal is
        waited out, any other error is raised."""
        from app.core.k8s import orchestrator as orchestrator_mod

        monkeypatch.setattr(orchestrator_mod, "BINDING_SETTLE_SECONDS", (0, 0))
        orch = Orchestrator(MemoryKube())
        kube = cast(MemoryKube, orch.kube)
        original = kube.apply
        refusals = {"left": 2}

        async def settling(kind: Any, obj: Any) -> Any:
            if refusals["left"]:
                refusals["left"] -= 1
                raise KubeError(403, "Forbidden", "not yet")
            return await original(kind, obj)

        monkeypatch.setattr(kube, "apply", settling)
        await orch.ensure_namespace("tenant-new")
        assert await kube.get(RESOURCE_QUOTA, "tenant-quota", "tenant-new") is not None

        async def broken(_kind: Any, _obj: Any) -> Any:
            raise KubeError(500, "InternalError", "boom")

        monkeypatch.setattr(kube, "apply", broken)
        with pytest.raises(KubeError, match="boom"):
            await orch.ensure_namespace("tenant-other")

    async def test_existing_namespaces_take_a_changed_baseline(self, monkeypatch):
        """Fails when a new binding, policy or quota only reaches namespaces created afterwards:
        after an upgrade the worker has no access inside the namespaces that already exist."""
        from app.core.k8s import orchestrator as orchestrator_mod

        orch = Orchestrator(MemoryKube())
        kube = cast(MemoryKube, orch.kube)
        await orch.ensure_namespace("tenant-1")
        managed = {"superdl.io/managed": "true"}
        kube.put(
            NAMESPACE,
            k8s_client.V1Namespace(
                metadata=k8s_client.V1ObjectMeta(name="tenant-old", labels=managed)
            ),
        )
        kube.put(
            NAMESPACE,
            k8s_client.V1Namespace(
                metadata=k8s_client.V1ObjectMeta(name="other-team", labels=managed)
            ),
        )
        assert await orch.converge_tenant_namespaces() == 1
        assert await kube.get(ROLE_BINDING, TENANT_ROLE_BINDING, "tenant-old") is not None
        assert await kube.get(ROLE_BINDING, TENANT_ROLE_BINDING, "other-team") is None
        assert await orch.converge_tenant_namespaces() == 0

        monkeypatch.setitem(orchestrator_mod.TENANT_QUOTA, "pods", "7")
        assert await orch.converge_tenant_namespaces() == 2
        for namespace in ("tenant-1", "tenant-old"):
            quota = await kube.get(RESOURCE_QUOTA, "tenant-quota", namespace)
            assert quota.spec.hard["pods"] == "7"


class TestServiceWorkloadObjects:
    """Object specs of service instances (workload_type='service')."""

    def _dev(self, **over: Any) -> InstancePodSpec:
        base: dict[str, Any] = {
            "namespace": "tenant-1",
            "name": "inst-1",
            "image": "img",
            "gpu_resources": {},
            "runtime_class": None,
            "host_users": True,
            "vcpu": 1,
            "mem_gb": 1,
            "system_disk_pvc": "inst-1-root",
            "jupyter_host": "inst-1.app.example.com",
        }
        base.update(over)
        return InstancePodSpec(**base)

    def _svc(self, **over: Any) -> InstancePodSpec:
        svc: dict[str, Any] = {
            "restart_policy": "Always",
            "service_port": 8000,
            "service_host": "svc-abc123.svc.example.com",
            "with_ssh": False,
        }
        svc.update(over)
        return self._dev(**svc)

    def test_dev_route_targets_jupyter_listener(self):
        body = _bare()._httproute_body(self._dev())
        parent = body["spec"]["parentRefs"][0]
        assert parent["sectionName"] == "app-https"
        assert body["spec"]["hostnames"] == ["inst-1.app.example.com"]
        assert body["spec"]["rules"][0]["backendRefs"] == [{"name": "inst-1-jupyter", "port": 8888}]

    def test_service_route_targets_svc_listener(self):
        """The HTTPRoute attaches to the listener with extAuth."""
        body = _bare()._httproute_body(self._svc())
        parent = body["spec"]["parentRefs"][0]
        assert parent["sectionName"] == "svc-https"
        assert body["spec"]["hostnames"] == ["svc-abc123.svc.example.com"]
        assert body["spec"]["rules"][0]["backendRefs"] == [{"name": "inst-1-svc", "port": 8000}]

    def test_service_route_without_host_refuses(self):
        """service_port set but service_host empty: creation fails, no HTTPRoute without a
        hostname."""
        with pytest.raises(RuntimeError, match="service_host"):
            _bare()._httproute_body(self._svc(service_host=None))

    async def _services(self, spec: InstancePodSpec) -> dict[str, Any]:
        orch, kube = await _tenant_orch()
        await orch.create_instance(spec)
        return {s.metadata.name: s for s in await kube.list(SERVICE, namespace="tenant-1")}

    async def test_dev_builds_the_jupyter_service(self):
        created = await self._services(self._dev())
        assert set(created) == {"inst-1-jupyter"}
        assert created["inst-1-jupyter"].spec.type == "ClusterIP"

    async def test_service_builds_only_the_endpoint_service(self):
        created = await self._services(self._svc())
        assert set(created) == {"inst-1-svc"}
        assert created["inst-1-svc"].spec.type == "ClusterIP"
        assert created["inst-1-svc"].spec.ports[0].port == 8000

    def _pod(self, spec: InstancePodSpec) -> Any:
        return build_instance_pod(spec)

    def test_dev_pod_restart_never_no_probes(self):
        pod = self._pod(self._dev())
        assert pod.spec.restart_policy == "Never"
        c = pod.spec.containers[0]
        assert c.command is None and c.args is None
        assert c.startup_probe is None and c.readiness_probe is None
        assert {p.name for p in c.ports} == {"ssh", "jupyter"}

    def test_service_pod_restart_always_and_command(self):
        """The service Pod uses the Always restart policy and the configured command."""
        pod = self._pod(
            self._svc(command=("python",), args=("-m", "vllm.entrypoints.openai.api_server"))
        )
        assert pod.spec.restart_policy == "Always"
        c = pod.spec.containers[0]
        assert c.command == ["python"]
        assert c.args == ["-m", "vllm.entrypoints.openai.api_server"]
        assert {p.name for p in c.ports} == {"svc"}

    def test_health_path_yields_startup_and_readiness(self):
        """The startupProbe failureThreshold is far above the readiness one."""
        c = self._pod(self._svc(health_path="/health")).spec.containers[0]
        assert c.startup_probe.http_get.path == "/health"
        assert c.startup_probe.http_get.port == 8000
        assert c.readiness_probe.http_get.path == "/health"
        assert c.startup_probe.failure_threshold > c.readiness_probe.failure_threshold
        assert c.startup_probe.failure_threshold * c.startup_probe.period_seconds >= 600

    def test_no_health_path_yields_no_probes(self):
        c = self._pod(self._svc()).spec.containers[0]
        assert c.startup_probe is None and c.readiness_probe is None


class TestDataDiskMount:
    """The instance Pod mounts each data-disk PVC directly at its mount point, without subPath,
    and keeps hostUsers=false."""

    def _pod_with_disk(self) -> Any:
        from app.core.k8s.orchestrator import build_instance_pod

        spec = InstancePodSpec(
            **{
                **_spec().__dict__,
                "extra_mounts": (PodVolumeMount("disk-" + "a" * 32, "/data"),),
                "host_users": False,
            }
        )
        return build_instance_pod(spec)

    def test_mounts_own_pvc_without_subpath(self):
        pod = self._pod_with_disk()
        pod_spec = cast(Any, pod).spec
        vol = next(v for v in pod_spec.volumes if v.name == "mount-0")
        assert vol.persistent_volume_claim.claim_name == "disk-" + "a" * 32
        mount = next(m for m in pod_spec.containers[0].volume_mounts if m.name == "mount-0")
        assert mount.mount_path == "/data"
        assert mount.sub_path is None

    def test_keeps_tenant_baseline(self):
        pod_spec = cast(Any, self._pod_with_disk()).spec
        assert pod_spec.host_users is False
        assert pod_spec.automount_service_account_token is False

    def test_no_data_disk_means_no_volume(self):
        from app.core.k8s.orchestrator import build_instance_pod

        pod_spec = cast(Any, build_instance_pod(_spec())).spec
        assert [v.name for v in pod_spec.volumes] == ["system-disk", "shm"]

    def test_system_disk_is_root_and_extra_mounts_keep_their_access(self):
        from app.core.k8s.orchestrator import build_instance_pod

        spec = InstancePodSpec(
            **{
                **_spec().__dict__,
                "extra_mounts": (PodVolumeMount("orgmount-x", "/mnt/datasets", read_only=True),),
            }
        )
        pod_spec = cast(Any, build_instance_pod(spec)).spec
        claims = {v.name: v.persistent_volume_claim for v in pod_spec.volumes}
        assert claims["system-disk"].claim_name == "inst-1-root"
        assert claims["mount-0"].claim_name == "orgmount-x"
        assert claims["mount-0"].read_only is True
        mounts = {m.name: m for m in pod_spec.containers[0].volume_mounts}
        assert mounts["system-disk"].mount_path == "/root"
        assert (mounts["mount-0"].mount_path, mounts["mount-0"].read_only) == (
            "/mnt/datasets",
            True,
        )


class TestInstancePodPrivileges:
    """What the workspace container may do, by isolation tier."""

    @staticmethod
    def _workspace(**over: Any) -> Any:
        from app.core.k8s.orchestrator import build_instance_pod

        pod = build_instance_pod(InstancePodSpec(**{**_spec().__dict__, **over}))
        return cast(Any, pod).spec.containers[0]

    def test_shared_kernel_workspace_gets_the_default_set_and_nothing_wider(self):
        """Fails when a shared-kernel instance loses root's everyday abilities (apt, chown,
        ping, debuggers) or gains one that opens mount / netfilter / bpf on the shared kernel."""
        sc = self._workspace(host_users=False).security_context
        assert sc.privileged is None
        assert sc.capabilities.drop == ["ALL"]
        assert sc.capabilities.add == list(TENANT_CAPABILITIES)
        assert {"CHOWN", "DAC_OVERRIDE", "FOWNER", "NET_RAW", "SYS_PTRACE"} <= set(
            TENANT_CAPABILITIES
        )
        assert not set(TENANT_CAPABILITIES) & {
            "SYS_ADMIN",
            "NET_ADMIN",
            "BPF",
            "PERFMON",
            "SYS_MODULE",
            "SYS_RAWIO",
            "DAC_READ_SEARCH",
        }
        assert sc.seccomp_profile.type == "RuntimeDefault"
        assert sc.allow_privilege_escalation is None

    def test_kata_workspace_is_privileged_inside_its_vm(self):
        """Fails when a dedicated instance gets less than the rights of a full virtual machine
        (no mounts, no network setup, no nested containers)."""
        sc = self._workspace(runtime_class=KATA_RUNTIME_CLASS).security_context
        assert sc.privileged is True
        assert sc.capabilities is None and sc.allow_privilege_escalation is None

    def test_a_shared_kernel_pod_is_never_privileged(self):
        """Fails when a runc Pod turns privileged: privileged there is host root."""
        for runtime_class in (None, "nvidia"):
            sc = self._workspace(runtime_class=runtime_class).security_context
            assert sc.privileged is None
            assert sc.capabilities.drop == ["ALL"]

    def test_shared_memory_is_sized_to_the_instance_memory(self):
        """Fails when /dev/shm falls back to the runtime's 64 MiB (DataLoader workers and NCCL
        die) or is no longer bounded by the instance memory."""
        from app.core.k8s.orchestrator import build_instance_pod

        pod_spec = cast(
            Any, build_instance_pod(InstancePodSpec(**{**_spec().__dict__, "mem_gb": 48}))
        ).spec
        shm = next(v for v in pod_spec.volumes if v.name == "shm")
        assert (shm.empty_dir.medium, shm.empty_dir.size_limit) == ("Memory", "48Gi")
        mount = next(m for m in pod_spec.containers[0].volume_mounts if m.name == "shm")
        assert mount.mount_path == "/dev/shm"

    def test_a_pod_without_gpus_hides_every_card_from_its_image(self):
        """Fails when a custom image that sets NVIDIA_VISIBLE_DEVICES=all sees the node's cards
        from an instance that rents none (nodes whose default runtime is the NVIDIA one)."""

        def nvidia_env(**over: Any) -> dict[str, str]:
            return {
                e.name: e.value for e in self._workspace(**over).env if e.name.startswith("NVIDIA_")
            }

        assert nvidia_env() == {"NVIDIA_VISIBLE_DEVICES": "void"}
        assert nvidia_env(gpu_resources={"nvidia.com/gpu": "1"}) == {}

    def test_admission_policy_holds_the_same_capability_list(self):
        """Fails when the Pod builder and the tenant Pod baseline policy disagree: every instance
        is refused at admission, or the policy admits more than the platform ever sets."""
        path = (
            Path(__file__).resolve().parents[3]
            / "deploy/cluster/admission/tenant-restrictions.yaml"
        )
        policy = next(
            d
            for d in yaml.safe_load_all(path.read_text(encoding="utf-8"))
            if d["kind"] == "ValidatingAdmissionPolicy"
            and d["metadata"]["name"] == "superdl-tenant-pod-baseline"
        )
        rules = "\n".join(v["expression"] for v in policy["spec"]["validations"])
        (allowed,) = re.findall(r"capabilities\.add\.all\(a, a in \[([^\]]+)\]\)", rules)
        assert re.findall(r"'([A-Z_]+)'", allowed) == list(TENANT_CAPABILITIES)


class TestKataRuntimeBinding:
    """The dedicated tier dispatches only to a Kata RuntimeClass that runs the Kata handler."""

    @pytest.mark.parametrize(
        ("rows", "bound"),
        [
            ([RuntimeClassRow(KATA_RUNTIME_CLASS, KATA_RUNTIME_CLASS)], True),
            ([RuntimeClassRow(KATA_RUNTIME_CLASS, "runc")], False),
            ([RuntimeClassRow(KATA_RUNTIME_CLASS, "")], False),
            ([RuntimeClassRow("nvidia", KATA_RUNTIME_CLASS)], False),
            ([], False),
        ],
    )
    def test_a_class_bound_to_another_handler_closes_the_gate(
        self, rows: list[RuntimeClassRow], bound: bool
    ):
        """Fails when a RuntimeClass of the Kata name that runs runc passes for the VM tier:
        dedicated instances would share the node kernel, privileged ones as host root."""
        assert kata_runtime_bound(rows) is bound
        facts = kata_runtimeclass_facts(rows, WorkloadRow("kata-deploy", ready=1, desired=1), [])
        assert (facts.state == "down") is (not bound)


class TestInstancePodPlacement:
    """A placed Pod is bound to its node by a required node affinity on the node's name."""

    def test_placed_pod_requires_its_node(self):
        """Fails when the Pod may be scheduled anywhere but the node the ledger charged."""
        from app.core.k8s.orchestrator import build_instance_pod

        spec = InstancePodSpec(**{**_spec().__dict__, "node_name": "gpu-7"})
        pod_spec = cast(Any, build_instance_pod(spec)).spec
        affinity = pod_spec.affinity.node_affinity
        [term] = affinity.required_during_scheduling_ignored_during_execution.node_selector_terms
        [field] = term.match_fields
        assert (field.key, field.operator, field.values) == ("metadata.name", "In", ["gpu-7"])
        assert pod_spec.node_name is None
        assert pod_spec.node_selector == (_spec().node_selector or None)

    def test_unplaced_spec_carries_no_affinity(self):
        from app.core.k8s.orchestrator import build_instance_pod

        assert cast(Any, build_instance_pod(_spec())).spec.affinity is None


class TestInstancePodBandwidth:
    """Bandwidth annotations follow spec.annotations into the Pod."""

    def test_annotations_reach_pod_metadata(self):
        from app.core.k8s.orchestrator import build_instance_pod

        spec = _spec()
        spec = InstancePodSpec(
            **{**spec.__dict__, "annotations": {"kubernetes.io/egress-bandwidth": "200M"}}
        )
        pod = cast(Any, build_instance_pod(spec))
        assert pod.metadata.annotations["kubernetes.io/egress-bandwidth"] == "200M"
        assert pod.spec.host_users is None
