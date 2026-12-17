"""Public IP objects, built without calling the API. Cluster: the CiliumPodIPPool holding one
bind address, which the instance's Pod takes as its own (traffic to and from the Internet keeps
it). Tenant namespace: the CiliumNetworkPolicy opening that Pod to the Internet on every port but
the blocked ones."""

import ipaddress
from collections.abc import Iterable, Sequence
from typing import Any

from app.core.k8s.base import (
    INSTANCE_LABEL,
    IP_POOL_SKIP_MASQUERADE_ANNOTATION,
    PUBIP_LABEL,
    PublicIpSpec,
    pubip_object_name,
    pubip_pool_name,
)
from app.core.k8s.policy import CILIUM_POLICY_API_VERSION

POOL_API_VERSION = "cilium.io/v2alpha1"


def build_address_pool(bind_address: str) -> dict[str, Any]:
    """One address, never masqueraded: the Pod that asks for the pool gets exactly this one."""
    return {
        "apiVersion": POOL_API_VERSION,
        "kind": "CiliumPodIPPool",
        "metadata": {
            "name": pubip_pool_name(bind_address),
            "labels": {PUBIP_LABEL: bind_address},
            "annotations": {IP_POOL_SKIP_MASQUERADE_ANNOTATION: "true"},
        },
        "spec": {"ipv4": {"cidrs": [f"{bind_address}/32"], "maskSize": 32}},
    }


def build_public_ip_policy(spec: PublicIpSpec, blocked_ports: Sequence[int]) -> dict[str, Any]:
    """Adds to tenant-default: every port and protocol from outside the cluster, except the
    blocked ports (TCP and UDP)."""
    rules: dict[str, Any] = {
        "endpointSelector": {"matchLabels": {INSTANCE_LABEL: spec.instance}},
        "ingress": [{"fromEntities": ["world"]}],
    }
    if blocked_ports:
        rules["ingressDeny"] = [
            {
                "fromEntities": ["world"],
                "toPorts": [
                    {
                        "ports": [
                            {"port": str(port), "protocol": protocol}
                            for port in blocked_ports
                            for protocol in ("TCP", "UDP")
                        ]
                    }
                ],
            }
        ]
    return {
        "apiVersion": CILIUM_POLICY_API_VERSION,
        "kind": "CiliumNetworkPolicy",
        "metadata": {
            "name": pubip_object_name(spec.instance),
            "namespace": spec.namespace,
            "labels": {PUBIP_LABEL: spec.instance},
        },
        "spec": rules,
    }


def render_addresses(addresses: Iterable[str]) -> str:
    """Value of one node's key in ConfigMap `desired`, as the agent parses it."""
    return ",".join(sorted(set(addresses), key=ipaddress.IPv4Address))
