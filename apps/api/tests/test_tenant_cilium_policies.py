"""The tenant policies of deploy/cluster/cilium-policies.yaml against the code they complete."""

from pathlib import Path
from typing import Any

import yaml

from app.core.k8s.base import INSTANCE_LABEL, PRIVATE_CIDRS

POLICY_FILE = Path(__file__).resolve().parents[3] / "deploy" / "cluster" / "cilium-policies.yaml"


def _policy(name: str) -> dict[str, Any]:
    for doc in yaml.safe_load_all(POLICY_FILE.read_text(encoding="utf-8")):
        if doc and doc["metadata"]["name"] == name:
            return doc
    raise AssertionError(f"{POLICY_FILE.name} has no policy {name}")


def _selects_instances(policy: dict[str, Any]) -> bool:
    return policy["spec"]["endpointSelector"]["matchExpressions"] == [
        {"key": INSTANCE_LABEL, "operator": "Exists"}
    ]


def test_ping_reaches_public_addresses_only() -> None:
    """Fails when the ICMP rule and the tenant NetworkPolicy disagree on the closed ranges: an
    instance could ping a private, metadata or platform address it cannot otherwise reach."""
    policy = _policy("superdl-tenant-icmp-egress")
    assert _selects_instances(policy)
    (rule,) = policy["spec"]["egress"]
    (cidr,) = rule["toCIDRSet"]
    assert cidr["cidr"] == "0.0.0.0/0"
    assert set(cidr["except"]) == set(PRIVATE_CIDRS)
    assert rule["icmps"] == [{"fields": [{"type": 8, "family": "IPv4"}]}]
    assert set(rule) == {"toCIDRSet", "icmps"}


def test_instances_are_denied_every_node() -> None:
    """Fails when instances may open connections to cluster nodes: with every UDP port open, a
    node on a public address would expose its overlay and control-plane ports to tenants."""
    policy = _policy("superdl-tenant-node-egress-deny")
    assert _selects_instances(policy)
    assert policy["spec"]["egressDeny"] == [
        {"toEntities": ["host", "remote-node", "kube-apiserver"]}
    ]
    assert "egress" not in policy["spec"]
