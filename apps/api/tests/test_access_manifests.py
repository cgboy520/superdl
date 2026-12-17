"""The names the code and the deploy manifests share: admission policies, the cluster worker's
account and roles, the namespaces of the platform. The constants of app/core/k8s are the source;
the manifests and scripts must say the same."""

import importlib.util
import re
from pathlib import Path
from typing import Any

import yaml

from app.core.k8s.base import (
    ADMISSION_POLICIES,
    KATA_RUNTIME_CLASS,
    NETGW_NAMESPACE,
    PREWARM_NAMESPACE,
)
from app.core.k8s.orchestrator import CLUSTER_WORKER_SA, TENANT_CLUSTER_ROLE

REPO = Path(__file__).resolve().parents[3]
ADMISSION = REPO / "deploy/cluster/admission/tenant-restrictions.yaml"
RBAC = REPO / "deploy/app/k8s/01-rbac.yaml"
NAMESPACES = REPO / "deploy/app/k8s/00-namespace-config.yaml"
WORKERS = REPO / "deploy/app/k8s/03-worker.yaml"


def _docs(path: Path) -> list[dict[str, Any]]:
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]


def _named(docs: list[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    return {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}


class TestAdmissionPolicies:
    def test_the_manifest_ships_the_policies_the_patrol_checks(self):
        """Fails when a policy is added, renamed or removed on one side only: the health item
        would report a shipped policy missing, or never look at a new one."""
        docs = _docs(ADMISSION)
        assert sorted(_named(docs, "ValidatingAdmissionPolicy")) == sorted(ADMISSION_POLICIES)
        bindings = _named(docs, "ValidatingAdmissionPolicyBinding")
        assert sorted(bindings) == sorted(ADMISSION_POLICIES)
        for name, binding in bindings.items():
            assert binding["spec"]["policyName"] == name
            assert binding["spec"]["validationActions"] == ["Deny"]

    def test_every_policy_fails_closed(self):
        """Fails when a policy would admit a request it cannot evaluate."""
        for policy in _named(_docs(ADMISSION), "ValidatingAdmissionPolicy").values():
            assert policy["spec"]["failurePolicy"] == "Fail"

    def test_scripts_assert_the_same_policies(self):
        """Fails when the preflight, the release script or the access test checks another set:
        a release would stop on a policy that no longer exists, or pass without a new one."""
        for script in (
            "deploy/cluster/preflight.sh",
            "deploy/cluster/apply.sh",
            "scripts/release.sh",
            "deploy/app/tests/access.sh",
        ):
            text = (REPO / script).read_text(encoding="utf-8")
            named = set(
                re.findall(r"\bsuperdl-[a-z-]+-(?:baseline|registration|scope|guard)\b", text)
            )
            assert named == set(ADMISSION_POLICIES), script

    def test_the_kata_class_prefix_is_the_one_the_platform_dispatches_to(self):
        """Fails when the tenant Pod baseline admits another RuntimeClass prefix than the one
        every kata class starts with: dedicated instances are refused, or a foreign class is
        let in."""
        text = ADMISSION.read_text(encoding="utf-8")
        prefixes = set(re.findall(r"runtimeClassName\.startsWith\('([^']+)'\)", text))
        assert prefixes == {KATA_RUNTIME_CLASS}

    def test_the_probe_renderer_runs_on_the_current_builders(self, tmp_path: Path):
        """Fails when a builder moved away from scripts/render_admission_probes.py: the CI kind
        job would be the first to notice."""
        script = REPO / "apps/api/scripts/render_admission_probes.py"
        spec = importlib.util.spec_from_file_location("render_admission_probes", script)
        assert spec is not None and spec.loader is not None
        mod: Any = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.main(tmp_path)
        names = {p.stem for p in tmp_path.glob("*.yaml")}
        assert {
            "instance-cpu",
            "instance-cpu-on-shared-node",
            "instance-hami-k3s",
            "instance-kata",
            "instance-l3",
            "prewarm-job",
            "prewarm-pod",
            "netgw-deployment",
            "netgw-pod",
            "pubip-policy",
            "pubip-pool",
            "ceph-pv",
        } <= names
        assert any(name.startswith("deny-") for name in names)
        assert all((tmp_path / f"{name}.as").exists() for name in names)
        prewarm = yaml.safe_load((tmp_path / "prewarm-job.yaml").read_text(encoding="utf-8"))
        assert prewarm["metadata"]["namespace"] == PREWARM_NAMESPACE


class TestClusterWorkerAccess:
    def test_the_account_and_the_tenant_role_exist_under_the_names_the_code_binds(self):
        """Fails when ensure_namespace would bind a role or an account the manifest does not
        ship: every tenant namespace would be unusable."""
        docs = _docs(RBAC)
        assert CLUSTER_WORKER_SA in _named(docs, "ServiceAccount")
        roles = _named(docs, "ClusterRole")
        assert TENANT_CLUSTER_ROLE in roles
        bind = [rule for rule in roles["superdl-cluster"]["rules"] if rule["verbs"] == ["bind"]]
        assert [rule["resourceNames"] for rule in bind] == [[TENANT_CLUSTER_ROLE]]

    def test_the_tenant_role_is_never_bound_across_the_cluster(self):
        """Fails when the manifest hands the worker every namespace at once: its access inside
        a namespace must come from the binding of that namespace."""
        bound = {
            binding["roleRef"]["name"]
            for binding in _named(_docs(RBAC), "ClusterRoleBinding").values()
        }
        assert TENANT_CLUSTER_ROLE not in bound
        cluster_wide = _named(_docs(RBAC), "ClusterRole")["superdl-cluster"]["rules"]
        writes = {"create", "patch", "update", "delete"}
        for rule in cluster_wide:
            if "secrets" in rule["resources"]:
                raise AssertionError("the cluster worker reads Secrets across the cluster")
            if {"pods", "services", "persistentvolumeclaims"} & set(rule["resources"]):
                assert not writes & set(rule["verbs"]), rule

    def test_the_platform_namespaces_carry_a_role_for_the_worker(self):
        """Fails when a namespace the worker writes to is missing from the manifests, or its
        Role is bound to another account."""
        namespaces = _named(_docs(NAMESPACES), "Namespace")
        assert {NETGW_NAMESPACE, PREWARM_NAMESPACE} <= set(namespaces)
        enforce = "pod-security.kubernetes.io/enforce"
        assert namespaces[PREWARM_NAMESPACE]["metadata"]["labels"][enforce] == "restricted"
        bindings = [d for d in _docs(RBAC) if d["kind"] == "RoleBinding"]
        by_namespace = {b["metadata"]["namespace"]: b for b in bindings}
        for namespace in (NETGW_NAMESPACE, PREWARM_NAMESPACE, "superdl"):
            subjects = by_namespace[namespace]["subjects"]
            assert [(s["name"], s["namespace"]) for s in subjects] == [
                (CLUSTER_WORKER_SA, "superdl")
            ]

    def test_the_cluster_worker_deployment_runs_under_the_account(self):
        """Fails when the Deployment of the cluster component runs under another account than
        the one the roles are bound to."""
        deployments = _named(_docs(WORKERS), "Deployment")
        accounts = {}
        for deployment in deployments.values():
            pod = deployment["spec"]["template"]["spec"]
            component = next(
                e["value"]
                for e in pod["containers"][0]["env"]
                if e["name"] == "SUPERDL_WORKER_COMPONENT"
            )
            accounts[component] = pod["serviceAccountName"]
        assert accounts == {
            "core": "superdl-worker",
            "cluster": CLUSTER_WORKER_SA,
            "image-ops": "superdl-image-ops",
        }
