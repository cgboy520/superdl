"""Tenant network policies, built without calling the API: the CiliumNetworkPolicy every tenant
namespace carries and the one that opens an instance's mapped ports."""

from collections.abc import Sequence
from typing import Any

from app.core.k8s.base import (
    EGRESS_BLOCKED_TCP_PORTS,
    GATEWAY_DATAPLANE_NAMESPACE,
    INSTANCE_LABEL,
    MANAGED_LABEL,
    NETGW_NAMESPACE,
    NETGW_TENANT_LABEL,
    PRIVATE_CIDRS,
)

CILIUM_POLICY_API_VERSION = "cilium.io/v2"
TENANT_POLICY_NAME = "tenant-default"
#: Cilium's label for a Pod's namespace.
POD_NAMESPACE_LABEL = "k8s:io.kubernetes.pod.namespace"
#: What a connection through a node port reads as: the client itself when the instance's own node
#: took it, a node when another one forwarded it.
NODE_PORT_SOURCES = ("world", "remote-node", "host")


def _in_namespace(namespace: str, **labels: str) -> dict[str, Any]:
    return {"matchLabels": {POD_NAMESPACE_LABEL: namespace, **labels}}


def build_tenant_policy(namespace: str) -> dict[str, Any]:
    """Every Pod of a tenant namespace. In: the namespace itself (one account's instances), the
    gateway data plane, the account's private-network gateways. Out: the same peers, cluster DNS
    and the Internet without the private ranges; never a cluster node or the API server, whatever
    their address, and never the blocked TCP ports. Mapped ports are opened per instance
    (build_port_policy)."""
    same_account: dict[str, Any] = {}
    netgw = _in_namespace(NETGW_NAMESPACE, **{NETGW_TENANT_LABEL: namespace})
    dns = _in_namespace("kube-system", **{"k8s-app": "kube-dns"})
    return {
        "apiVersion": CILIUM_POLICY_API_VERSION,
        "kind": "CiliumNetworkPolicy",
        "metadata": {
            "name": TENANT_POLICY_NAME,
            "namespace": namespace,
            "labels": {MANAGED_LABEL: "true"},
        },
        "spec": {
            "endpointSelector": {},
            "ingress": [
                {"fromEndpoints": [same_account]},
                {"fromEndpoints": [_in_namespace(GATEWAY_DATAPLANE_NAMESPACE)]},
                {"fromEndpoints": [netgw]},
            ],
            "egress": [
                {"toEndpoints": [same_account]},
                {"toEndpoints": [netgw]},
                {
                    "toEndpoints": [dns],
                    "toPorts": [
                        {
                            "ports": [
                                {"port": "53", "protocol": "UDP"},
                                {"port": "53", "protocol": "TCP"},
                            ]
                        }
                    ],
                },
                {"toCIDRSet": [{"cidr": "0.0.0.0/0", "except": list(PRIVATE_CIDRS)}]},
            ],
            "egressDeny": [
                {"toEntities": ["host", "remote-node", "kube-apiserver"]},
                {
                    "toCIDRSet": [{"cidr": "0.0.0.0/0"}],
                    "toPorts": [
                        {
                            "ports": [
                                {"port": str(port), "protocol": "TCP"}
                                for port in EGRESS_BLOCKED_TCP_PORTS
                            ]
                        }
                    ],
                },
            ],
        },
    }


def build_port_policy(namespace: str, instance: str, ports: Sequence[int]) -> dict[str, Any]:
    """Opens the instance's mapped ports to whatever reaches its node ports."""
    return {
        "apiVersion": CILIUM_POLICY_API_VERSION,
        "kind": "CiliumNetworkPolicy",
        "metadata": {
            "name": instance,
            "namespace": namespace,
            "labels": {INSTANCE_LABEL: instance, MANAGED_LABEL: "true"},
        },
        "spec": {
            "endpointSelector": {"matchLabels": {INSTANCE_LABEL: instance}},
            "ingress": [
                {
                    "fromEntities": list(NODE_PORT_SOURCES),
                    "toPorts": [
                        {"ports": [{"port": str(port), "protocol": "TCP"} for port in ports]}
                    ],
                }
            ],
        },
    }
