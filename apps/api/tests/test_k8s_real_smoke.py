"""Real K8s objects and disk lifecycle; skipped unless SUPERDL_TEST_KUBECONFIG is set."""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import pytest
from kubernetes_asyncio import client as k8s_client

from app.core.config import get_settings
from app.core.k8s.base import (
    GATEWAY_APP_LISTENER,
    GATEWAY_NAME,
    NETGW_LABEL,
    NETGW_NAMESPACE,
    POOL_NODE_LABEL,
    PREWARM_NAMESPACE,
    PUBIP_APPLIED_CONFIGMAP,
    PUBIP_DESIRED_CONFIGMAP,
    PUBIP_LB_CLASS,
    PUBIP_NAMESPACE,
    TENANT_CAPABILITIES,
    CephVolumeSpec,
    InstancePodSpec,
    NetgwInstanceForward,
    NetgwIntranetForward,
    NetgwSpec,
    PublicIpNode,
    PublicIpObserved,
    PublicIpSpec,
    ceph_pv_name,
    ceph_secret_name,
    data_disk_pvc_name,
    instance_disk_pvc_name,
    jupyter_service_name,
    netgw_object_name,
    pubip_object_name,
)
from app.core.k8s.kube import (
    CONFIG_MAP,
    DEPLOYMENT,
    HTTP_ROUTE,
    LIMIT_RANGE,
    NAMESPACE,
    NETWORK_POLICY,
    NODE,
    PERSISTENT_VOLUME,
    PERSISTENT_VOLUME_CLAIM,
    POD,
    RESOURCE_QUOTA,
    SECRET,
    SERVICE,
    Kind,
    KubeError,
    name_of,
)
from app.core.k8s.kube_real import RealKube
from app.core.k8s.orchestrator import MANAGED_LABEL, PREWARM_LABEL, PRIVATE_CIDRS, Orchestrator
from app.core.registry import PULL_SECRET_NAME
from tests.helpers import use_kubeconfig, wait_pvc_bound

pytestmark = [
    pytest.mark.real_k8s,
    pytest.mark.skipif(
        not os.environ.get("SUPERDL_TEST_KUBECONFIG"),
        reason="SUPERDL_TEST_KUBECONFIG unset, skipping the real K8s smoke",
    ),
]

POD_GONE_TIMEOUT = 30.0
PVC_GONE_TIMEOUT = 30.0


def _orchestrator(kubeconfig: str) -> Orchestrator:
    return Orchestrator(RealKube(connect_timeout=5, read_timeout=30, kubeconfig=kubeconfig))


@pytest.fixture(scope="module")
def orch() -> Orchestrator:
    """Orchestrator against the cluster; SUPERDL_TEST_KUBECONFIG becomes the standard KUBECONFIG
    for the client."""
    use_kubeconfig(os.environ["SUPERDL_TEST_KUBECONFIG"])
    return _orchestrator(os.environ["SUPERDL_TEST_KUBECONFIG"])


@pytest.fixture(scope="module")
def orch_restricted() -> Orchestrator:
    """Orchestrator under the restricted identity (superdl-cluster SA): skipped without
    SUPERDL_TEST_KUBECONFIG_RESTRICTED."""
    path = os.environ.get("SUPERDL_TEST_KUBECONFIG_RESTRICTED")
    if not path:
        pytest.skip(
            "SUPERDL_TEST_KUBECONFIG_RESTRICTED unset (only the CI kind job injects the restricted"
            " identity)"
        )
    return _orchestrator(path)


@pytest.fixture
async def namespace(orch: Orchestrator) -> AsyncIterator[str]:
    """One dedicated tenant ns per case, deleted at the end."""
    ns = f"tenant-smoke-{uuid.uuid4().hex[:8]}"
    await orch.ensure_namespace(ns)
    yield ns
    await orch.kube.delete(NAMESPACE, ns)


