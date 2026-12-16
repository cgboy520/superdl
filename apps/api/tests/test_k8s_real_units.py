"""RealOrchestrator object specs, resource conversion and conflict handling."""

# pyright: reportPrivateUsage=false

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml
from kubernetes import client as k8s_client

from app.core.k8s.base import (
    GPU_DEPLOY_DEVICE_PLUGIN_LABEL,
    INFRA_NODE_LABEL,
    KATA_RUNTIME_CLASS,
    NETGW_NAMESPACE,
    NETGW_TENANT_LABEL,
    POOL_NODE_LABEL,
    TENANT_CAPABILITIES,
    CephVolumeSpec,
    InstancePodSpec,
    NodePortTaken,
    PodVolumeMount,
)
from app.core.k8s.health import (
    RuntimeClassRow,
    WorkloadRow,
    kata_runtime_bound,
    kata_runtimeclass_facts,
)
from app.core.k8s.real import (
    EGRESS_BLOCKED_TCP_PORTS,
    GATEWAY_DATAPLANE_NAMESPACE,
    PRIVATE_CIDRS,
    RealOrchestrator,
    _node_is_infra,
    build_ceph_pv,
    build_ceph_pvc,
    build_ceph_secret,
)


def _bare() -> RealOrchestrator:
    """A RealOrchestrator without running __init__."""
    return RealOrchestrator.__new__(RealOrchestrator)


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
        assert RealOrchestrator._qty_to_bytes(q) == expected


class TestEgressPortRanges:
    """The TCP allowed range covers exactly 1-65535 minus the blocklist."""

    def test_ranges(self):
        from app.core.k8s.real import _allowed_tcp_port_ranges

        covered: set[int] = set()
        for p in _allowed_tcp_port_ranges():
            assert p.protocol == "TCP"
            lo, hi = cast(int, p.port), cast(int, p.end_port or p.port)
            assert lo <= hi
            covered.update(range(lo, hi + 1))
        assert covered == set(range(1, 65536)) - set(EGRESS_BLOCKED_TCP_PORTS)


