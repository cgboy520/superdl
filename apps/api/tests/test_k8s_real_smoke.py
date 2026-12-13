"""Real K8s objects and disk lifecycle; skipped unless SUPERDL_TEST_KUBECONFIG is set."""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import pytest
from kubernetes import client as k8s_client

from app.core.config import get_settings
from app.core.k8s.base import (
    GATEWAY_API_GROUP,
    GATEWAY_API_VERSION,
    GATEWAY_APP_LISTENER,
    GATEWAY_NAME,
    HTTPROUTE_PLURAL,
    NETGW_LABEL,
    NETGW_NAMESPACE,
    POOL_NODE_LABEL,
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
from app.core.k8s.real import MANAGED_LABEL, PRIVATE_CIDRS, RealOrchestrator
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


@pytest.fixture(scope="module")
def orch() -> RealOrchestrator:
    """RealOrchestrator against the cluster; SUPERDL_TEST_KUBECONFIG becomes the standard KUBECONFIG
    for the client."""
    use_kubeconfig(os.environ["SUPERDL_TEST_KUBECONFIG"])
    return RealOrchestrator()


@pytest.fixture(scope="module")
def orch_restricted() -> RealOrchestrator:
    """Orchestrator under the restricted identity (superdl-tenant-mgr SA): skipped without
    SUPERDL_TEST_KUBECONFIG_RESTRICTED."""
    path = os.environ.get("SUPERDL_TEST_KUBECONFIG_RESTRICTED")
    if not path:
        pytest.skip(
            "SUPERDL_TEST_KUBECONFIG_RESTRICTED unset (only the CI kind job injects the restricted"
            " identity)"
        )
    use_kubeconfig(path)
    return RealOrchestrator()


@pytest.fixture
async def namespace(orch: RealOrchestrator) -> AsyncIterator[str]:
    """One dedicated tenant ns per case, deleted at the end."""
    ns = f"tenant-smoke-{uuid.uuid4().hex[:8]}"
    await orch.ensure_namespace(ns)
    yield ns
    try:
        await asyncio.to_thread(orch.core.delete_namespace, ns)
    except k8s_client.ApiException as exc:
        if exc.status != 404:
            raise


async def _wait_pod_gone(orch: RealOrchestrator, namespace: str, name: str) -> None:
    deadline = asyncio.get_running_loop().time() + POD_GONE_TIMEOUT
    while True:
        status = await orch.get_status(namespace, name)
        if not status.exists:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"pod {name} deletion timed out")
        await asyncio.sleep(0.5)


async def _wait_pvc_gone(orch: RealOrchestrator, namespace: str, pvc_name: str) -> None:
    """Wait for the PVC to really vanish (404 only once the finalizers are cleared)."""
    deadline = asyncio.get_running_loop().time() + PVC_GONE_TIMEOUT
    while True:
        try:
            orch.core.read_namespaced_persistent_volume_claim(pvc_name, namespace)
        except k8s_client.ApiException as exc:
            if exc.status == 404:
                return
            raise
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"pvc {pvc_name} deletion timed out")
        await asyncio.sleep(0.5)


async def test_namespace_security_baseline(orch: RealOrchestrator, namespace: str) -> None:
    """Tenant namespace PSA, NetworkPolicy, quota and per-disk PVC apply idempotently."""
    await orch.ensure_namespace(namespace)

    ns: Any = orch.core.read_namespace(namespace)
    assert ns.metadata.labels[MANAGED_LABEL] == "true"
    assert ns.metadata.labels["pod-security.kubernetes.io/enforce"] == "privileged"
    assert ns.metadata.labels["pod-security.kubernetes.io/audit"] == "restricted"

    netpol: Any = orch.net.read_namespaced_network_policy("tenant-default", namespace)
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

    quota: Any = orch.core.read_namespaced_resource_quota("tenant-quota", namespace)
    assert quota.spec is not None and "pods" in quota.spec.hard
    assert "requests.cpu" in quota.spec.hard and "limits.ephemeral-storage" in quota.spec.hard

    disk = _ceph_volume(namespace, data_disk_pvc_name("a" * 32), "u1-disk-" + "a" * 32)
    await orch.ensure_ceph_volume(disk)
    await orch.ensure_ceph_volume(disk)
    created: Any = orch.core.read_namespaced_persistent_volume_claim(disk.pvc_name, namespace)
    assert created.spec.access_modes == ["ReadWriteMany"]
    assert created.spec.volume_name == disk.pv_name
    await wait_pvc_bound(orch.core, namespace, disk.pvc_name)
    pv: Any = orch.core.read_persistent_volume(disk.pv_name)
    assert pv.spec.csi.volume_attributes["staticVolume"] == "true"
    secret: Any = orch.core.read_namespaced_secret(disk.secret_name, namespace)
    assert set(secret.data) == {"userID", "userKey"}
    await _delete_volume(orch, disk)
    await _delete_volume(orch, disk)
    await _wait_pvc_gone(orch, namespace, disk.pvc_name)