async def _wait_pod_gone(orch: Orchestrator, namespace: str, name: str) -> None:
    deadline = asyncio.get_running_loop().time() + POD_GONE_TIMEOUT
    while True:
        status = await orch.get_status(namespace, name)
        if not status.exists:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"pod {name} deletion timed out")
        await asyncio.sleep(0.5)


async def _wait_gone(orch: Orchestrator, kind: Kind, name: str, namespace: str) -> None:
    """Wait for the garbage collector to remove an object its Pod owned."""
    deadline = asyncio.get_running_loop().time() + POD_GONE_TIMEOUT
    while await orch.kube.get(kind, name, namespace) is not None:
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"{kind.kind} {name} outlived its Pod")
        await asyncio.sleep(0.5)


async def _wait_pvc_gone(orch: Orchestrator, namespace: str, pvc_name: str) -> None:
    """Wait for the PVC to really vanish (404 only once the finalizers are cleared)."""
    deadline = asyncio.get_running_loop().time() + PVC_GONE_TIMEOUT
    while True:
        if await orch.kube.get(PERSISTENT_VOLUME_CLAIM, pvc_name, namespace) is None:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"pvc {pvc_name} deletion timed out")
        await asyncio.sleep(0.5)


async def test_namespace_security_baseline(orch: Orchestrator, namespace: str) -> None:
    """Tenant namespace PSA, NetworkPolicy, quota and per-disk PVC apply idempotently."""
    await orch.ensure_namespace(namespace)

    ns: Any = await orch.kube.get(NAMESPACE, namespace)
    assert ns.metadata.labels[MANAGED_LABEL] == "true"
    assert ns.metadata.labels["pod-security.kubernetes.io/enforce"] == "privileged"
    assert ns.metadata.labels["pod-security.kubernetes.io/audit"] == "restricted"

    netpol: Any = await orch.kube.get(NETWORK_POLICY, "tenant-default", namespace)
    spec = netpol.spec
    assert spec is not None and set(spec.policy_types) == {"Ingress", "Egress"}
    assert spec.egress is not None and len(spec.egress) == 5
    tcp_rule = spec.egress[1]
    assert tcp_rule.ports is not None and any(p.end_port for p in tcp_rule.ports)
    assert tcp_rule.to is not None and tcp_rule.to[0].ip_block is not None
    assert set(tcp_rule.to[0].ip_block._except or []) == set(PRIVATE_CIDRS)
    assert spec.ingress is not None and len(spec.ingress) == 4
    same_account = spec.egress[4].to[0]
    assert same_account.pod_selector is not None and same_account.namespace_selector is None
    ssh_block = spec.ingress[1]._from[0].ip_block
    assert ssh_block is not None and ssh_block.cidr == "0.0.0.0/0"
    assert ssh_block._except == [get_settings().tenant_pod_cidr]

    quota: Any = await orch.kube.get(RESOURCE_QUOTA, "tenant-quota", namespace)
    assert quota.spec is not None and "pods" in quota.spec.hard
    assert "requests.cpu" in quota.spec.hard and "limits.ephemeral-storage" in quota.spec.hard

    disk = _ceph_volume(namespace, data_disk_pvc_name("a" * 32), "u1-disk-" + "a" * 32)
    await orch.ensure_ceph_volume(disk)
    await orch.ensure_ceph_volume(disk)
    created: Any = await orch.kube.get(PERSISTENT_VOLUME_CLAIM, disk.pvc_name, namespace)
    assert created.spec.access_modes == ["ReadWriteMany"]
    assert created.spec.volume_name == disk.pv_name
    await wait_pvc_bound(orch.kube, namespace, disk.pvc_name)
    pv: Any = await orch.kube.get(PERSISTENT_VOLUME, disk.pv_name)
    assert pv.spec.csi.volume_attributes["staticVolume"] == "true"
    secret: Any = await orch.kube.get(SECRET, disk.secret_name, namespace)
    assert set(secret.data) == {"userID", "userKey"}
    await _delete_volume(orch, disk)
    await _delete_volume(orch, disk)
    await _wait_pvc_gone(orch, namespace, disk.pvc_name)


