#!/usr/bin/env bash
# RBAC and admission surface of public IPs, by `auth can-i` and server-side dry-run against the
# current kubectl context: a cluster carrying deploy/app/k8s/01-rbac.yaml and the admission
# policies. Installs what is missing: the agent manifest, the probe tenant namespace with the
# cluster worker's binding, and on a cluster without Cilium the stand-in CRDs.
#
#   bash deploy/pubip/tests/admission.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
WORKER=system:serviceaccount:superdl:superdl-cluster
AGENT=system:serviceaccount:superdl-pubip:superdl-pubip-agent
DAEMONSETS=system:serviceaccount:kube-system:daemon-set-controller
PINNED="registry.invalid/superdl/superdl-pubip@sha256:$(printf '0%.0s' $(seq 64))"
POOLS=ciliumpodippools.cilium.io
POLICIES=ciliumnetworkpolicies.cilium.io

fail() {
  echo "::error::$*" >&2
  exit 1
}

if ! kubectl get crd "$POOLS" "$POLICIES" >/dev/null 2>&1; then
  kubectl apply -f "$ROOT/deploy/app/tests/cilium-crds.yaml" >/dev/null
  kubectl wait --for=condition=Established "crd/$POOLS" "crd/$POLICIES" --timeout=60s >/dev/null
fi
kubectl get namespace superdl-pubip >/dev/null 2>&1 || kubectl apply -f "$ROOT/deploy/pubip/agent.yaml" >/dev/null
kubectl get namespace tenant-probe >/dev/null 2>&1 || kubectl create namespace tenant-probe >/dev/null
kubectl -n tenant-probe get rolebinding superdl-tenant >/dev/null 2>&1 ||
  kubectl -n tenant-probe create rolebinding superdl-tenant --clusterrole=superdl-tenant \
    --serviceaccount=superdl:superdl-cluster >/dev/null

need() {
  kubectl auth can-i --as="$1" "${@:2}" >/dev/null 2>&1 || fail "$1 lacks: ${*:2}"
}
deny() {
  ! kubectl auth can-i --as="$1" "${@:2}" >/dev/null 2>&1 || fail "$1 holds: ${*:2}"
}

need "$WORKER" get configmaps/desired -n superdl-pubip
need "$WORKER" patch configmaps/desired -n superdl-pubip
for verb in get list create patch delete; do
  need "$WORKER" "$verb" "$POOLS"
done
need "$WORKER" list "$POLICIES" --all-namespaces
for verb in get create patch delete; do
  need "$WORKER" "$verb" "$POLICIES" -n tenant-probe
done
deny "$WORKER" create "$POLICIES" -n superdl-pubip
deny "$WORKER" patch services --subresource=status -n tenant-probe
deny "$WORKER" create configmaps -n superdl-pubip
deny "$WORKER" delete configmaps/desired -n superdl-pubip
deny "$WORKER" get secrets -n superdl-pubip
deny "$WORKER" create pods -n superdl-pubip
for verb in create update patch delete; do
  deny "$WORKER" "$verb" daemonsets.apps -n superdl-pubip
done
for sa in superdl-api superdl-worker superdl-image-ops; do
  deny "system:serviceaccount:superdl:$sa" create "$POOLS"
  deny "system:serviceaccount:superdl:$sa" patch configmaps/desired -n superdl-pubip
  deny "system:serviceaccount:superdl:$sa" create "$POLICIES" -n tenant-probe
done
need "$AGENT" get configmaps/desired -n superdl-pubip
deny "$AGENT" patch configmaps/desired -n superdl-pubip
deny "$AGENT" list configmaps -n superdl-pubip
deny "$AGENT" get secrets -n superdl-pubip
deny "$AGENT" patch pods -n superdl-pubip
deny "$AGENT" get nodes
deny "$AGENT" get "$POOLS"
echo "  ✓ RBAC surface"

