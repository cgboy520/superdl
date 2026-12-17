"""Tenant network policies, built without calling the API: the CiliumNetworkPolicy every tenant
namespace carries and the one that opens an instance's mapped ports."""

from collections.abc import Iterable, Sequence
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
#: Cluster nodes as a destination, whatever their address.
NODE_ENTITIES = ("host", "remote-node", "kube-apiserver")
LAST_PORT = 65535


def _in_namespace(namespace: str, **labels: str) -> dict[str, Any]:
    return {"matchLabels": {POD_NAMESPACE_LABEL: namespace, **labels}}


def _tcp(ports: Iterable[int]) -> list[dict[str, Any]]:
    return [{"ports": [{"port": str(port), "protocol": "TCP"} for port in ports]}]


def _port_range(first: int, last: int, protocol: str) -> dict[str, Any]:
    port: dict[str, Any] = {"port": str(first), "protocol": protocol}
    if last > first:
        port["endPort"] = last
    return port


def _allowed_destinations(allow: Sequence[tuple[str, int]]) -> list[dict[str, Any]]:
    """One egress rule per network of the deployment's allow-list."""
    ports: dict[str, list[int]] = {}
    for network, port in sorted(allow):
        ports.setdefault(network, []).append(port)
    return [{"toCIDR": [network], "toPorts": _tcp(ports[network])} for network in ports]


def _node_deny(open_ports: Sequence[int]) -> dict[str, Any]:
    """Nodes and the API server: everything, or with open ports every TCP port but those and
    every UDP port (a deny wins over the allow of a listed destination)."""
    rule: dict[str, Any] = {"toEntities": list(NODE_ENTITIES)}
    if not open_ports:
        return rule
    closed: list[dict[str, Any]] = []
    first = 1
    for port in [*sorted(set(open_ports)), LAST_PORT + 1]:
        if first < port:
            closed.append(_port_range(first, port - 1, "TCP"))
        first = port + 1
    closed.append(_port_range(1, LAST_PORT, "UDP"))
    rule["toPorts"] = [{"ports": closed}]
    return rule


def build_tenant_policy(
    namespace: str, egress_allow: Sequence[tuple[str, int]] = ()
) -> dict[str, Any]:
    """Every Pod of a tenant namespace. In: the namespace itself (one account's instances), the
    gateway data plane, the account's private-network gateways. Out: the same peers, cluster DNS,
    the Internet without the private ranges and the deployment's allow-list (network, TCP port);
    never a cluster node or the API server, whatever their address, outside that list, and never
    the blocked TCP ports. Mapped ports are opened per instance (build_port_policy)."""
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
                *_allowed_destinations(egress_allow),
            ],
            "egressDeny": [
                _node_deny([port for _network, port in egress_allow]),
                {"toCIDRSet": [{"cidr": "0.0.0.0/0"}], "toPorts": _tcp(EGRESS_BLOCKED_TCP_PORTS)},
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
                    "toPorts": _tcp(ports),
                }
            ],
        },
    }
