"""Export the instance Pod, the prewarm Job and its Pod template, the private-network gateway
objects, the objects of a public IP binding (its egress policy needs the CiliumEgressGatewayPolicy
CRD in the cluster) and a static CephFS PV as admission probe manifests, plus deny-*.yaml variants
of an L3-attached instance Pod and of a privileged Kata instance Pod the tenant Pod baseline policy
must refuse, and of the PV and the namespace the platform SA write scope must refuse.

Usage: uv run python scripts/render_admission_probes.py <output dir>
Output: <name>.yaml (object) and <name>.as (the --as identity for dry-run; empty = current
identity).
"""

import copy
import pathlib
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import yaml
from kubernetes_asyncio import client

from app.core.gpu_adapter import POOL_CPU, POOL_HAMI, POOL_KATA, POOL_MIG, build_gpu_request
from app.core.k8s.base import (
    NETGW_NAMESPACE,
    PRIVATE_CIDRS,
    CephVolumeSpec,
    InstancePodSpec,
    NetgwAttach,
    NetgwInstanceForward,
    NetgwIntranetForward,
    NetgwSpec,
    PodVolumeMount,
    PublicIpSpec,
)
from app.core.k8s.kube_memory import to_dict
from app.core.k8s.netgw import (
    build_netgw_deployment,
    build_netgw_netpol,
    build_netgw_secret,
    build_netgw_services,
    build_tenant_services,
)
from app.core.k8s.orchestrator import (
    build_ceph_pv,
    build_instance_pod,
    build_prewarm_job,
)
from app.core.k8s.publicip import (
    build_egress_policy,
    build_public_ip_netpol,
    build_public_ip_service,
)

TENANT_NS = "tenant-probe"
PLATFORM_NS = "superdl"
SA = "system:serviceaccount:superdl:"
JOB_CONTROLLER = "system:serviceaccount:kube-system:job-controller"
REPLICASET_CONTROLLER = "system:serviceaccount:kube-system:replicaset-controller"
NETGW_PROBE = NetgwSpec(
    uuid="0" * 32,
    tenant_namespace=TENANT_NS,
    socks_name="probe",
    image="registry.invalid/superdl/superdl-netgw@sha256:" + "0" * 64,
    spec_json="{}",
    egress_ports=(("udp", 51820),),
    intranet=(NetgwIntranetForward(forward_id=1, name="nas", port=2049, listen_port=20000),),
    instance=(NetgwInstanceForward(forward_id=2, instance_name="probe", port=22),),
    bandwidth_mbps=100,
    image_pull_secret="superdl-registry-pull",
    l3=True,
)
PUBIP_PROBE = PublicIpSpec(
    namespace=TENANT_NS,
    instance="probe",
    bind_address="10.24.2.5",
    ports=(("TCP", 22), ("UDP", 5000)),
)
NETGW_ATTACH_PROBE = NetgwAttach(
    gateway_uuid="0" * 32, image=NETGW_PROBE.image, config_json='{"version": 1}'
)


def _instance_spec(name: str, gpu_req: object) -> InstancePodSpec:
    req = gpu_req
    return InstancePodSpec(
        namespace=TENANT_NS,
        name=name,
        image="registry.invalid/probe:0",
        gpu_resources=req.resources,  # type: ignore[attr-defined]
        runtime_class=req.runtime_class,  # type: ignore[attr-defined]
        host_users=req.host_users,  # type: ignore[attr-defined]
        vcpu=1,
        mem_gb=1,
        system_disk_pvc=f"{name}-root",
        ssh_node_port=31999,
        jupyter_host=f"{name}.app.example.invalid",
        secret_env={"JUPYTER_TOKEN": "probe"},
        node_selector=req.node_selector,  # type: ignore[attr-defined]
        node_pools=req.node_pools,  # type: ignore[attr-defined]
        scheduler_name=req.scheduler_name,  # type: ignore[attr-defined]
        annotations=dict(req.annotations),  # type: ignore[attr-defined]
        image_pull_secret="superdl-registry-pull",
    )