class TestTenantNetpol:
    """Ingress and egress rules of the tenant NetworkPolicy."""

    @staticmethod
    def _orch(pod_cidr: str = "10.42.0.0/16") -> RealOrchestrator:
        orch = _bare()
        orch.settings = cast(Any, SimpleNamespace(tenant_pod_cidr=pod_cidr))
        return orch

    def test_structure(self):
        policy = self._orch()._tenant_netpol("tenant-x")
        spec: Any = policy.spec
        assert set(spec.policy_types) == {"Ingress", "Egress"}

        assert len(spec.ingress) == 4
        gateway, ssh, netgw_in = spec.ingress[:3]
        assert gateway.ports is None
        assert gateway._from[0].pod_selector is None
        assert gateway._from[0].namespace_selector.match_labels == {
            "kubernetes.io/metadata.name": GATEWAY_DATAPLANE_NAMESPACE
        }
        assert [(p.protocol, p.port) for p in ssh.ports] == [("TCP", 22)]
        assert len(ssh._from) == 1
        assert ssh._from[0].ip_block.cidr == "0.0.0.0/0"
        assert ssh._from[0].ip_block._except == ["10.42.0.0/16"]

        assert len(spec.egress) == 5
        dns = spec.egress[0].to[0]
        assert dns.namespace_selector.match_labels == {"kubernetes.io/metadata.name": "kube-system"}
        assert dns.pod_selector.match_labels == {"k8s-app": "kube-dns"}
        for rule in spec.egress[1:3]:
            ip_block = rule.to[0].ip_block
            assert ip_block.cidr == "0.0.0.0/0"
            assert set(ip_block._except) == set(PRIVATE_CIDRS)
        udp_ports = spec.egress[2].ports
        assert [(p.protocol, p.port, p.end_port) for p in udp_ports] == [("UDP", 1, 65535)]
        netgw_out = spec.egress[3]
        for peer in (netgw_in._from[0], netgw_out.to[0]):
            assert peer.namespace_selector.match_labels == {
                "kubernetes.io/metadata.name": NETGW_NAMESPACE
            }
            assert peer.pod_selector.match_labels == {NETGW_TENANT_LABEL: "tenant-x"}
        assert netgw_in.ports is None and netgw_out.ports is None

    def test_one_account_instances_reach_each_other_and_nobody_else(self):
        """Fails when instances of one account cannot talk on every port (multi-node training),
        or when the rule reaches beyond the namespace: a peer with a namespace selector would
        open the account to other tenants."""
        spec: Any = self._orch()._tenant_netpol("tenant-x").spec
        for rule, peers in (
            (spec.ingress[3], spec.ingress[3]._from),
            (spec.egress[4], spec.egress[4].to),
        ):
            assert rule.ports is None
            (peer,) = peers
            assert peer.namespace_selector is None and peer.ip_block is None
            assert peer.pod_selector.match_labels is None
            assert peer.pod_selector.match_expressions is None

    def test_ssh_ingress_except_is_pod_cidr_only(self):
        """Only the Pod range is excluded, not the whole private space."""
        spec: Any = self._orch("10.244.0.0/16")._tenant_netpol("tenant-x").spec
        ssh = spec.ingress[1]
        ip_block: Any = ssh._from[0].ip_block
        assert ip_block._except == ["10.244.0.0/16"]
        assert not set(PRIVATE_CIDRS) <= set(ip_block._except)

    def test_empty_pod_cidr_emits_no_except(self):
        """Empty config: the except field is absent entirely, not []."""
        spec: Any = self._orch("")._tenant_netpol("tenant-x").spec
        ssh = spec.ingress[1]
        assert ssh._from[0].ip_block._except is None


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
            ssh_node_port=31234,
            jupyter_host="inst-1.app.example.com",
            secret_env={"JUPYTER_TOKEN": "plain-token-1"},
        )

    def test_secret_created_and_pod_references_it(self):
        orch = _bare()
        created: dict[str, Any] = {}

        class Core:
            def create_namespaced_secret(self, ns: str, secret: Any) -> None:
                created["secret"] = secret

            def create_namespaced_pod(self, ns: str, pod: Any) -> None:
                created["pod"] = pod

        orch.core = cast(Any, Core())
        spec = self._spec()
        orch._ensure_instance_secret_sync(spec)
        assert created["secret"].metadata.name == "jupyter-inst-1"
        assert created["secret"].string_data == {"JUPYTER_TOKEN": "plain-token-1"}
        assert created["secret"].metadata.labels["superdl.io/managed"] == "true"

        orch._create_pod_sync(spec)
        env = created["pod"].spec.containers[0].env
        token_env = next(e for e in env if e.name == "JUPYTER_TOKEN")
        assert token_env.value is None
        assert token_env.value_from.secret_key_ref.name == "jupyter-inst-1"
        assert token_env.value_from.secret_key_ref.key == "JUPYTER_TOKEN"

    def test_existing_secret_is_patched_not_duplicated(self):
        """Idempotent replay: an existing object is patched into shape."""
        orch = _bare()
        calls: list[str] = []
        body_holder: dict[str, Any] = {}

        class Core:
            def create_namespaced_secret(self, ns: str, secret: Any) -> None:
                calls.append("create")
                raise k8s_client.ApiException(status=409)

            def patch_namespaced_secret(self, name: str, ns: str, body: Any) -> None:
                calls.append("patch")
                body_holder.update(body)

        orch.core = cast(Any, Core())
        orch._ensure_instance_secret_sync(self._spec())
        assert calls == ["create", "patch"]
        assert body_holder["stringData"] == {"JUPYTER_TOKEN": "plain-token-1"}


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

    def _orch(self, *, pv: Any = None, pvc: Any = None) -> tuple[Any, list[str]]:
        orch = _bare()
        calls: list[str] = []

        def read_or_404(obj: Any) -> Any:
            if obj is None:
                raise k8s_client.ApiException(status=404)
            return obj

        orch.core = cast(
            Any,
            SimpleNamespace(
                create_namespaced_secret=lambda ns, body: calls.append("create-secret"),
                patch_namespaced_secret=lambda name, ns, body: calls.append("patch-secret"),
                read_persistent_volume=lambda name: read_or_404(pv),
                create_persistent_volume=lambda body: calls.append("create-pv"),
                read_namespaced_persistent_volume_claim=lambda name, ns: read_or_404(pvc),
                create_namespaced_persistent_volume_claim=lambda ns, body: calls.append(
                    "create-pvc"
                ),
            ),
        )
        return orch, calls

    def test_creates_every_object_when_absent(self):
        orch, calls = self._orch()
        orch._ensure_ceph_volume_sync(_ceph_spec())
        assert calls == ["create-secret", "create-pv", "create-pvc"]

    def test_existing_objects_are_kept(self):
        alive = SimpleNamespace(metadata=SimpleNamespace(deletion_timestamp=None))
        orch, calls = self._orch(pv=alive, pvc=alive)
        orch._ensure_ceph_volume_sync(_ceph_spec())
        assert calls == ["create-secret"]

    def test_terminating_pv_raises_for_retry(self):
        dying = SimpleNamespace(metadata=SimpleNamespace(deletion_timestamp="2026-11-09T00:00:00Z"))
        orch, _calls = self._orch(pv=dying)
        with pytest.raises(RuntimeError, match="terminating"):
            orch._ensure_ceph_volume_sync(_ceph_spec())