async def test_pod_watch_under_the_cluster_worker_sa(orch_restricted: Orchestrator) -> None:
    """Fails when the API server refuses the worker's Pod watch: instances would move only on
    the 30 s tick."""
    version = await orch_restricted.kube.resource_version(POD)
    stream = orch_restricted.kube.watch(POD, labels=MANAGED_LABEL, resource_version=version)
    try:
        await asyncio.wait_for(anext(stream), timeout=2)
    except TimeoutError:
        pass
    finally:
        await stream.aclose()


async def test_node_watch_under_the_cluster_worker_sa(orch_restricted: Orchestrator) -> None:
    """Fails when the API server refuses the worker's Node watch, or a watched Node reads
    differently from a listed one: the node pass would wait for the 60 s patrol, or run on every
    heartbeat."""
    name = (await orch_restricted.list_nodes())[0].name
    marker = "superdl.io/smoke-watch"
    version = await orch_restricted.kube.resource_version(NODE)
    await orch_restricted.set_node_labels(name, {marker: uuid.uuid4().hex[:8]})
    stream = orch_restricted.kube.watch(NODE, resource_version=version)
    try:
        while True:
            event = await asyncio.wait_for(anext(stream), timeout=10)
            if name_of(event.obj) == name and marker in (event.obj.metadata.labels or {}):
                break
        listed = {n.name: n for n in await orch_restricted.list_nodes()}
        assert orch_restricted.node_facts(event.obj) == listed[name]
    finally:
        await stream.aclose()
        await orch_restricted.set_node_labels(name, {marker: None})


async def test_a_namespace_never_created_reads_as_empty(orch_restricted: Orchestrator) -> None:
    """Fails when a sweep over an account that never had an instance is refused instead of
    finding nothing: the task would retry for ever."""
    ns = f"tenant-none-{uuid.uuid4().hex[:8]}"
    kube = orch_restricted.kube
    assert await kube.get(SECRET, "absent", ns) is None
    assert await kube.list(PERSISTENT_VOLUME_CLAIM, namespace=ns) == []
    assert await kube.delete(POD, "absent", ns) is False
    assert await orch_restricted.delete_org_mount_volumes(namespace=ns) == 0


async def test_writes_outside_tenant_namespaces_are_refused(orch_restricted: Orchestrator) -> None:
    """Fails when the cluster worker can write where no role is bound to it: its namespaced
    access must come from the binding of a tenant namespace or a Role of the manifest."""
    kube = orch_restricted.kube
    with pytest.raises(KubeError) as secret:
        await kube.get(SECRET, "absent", "kube-system")
    assert secret.value.status == 403
    with pytest.raises(KubeError) as pod:
        await kube.delete(POD, "absent", "superdl")
    assert pod.value.status == 403


async def test_prewarm_job_under_the_cluster_worker_sa(orch_restricted: Orchestrator) -> None:
    """Fails when the cluster worker cannot run a prewarm Job in its namespace, or Pod Security
    refuses the Job's Pod there."""
    node = (await orch_restricted.list_nodes())[0].name
    image = f"registry.invalid/prewarm/{uuid.uuid4().hex[:8]}:1"
    await orch_restricted.ensure_pull_secret(PREWARM_NAMESPACE, "{}", "smoke")
    await orch_restricted.prewarm_image(node, image, image_pull_secret=PULL_SECRET_NAME)
    try:
        assert (await orch_restricted.get_prewarm_status(node, image)).state != "absent"
        pods: list[Any] = []
        for _ in range(40):
            pods = await orch_restricted.kube.list(
                POD, namespace=PREWARM_NAMESPACE, labels=f"{PREWARM_LABEL}=true"
            )
            if any(p.spec.node_name == node for p in pods):
                break
            await asyncio.sleep(0.25)
        assert [p.spec.node_name for p in pods] == [node]
    finally:
        await orch_restricted.delete_prewarm_job(node, image)
    assert (await orch_restricted.get_prewarm_status(node, image)).state == "absent"