def _pod_from_job(job: client.V1Job, name: str, namespace: str) -> client.V1Pod:
    """Turn the Job's Pod template into a standalone Pod."""
    tpl = job.spec.template
    return client.V1Pod(
        api_version="v1",
        kind="Pod",
        metadata=client.V1ObjectMeta(name=name, namespace=namespace, labels=tpl.metadata.labels),
        spec=tpl.spec,
    )


def _netgw_objects() -> list[tuple[str, object, str]]:
    """Gateway objects as tenant-mgr writes them, plus the Pod the ReplicaSet controller creates
    from the Deployment template (admission policy 4 judges that Pod)."""
    mgr = SA + "superdl-tenant-mgr"
    deployment = build_netgw_deployment(NETGW_PROBE)
    tpl = deployment.spec.template  # type: ignore[union-attr]
    pod = client.V1Pod(
        metadata=client.V1ObjectMeta(
            name="netgw-probe", namespace=NETGW_NAMESPACE, labels=tpl.metadata.labels
        ),
        spec=tpl.spec,
    )
    out: list[tuple[str, object, str]] = [
        ("netgw-deployment", deployment, mgr),
        ("netgw-pod", pod, REPLICASET_CONTROLLER),
        ("netgw-secret", build_netgw_secret(NETGW_PROBE), mgr),
        ("netgw-netpol", build_netgw_netpol(NETGW_PROBE, except_cidrs=PRIVATE_CIDRS), mgr),
    ]
    services = build_netgw_services(NETGW_PROBE) + build_tenant_services(NETGW_PROBE)
    out.extend((f"netgw-service-{i}", svc, mgr) for i, svc in enumerate(services))
    return out


def _pubip_objects() -> list[tuple[str, object, str]]:
    """What a public IP binding puts into the tenant namespace."""
    mgr = SA + "superdl-tenant-mgr"
    return [
        ("pubip-service", build_public_ip_service(PUBIP_PROBE), mgr),
        ("pubip-netpol", build_public_ip_netpol(PUBIP_PROBE), mgr),
    ]


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    """Mutator setting a dotted path below the Pod dict (`spec.initContainers.0.image`)."""

    def apply(pod: dict[str, Any]) -> None:
        *head, last = path.split(".")
        node: Any = pod
        for key in head:
            node = node[int(key)] if key.isdigit() else node.setdefault(key, {})
        node[int(last) if last.isdigit() else last] = value

    return apply


def _drop(path: str) -> Callable[[dict[str, Any]], None]:
    def mutate(obj: dict[str, Any]) -> None:
        *parents, leaf = path.split(".")
        node: Any = obj
        for part in parents:
            node = node[int(part)] if part.isdigit() else node[part]
        node.pop(leaf)

    return mutate


def _attach_as_container(pod: dict[str, Any]) -> None:
    pod["spec"]["containers"].append(pod["spec"].pop("initContainers")[0])


def _annotate(key: str, value: str) -> Callable[[dict[str, Any]], None]:
    def apply(pod: dict[str, Any]) -> None:
        pod["metadata"].setdefault("annotations", {})[key] = value

    return apply