def _page(items: list[Any], cont: str | None = None) -> Any:
    return SimpleNamespace(items=items, metadata=SimpleNamespace(_continue=cont))


class TestListAll:
    def test_pagination_collects_all_pages(self):
        calls: list[dict] = []

        def list_fn(**kwargs: Any) -> Any:
            calls.append(kwargs)
            if "_continue" not in kwargs:
                return _page(["a", "b"], cont="tok-1")
            return _page(["c"])

        out = RealOrchestrator._list_all(list_fn, label_selector="x=y")
        assert out == ["a", "b", "c"]
        assert calls[0]["limit"] == 500 and calls[0]["label_selector"] == "x=y"
        assert calls[1]["_continue"] == "tok-1"


def _pod(
    *,
    pool: str | None,
    node_name: str | None,
    gpu: int,
    cores: int | None = None,
    extra: dict[str, str] | None = None,
) -> Any:
    limits = {"nvidia.com/gpu": str(gpu), **(extra or {})}
    if cores is not None:
        limits["nvidia.com/gpucores"] = str(cores)
    return SimpleNamespace(
        spec=SimpleNamespace(
            node_selector=({POOL_NODE_LABEL: pool} if pool else None),
            node_name=node_name,
            containers=[SimpleNamespace(resources=SimpleNamespace(limits=limits))],
        )
    )


def test_cordon_of_a_node_absent_from_the_cluster_succeeds() -> None:
    """A lost node the operator stops selling leaves a task that can never succeed when the 404 is
    raised; other errors still surface."""
    orch = _bare()

    def patch_node(name: str, body: Any) -> None:
        raise k8s_client.ApiException(status=404 if name == "gone" else 500)

    orch.core = cast(Any, SimpleNamespace(patch_node=patch_node))
    orch._set_node_unschedulable_sync("gone", True)
    with pytest.raises(k8s_client.ApiException):
        orch._set_node_unschedulable_sync("broken", True)


async def test_node_bar_is_one_key_of_the_refusal_list() -> None:
    """Fails when barring or admitting one node rewrites other entries of the refusal list, or
    writes outside the platform namespace: the admission policy would read the wrong names."""
    orch = RealOrchestrator.__new__(RealOrchestrator)
    orch.settings = cast(Any, SimpleNamespace(k8s_platform_namespace="superdl"))
    patches: list[tuple[str, str, Any]] = []
    stored = SimpleNamespace(data={"gone-node": "removed"})
    orch.core = cast(
        Any,
        SimpleNamespace(
            patch_namespaced_config_map=lambda name, ns, body: patches.append((name, ns, body)),
            read_namespaced_config_map=lambda name, ns: stored,
        ),
    )

    async def run(fn: Any, *args: Any) -> Any:
        return fn(*args)

    orch._run = cast(Any, run)
    await orch.set_node_barred("gone-node", True)
    await orch.set_node_barred("back-node", False)
    assert patches == [
        ("superdl-removed-nodes", "superdl", {"data": {"gone-node": "removed"}}),
        ("superdl-removed-nodes", "superdl", {"data": {"back-node": None}}),
    ]
    assert await orch.barred_nodes() == {"gone-node"}
    stored.data = None
    assert await orch.barred_nodes() == set()