async def test_admission_policies_are_read_under_the_cluster_worker_sa(
    orch_restricted: Orchestrator,
) -> None:
    """Fails when the cluster patrol cannot read the admission policies: the health item would
    stay unknown."""
    probe = await orch_restricted.probe_cluster()
    assert probe.component_facts["admission"].state in ("ok", "down")
    assert "admission" not in (probe.error or "")


async def test_ensure_namespace_under_the_cluster_worker_sa(orch_restricted: Orchestrator) -> None:
    """The superdl-cluster identity applies tenant namespace resources idempotently."""
    ns = f"tenant-rbac-{uuid.uuid4().hex[:8]}"
    await orch_restricted.ensure_namespace(ns)
    try:
        await orch_restricted.ensure_namespace(ns)
        ns_obj: Any = await orch_restricted.kube.get(NAMESPACE, ns)
        assert ns_obj.metadata.labels[MANAGED_LABEL] == "true"
        for kind, name in (
            (RESOURCE_QUOTA, "tenant-quota"),
            (LIMIT_RANGE, "tenant-defaults"),
            (NETWORK_POLICY, "tenant-default"),
        ):
            assert await orch_restricted.kube.get(kind, name, ns) is not None
    finally:
        await _orchestrator(os.environ["SUPERDL_TEST_KUBECONFIG"]).kube.delete(NAMESPACE, ns)


async def test_instance_and_gateway_writes_under_the_cluster_worker_sa(
    orch: Orchestrator, orch_restricted: Orchestrator
) -> None:
    """Fails when the tenant worker's identity lacks a verb the orchestrator uses for an
    instance, its disk or a private-network gateway: the first one of a deployment would fail at
    runtime."""
    ns = f"tenant-rbac-{uuid.uuid4().hex[:8]}"
    name = f"smoke-{uuid.uuid4().hex[:12]}"
    await _ensure_netgw_namespace(orch)
    await orch_restricted.ensure_namespace(ns)
    try:
        system = _ceph_volume(ns, instance_disk_pvc_name(name), f"u1-sys-{name}")
        await orch_restricted.ensure_ceph_volume(system)
        spec = InstancePodSpec(
            namespace=ns,
            name=name,
            image="registry.invalid/smoke:0",
            gpu_resources={},
            runtime_class=None,
            host_users=True,
            vcpu=1,
            mem_gb=1,
            system_disk_pvc=instance_disk_pvc_name(name),
            ssh_node_port=31998,
            jupyter_host=f"{name}.app.example.invalid",
            secret_env={"JUPYTER_TOKEN": "smoke"},
        )
        await orch_restricted.create_instance(spec)
        await orch_restricted.create_instance(spec)
        assert (await orch_restricted.get_status(ns, name)).exists
        assert [p.name for p in await orch_restricted.list_instance_pods() if p.name == name]
        await orch_restricted.delete_instance(ns, name, force=True)
        await _wait_pod_gone(orch_restricted, ns, name)
        await orch_restricted.delete_instance_objects(ns, name)
        await _delete_volume(orch_restricted, system)

        gw = uuid.uuid4().hex
        gateway = NetgwSpec(
            uuid=gw,
            tenant_namespace=ns,
            socks_name="corp",
            image="registry.invalid/superdl/superdl-netgw@sha256:" + "0" * 64,
            spec_json='{"version": 1}',
            egress_ports=(("udp", 51820),),
            intranet=(
                NetgwIntranetForward(forward_id=1, name="nas", port=2049, listen_port=20000),
            ),
        )
        await orch_restricted.apply_netgw(gateway)
        await orch_restricted.apply_netgw(replace(gateway, intranet=()))
        assert [s.uuid for s in await orch_restricted.list_netgw() if s.uuid == gw] == [gw]
        await orch_restricted.delete_netgw(gw)
    finally:
        await orch.kube.delete(NAMESPACE, ns)