def _add_container(field: str, container: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    def apply(pod: dict[str, Any]) -> None:
        pod["spec"].setdefault(field, []).append(container)

    return apply


def _add_volume(volume: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    def apply(pod: dict[str, Any]) -> None:
        pod["spec"]["volumes"].append(volume)

    return apply


def _deny_probes(attached: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Variants of the attached instance Pod, each breaking one rule of the tenant Pod baseline
    policy (the netgw-attach exception, and the PSA baseline controls the policy enforces)."""
    init = "spec.initContainers.0"
    cases: dict[str, Callable[[dict[str, Any]], None]] = {
        "attach-as-container": _attach_as_container,
        "attach-other-image": _set(f"{init}.image", "busybox:1.37"),
        "attach-extra-capability": _set(
            f"{init}.securityContext.capabilities.add", ["NET_ADMIN", "SYS_ADMIN"]
        ),
        "attach-writable-root": _set(f"{init}.securityContext.readOnlyRootFilesystem", False),
        "attach-env": _set(f"{init}.env", [{"name": "X", "value": "1"}]),
        "attach-sidecar": _set(f"{init}.restartPolicy", "Always"),
        "attach-extra-mount": _set(
            f"{init}.volumeMounts", [{"name": "system-disk", "mountPath": "/root"}]
        ),
        "netadmin-other-init": _set(f"{init}.name", "setup"),
        "workspace-netadmin": _set(
            "spec.containers.0.securityContext.capabilities.add", ["NET_ADMIN"]
        ),
        "workspace-sysadmin": _set(
            "spec.containers.0.securityContext.capabilities.add", ["SYS_ADMIN"]
        ),
        "workspace-keeps-defaults": _drop("spec.containers.0.securityContext.capabilities.drop"),
        "workspace-privileged": _set("spec.containers.0.securityContext.privileged", True),
        "workspace-seccomp-unconfined": _set(
            "spec.containers.0.securityContext.seccompProfile", {"type": "Unconfined"}
        ),
        "source-check-off": _annotate("config.cilium.io/disable-source-ip-verification", "true"),
        "host-port": _set("spec.containers.0.ports", [{"containerPort": 8080, "hostPort": 8080}]),
        "proc-unmasked": _set("spec.containers.0.securityContext.procMount", "Unmasked"),
        "sysctl": _set(
            "spec.securityContext.sysctls", [{"name": "net.ipv4.ip_forward", "value": "0"}]
        ),
        "apparmor-unconfined": _set(
            "spec.containers.0.securityContext.appArmorProfile", {"type": "Unconfined"}
        ),
        "selinux-user": _set("spec.securityContext.seLinuxOptions", {"user": "system_u"}),
        "selinux-type": _set("spec.containers.0.securityContext.seLinuxOptions", {"type": "spc_t"}),
    }
    out: list[tuple[str, dict[str, Any]]] = []
    for name, mutate in cases.items():
        pod = copy.deepcopy(attached)
        pod["metadata"]["name"] = f"deny-{name}"
        mutate(pod)
        out.append((f"deny-{name}", pod))
    return out


#: A tenant namespace that would let its Pods switch off source-address verification.
NAMESPACE_DENY: dict[str, Any] = {
    "apiVersion": "v1",
    "kind": "Namespace",
    "metadata": {
        "name": "tenant-deny-datapath-delegation",
        "labels": {"superdl.io/managed": "true"},
        "annotations": {"config.cilium.io/delegate-source-ip-verification": "true"},
    },
}


def _kata_deny_probes(kata: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Variants of the privileged Kata instance Pod: the workspace is privileged inside its VM,
    everything that reaches the host or widens the VM's contents stays refused."""
    privileged = {"privileged": True}
    plain = {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]},
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    cases: dict[str, Callable[[dict[str, Any]], None]] = {
        "kata-host-path": _add_volume({"name": "host", "hostPath": {"path": "/"}}),
        "kata-host-network": _set("spec.hostNetwork", True),
        "kata-host-pid": _set("spec.hostPID", True),
        "kata-host-port": _set(
            "spec.containers.0.ports", [{"containerPort": 8080, "hostPort": 8080}]
        ),
        "kata-node-name": _set("spec.nodeName", "probe-node"),
        "kata-token-mounted": _set("spec.automountServiceAccountToken", True),
        "kata-privileged-init": _add_container(
            "initContainers",
            {"name": "setup", "image": "busybox:1.37", "securityContext": privileged},
        ),
        "kata-privileged-sidecar": _add_container(
            "containers",
            {"name": "helper", "image": "busybox:1.37", "securityContext": privileged},
        ),
        "kata-nvidia-env": _set(
            "spec.containers.0.env", [{"name": "NVIDIA_VISIBLE_DEVICES", "value": "all"}]
        ),
        "kata-plain-sidecar": _add_container(
            "containers", {"name": "helper", "image": "busybox:1.37", "securityContext": plain}
        ),
        "kata-plain-init": _add_container(
            "initContainers", {"name": "setup", "image": "busybox:1.37", "securityContext": plain}
        ),
        "kata-secret-volume": _add_volume({"name": "extra", "secret": {"secretName": "probe"}}),
        "kata-hypervisor-annotation": _annotate(
            "io.katacontainers.config.hypervisor.kernel_params", "probe"
        ),
    }
    out: list[tuple[str, dict[str, Any]]] = []
    for name, mutate in cases.items():
        pod = copy.deepcopy(kata)
        pod["metadata"]["name"] = f"deny-{name}"
        mutate(pod)
        out.append((f"deny-{name}", pod))
    return out


CEPH_PV_PROBE = CephVolumeSpec(
    namespace=TENANT_NS,
    pvc_name="disk-probe",
    pv_name="superdl-u0-disk-probe",
    secret_name="ceph-u0-disk-probe",
    cluster_id="00000000-0000-0000-0000-000000000000",
    fs_name="cephfs",
    root_path="/volumes/probe/u0-disk-probe/0",
    client_id="probe.u0-disk-probe",
    client_key="AQBprobe==",
    size_gb=1,
    mount_options="ms_mode=prefer-crc",
)


def _pv_deny_probes(pv: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Variants of the static CephFS PV, each breaking one rule of the platform SA PV scope."""
    csi = "spec.csi"
    cases: dict[str, Callable[[dict[str, Any]], None]] = {
        "pv-hostpath": lambda d: (
            d["spec"].pop("csi"),
            d["spec"].__setitem__("hostPath", {"path": "/"}),
        ),
        "pv-other-driver": _set(f"{csi}.driver", "rbd.csi.ceph.com"),
        "pv-dynamic": _drop(f"{csi}.volumeAttributes.staticVolume"),
        "pv-secret-elsewhere": _set(f"{csi}.nodeStageSecretRef.namespace", "kube-system"),
        "pv-claim-elsewhere": _set("spec.claimRef.namespace", "superdl"),
        "pv-delete-policy": _set("spec.persistentVolumeReclaimPolicy", "Delete"),
        "pv-publish-secret": _set(
            f"{csi}.nodePublishSecretRef", {"name": "x", "namespace": TENANT_NS}
        ),
    }
    out: list[tuple[str, dict[str, Any]]] = []
    for name, mutate in cases.items():
        obj = copy.deepcopy(pv)
        obj["metadata"]["name"] = f"deny-{name}"
        mutate(obj)
        out.append((f"deny-{name}", obj))
    return out


def main(out_dir: pathlib.Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    objects: list[tuple[str, object, str]] = []

    shapes = {
        "instance-cpu": build_gpu_request(
            pool_label=POOL_CPU,
            gpu_count=0,
            gpu_cores_pct=0,
            vram_gb=0,
            mig_profile=None,
            cpu_pools=(POOL_CPU, POOL_HAMI),
        ),
        "instance-hami-k3s": build_gpu_request(
            pool_label=POOL_HAMI,
            gpu_count=1,
            gpu_cores_pct=50,
            vram_gb=32,
            mig_profile=None,
            gpu_model="GB10",
            distro="k3s",
        ),
        "instance-hami-rke2": build_gpu_request(
            pool_label=POOL_HAMI,
            gpu_count=1,
            gpu_cores_pct=50,
            vram_gb=32,
            mig_profile=None,
            distro="rke2",
        ),
        "instance-mig": build_gpu_request(
            pool_label=POOL_MIG, gpu_count=1, gpu_cores_pct=100, vram_gb=20, mig_profile="1g.20gb"
        ),
        "instance-kata": build_gpu_request(
            pool_label=POOL_KATA, gpu_count=1, gpu_cores_pct=100, vram_gb=80, mig_profile=None
        ),
    }
    for name, req in shapes.items():
        objects.append(
            (name, build_instance_pod(_instance_spec(name, req)), SA + "superdl-tenant-mgr")
        )

    disk_spec = _instance_spec("instance-with-disk", shapes["instance-hami-k3s"])
    disk_spec = replace(
        disk_spec,
        extra_mounts=(
            PodVolumeMount("disk-probe", "/data"),
            PodVolumeMount("orgmount-probe", "/mnt/org/probe", read_only=True),
        ),
    )
    objects.append(
        (
            "instance-with-disk",
            build_instance_pod(disk_spec),
            SA + "superdl-tenant-mgr",
        )
    )

    attached_spec = replace(
        _instance_spec("instance-l3", shapes["instance-hami-k3s"]), netgw=NETGW_ATTACH_PROBE
    )
    attached = build_instance_pod(attached_spec)
    objects.append(("instance-l3", attached, SA + "superdl-tenant-mgr"))

    prewarm_job = build_prewarm_job(
        PLATFORM_NS,
        "prewarm-probe",
        "probe-node",
        "registry.invalid/probe:0",
        "superdl-registry-pull",
    )
    objects.append(("prewarm-job", prewarm_job, SA + "superdl-prewarm"))
    objects.append(
        ("prewarm-pod", _pod_from_job(prewarm_job, "prewarm-probe", PLATFORM_NS), JOB_CONTROLLER)
    )

    objects.extend(_netgw_objects())
    objects.extend(_pubip_objects())
    objects.append(("ceph-pv", build_ceph_pv(CEPH_PV_PROBE), SA + "superdl-tenant-mgr"))

    kinds = {
        client.V1Pod: ("v1", "Pod"),
        client.V1Job: ("batch/v1", "Job"),
        client.V1Deployment: ("apps/v1", "Deployment"),
        client.V1Secret: ("v1", "Secret"),
        client.V1Service: ("v1", "Service"),
        client.V1NetworkPolicy: ("networking.k8s.io/v1", "NetworkPolicy"),
        client.V1PersistentVolume: ("v1", "PersistentVolume"),
    }
    rendered: list[tuple[str, dict[str, Any], str]] = []
    for name, obj, as_user in objects:
        obj.api_version, obj.kind = kinds[type(obj)]  # type: ignore[attr-defined]
        rendered.append((name, to_dict(obj), as_user))
    egress = build_egress_policy(PUBIP_PROBE, node="probe-node", boot_id="probe-boot")
    rendered.append(("pubip-egress-policy", egress, SA + "superdl-tenant-mgr"))
    attached_dict = next(d for n, d, _ in rendered if n == "instance-l3")
    rendered.extend(
        (name, pod, SA + "superdl-tenant-mgr") for name, pod in _deny_probes(attached_dict)
    )
    kata_dict = next(d for n, d, _ in rendered if n == "instance-kata")
    rendered.extend(
        (name, pod, SA + "superdl-tenant-mgr") for name, pod in _kata_deny_probes(kata_dict)
    )
    rendered.append(
        ("deny-namespace-datapath-delegation", NAMESPACE_DENY, SA + "superdl-tenant-mgr")
    )
    elsewhere = copy.deepcopy(kata_dict)
    elsewhere["metadata"].update(name="deny-kata-privileged-elsewhere", namespace="default")
    rendered.append(("deny-kata-privileged-elsewhere", elsewhere, REPLICASET_CONTROLLER))
    pv_dict = next(d for n, d, _ in rendered if n == "ceph-pv")
    rendered.extend((name, pv, SA + "superdl-tenant-mgr") for name, pv in _pv_deny_probes(pv_dict))
    for name, data, as_user in rendered:
        (out_dir / f"{name}.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
        (out_dir / f"{name}.as").write_text(as_user)
    print(f"rendered {len(rendered)} probes into {out_dir}")  # noqa: T201


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)  # noqa: T201
        sys.exit(2)
    main(pathlib.Path(sys.argv[1]))