def _orch_with(pods: list[Any]) -> RealOrchestrator:
    """A bare RealOrchestrator with a CoreStub attached."""
    orch = _bare()

    class CoreStub:
        def list_pod_for_all_namespaces(self, **kwargs: Any) -> Any:
            return _page(pods)

    orch.core = cast(Any, CoreStub())
    return orch


def _k8s_node(name: str, labels: dict[str, str]) -> Any:
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels),
        spec=SimpleNamespace(unschedulable=False),
        status=SimpleNamespace(
            conditions=[SimpleNamespace(type="Ready", status="True")],
            allocatable={"nvidia.com/gpu": "0"},
            capacity={"cpu": "8", "memory": "16Gi", "ephemeral-storage": "100Gi"},
        ),
    )


class TestListNodesInfra:
    """infra flag and pool-label selector of the node view."""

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

    def test_list_nodes_marks_infra_and_selects_by_pool_label(self):
        """Only the new pool label key selects nodes by default; the infra flag follows the
        control-plane role / placement labels."""
        calls: list[dict[str, Any]] = []
        nodes = [
            _k8s_node("cp-1", {"node-role.kubernetes.io/control-plane": "true"}),
            _k8s_node("gpu-1", {POOL_NODE_LABEL: "hami"}),
            _k8s_node("rogue-1", {"superdl.io/pool": "hami"}),
        ]
        orch = _bare()

        class CoreStub:
            def list_node(self, **kwargs: Any) -> Any:
                calls.append(kwargs)
                return _page(nodes)

            def list_pod_for_all_namespaces(self, **kwargs: Any) -> Any:
                return _page([])

        orch.core = cast(Any, CoreStub())
        out = {n.name: n for n in orch._list_nodes_sync(include_unlabeled=True)}
        assert calls[-1]["label_selector"] is None
        assert out["cp-1"].infra is True and out["cp-1"].pool_label == "unknown"
        assert out["gpu-1"].infra is False and out["gpu-1"].pool_label == "hami"
        assert out["rogue-1"].infra is False and out["rogue-1"].pool_label == "unknown"
        orch._list_nodes_sync(include_unlabeled=False)
        assert calls[-1]["label_selector"] == POOL_NODE_LABEL

    def test_list_nodes_without_gpu_usage_reads_no_pods(self):
        """gpu_usage=False never lists Pods: the prewarm SA has no pods RBAC (403 every round)."""
        orch = _bare()

        class CoreStub:
            def list_node(self, **kwargs: Any) -> Any:
                return _page([_k8s_node("gpu-1", {POOL_NODE_LABEL: "hami"})])

            def list_pod_for_all_namespaces(self, **kwargs: Any) -> Any:
                raise AssertionError("pods listed with gpu_usage=False")

        orch.core = cast(Any, CoreStub())
        out = orch._list_nodes_sync(gpu_usage=False)
        assert [(n.name, n.gpu_used) for n in out] == [("gpu-1", 0)]