async def test_removed_node_bar_round_trip(orch: Orchestrator) -> None:
    """Fails when the patch does not add or drop exactly one key of the refusal list on a real API
    server: a removed node would stay admitted, or admitting one node would admit the others."""
    name = f"bar-probe-{uuid.uuid4().hex[:8]}"
    other = f"{name}-other"
    await orch.set_node_barred(other, True)
    try:
        await orch.set_node_barred(name, True)
        assert {name, other} <= await orch.barred_nodes()
        await orch.set_node_barred(name, False)
        barred = await orch.barred_nodes()
        assert name not in barred
        assert other in barred
        await orch.set_node_barred(name, False)
    finally:
        await orch.set_node_barred(other, False)


async def test_node_capacity_is_read_from_the_cluster(orch: Orchestrator) -> None:
    """Fails when the node read behind the allocation ledger does not hold against a real API
    server: allocatable minus the platform's own Pods leaves every node a budget."""
    nodes = await orch.list_nodes(capacity=True)
    assert nodes
    for node in nodes:
        assert node.tenant_cpu_m > 0 and node.tenant_mem_mi > 0 and node.tenant_disk_gi > 0


async def test_instance_lifecycle_and_disk_reclaim(orch: Orchestrator, namespace: str) -> None:
    """Full instance lifecycle: create (idempotent) → hardening assertions → delete the instance,
    keep the disk → reclaim the disk explicitly."""
    name = f"smoke-{uuid.uuid4().hex[:12]}"
    node = (await orch.list_nodes())[0].name
    spec = InstancePodSpec(
        namespace=namespace,
        name=name,
        image="registry.invalid/smoke:0",
        gpu_resources={},
        runtime_class=None,
        host_users=True,
        vcpu=1,
        mem_gb=1,
        node_name=node,
        system_disk_pvc=instance_disk_pvc_name(name),
        ssh_node_port=31999,
        jupyter_host=f"{name}.app.example.invalid",
        secret_env={"JUPYTER_TOKEN": "smoke"},
        authorized_keys=(
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeFakeFakeFakeFakeFakeFakeFakeFak smoke",
        ),
    )
    system = _ceph_volume(namespace, instance_disk_pvc_name(name), f"u1-sys-{name}")
    await orch.ensure_ceph_volume(system)
    await orch.create_instance(spec)
    await orch.create_instance(spec)

    status = await orch.get_status(namespace, name)
    assert status.exists and not status.ready and not status.deleting

    pod: Any = await orch.kube.get(POD, name, namespace)
    assert pod.spec is not None
    token_env = next(e for e in pod.spec.containers[0].env if e.name == "JUPYTER_TOKEN")
    assert token_env.value is None
    assert token_env.value_from is not None
    assert token_env.value_from.secret_key_ref.name == f"jupyter-{name}"
    assert await orch.kube.get(SECRET, f"jupyter-{name}", namespace) is not None
    sc = pod.spec.containers[0].security_context
    assert sc is not None
    assert sc.privileged is None and sc.allow_privilege_escalation is None
    assert sc.capabilities is not None and sc.capabilities.drop == ["ALL"]
    assert set(sc.capabilities.add or []) == set(TENANT_CAPABILITIES)
    assert sc.seccomp_profile is not None and sc.seccomp_profile.type == "RuntimeDefault"
    assert pod.spec.automount_service_account_token is False
    [term] = (
        pod.spec.affinity.node_affinity.required_during_scheduling_ignored_during_execution.node_selector_terms
    )
    [pin] = term.match_fields
    assert (pin.key, pin.operator, pin.values) == ("metadata.name", "In", [node])
    res = pod.spec.containers[0].resources
    assert res is not None
    assert res.limits is not None and res.limits.get("ephemeral-storage")
    assert res.requests is not None and res.requests.get("ephemeral-storage")

    pvc_name = instance_disk_pvc_name(name)
    assert await orch.kube.get(PERSISTENT_VOLUME_CLAIM, pvc_name, namespace) is not None
    svc: Any = await orch.kube.get(SERVICE, name, namespace)
    assert svc.spec is not None and svc.spec.ports[0].node_port == 31999
    assert await orch.kube.get(SERVICE, jupyter_service_name(name), namespace) is not None
    route: Any = await orch.kube.get(HTTP_ROUTE, name, namespace)
    parent = route["spec"]["parentRefs"][0]
    assert parent["name"] == GATEWAY_NAME and parent["sectionName"] == GATEWAY_APP_LISTENER

    await orch.delete_instance(namespace, name, force=True)
    await _wait_pod_gone(orch, namespace, name)
    assert await orch.kube.get(PERSISTENT_VOLUME_CLAIM, pvc_name, namespace) is not None
    for kind, owned in (
        (SECRET, f"jupyter-{name}"),
        (SERVICE, jupyter_service_name(name)),
        (HTTP_ROUTE, name),
    ):
        await _wait_gone(orch, kind, owned, namespace)
    assert await orch.kube.get(SERVICE, name, namespace) is not None
    await orch.delete_instance_objects(namespace, name)
    assert await orch.kube.get(SERVICE, name, namespace) is None

    await _delete_volume(orch, system)
    await _wait_pvc_gone(orch, namespace, pvc_name)


