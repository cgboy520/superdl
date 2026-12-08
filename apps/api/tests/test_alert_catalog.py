"""The alert rules and routing shipped to the cluster against what the application names, exports
and expects to receive."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from prometheus_client import REGISTRY

from app.main import app
from app.modules.notify import alert_catalog
from app.workers.components import SPLIT_COMPONENTS

VALUES = Path(__file__).resolve().parents[3] / "deploy" / "cluster" / "values"
#: Written by host scripts through the node exporter's textfile collector, not by the application.
HOST_SCRIPT_METRICS = {
    "superdl_cert_not_after_seconds",
    "superdl_k3s_state_backup_last_success_timestamp_seconds",
    "superdl_pg_backup_last_success_timestamp_seconds",
    "superdl_pg_basebackup_last_success_timestamp_seconds",
    "superdl_pg_wal_sync_last_success_timestamp_seconds",
}


@pytest.fixture(scope="module")
def kps() -> dict[str, Any]:
    return yaml.safe_load((VALUES / "kps.yaml").read_text())


def _rules(kps: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        rule["alert"]: rule
        for bundle in kps["additionalPrometheusRulesMap"].values()
        for group in bundle["groups"]
        for rule in group["rules"]
    }


def test_every_shipped_rule_is_named_and_every_named_rule_is_shipped(kps):
    """A rule missing from the catalogue shows its raw English name in the console; a catalogue
    entry without a rule is a promise of an alert that never comes."""
    assert set(_rules(kps)) == set(alert_catalog.PLATFORM_RULES)
    assert not set(alert_catalog.PLATFORM_RULES) & set(alert_catalog.CLUSTER_RULES)
    for name, entry in alert_catalog.CATALOG.items():
        assert entry.title and (entry.action or name == alert_catalog.NOTICE_LEGACY), name
        assert entry.journey is None or entry.journey in alert_catalog.JOURNEYS, name


def test_shipped_rules_reach_the_console(kps):
    """Severity none / info goes to the null route: a platform rule carrying it would never
    arrive."""
    for name, rule in _rules(kps).items():
        assert rule["labels"]["severity"] in ("critical", "warning"), name
        assert rule["annotations"]["summary"], name


def test_rules_only_read_metrics_somebody_exports(kps):
    """A rule over a metric nobody writes never fires."""
    exported: set[str] = set(HOST_SCRIPT_METRICS)
    for metric in REGISTRY.collect():
        exported |= {metric.name, *(s.name for s in metric.samples)}
        exported |= {metric.name + suffix for suffix in ("_total", "_count", "_bucket", "_sum")}
    for name, rule in _rules(kps).items():
        used = set(re.findall(r"superdl_[a-z0-9_]+", rule["expr"]))
        assert used <= exported, (name, used - exported)


def test_worker_down_watches_every_component(kps):
    """A component left out of the rule can stay dead without an alert while the others beat."""
    expr = _rules(kps)["WorkerDown"]["expr"]
    assert "max by (component)" in expr
    named = set(
        re.findall(
            r'absent\(superdl_worker_heartbeat_timestamp_seconds\{component="([^"]+)"\}\)', expr
        )
    )
    assert named == {c.value for c in SPLIT_COMPONENTS}
    assert "task_type" in _rules(kps)["OutboxBacklogStale"]["expr"]


def test_heartbeat_reaches_the_api_and_noise_does_not(kps):
    """The status page reads the Watchdog's age as proof that alerts still arrive: it must be
    routed to the webhook, before the route that drops none / info, and never inhibited."""
    config = kps["alertmanager"]["config"]
    routes = config["route"]["routes"]
    first, second = routes[0], routes[1]
    assert first["matchers"] == [f'alertname="{alert_catalog.WATCHDOG_RULE}"']
    assert first["receiver"] == "superdl-api" and not first.get("continue")
    assert first["repeat_interval"] == "5m"
    assert (second["matchers"], second["receiver"]) == (['severity=~"none|info"'], "null")
    assert routes[-1]["receiver"] == "superdl-api"
    for rule in config["inhibit_rules"]:
        assert "Watchdog" not in str(rule["target_matchers"])

    (receiver,) = [r for r in config["receivers"] if r["name"] == "superdl-api"]
    (hook,) = receiver["webhook_configs"]
    assert hook["send_resolved"] is True, "without resolves a condition stays open until it expires"
    path = "/" + hook["url"].split("/", 3)[3]
    assert "post" in app.openapi()["paths"][path]


def test_node_down_hides_its_followers_but_never_the_application(kps):
    (rule,) = [
        r
        for r in kps["alertmanager"]["config"]["inhibit_rules"]
        if "KubeNodeNotReady" in str(r["source_matchers"])
    ]
    targets = " ".join(rule["target_matchers"])
    assert "KubeDaemonSetRolloutStuck" in targets and "KubePodNotReady" in targets
    assert 'namespace!="superdl"' in rule["target_matchers"]
    assert "equal" not in rule


def test_default_rules_leave_tenant_namespaces_alone(kps):
    """Tenant workloads crash and pend by design; they must not page the operator."""
    defaults = kps["defaultRules"]
    assert (defaults["appNamespacesOperator"], defaults["appNamespacesTarget"]) == (
        "!~",
        "tenant-.+",
    )
    light = yaml.safe_load((VALUES / "light" / "kps-light.yaml").read_text())
    for component in ("kubeScheduler", "kubeControllerManager", "kubeEtcd", "kubeProxy"):
        assert light[component] == {"enabled": False}, component