class TestHamiCapacityAccounting:
    """HAMi pool capacity: physical cards from the GFD label, used share converted by gpucores."""

    def _node(self, *, allocatable_gpu: int, gfd_count: str | None) -> Any:
        labels = {POOL_NODE_LABEL: "hami"}
        if gfd_count is not None:
            labels["nvidia.com/gpu.count"] = gfd_count
        return SimpleNamespace(
            metadata=SimpleNamespace(name="hami-n1", labels=labels),
            status=SimpleNamespace(allocatable={"nvidia.com/gpu": str(allocatable_gpu)}),
        )

    def test_physical_count_prefers_gfd_label(self):
        node = self._node(allocatable_gpu=20, gfd_count="2")
        assert RealOrchestrator._physical_gpu_amount(node) == 2

    def test_no_gfd_label_falls_back_to_allocatable(self):
        """A non-partitioned pool (kata) without the GFD label: allocatable is the physical
        count; vfio-bound cards are advertised as nvidia.com/pgpu by the sandbox device plugin
        (no host driver, so no GFD label either)."""
        node = SimpleNamespace(
            metadata=SimpleNamespace(name="kata-n1", labels={POOL_NODE_LABEL: "kata"}),
            status=SimpleNamespace(allocatable={"nvidia.com/pgpu": "8"}),
        )
        assert RealOrchestrator._physical_gpu_amount(node) == 8

    def test_kata_passthrough_card_counts_as_one(self):
        """A kata Pod holding nvidia.com/pgpu occupies whole cards."""
        assert RealOrchestrator._pod_gpu_occupancy({"nvidia.com/pgpu": "2"}) == 2.0

    def test_hami_pool_missing_gfd_label_refused(self):
        """A hami node without the GFD label: refused, counted as 0."""
        node = self._node(allocatable_gpu=80, gfd_count=None)
        assert RealOrchestrator._physical_gpu_amount(node) == 0

    def test_one_share_per_card_counts_cards(self):
        """deviceSplitCount 1: HAMi advertises one share per card, so allocatable equals the GFD
        count; with the NVIDIA device plugin switched off the node counts its cards."""
        node = self._node(allocatable_gpu=8, gfd_count="8")
        node.metadata.labels[GPU_DEPLOY_DEVICE_PLUGIN_LABEL] = "false"
        assert RealOrchestrator._physical_gpu_amount(node) == 8

    def test_one_share_per_card_with_device_plugin_refused(self):
        """allocatable == cards while the NVIDIA device plugin may run (label true or missing):
        the whole-card plugin advertising next to HAMi, refused as before."""
        for value in ("true", None):
            node = self._node(allocatable_gpu=8, gfd_count="8")
            if value is not None:
                node.metadata.labels[GPU_DEPLOY_DEVICE_PLUGIN_LABEL] = value
            assert RealOrchestrator._physical_gpu_amount(node) == 0

    def test_gfd_version_full_label(self):
        labels = {
            "nvidia.com/cuda.driver-version.full": "610.57.04",
            "nvidia.com/cuda.runtime-version.full": "13.3",
        }
        assert RealOrchestrator._gfd_version(labels, "driver") == "610.57.04"
        assert RealOrchestrator._gfd_version(labels, "runtime") == "13.3"

    def test_gfd_version_composed_from_parts(self):
        """When GFD only publishes major/minor(/revision) the full version is reassembled without
        empty segments."""
        labels = {
            "nvidia.com/cuda.driver-version.major": "610",
            "nvidia.com/cuda.driver-version.minor": "57",
            "nvidia.com/cuda.runtime-version.major": "13",
            "nvidia.com/cuda.runtime-version.minor": "3",
        }
        assert RealOrchestrator._gfd_version(labels, "driver") == "610.57"
        assert RealOrchestrator._gfd_version(labels, "runtime") == "13.3"
        assert RealOrchestrator._gfd_version({}, "driver") == ""

    def test_occupancy_by_gpucores(self):
        assert (
            RealOrchestrator._pod_gpu_occupancy(
                {"nvidia.com/gpu": "1", "nvidia.com/gpucores": "50"}
            )
            == 0.5
        )
        assert (
            RealOrchestrator._pod_gpu_occupancy(
                {"nvidia.com/gpu": "2", "nvidia.com/gpucores": "30"}
            )
            == 0.6
        )
        assert RealOrchestrator._pod_gpu_occupancy({"nvidia.com/gpu": "1"}) == 1.0

    def test_mig_slices_are_counted_apart_from_whole_cards(self):
        """A MIG request occupies slices of its profile, not whole cards."""
        limits = {"nvidia.com/mig-1g.10gb": "2", "nvidia.com/mig-3g.40gb": "0", "cpu": "8"}
        assert RealOrchestrator._pod_gpu_occupancy(limits) == 0.0
        assert RealOrchestrator._mig_amounts(limits) == {"1g.10gb": 2}
        assert RealOrchestrator._mig_amounts(None) == {}

    def test_used_by_node_ceils_after_share_sum(self):
        """Shares are summed before rounding up (0.5 + 0.3 → 1); unscheduled Pods belong to no
        node."""
        pods = [
            _pod(pool="hami", node_name="n1", gpu=1, cores=50),
            _pod(pool="hami", node_name="n1", gpu=1, cores=30),
            _pod(pool=None, node_name=None, gpu=9),
        ]
        assert _orch_with(pods)._used_gpus_by_node() == ({"n1": 1}, {})

    def test_mig_slices_used_summed_per_node_and_profile(self):
        pods = [
            _pod(pool="mig", node_name="m1", gpu=0, extra={"nvidia.com/mig-1g.10gb": "2"}),
            _pod(pool="mig", node_name="m1", gpu=0, extra={"nvidia.com/mig-1g.10gb": "1"}),
            _pod(pool="mig", node_name=None, gpu=0, extra={"nvidia.com/mig-1g.10gb": "4"}),
        ]
        cards, slices = _orch_with(pods)._used_gpus_by_node()
        assert cards == {"m1": 0}
        assert slices == {"m1": {"1g.10gb": 3}}