def _ceph_volume(namespace: str, pvc_name: str, subvolume: str) -> CephVolumeSpec:
    """A static CephFS volume pointing at a path no node mounts in the smoke cluster: the objects
    bind, the CSI node stage is never reached."""
    return CephVolumeSpec(
        namespace=namespace,
        pvc_name=pvc_name,
        pv_name=ceph_pv_name(subvolume),
        secret_name=ceph_secret_name(subvolume),
        cluster_id="00000000-0000-0000-0000-000000000000",
        fs_name="cephfs",
        root_path=f"/volumes/smoke/{subvolume}/0",
        client_id=f"smoke.{subvolume}",
        client_key="AQBsmokeKeyNotUsedAnywhere==",
        size_gb=1,
    )


async def _delete_volume(orch: Orchestrator, spec: CephVolumeSpec) -> None:
    await orch.delete_ceph_volume(
        spec.namespace, pvc_name=spec.pvc_name, pv_name=spec.pv_name, secret_name=spec.secret_name
    )


async def _netgw_service_names(orch: Orchestrator, namespace: str, gateway_uuid: str) -> set[str]:
    svcs = await orch.kube.list(
        SERVICE, namespace=namespace, labels=f"{NETGW_LABEL}={gateway_uuid}"
    )
    return {s.metadata.name for s in svcs}


async def _ensure_netgw_namespace(orch: Orchestrator) -> None:
    await orch.kube.apply(
        NAMESPACE, k8s_client.V1Namespace(metadata=k8s_client.V1ObjectMeta(name=NETGW_NAMESPACE))
    )


async def test_netgw_converge_and_delete(orch: Orchestrator, namespace: str) -> None:
    """Fails when gateway objects do not converge (create, shrink on re-apply) or survive
    deletion in either namespace."""
    await _ensure_netgw_namespace(orch)
    gw = uuid.uuid4().hex
    spec = NetgwSpec(
        uuid=gw,
        tenant_namespace=namespace,
        socks_name="corp",
        image="registry.invalid/superdl/superdl-netgw@sha256:" + "0" * 64,
        spec_json='{"version": 1}',
        egress_ports=(("udp", 51820),),
        intranet=(NetgwIntranetForward(forward_id=1, name="nas", port=2049, listen_port=20000),),
        instance=(NetgwInstanceForward(forward_id=2, instance_name="box", port=22),),
    )
    await orch.apply_netgw(spec)
    await orch.apply_netgw(spec)
    name = netgw_object_name(gw)
    assert await orch.kube.get(DEPLOYMENT, name, NETGW_NAMESPACE) is not None
    assert await orch.kube.get(NETWORK_POLICY, name, NETGW_NAMESPACE) is not None
    secret: Any = await orch.kube.get(SECRET, name, NETGW_NAMESPACE)
    assert set(secret.data) == {"spec.json", "peers.json"}
    assert await _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {name, f"{name}-1"}
    assert await _netgw_service_names(orch, namespace, gw) == {"corp", "nas", f"{name}-2"}
    assert [s.uuid for s in await orch.list_netgw() if s.uuid == gw] == [gw]

    await orch.apply_netgw(replace(spec, l3=True))
    assert await _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {
        name,
        f"{name}-1",
        f"{name}-hub",
    }
    l3_svc: Any = await orch.kube.get(SERVICE, f"{name}-l3", namespace)
    assert l3_svc.spec.cluster_ip == "None" and l3_svc.spec.publish_not_ready_addresses is True

    await orch.apply_netgw(replace(spec, intranet=(), instance=()))
    assert await _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {name}
    assert await _netgw_service_names(orch, namespace, gw) == {"corp"}

    await orch.delete_netgw(gw)
    assert await _netgw_service_names(orch, NETGW_NAMESPACE, gw) == set()
    assert await _netgw_service_names(orch, namespace, gw) == set()
    assert await orch.kube.get(SECRET, name, NETGW_NAMESPACE) is None
    assert await orch.kube.get(NETWORK_POLICY, name, NETGW_NAMESPACE) is None


