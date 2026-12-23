"""The TLS entry, the gateway behind it and the application name the same hostnames, ports and
paths: the Caddyfile, the Gateway listeners, the network policies and the code constants."""

import re
from pathlib import Path
from typing import Any

import yaml
from starlette.routing import Match

from app.core.k8s.base import (
    GATEWAY_APP_LISTENER,
    GATEWAY_DATAPLANE_NAMESPACE,
    GATEWAY_NAME,
    GATEWAY_SVC_LISTENER,
)
from app.main import app
from app.modules.services.service import ENDPOINT_SLUG_PREFIX

REPO = Path(__file__).resolve().parents[3]
K8S = REPO / "deploy/app/k8s"


def _docs(name: str) -> list[dict[str, Any]]:
    path = K8S / name if "/" not in name else REPO / name
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]


def _one(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


def _caddyfile() -> str:
    return _one(_docs("05-caddy.yaml"), "ConfigMap", "superdl-caddy")["data"]["Caddyfile"]


def _config() -> dict[str, str]:
    return _one(_docs("00-namespace-config.yaml"), "ConfigMap", "superdl-api-config")["data"]


def _listeners() -> dict[str, dict[str, Any]]:
    gateway = _one(_docs("04-gateway.yaml"), "Gateway", GATEWAY_NAME)
    return {lis["name"]: lis for lis in gateway["spec"]["listeners"]}


class TestOneSuffix:
    def test_entry_gateway_and_application_share_the_instance_suffix(self):
        """Fails when the suffix differs in one place: the entry issues certificates for
        hostnames no listener routes, or instances get URLs the entry does not serve."""
        suffix = _config()["SUPERDL_INSTANCE_DOMAIN_SUFFIX"]
        wildcard = f"*.{suffix}"
        assert re.search(rf"^{re.escape(wildcard)} \{{$", _caddyfile(), re.MULTILINE)
        listeners = _listeners()
        assert listeners[GATEWAY_APP_LISTENER]["hostname"] == wildcard
        assert listeners[GATEWAY_SVC_LISTENER]["hostname"] == wildcard

    def test_service_hosts_go_to_the_listener_that_authenticates(self):
        """Fails when the entry's split and the gateway's ports drift apart: service endpoints
        answer without their key, or every instance is asked for one."""
        caddyfile, listeners = _caddyfile(), _listeners()
        svc_port = listeners[GATEWAY_SVC_LISTENER]["port"]
        app_port = listeners[GATEWAY_APP_LISTENER]["port"]
        assert svc_port != app_port
        assert f"@service header_regexp Host ^{ENDPOINT_SLUG_PREFIX}\n" in caddyfile
        assert re.search(rf"handle @service \{{\s+import gateway {svc_port}\s+\}}", caddyfile)
        assert re.search(rf"handle \{{\s+import gateway {app_port}\s+\}}", caddyfile)
        policies = _docs("04-gateway.yaml")
        ext_auth = _one(policies, "SecurityPolicy", "superdl-svc-extauth")
        assert [t["sectionName"] for t in ext_auth["spec"]["targetRefs"]] == [GATEWAY_SVC_LISTENER]


class TestChain:
    def test_entry_reaches_the_gateway_service_it_names(self):
        """Fails when the gateway's Service is renamed on one side: every request is a 502."""
        proxy = _one(_docs("04-gateway.yaml"), "EnvoyProxy", "superdl-proxy")
        service = proxy["spec"]["provider"]["kubernetes"]["envoyService"]
        assert service["type"] == "ClusterIP"
        upstream = f"{service['name']}.{GATEWAY_DATAPLANE_NAMESPACE}.svc.cluster.local"
        assert f"reverse_proxy {upstream}:{{args[0]}} {{" in _caddyfile()

    def test_client_address_is_the_single_value_the_entry_sets(self):
        """Fails when the hop count, the header the entry sets or the addresses the API trusts
        disagree: per-IP limits, the admin allow-list and the audit log read a proxy's address or
        one the client chose."""
        assert "header_up X-Forwarded-For {client_ip}" in _caddyfile()
        policy = _one(_docs("04-gateway.yaml"), "ClientTrafficPolicy", "superdl-gateway")
        assert policy["spec"]["clientIPDetection"] == {"xForwardedFor": {"numTrustedHops": 1}}
        config = _config()
        assert config["FORWARDED_ALLOW_IPS"] == config["SUPERDL_TENANT_POD_CIDR"]
        entry = _one(_docs("05-caddy.yaml"), "Service", "superdl-caddy")
        assert entry["spec"]["externalTrafficPolicy"] == "Local"

    def test_gateway_accepts_the_entry_only(self):
        """Fails when another workload may connect to the gateway's listeners: it could name any
        client address, an allow-listed one included."""
        policy = _one(
            _docs("deploy/cluster/cilium-policies.yaml"),
            "CiliumClusterwideNetworkPolicy",
            "superdl-gateway-from-entry",
        )
        selector = policy["spec"]["endpointSelector"]["matchLabels"]
        assert selector["k8s:io.kubernetes.pod.namespace"] == GATEWAY_DATAPLANE_NAMESPACE
        assert selector["gateway.envoyproxy.io/owning-gateway-name"] == GATEWAY_NAME
        ports = {str(lis["port"]) for lis in _listeners().values()}
        open_to = {
            port["port"]: rule
            for rule in policy["spec"]["ingress"]
            for to in rule["toPorts"]
            for port in to["ports"]
        }
        for port in ports:
            assert open_to[port]["fromEndpoints"] == [
                {
                    "matchLabels": {
                        "k8s:io.kubernetes.pod.namespace": "superdl",
                        "app": "superdl-caddy",
                    }
                }
            ]
        assert all("fromEntities" not in open_to[port] for port in ports)


class TestQuestionAndHandshake:
    def test_entry_asks_the_route_the_api_serves(self):
        """Fails when the path moves on one side: no instance or service hostname gets a
        certificate."""
        match = re.search(
            r"ask http://superdl-api\.superdl\.svc\.cluster\.local(/\S+)", _caddyfile()
        )
        assert match is not None
        scope = {"type": "http", "path": match.group(1), "method": "GET", "root_path": ""}
        assert any(route.matches(scope)[0] is Match.FULL for route in app.routes)

    def test_workers_reach_the_port_they_are_pointed_at(self):
        """Fails when the address the workers handshake with is not the entry's TLS port or the
        policies do not open it: certificates are never warmed up and their expiry goes unread."""
        host, _, port = _config()["SUPERDL_TLS_EDGE_ADDR"].rpartition(":")
        entry = _one(_docs("05-caddy.yaml"), "Service", "superdl-caddy")
        assert host == "superdl-caddy.superdl.svc.cluster.local"
        https = next(p for p in entry["spec"]["ports"] if p["port"] == int(port))
        deployment = _one(_docs("05-caddy.yaml"), "Deployment", "superdl-caddy")
        container_ports = {
            p["name"]: p["containerPort"]
            for p in deployment["spec"]["template"]["spec"]["containers"][0]["ports"]
        }
        target = container_ports[https["targetPort"]]
        assert f"https_port {target}\n" in _caddyfile()
        egress = _one(_docs("09-networkpolicy.yaml"), "NetworkPolicy", "worker-egress")
        assert {
            "to": [{"podSelector": {"matchLabels": {"app": "superdl-caddy"}}}],
            "ports": [{"protocol": "TCP", "port": target}],
        } in egress["spec"]["egress"]

    def test_entry_reaches_every_hostname_of_its_issuers(self):
        """Fails when the entry's egress names single hostnames again or misses an issuer's
        domain: an endpoint the issuer hosts elsewhere (ZeroSSL's renewal information) holds
        every order until it times out, and an issuer outside the list never issues."""
        policy = _one(
            _docs("deploy/cluster/cilium-policies.yaml"),
            "CiliumClusterwideNetworkPolicy",
            "superdl-caddy-acme-egress",
        )
        assert policy["spec"]["endpointSelector"]["matchLabels"]["app"] == "superdl-caddy"
        (rule,) = [r for r in policy["spec"]["egress"] if "toFQDNs" in r]
        assert rule["toPorts"] == [{"ports": [{"port": "443", "protocol": "TCP"}]}]
        assert all(set(name) == {"matchPattern"} for name in rule["toFQDNs"])
        patterns = {name["matchPattern"] for name in rule["toFQDNs"]}
        directories = re.findall(r"\bdir https://([a-z0-9.-]+)/", _caddyfile())
        assert len(directories) == 2
        for host in directories:
            assert "**." + ".".join(host.split(".")[-2:]) in patterns
        assert "**.trust-provider.com" in patterns

    def test_entry_may_ask_the_api(self):
        """Fails when the API's ingress policy forgets the entry: every question times out and
        no hostname under the suffix gets a certificate."""
        ingress = _one(_docs("09-networkpolicy.yaml"), "NetworkPolicy", "api-ingress")
        sources = [src for rule in ingress["spec"]["ingress"] for src in rule["from"]]
        pods = next(s["podSelector"]["matchExpressions"][0] for s in sources if "podSelector" in s)
        assert "superdl-caddy" in pods["values"]