def _api_exc(status: int, body: str = "") -> k8s_client.ApiException:
    exc = k8s_client.ApiException(status=status)
    exc.body = body
    return exc


def _spec(node_port: int = 31001) -> InstancePodSpec:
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
        ssh_node_port=node_port,
        jupyter_host="x.app.example.com",
    )


class TestServiceConflict:
    """After a 409/422 on the SSH Service the nodePort is read back and checked, drift is
    patched."""

    def _orch(self, existing: Any, create_exc: k8s_client.ApiException | None = None) -> Any:
        """existing as an ApiException means the read-back raises it."""
        orch = _bare()
        calls: dict[str, list] = {"patch": []}

        class CoreStub:
            def create_namespaced_service(self, ns: str, svc: Any) -> None:
                if svc.spec.type != "NodePort":
                    raise _api_exc(409)
                raise create_exc or _api_exc(409)

            def read_namespaced_service(self, name: str, ns: str) -> Any:
                if isinstance(existing, k8s_client.ApiException):
                    raise existing
                return existing

            def patch_namespaced_service(self, name: str, ns: str, body: Any) -> None:
                calls["patch"].append(body)

        orch.core = cast(Any, CoreStub())
        return orch, calls

    def _existing_svc(self, node_port: int | None, deleting: bool = False) -> Any:
        ports = [] if node_port is None else [SimpleNamespace(node_port=node_port)]
        return SimpleNamespace(
            metadata=SimpleNamespace(deletion_timestamp="ts" if deleting else None),
            spec=SimpleNamespace(ports=ports),
        )

    def test_same_node_port_is_idempotent_noop(self):
        orch, calls = self._orch(self._existing_svc(31001))
        orch._create_service_sync(_spec(31001))
        assert calls["patch"] == []

    def test_drifted_node_port_is_patched(self):
        orch, calls = self._orch(self._existing_svc(31999))
        orch._create_service_sync(_spec(31001))
        assert len(calls["patch"]) == 1
        assert calls["patch"][0]["spec"]["ports"][0]["nodePort"] == 31001

    def test_terminating_service_raises(self):
        orch, _calls = self._orch(self._existing_svc(31001, deleting=True))
        with pytest.raises(RuntimeError, match="terminating"):
            orch._create_service_sync(_spec(31001))

    def test_replayed_create_keeps_own_port(self):
        """A same-named Service already holding the expected port makes 422 an idempotent success,
        no
        new port."""
        orch, calls = self._orch(
            self._existing_svc(31001), _api_exc(422, "provided port is already allocated")
        )
        orch._create_service_sync(_spec(31001))
        assert calls["patch"] == []

    def test_port_taken_by_other_object_raises_nodeporttaken(self):
        """422 with the same-named Service reading back 404 = port taken, pick another."""
        orch, _calls = self._orch(
            _api_exc(404), _api_exc(422, "provided port is already allocated")
        )
        with pytest.raises(NodePortTaken):
            orch._create_service_sync(_spec(31001))

    def test_port_taken_on_patch_raises_nodeporttaken(self):
        orch, _calls = self._orch(self._existing_svc(31999))

        def _patch(name: str, ns: str, body: Any) -> None:
            raise _api_exc(422, "provided port is already allocated")

        orch.core.patch_namespaced_service = _patch
        with pytest.raises(NodePortTaken):
            orch._create_service_sync(_spec(31001))


