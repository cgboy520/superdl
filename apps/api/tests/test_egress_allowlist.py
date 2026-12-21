"""The platform's egress allow-list against the code: every third-party host the backend calls is a
name of the provider policy in deploy/cluster/cilium-policies.yaml."""

import re
from pathlib import Path
from typing import Any

import yaml

from app.modules.billing.invoice_providers import PROVIDERS
from app.modules.billing.payment_channels.spec import CHANNELS

REPO = Path(__file__).resolve().parents[3]
POLICY_FILE = REPO / "deploy" / "cluster" / "cilium-policies.yaml"
APP = REPO / "apps" / "api" / "app"

HOST = re.compile(r"https://([a-z0-9-]+(?:\.[a-z0-9-]+)+)")
#: Hosts in the source that nothing calls: example values of settings.
NOT_CALLED = {"api.superdl.example.com"}
#: Gateway of each payment channel; the SDK-backed ones never spell it in our source.
CHANNEL_HOSTS = {
    "alipay": "openapi.alipay.com",
    "wechat": "api.mch.weixin.qq.com",
    "stripe": "api.stripe.com",
}


#: Domains each e-invoice service serves invoice files from (the host comes in its answers).
INVOICE_FILE_PATTERNS = {
    "nuonuo": {"*.jss.com.cn", "*.nuonuo.com"},
    "baiwang": {"*.baiwang.com"},
}


def _policy(name: str) -> dict[str, Any]:
    for doc in yaml.safe_load_all(POLICY_FILE.read_text(encoding="utf-8")):
        if doc and doc["metadata"]["name"] == name:
            return doc
    raise AssertionError(f"{POLICY_FILE.name} has no policy {name}")


def _fqdns(policy: dict[str, Any], kind: str = "matchName") -> set[str]:
    return {
        rule[kind]
        for egress in policy["spec"]["egress"]
        for rule in egress.get("toFQDNs", [])
        if kind in rule
    }


def _hosts_in_source() -> dict[str, str]:
    """Third-party host → the first source file that names it."""
    found: dict[str, str] = {}
    for path in sorted(APP.rglob("*.py")):
        for host in HOST.findall(path.read_text(encoding="utf-8")):
            found.setdefault(host, str(path.relative_to(REPO)))
    return {host: path for host, path in found.items() if host not in NOT_CALLED}


def test_every_host_the_backend_calls_is_allowed() -> None:
    """Fails when the backend calls a third-party host the platform's default-deny egress does not
    let through: the provider works in development and times out in the cluster."""
    allowed = _fqdns(_policy("superdl-platform-provider-egress"))
    missing = {host: path for host, path in _hosts_in_source().items() if host not in allowed}
    assert not missing, f"add to superdl-platform-provider-egress: {missing}"


def test_every_payment_channel_has_its_gateway_allowed() -> None:
    """Fails when a payment channel is added without naming its gateway here and in the policy:
    orders of that channel cannot be created or reconciled from the cluster."""
    allowed = _fqdns(_policy("superdl-platform-provider-egress"))
    assert set(CHANNEL_HOSTS) == set(CHANNELS) - {"mock"}
    assert set(CHANNEL_HOSTS.values()) <= allowed


def test_every_invoice_service_can_fetch_its_files() -> None:
    """Fails when an e-invoice service is added without its file domains: invoices are issued but
    their PDF / OFD never arrive and finance uploads each one by hand."""
    patterns = _fqdns(_policy("superdl-platform-provider-egress"), "matchPattern")
    assert set(INVOICE_FILE_PATTERNS) == {n for n, s in PROVIDERS.items() if not s.manual}
    assert set().union(*INVOICE_FILE_PATTERNS.values()) <= patterns


def test_provider_and_mail_policies_select_the_api_and_the_workers_only() -> None:
    """Fails when the allow-list reaches other workloads (the frontends, tenant Pods) or misses the
    worker, which sends notifications and reconciles payments."""
    for name in ("superdl-platform-provider-egress", "superdl-platform-smtp-egress"):
        selector = {
            expr["key"]: sorted(expr["values"])
            for expr in _policy(name)["spec"]["endpointSelector"]["matchExpressions"]
        }
        assert selector == {
            "k8s:io.kubernetes.pod.namespace": ["superdl"],
            "app": ["superdl-api", "superdl-worker"],
        }


def test_mail_egress_ships_closed() -> None:
    """Fails when the template opens mail egress to a real host: the relay is the operator's
    choice and the reserved .invalid name resolves nowhere."""
    assert _fqdns(_policy("superdl-platform-smtp-egress")) == {"smtp-relay.invalid"}