allowed() {
  local what="$1" as="$2" out
  out="$(kubectl --as="$as" create --dry-run=server -f - 2>&1)" || fail "$what was refused (as=$as): $out"
  echo "  ✓ admitted: $what"
}
denied() {
  local what="$1" as="$2" out
  if out="$(kubectl --as="$as" create --dry-run=server -f - 2>&1)"; then
    fail "$what was admitted (as=$as)"
  fi
  case "$out" in
    *ValidatingAdmissionPolicy*) echo "  ✓ denied: $what" ;;
    *) fail "$what was refused, but not by an admission policy (as=$as): $out" ;;
  esac
}

# The Pod the DaemonSet controller creates from the shipped template, after the given Python
# statements changed it (p = Pod, c = its container).
agent_pod() {
  kubectl create --dry-run=client -o json -f "$ROOT/deploy/pubip/agent.yaml" | python3 -c '
import json, sys

decoder, text, at, template = json.JSONDecoder(), sys.stdin.read(), 0, None
while at < len(text):
    obj, at = decoder.raw_decode(text, at)
    at += len(text[at:]) - len(text[at:].lstrip())
    for item in obj.get("items", [obj]):
        if item["kind"] == "DaemonSet":
            template = item["spec"]["template"]
p = {
    "apiVersion": "v1",
    "kind": "Pod",
    "metadata": {"name": "probe", "namespace": "superdl-pubip", "labels": template["metadata"]["labels"]},
    "spec": template["spec"],
}
c = p["spec"]["containers"][0]
c["image"] = sys.argv[1]
exec(sys.argv[2])
json.dump(p, sys.stdout)' "$PINNED" "$1"
}

agent_pod "" | allowed "the address agent Pod as shipped" "$DAEMONSETS"
agent_pod 'c["image"] = "registry.invalid/superdl/other@sha256:" + "0" * 64' |
  denied "an agent Pod running another image" "$DAEMONSETS"
agent_pod 'c["image"] = "registry.invalid/superdl/superdl-pubip:v1"' |
  denied "an agent Pod whose image is not pinned by digest" "$DAEMONSETS"
agent_pod 'c["securityContext"]["capabilities"]["add"].append("SYS_ADMIN")' |
  denied "an agent Pod adding SYS_ADMIN" "$DAEMONSETS"
agent_pod 'c["securityContext"].update(privileged=True, allowPrivilegeEscalation=True)' |
  denied "a privileged agent Pod" "$DAEMONSETS"
agent_pod 'c["securityContext"]["readOnlyRootFilesystem"] = False' |
  denied "an agent Pod with a writable root" "$DAEMONSETS"
agent_pod 'p["spec"]["serviceAccountName"] = "default"' |
  denied "an agent Pod under another service account" "$DAEMONSETS"
agent_pod 'p["spec"]["hostPID"] = True' |
  denied "an agent Pod in the host PID namespace" "$DAEMONSETS"
agent_pod 'p["spec"]["volumes"].append({"name": "host", "hostPath": {"path": "/"}})' |
  denied "an agent Pod mounting a host path" "$DAEMONSETS"

# One binding's objects as the cluster worker writes them.
address_pool() {
  cat <<'YAML'
apiVersion: cilium.io/v2alpha1
kind: CiliumPodIPPool
metadata:
  name: pubip-10-24-2-5
  labels:
    superdl.io/public-ip: 10.24.2.5
  annotations:
    ipam.cilium.io/skip-masquerade: "true"
spec:
  ipv4:
    cidrs: ["10.24.2.5/32"]
    maskSize: 32
YAML
}
binding_policy() {
  cat <<'YAML'
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata:
  name: pubip-probe
  namespace: tenant-probe
  labels:
    superdl.io/public-ip: probe
spec:
  endpointSelector:
    matchLabels:
      superdl.io/instance: probe
  ingress:
    - fromEntities: ["world"]
  ingressDeny:
    - fromEntities: ["world"]
      toPorts:
        - ports:
            - {port: "53", protocol: TCP}
            - {port: "53", protocol: UDP}
YAML
}

address_pool | allowed "the address pool of a bind address" "$WORKER"
binding_policy | allowed "the policy of a binding" "$WORKER"
echo "PASS"