class TestTenantQuota:
    """ResourceQuota carries cpu/memory/ephemeral; existing namespaces are patched into shape."""

    def test_conflict_patches_existing(self):
        orch = _bare()
        calls: list[Any] = []

        class CoreStub:
            def create_namespaced_resource_quota(self, ns: str, quota: Any) -> None:
                raise _api_exc(409)

            def patch_namespaced_resource_quota(self, name: str, ns: str, quota: Any) -> None:
                calls.append(quota)

        orch.core = cast(Any, CoreStub())
        orch._ensure_quota_sync("tenant-1")
        assert len(calls) == 1
        hard = calls[0].spec.hard
        assert "requests.cpu" in hard and "limits.ephemeral-storage" in hard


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
            "ssh_node_port": 31234,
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
            "ssh_node_port": None,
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

    def _services(self, spec: InstancePodSpec) -> dict[str, Any]:
        created: dict[str, Any] = {}

        class Core:
            def create_namespaced_service(self, ns: str, svc: Any) -> None:
                created[svc.metadata.name] = svc

        orch = _bare()
        orch.core = cast(Any, Core())
        orch._create_service_sync(spec)
        return created

    def test_dev_builds_ssh_and_jupyter_services(self):
        created = self._services(self._dev())
        assert set(created) == {"inst-1", "inst-1-jupyter"}
        assert created["inst-1"].spec.ports[0].node_port == 31234

    def test_service_without_ssh_builds_only_endpoint_service(self):
        """No NodePort Service without SSH."""
        created = self._services(self._svc())
        assert set(created) == {"inst-1-svc"}
        assert created["inst-1-svc"].spec.type == "ClusterIP"
        assert created["inst-1-svc"].spec.ports[0].port == 8000

    def test_service_with_ssh_builds_both_but_no_jupyter(self):
        created = self._services(self._svc(with_ssh=True, ssh_node_port=31500))
        assert set(created) == {"inst-1", "inst-1-svc"}

    def test_service_wanting_ssh_without_port_refuses(self):
        with pytest.raises(RuntimeError, match="node port"):
            self._services(self._svc(with_ssh=True))

    def _pod(self, spec: InstancePodSpec) -> Any:
        created: dict[str, Any] = {}

        class Core:
            def create_namespaced_pod(self, ns: str, pod: Any) -> None:
                created["pod"] = pod

        orch = _bare()
        orch.core = cast(Any, Core())
        orch._create_pod_sync(spec)
        return created["pod"]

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
        from app.core.k8s.real import build_instance_pod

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
        from app.core.k8s.real import build_instance_pod

        pod_spec = cast(Any, build_instance_pod(_spec())).spec
        assert [v.name for v in pod_spec.volumes] == ["system-disk", "shm"]

    def test_system_disk_is_root_and_extra_mounts_keep_their_access(self):
        from app.core.k8s.real import build_instance_pod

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
        from app.core.k8s.real import build_instance_pod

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
        from app.core.k8s.real import build_instance_pod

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
    """A Pod with several placement pools carries node affinity instead of a pool selector."""

    def test_two_pools_become_required_in_and_a_preference_for_the_first(self):
        from app.core.k8s.real import build_instance_pod

        spec = InstancePodSpec(
            **{**_spec().__dict__, "node_selector": {}, "node_pools": ("cpu", "hami")}
        )
        affinity = cast(Any, build_instance_pod(spec)).spec.affinity.node_affinity
        [required] = (
            affinity.required_during_scheduling_ignored_during_execution.node_selector_terms
        )
        [req] = required.match_expressions
        assert (req.key, req.operator, req.values) == (POOL_NODE_LABEL, "In", ["cpu", "hami"])
        [preferred] = affinity.preferred_during_scheduling_ignored_during_execution
        assert preferred.preference.match_expressions[0].values == ["cpu"]

    def test_single_pool_keeps_the_plain_selector(self):
        from app.core.k8s.real import build_instance_pod

        assert cast(Any, build_instance_pod(_spec())).spec.affinity is None


class TestInstancePodBandwidth:
    """Bandwidth annotations follow spec.annotations into the Pod."""

    def test_annotations_reach_pod_metadata(self):
        from app.core.k8s.real import build_instance_pod

        spec = _spec()
        spec = InstancePodSpec(
            **{**spec.__dict__, "annotations": {"kubernetes.io/egress-bandwidth": "200M"}}
        )
        pod = cast(Any, build_instance_pod(spec))
        assert pod.metadata.annotations["kubernetes.io/egress-bandwidth"] == "200M"
        assert pod.spec.host_users is None


