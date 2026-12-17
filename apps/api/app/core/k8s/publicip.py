"""Public IP objects, built without calling the API. Tenant namespace: the LoadBalancer Service
of the platform's own class and the NetworkPolicy opening its ports to public sources. Cluster:
the CiliumEgressGatewayPolicy sending the instance's Internet traffic out with the same address.
Every object carries PUBIP_LABEL=<instance name>."""

import ipaddress
from collections.abc import Iterable
from typing import Any

from kubernetes_asyncio import client

from app.core.k8s.base import (
    EGRESS_POLICY_GROUP,
    EGRESS_POLICY_VERSION,
    INSTANCE_LABEL,
    PRIVATE_CIDRS,
    PUBIP_BOOT_ANNOTATION,
    PUBIP_LABEL,
    PUBIP_LB_CLASS,
    PublicIpSpec,
    pubip_egress_policy_name,
    pubip_object_name,
)

HOSTNAME_LABEL = "kubernetes.io/hostname"
POD_NAMESPACE_LABEL = "io.kubernetes.pod.namespace"


def _meta(spec: PublicIpSpec) -> "client.V1ObjectMeta":
    return client.V1ObjectMeta(
        name=pubip_object_name(spec.instance),
        namespace=spec.namespace,
        labels={PUBIP_LABEL: spec.instance},
    )


def build_public_ip_service(spec: PublicIpSpec) -> "client.V1Service":
    """No controller serves the class, so only the platform assigns the address (written to the
    status afterwards). externalTrafficPolicy Local keeps the client address; no node ports."""
    return client.V1Service(
        metadata=_meta(spec),
        spec=client.V1ServiceSpec(
            type="LoadBalancer",
            load_balancer_class=PUBIP_LB_CLASS,
            allocate_load_balancer_node_ports=False,
            external_traffic_policy="Local",
            selector={INSTANCE_LABEL: spec.instance},
            ports=[
                client.V1ServicePort(
                    name=f"{protocol.lower()}-{port}",
                    protocol=protocol,
                    port=port,
                    target_port=port,
                )
                for protocol, port in spec.ports
            ],
        ),
    )


def public_ip_status(spec: PublicIpSpec) -> dict[str, Any]:
    """Body of the Service status patch: Cilium answers on the addresses found here."""
    return {"status": {"loadBalancer": {"ingress": [{"ip": spec.bind_address, "ipMode": "VIP"}]}}}


def build_public_ip_netpol(spec: PublicIpSpec) -> "client.V1NetworkPolicy":
    """Adds to tenant-default: the opened ports from anywhere but the private ranges."""
    return client.V1NetworkPolicy(
        metadata=_meta(spec),
        spec=client.V1NetworkPolicySpec(
            pod_selector=client.V1LabelSelector(match_labels={INSTANCE_LABEL: spec.instance}),
            policy_types=["Ingress"],
            ingress=[
                client.V1NetworkPolicyIngressRule(
                    _from=[
                        client.V1NetworkPolicyPeer(
                            ip_block=client.V1IPBlock(cidr="0.0.0.0/0", _except=PRIVATE_CIDRS)
                        )
                    ],
                    ports=[
                        client.V1NetworkPolicyPort(protocol=protocol, port=port)
                        for protocol, port in spec.ports
                    ],
                )
            ],
        ),
    )


def build_egress_policy(spec: PublicIpSpec, *, node: str, boot_id: str) -> dict[str, Any]:
    """The shape admission policy 1 pins: one instance of one tenant namespace, one node by host
    name, one egress address. Private destinations keep the node's address."""
    return {
        "apiVersion": f"{EGRESS_POLICY_GROUP}/{EGRESS_POLICY_VERSION}",
        "kind": "CiliumEgressGatewayPolicy",
        "metadata": {
            "name": pubip_egress_policy_name(spec.instance),
            "labels": {PUBIP_LABEL: spec.instance},
            "annotations": {PUBIP_BOOT_ANNOTATION: boot_id},
        },
        "spec": {
            "selectors": [
                {
                    "podSelector": {
                        "matchLabels": {
                            INSTANCE_LABEL: spec.instance,
                            POD_NAMESPACE_LABEL: spec.namespace,
                        }
                    }
                }
            ],
            "destinationCIDRs": ["0.0.0.0/0"],
            "excludedCIDRs": list(PRIVATE_CIDRS),
            "egressGateway": {
                "nodeSelector": {"matchLabels": {HOSTNAME_LABEL: node}},
                "egressIP": spec.bind_address,
            },
        },
    }


def render_addresses(addresses: Iterable[str]) -> str:
    """Value of one node's key in ConfigMap `desired`, as the agent parses it."""
    return ",".join(sorted(set(addresses), key=ipaddress.IPv4Address))


def parse_report(value: str) -> tuple[str, frozenset[str]] | None:
    """`<boot id>=<a,b>` of ConfigMap `applied`; None when it is not of that form."""
    boot_id, sep, rest = value.partition("=")
    if not sep or not boot_id:
        return None
    return boot_id, frozenset(a for a in rest.split(",") if a)