async def _netgw_policy(orch: Orchestrator, namespace: str, gateway_uuid: str) -> Any:
    return await orch.kube.get(NETWORK_POLICY, netgw_object_name(gateway_uuid), namespace)


async def test_netgw_org_converges_per_namespace_and_sweeps(
    orch: Orchestrator, namespace: str
) -> None:
    """Fails when an organization gateway leaves its admission policy or headless Service in a
    namespace whose instances were detached (a removed member would stay reachable), or when
    deletion misses a namespace."""
    await _ensure_netgw_namespace(orch)
    other = f"tenant-smoke-{uuid.uuid4().hex[:8]}"
    await orch.ensure_namespace(other)
    gw = uuid.uuid4().hex
    name = netgw_object_name(gw)
    spec = NetgwSpec(
        uuid=gw,
        tenant_namespace=None,
        socks_name="corp",
        image="registry.invalid/superdl/superdl-netgw@sha256:" + "0" * 64,
        spec_json='{"version": 1}',
        egress_ports=(("udp", 51820),),
        l3=True,
        l3_namespaces=tuple(sorted((namespace, other))),
    )
    try:
        await orch.apply_netgw(spec)
        for ns in (namespace, other):
            assert await _netgw_service_names(orch, ns, gw) == {f"{name}-l3"}
            policy: Any = await _netgw_policy(orch, ns, gw)
            assert policy is not None
            assert policy.spec.pod_selector.match_labels == {"superdl.io/netgw-l3": gw}
        assert await _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {f"{name}-hub"}
        dep: Any = await orch.kube.get(DEPLOYMENT, name, NETGW_NAMESPACE)
        assert "superdl.io/tenant" not in dep.spec.template.metadata.labels

        await orch.apply_netgw(replace(spec, l3_namespaces=(namespace,)))
        assert await _netgw_policy(orch, other, gw) is None
        assert await _netgw_service_names(orch, other, gw) == set()
        gw_policy: Any = await orch.kube.get(NETWORK_POLICY, name, NETGW_NAMESPACE)
        (peer,) = gw_policy.spec.ingress[0]._from
        assert peer.namespace_selector.match_expressions[0].values == [namespace]

        await orch.apply_netgw(replace(spec, l3_namespaces=()))
        gw_policy = await orch.kube.get(NETWORK_POLICY, name, NETGW_NAMESPACE)
        assert not gw_policy.spec.ingress
        assert await _netgw_policy(orch, namespace, gw) is None

        await orch.apply_netgw(spec)
        await orch.delete_netgw(gw)
        for ns in (namespace, other):
            assert await _netgw_service_names(orch, ns, gw) == set()
            assert await _netgw_policy(orch, ns, gw) is None
    finally:
        await orch.kube.delete(NAMESPACE, other)