class TestTenantRbacSync:
    """Secret permissions in tenant namespaces go only through RoleBinding → ClusterRole
    superdl-tenant-secrets; no Role is written live,
    an old binding pointing at a namespaced Role is deleted, recreated and the old Role removed."""

    class _Rbac:
        def __init__(self, existing_ref: tuple[str, str] | None = None):
            self.existing_ref = existing_ref
            self.calls: list[tuple[str, Any]] = []
            self.role_deleted_status = 404

        def create_namespaced_role(self, ns: str, body: Any) -> None:
            raise AssertionError("must not write a Role live")

        def create_namespaced_role_binding(self, ns: str, body: Any) -> None:
            self.calls.append(("create_binding", body))
            if self.existing_ref is not None:
                self.existing_ref = None
                raise k8s_client.ApiException(status=409)

        def read_namespaced_role_binding(self, name: str, ns: str) -> Any:
            self.calls.append(("read_binding", name))
            assert self.existing_ref is not None or self.calls[-2][0] == "create_binding"
            kind, ref_name = self._last_ref
            return SimpleNamespace(role_ref=SimpleNamespace(kind=kind, name=ref_name))

        def patch_namespaced_role_binding(self, name: str, ns: str, body: Any) -> None:
            self.calls.append(("patch_binding", body))

        def delete_namespaced_role_binding(self, name: str, ns: str) -> None:
            self.calls.append(("delete_binding", name))

        def delete_namespaced_role(self, name: str, ns: str) -> None:
            self.calls.append(("delete_role", name))
            raise k8s_client.ApiException(status=self.role_deleted_status)

        @property
        def _last_ref(self) -> tuple[str, str]:
            return self._ref_at_conflict

        def with_conflict_ref(self, kind: str, name: str) -> "TestTenantRbacSync._Rbac":
            self._ref_at_conflict = (kind, name)
            self.existing_ref = (kind, name)
            return self

    @staticmethod
    def _orch(rbac: Any) -> RealOrchestrator:
        orch = _bare()
        orch.settings = cast(Any, SimpleNamespace(k8s_platform_namespace="superdl"))
        orch.rbac = cast(Any, rbac)
        return orch

    def test_fresh_namespace_creates_binding_to_cluster_role_only(self):
        from app.core.k8s.real import TENANT_SECRETS_CLUSTER_ROLE

        rbac = self._Rbac()
        self._orch(rbac)._ensure_tenant_rbac_sync("tenant-a")
        assert [c[0] for c in rbac.calls] == ["create_binding"]
        body = rbac.calls[0][1]
        assert (body.role_ref.kind, body.role_ref.name) == (
            "ClusterRole",
            TENANT_SECRETS_CLUSTER_ROLE,
        )
        assert body.metadata.namespace == "tenant-a"
        assert (body.subjects[0].name, body.subjects[0].namespace) == (
            "superdl-tenant-mgr",
            "superdl",
        )

    def test_existing_binding_with_cluster_role_ref_only_gets_subjects_patched(self):
        from app.core.k8s.real import TENANT_SECRETS_CLUSTER_ROLE

        rbac = self._Rbac().with_conflict_ref("ClusterRole", TENANT_SECRETS_CLUSTER_ROLE)
        self._orch(rbac)._ensure_tenant_rbac_sync("tenant-a")
        assert [c[0] for c in rbac.calls] == ["create_binding", "read_binding", "patch_binding"]
        assert rbac.calls[-1][1]["subjects"][0].name == "superdl-tenant-mgr"

    def test_legacy_role_ref_binding_is_recreated_and_role_removed(self):
        from app.core.k8s.real import TENANT_MGR_ROLE_NAME

        rbac = self._Rbac().with_conflict_ref("Role", TENANT_MGR_ROLE_NAME)
        self._orch(rbac)._ensure_tenant_rbac_sync("tenant-a")
        assert [c[0] for c in rbac.calls] == [
            "create_binding",
            "read_binding",
            "delete_binding",
            "create_binding",
            "delete_role",
        ]
        assert rbac.calls[-1][1] == TENANT_MGR_ROLE_NAME

    def test_legacy_role_delete_non_404_propagates(self):
        from app.core.k8s.real import TENANT_MGR_ROLE_NAME

        rbac = self._Rbac().with_conflict_ref("Role", TENANT_MGR_ROLE_NAME)
        rbac.role_deleted_status = 403
        with pytest.raises(k8s_client.ApiException):
            self._orch(rbac)._ensure_tenant_rbac_sync("tenant-a")