async def test_ensure_namespace_under_tenant_mgr_sa(orch_restricted: RealOrchestrator) -> None:
    """The superdl-tenant-mgr identity applies tenant namespace resources idempotently."""
    from kubernetes import config as k8s_config

    ns = f"tenant-rbac-{uuid.uuid4().hex[:8]}"
    await orch_restricted.ensure_namespace(ns)
    try:
        await orch_restricted.ensure_namespace(ns)
        ns_obj: Any = orch_restricted.core.read_namespace(ns)
        assert ns_obj.metadata.labels[MANAGED_LABEL] == "true"
        orch_restricted.core.read_namespaced_resource_quota("tenant-quota", ns)
        orch_restricted.core.read_namespaced_limit_range("tenant-defaults", ns)
        orch_restricted.net.read_namespaced_network_policy("tenant-default", ns)
    finally:
        k8s_config.load_kube_config(config_file=os.environ["SUPERDL_TEST_KUBECONFIG"])
        await asyncio.to_thread(k8s_client.CoreV1Api().delete_namespace, ns)


async def test_removed_node_bar_round_trip(orch: RealOrchestrator) -> None:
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


async def test_instance_lifecycle_and_disk_reclaim(orch: RealOrchestrator, namespace: str) -> None:
    """Full instance lifecycle: create (idempotent) → hardening assertions → delete the instance,
    keep the disk → reclaim the disk explicitly."""
    name = f"smoke-{uuid.uuid4().hex[:12]}"
    spec = InstancePodSpec(
        namespace=namespace,
        name=name,
        image="registry.invalid/smoke:0",
        gpu_resources={},
        runtime_class=None,
        host_users=True,
        vcpu=1,
        mem_gb=1,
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

    pod: Any = orch.core.read_namespaced_pod(name, namespace)
    assert pod.spec is not None
    token_env = next(e for e in pod.spec.containers[0].env if e.name == "JUPYTER_TOKEN")
    assert token_env.value is None
    assert token_env.value_from is not None
    assert token_env.value_from.secret_key_ref.name == f"jupyter-{name}"
    secret: Any = orch.core.read_namespaced_secret(f"jupyter-{name}", namespace)
    assert secret is not None
    sc = pod.spec.containers[0].security_context
    assert sc is not None
    assert sc.privileged is None and sc.allow_privilege_escalation is None
    assert sc.capabilities is not None and sc.capabilities.drop == ["ALL"]
    assert set(sc.capabilities.add or []) == set(TENANT_CAPABILITIES)
    assert sc.seccomp_profile is not None and sc.seccomp_profile.type == "RuntimeDefault"
    assert pod.spec.automount_service_account_token is False
    res = pod.spec.containers[0].resources
    assert res is not None
    assert res.limits is not None and res.limits.get("ephemeral-storage")
    assert res.requests is not None and res.requests.get("ephemeral-storage")

    pvc_name = instance_disk_pvc_name(name)
    orch.core.read_namespaced_persistent_volume_claim(pvc_name, namespace)
    svc: Any = orch.core.read_namespaced_service(name, namespace)
    assert svc.spec is not None and svc.spec.ports[0].node_port == 31999
    orch.core.read_namespaced_service(jupyter_service_name(name), namespace)
    route: Any = orch.custom.get_namespaced_custom_object(
        GATEWAY_API_GROUP, GATEWAY_API_VERSION, namespace, HTTPROUTE_PLURAL, name
    )
    parent = route["spec"]["parentRefs"][0]
    assert parent["name"] == GATEWAY_NAME and parent["sectionName"] == GATEWAY_APP_LISTENER

    await orch.delete_instance(namespace, name, force=True)
    await _wait_pod_gone(orch, namespace, name)
    orch.core.read_namespaced_persistent_volume_claim(pvc_name, namespace)
    with pytest.raises(k8s_client.ApiException) as exc_secret:
        orch.core.read_namespaced_secret(f"jupyter-{name}", namespace)
    assert exc_secret.value.status == 404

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


async def _delete_volume(orch: RealOrchestrator, spec: CephVolumeSpec) -> None:
    await orch.delete_ceph_volume(
        spec.namespace, pvc_name=spec.pvc_name, pv_name=spec.pv_name, secret_name=spec.secret_name
    )


def _netgw_service_names(orch: RealOrchestrator, namespace: str, gateway_uuid: str) -> set[str]:
    svcs: Any = orch.core.list_namespaced_service(
        namespace, label_selector=f"{NETGW_LABEL}={gateway_uuid}"
    )
    return {s.metadata.name for s in svcs.items}


async def test_netgw_converge_and_delete(orch: RealOrchestrator, namespace: str) -> None:
    """Fails when gateway objects do not converge (create, shrink on re-apply) or survive
    deletion in either namespace."""
    try:
        await asyncio.to_thread(
            orch.core.create_namespace,
            k8s_client.V1Namespace(metadata=k8s_client.V1ObjectMeta(name=NETGW_NAMESPACE)),
        )
    except k8s_client.ApiException as exc:
        if exc.status != 409:
            raise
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
    orch.apps.read_namespaced_deployment(name, NETGW_NAMESPACE)
    orch.net.read_namespaced_network_policy(name, NETGW_NAMESPACE)
    secret: Any = orch.core.read_namespaced_secret(name, NETGW_NAMESPACE)
    assert set(secret.data) == {"spec.json", "peers.json"}
    assert _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {name, f"{name}-1"}
    assert _netgw_service_names(orch, namespace, gw) == {"corp", "nas", f"{name}-2"}
    assert [s.uuid for s in await orch.list_netgw() if s.uuid == gw] == [gw]

    await orch.apply_netgw(replace(spec, l3=True))
    assert _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {name, f"{name}-1", f"{name}-hub"}
    l3_svc: Any = orch.core.read_namespaced_service(f"{name}-l3", namespace)
    assert l3_svc.spec.cluster_ip == "None" and l3_svc.spec.publish_not_ready_addresses is True

    await orch.apply_netgw(replace(spec, intranet=(), instance=()))
    assert _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {name}
    assert _netgw_service_names(orch, namespace, gw) == {"corp"}

    await orch.delete_netgw(gw)
    assert _netgw_service_names(orch, NETGW_NAMESPACE, gw) == set()
    assert _netgw_service_names(orch, namespace, gw) == set()
    for read in (
        lambda: orch.core.read_namespaced_secret(name, NETGW_NAMESPACE),
        lambda: orch.net.read_namespaced_network_policy(name, NETGW_NAMESPACE),
    ):
        with pytest.raises(k8s_client.ApiException) as exc_info:
            read()
        assert exc_info.value.status == 404


def _netgw_policy(orch: RealOrchestrator, namespace: str, gateway_uuid: str) -> Any:
    try:
        return orch.net.read_namespaced_network_policy(netgw_object_name(gateway_uuid), namespace)
    except k8s_client.ApiException as exc:
        if exc.status == 404:
            return None
        raise


async def test_netgw_org_converges_per_namespace_and_sweeps(
    orch: RealOrchestrator, namespace: str
) -> None:
    """Fails when an organization gateway leaves its admission policy or headless Service in a
    namespace whose instances were detached (a removed member would stay reachable), or when
    deletion misses a namespace."""
    try:
        await asyncio.to_thread(
            orch.core.create_namespace,
            k8s_client.V1Namespace(metadata=k8s_client.V1ObjectMeta(name=NETGW_NAMESPACE)),
        )
    except k8s_client.ApiException as exc:
        if exc.status != 409:
            raise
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
            assert _netgw_service_names(orch, ns, gw) == {f"{name}-l3"}
            policy: Any = _netgw_policy(orch, ns, gw)
            assert policy is not None
            assert policy.spec.pod_selector.match_labels == {"superdl.io/netgw-l3": gw}
        assert _netgw_service_names(orch, NETGW_NAMESPACE, gw) == {f"{name}-hub"}
        dep: Any = orch.apps.read_namespaced_deployment(name, NETGW_NAMESPACE)
        assert "superdl.io/tenant" not in dep.spec.template.metadata.labels

        await orch.apply_netgw(replace(spec, l3_namespaces=(namespace,)))
        assert _netgw_policy(orch, other, gw) is None
        assert _netgw_service_names(orch, other, gw) == set()
        gw_policy: Any = orch.net.read_namespaced_network_policy(name, NETGW_NAMESPACE)
        (peer,) = gw_policy.spec.ingress[0]._from
        assert peer.namespace_selector.match_expressions[0].values == [namespace]

        await orch.apply_netgw(replace(spec, l3_namespaces=()))
        gw_policy = orch.net.read_namespaced_network_policy(name, NETGW_NAMESPACE)
        assert not gw_policy.spec.ingress
        assert _netgw_policy(orch, namespace, gw) is None

        await orch.apply_netgw(spec)
        await orch.delete_netgw(gw)
        for ns in (namespace, other):
            assert _netgw_service_names(orch, ns, gw) == set()
            assert _netgw_policy(orch, ns, gw) is None
    finally:
        try:
            await asyncio.to_thread(orch.core.delete_namespace, other)
        except k8s_client.ApiException as exc:
            if exc.status != 404:
                raise


async def test_public_ip_objects_under_tenant_mgr_sa(
    orch: RealOrchestrator, orch_restricted: RealOrchestrator
) -> None:
    """Fails when the tenant worker's identity cannot write, change, read back or remove what a
    public IP binding needs on a real API server, when a port change replaces the Service (open
    connections would drop), or when a node report from another boot counts. Needs
    deploy/pubip/agent.yaml and the CiliumEgressGatewayPolicy CRD in the cluster."""
    from kubernetes import config as k8s_config

    merge = "application/merge-patch+json"
    ns = f"tenant-pubip-{uuid.uuid4().hex[:8]}"
    instance = f"box-{uuid.uuid4().hex[:8]}"
    bind = "10.24.2.77"
    spec = PublicIpSpec(namespace=ns, instance=instance, bind_address=bind, ports=(("TCP", 22),))
    name = pubip_object_name(instance)
    node: Any = orch.core.list_node().items[0]
    node_name, boot_id = node.metadata.name, node.status.node_info.boot_id
    pooled = POOL_NODE_LABEL in (node.metadata.labels or {})

    def report(value: str | None) -> None:
        orch.core.patch_namespaced_config_map(
            PUBIP_APPLIED_CONFIGMAP,
            PUBIP_NAMESPACE,
            {"data": {node_name: value}},
            _content_type=merge,
        )

    def label(value: str | None) -> None:
        body = {"metadata": {"labels": {POOL_NODE_LABEL: value}}}
        orch.core.patch_node(node_name, body, _content_type=merge)

    def desired() -> dict[str, str]:
        cm: Any = orch.core.read_namespaced_config_map(PUBIP_DESIRED_CONFIGMAP, PUBIP_NAMESPACE)
        return cm.data or {}

    async def observed() -> list[PublicIpObserved]:
        return [o for o in await orch_restricted.list_public_ips() if o.instance == instance]

    if not pooled:
        label("hami")
    await orch_restricted.ensure_namespace(ns)
    try:
        await orch_restricted.apply_public_ip(spec)
        svc: Any = orch.core.read_namespaced_service(name, ns)
        assert (svc.spec.type, svc.spec.load_balancer_class) == ("LoadBalancer", PUBIP_LB_CLASS)
        assert [p.node_port for p in svc.spec.ports] == [None]
        assert [i.ip for i in svc.status.load_balancer.ingress] == [bind]

        both = (("TCP", 22), ("UDP", 5000))
        await orch_restricted.apply_public_ip(replace(spec, ports=both))
        changed: Any = orch.core.read_namespaced_service(name, ns)
        assert changed.metadata.uid == svc.metadata.uid
        assert tuple((p.protocol, p.port) for p in changed.spec.ports) == both
        assert [i.ip for i in changed.status.load_balancer.ingress] == [bind]
        policy: Any = orch.net.read_namespaced_network_policy(name, ns)
        assert tuple((p.protocol, p.port) for p in policy.spec.ingress[0].ports) == both

        await orch_restricted.write_public_ip_addresses({node_name: [bind], "gone": ["10.24.2.78"]})
        await orch_restricted.write_public_ip_addresses({node_name: [bind]})
        assert desired() == {node_name: bind}

        report(f"another-boot={bind}")
        assert node_name not in await orch_restricted.public_ip_nodes()
        report(f"{boot_id}={bind}")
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
        assert desired() == {}
    finally:
        k8s_config.load_kube_config(config_file=os.environ["SUPERDL_TEST_KUBECONFIG"])
        await orch.delete_public_ip_egress(instance)
        await orch.write_public_ip_addresses({})
        report(None)
        if not pooled:
            label(None)
        await asyncio.to_thread(orch.core.delete_namespace, ns)