async def test_public_ip_objects_under_the_cluster_worker_sa(
    orch: Orchestrator, orch_restricted: Orchestrator
) -> None:
    """Fails when the tenant worker's identity cannot write, change, read back or remove what a
    public IP binding needs on a real API server, when a port change replaces the Service (open
    connections would drop), or when a node report from another boot counts. Needs
    deploy/pubip/agent.yaml and the CiliumEgressGatewayPolicy CRD in the cluster."""
    ns = f"tenant-pubip-{uuid.uuid4().hex[:8]}"
    instance = f"box-{uuid.uuid4().hex[:8]}"
    bind = "10.24.2.77"
    spec = PublicIpSpec(namespace=ns, instance=instance, bind_address=bind, ports=(("TCP", 22),))
    name = pubip_object_name(instance)
    node: Any = (await orch.kube.list(NODE))[0]
    node_name, boot_id = node.metadata.name, node.status.node_info.boot_id
    pooled = POOL_NODE_LABEL in (node.metadata.labels or {})

    async def report(value: str | None) -> None:
        await orch.kube.patch(
            CONFIG_MAP, PUBIP_APPLIED_CONFIGMAP, {"data": {node_name: value}}, PUBIP_NAMESPACE
        )

    async def label(value: str | None) -> None:
        await orch.kube.patch(NODE, node_name, {"metadata": {"labels": {POOL_NODE_LABEL: value}}})

    async def desired() -> dict[str, str]:
        cm: Any = await orch.kube.get(CONFIG_MAP, PUBIP_DESIRED_CONFIGMAP, PUBIP_NAMESPACE)
        return cm.data or {}

    async def observed() -> list[PublicIpObserved]:
        return [o for o in await orch_restricted.list_public_ips() if o.instance == instance]

    if not pooled:
        await label("hami")
    await orch_restricted.ensure_namespace(ns)
    try:
        await orch_restricted.apply_public_ip(spec)
        svc: Any = await orch.kube.get(SERVICE, name, ns)
        assert (svc.spec.type, svc.spec.load_balancer_class) == ("LoadBalancer", PUBIP_LB_CLASS)
        assert [p.node_port for p in svc.spec.ports] == [None]
        assert [i.ip for i in svc.status.load_balancer.ingress] == [bind]

        both = (("TCP", 22), ("UDP", 5000))
        await orch_restricted.apply_public_ip(replace(spec, ports=both))
        changed: Any = await orch.kube.get(SERVICE, name, ns)
        assert changed.metadata.uid == svc.metadata.uid
        assert tuple((p.protocol, p.port) for p in changed.spec.ports) == both
        assert [i.ip for i in changed.status.load_balancer.ingress] == [bind]
        policy: Any = await orch.kube.get(NETWORK_POLICY, name, ns)
        assert tuple((p.protocol, p.port) for p in policy.spec.ingress[0].ports) == both

        await orch_restricted.write_public_ip_addresses({node_name: [bind], "gone": ["10.24.2.78"]})
        await orch_restricted.write_public_ip_addresses({node_name: [bind]})
        assert await desired() == {node_name: bind}

        await report(f"another-boot={bind}")
        assert node_name not in await orch_restricted.public_ip_nodes()
        await report(f"{boot_id}={bind}")
        assert (await orch_restricted.public_ip_nodes())[node_name] == PublicIpNode(
            boot_id=boot_id, addresses=frozenset({bind})
        )

        await orch_restricted.apply_public_ip_egress(spec, node="elsewhere", boot_id="old")
        await orch_restricted.apply_public_ip_egress(spec, node=node_name, boot_id=boot_id)
        assert await observed() == [
            PublicIpObserved(
                instance=instance, namespace=ns, egress_node=node_name, egress_boot=boot_id
            )
        ]

        for _ in range(2):
            await orch_restricted.delete_public_ip_egress(instance)
            await orch_restricted.delete_public_ip(ns, instance)
        assert await observed() == []
        await orch_restricted.write_public_ip_addresses({})
        assert await desired() == {}
    finally:
        await orch.delete_public_ip_egress(instance)
        await orch.write_public_ip_addresses({})
        await report(None)
        if not pooled:
            await label(None)
        await orch.kube.delete(NAMESPACE, ns)
