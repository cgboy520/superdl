#!/usr/bin/env bash
# What the platform may do in a cluster and what the cluster admits from it: the verbs of every
# service account (deploy/app/k8s/01-rbac.yaml) by `auth can-i`, and the admission policies
# (deploy/cluster/admission/tenant-restrictions.yaml) by server-side dry-run of the objects the
# platform generates and of the variants they must refuse.
#
# Runs against the current kubectl context as cluster-admin, on a cluster with the Gateway API
# CRDs. Applies both manifests, creates the namespaces, RuntimeClasses and the stand-in Cilium
# CRDs that are missing, and leaves the admission policies and the probe namespace (tenant-probe)
# in place.
#
#   bash deploy/app/tests/access.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
SA=system:serviceaccount:superdl
WORKER="$SA:superdl-cluster"
REPLICASETS=system:serviceaccount:kube-system:replicaset-controller
POLICIES=(superdl-tenant-pod-baseline superdl-dataplane-pod-baseline superdl-node-registration)
PROBE_NS=tenant-probe
NETGW_IMAGE="registry.invalid/superdl/superdl-netgw@sha256:$(printf '0%.0s' $(seq 64))"

fail() {
  echo "::error::$*" >&2
  exit 1
}
need() {
  kubectl auth can-i --as="$1" "${@:2}" >/dev/null 2>&1 || fail "$1 lacks: ${*:2}"
}
deny() {
  ! kubectl auth can-i --as="$1" "${@:2}" >/dev/null 2>&1 || fail "$1 holds: ${*:2}"
}

echo "==> namespaces and RBAC"
for ns in superdl superdl-netgw superdl-prewarm "$PROBE_NS"; do
  kubectl get namespace "$ns" >/dev/null 2>&1 || kubectl create namespace "$ns" >/dev/null
done
kubectl label namespace "$PROBE_NS" superdl.io/managed=true \
  pod-security.kubernetes.io/enforce=privileged pod-security.kubernetes.io/audit=restricted \
  pod-security.kubernetes.io/warn=restricted --overwrite >/dev/null
for ns in superdl superdl-prewarm; do
  kubectl label namespace "$ns" pod-security.kubernetes.io/enforce=restricted --overwrite >/dev/null
done
kubectl apply -f "$ROOT/deploy/app/k8s/01-rbac.yaml" >/dev/null
if ! kubectl get crd ciliumnetworkpolicies.cilium.io ciliumpodippools.cilium.io >/dev/null 2>&1; then
  kubectl apply -f "$ROOT/deploy/app/tests/cilium-crds.yaml" >/dev/null
  kubectl wait --for=condition=Established crd/ciliumnetworkpolicies.cilium.io \
    crd/ciliumpodippools.cilium.io --timeout=60s >/dev/null
fi
if ! kubectl get crd network-attachment-definitions.k8s.cni.cncf.io >/dev/null 2>&1; then
  kubectl apply -f "$ROOT/deploy/app/tests/fabric-crd.yaml" >/dev/null
  kubectl wait --for=condition=Established crd/network-attachment-definitions.k8s.cni.cncf.io \
    --timeout=60s >/dev/null
fi

echo "==> the cluster worker: cluster-wide verbs"
for verbs in "get namespaces" "list namespaces" "create namespaces" \
  "bind clusterroles/superdl-tenant" "watch pods --all-namespaces" "list pods --all-namespaces" \
  "list services --all-namespaces" "list persistentvolumeclaims --all-namespaces" \
  "get persistentvolumes" "list persistentvolumes" "create persistentvolumes" \
  "delete persistentvolumes" "get nodes" "list nodes" "watch nodes" "patch nodes" "delete nodes" \
  "list validatingadmissionpolicies.admissionregistration.k8s.io" \
  "list validatingadmissionpolicybindings.admissionregistration.k8s.io" \
  "list ciliumnetworkpolicies.cilium.io --all-namespaces" "get ciliumpodippools.cilium.io" \
  "list ciliumpodippools.cilium.io" "create ciliumpodippools.cilium.io" \
  "patch ciliumpodippools.cilium.io" "delete ciliumpodippools.cilium.io"; do
  # shellcheck disable=SC2086
  need "$WORKER" $verbs
done
for verbs in "delete namespaces" "patch namespaces" "create nodes" "list secrets --all-namespaces" \
  "create roles" "escalate roles" "bind roles" "create clusterroles" "escalate clusterroles" \
  "bind clusterroles" "bind clusterroles/cluster-admin" "bind clusterroles/superdl-cluster" \
  "create clusterrolebindings" "create pods --subresource=exec --all-namespaces" \
  "get pods --subresource=log --all-namespaces"; do
  # shellcheck disable=SC2086
  deny "$WORKER" $verbs
done

echo "==> the cluster worker: nothing inside a namespace without a binding"
for ns in kube-system default superdl-unbound; do
  for verbs in "create pods" "delete pods" "get secrets" "create secrets" "create services" \
    "create networkpolicies" "create ciliumnetworkpolicies.cilium.io" \
    "create persistentvolumeclaims" "patch rolebindings"; do
    # shellcheck disable=SC2086
    deny "$WORKER" $verbs -n "$ns"
  done
done

echo "==> the cluster worker: a tenant namespace through the binding it writes"
kubectl -n "$PROBE_NS" delete rolebinding superdl-tenant --ignore-not-found >/dev/null
deny "$WORKER" create pods -n "$PROBE_NS"
need "$WORKER" create rolebindings -n "$PROBE_NS"
kubectl --as="$WORKER" -n "$PROBE_NS" create rolebinding superdl-tenant \
  --clusterrole=superdl-tenant --serviceaccount=superdl:superdl-cluster >/dev/null
if kubectl --as="$WORKER" -n "$PROBE_NS" create rolebinding superdl-admin \
  --clusterrole=cluster-admin --serviceaccount=superdl:superdl-cluster >/dev/null 2>&1; then
  fail "the cluster worker bound cluster-admin in a tenant namespace"
fi
for verbs in "create pods" "delete pods" "get pods" "create persistentvolumeclaims" \
  "delete persistentvolumeclaims" "create services" "patch services" "delete services" \
  "get secrets" "create secrets" "patch secrets" \
  "delete secrets" "patch resourcequotas" "create limitranges" "patch limitranges" \
  "create networkpolicies" "patch networkpolicies" "delete networkpolicies" \
  "create ciliumnetworkpolicies.cilium.io" "patch ciliumnetworkpolicies.cilium.io" \
  "delete ciliumnetworkpolicies.cilium.io" \
  "create network-attachment-definitions.k8s.cni.cncf.io" \
  "patch network-attachment-definitions.k8s.cni.cncf.io" \
  "delete network-attachment-definitions.k8s.cni.cncf.io" \
  "create httproutes.gateway.networking.k8s.io" "patch httproutes.gateway.networking.k8s.io" \
  "delete httproutes.gateway.networking.k8s.io" "get rolebindings" "patch rolebindings" \
  "delete rolebindings" "patch namespaces/$PROBE_NS"; do
  # shellcheck disable=SC2086
  need "$WORKER" $verbs -n "$PROBE_NS"
done
for verbs in "list secrets" "create roles" "create deployments.apps" "create jobs.batch" \
  "patch services --subresource=status" "create pods --subresource=exec" \
  "get pods --subresource=log" "delete namespaces/$PROBE_NS"; do
  # shellcheck disable=SC2086
  deny "$WORKER" $verbs -n "$PROBE_NS"
done

echo "==> the cluster worker: the platform's own namespaces"
for verbs in "create deployments.apps" "patch deployments.apps" "delete deployments.apps" \
  "create secrets" "patch secrets" "delete secrets" "create services" "delete services" \
  "create networkpolicies" "delete networkpolicies"; do
  # shellcheck disable=SC2086
  need "$WORKER" $verbs -n superdl-netgw
done
deny "$WORKER" create pods -n superdl-netgw
for verbs in "get jobs.batch" "create jobs.batch" "delete jobs.batch" "get secrets" \
  "create secrets" "patch secrets"; do
  # shellcheck disable=SC2086
  need "$WORKER" $verbs -n superdl-prewarm
done
deny "$WORKER" create pods -n superdl-prewarm
deny "$WORKER" delete secrets -n superdl-prewarm
need "$WORKER" get configmaps/superdl-removed-nodes -n superdl
need "$WORKER" patch configmaps/superdl-removed-nodes -n superdl
need "$WORKER" get secrets/superdl-registry-pull -n superdl
need "$WORKER" patch secrets/superdl-registry-pull -n superdl
for verbs in "get secrets/superdl-auth" "get secrets/superdl-crypto" "get secrets/superdl-db" \
  "list secrets" "delete secrets/superdl-registry-pull" "create configmaps" \
  "patch configmaps/superdl-api-config" "delete configmaps/superdl-removed-nodes" \
  "create pods" "create jobs.batch" "create deployments.apps" "patch deployments.apps"; do
  # shellcheck disable=SC2086
  deny "$WORKER" $verbs -n superdl
done

echo "==> the other accounts"
need "$SA:superdl-api" list pods --all-namespaces
need "$SA:superdl-api" list nodes
deny "$SA:superdl-api" watch pods --all-namespaces
deny "$SA:superdl-api" watch nodes
for sa in superdl-api superdl-worker superdl-image-ops; do
  for verbs in "create pods -n $PROBE_NS" "get secrets -n $PROBE_NS" "get secrets -n superdl" \
    "list secrets --all-namespaces" "create namespaces" "create rolebindings -n $PROBE_NS" \
    "patch nodes" "delete nodes" "create persistentvolumes" "delete persistentvolumes" \
    "create ciliumpodippools.cilium.io" "delete ciliumpodippools.cilium.io" \
    "patch configmaps/superdl-removed-nodes -n superdl" "create jobs.batch -n superdl-prewarm" \
    "create pods --subresource=exec -n $PROBE_NS" "get pods --subresource=log -n $PROBE_NS"; do
    # shellcheck disable=SC2086
    deny "$SA:$sa" $verbs
  done
done
for verbs in "list pods --all-namespaces" "list nodes" "get persistentvolumes"; do
  for sa in superdl-worker superdl-image-ops; do
    # shellcheck disable=SC2086
    deny "$SA:$sa" $verbs
  done
done
for sa in alloy alloy-events loki kube-prometheus-stack-operator kube-prometheus-stack-prometheus; do
  deny "system:serviceaccount:monitoring:$sa" get secrets -n superdl
  deny "system:serviceaccount:monitoring:$sa" list secrets --all-namespaces
done
echo "  ✓ RBAC surface"

echo "==> admission policies"
kubectl apply -f "$ROOT/deploy/cluster/admission/tenant-restrictions.yaml" >/dev/null
applied="$(kubectl get validatingadmissionpolicy -o name | grep -c '/superdl-' || true)"
[[ "$applied" == "${#POLICIES[@]}" ]] || fail "the cluster holds $applied superdl-* policies, the platform ships ${#POLICIES[@]}"
for policy in "${POLICIES[@]}"; do
  kubectl get validatingadmissionpolicy "$policy" >/dev/null 2>&1 ||
    fail "ValidatingAdmissionPolicy $policy was not accepted by the API server: its binding admits everything"
  actions="$(kubectl get validatingadmissionpolicybinding "$policy" -o jsonpath='{.spec.validationActions[*]}')"
  [[ " $actions " == *" Deny "* ]] || fail "the binding of $policy does not deny: [$actions]"
  warnings="$(kubectl get validatingadmissionpolicy "$policy" -o jsonpath='{.status.typeChecking.expressionWarnings}')"
  [[ -z "$warnings" || "$warnings" == "[]" ]] || fail "$policy has expression warnings: $warnings"
done

for class in nvidia kata-qemu-nvidia-gpu; do
  kubectl get runtimeclass "$class" >/dev/null 2>&1 && continue
  kubectl apply -f - >/dev/null <<YAML
apiVersion: node.k8s.io/v1
kind: RuntimeClass
metadata: {name: $class}
handler: runc
YAML
done

privileged_pod() {
  cat <<YAML
apiVersion: v1
kind: Pod
metadata: {name: probe-privileged, namespace: $PROBE_NS}
spec:
  containers:
    - name: workspace
      image: busybox:1.37
      securityContext: {privileged: true}
YAML
}
enforced=""
for _ in $(seq 1 30); do
  out="$(privileged_pod | kubectl create --dry-run=server -f - 2>&1)" || true
  if [[ "$out" == *ValidatingAdmissionPolicy* ]]; then
    enforced=1
    break
  fi
  sleep 1
done
[[ -n "$enforced" ]] || fail "a privileged Pod in a tenant namespace is still admitted after 30 s: $out"
echo "  ✓ the policies are in force"

probes="$(mktemp -d)"
trap 'rm -rf "$probes"' EXIT
(cd "$ROOT/apps/api" && uv run python scripts/render_admission_probes.py "$probes" >/dev/null)
failed=0
for file in "$probes"/*.yaml; do
  name="$(basename "$file" .yaml)"
  as="$(cat "${file%.yaml}.as")"
  if out="$(kubectl create --dry-run=server -f "$file" ${as:+--as="$as"} 2>&1)"; then
    case "$name" in
      deny-*) echo "::error::$name was admitted (as=$as)" >&2; failed=1 ;;
      *) echo "  ✓ admitted: $name" ;;
    esac
  else
    case "$name:$out" in
      deny-*ValidatingAdmissionPolicy*) echo "  ✓ denied: $name" ;;
      deny-*) echo "::error::$name was refused, but not by an admission policy: $out" >&2; failed=1 ;;
      *) echo "::error::$name, an object the platform generates, was refused (as=${as:-admin}): $out" >&2; failed=1 ;;
    esac
  fi
done
[[ "$failed" == 0 ]] || exit 1

# A gateway Pod as the ReplicaSet controller creates it, after the given sed expression.
gateway_pod() {
  sed -e "$1" <<YAML
apiVersion: v1
kind: Pod
metadata: {name: probe-gateway, namespace: superdl-netgw}
spec:
  automountServiceAccountToken: false
  containers:
    - name: gateway
      image: $NETGW_IMAGE
      securityContext:
        allowPrivilegeEscalation: false
        capabilities: {drop: [ALL], add: [NET_ADMIN]}
YAML
}
denied() {
  local what="$1" out
  if out="$(kubectl --as="$REPLICASETS" create --dry-run=server -f - 2>&1)"; then
    fail "$what was admitted"
  fi
  [[ "$out" == *ValidatingAdmissionPolicy* ]] || fail "$what was refused, but not by an admission policy: $out"
  echo "  ✓ denied: $what"
}
gateway_pod "" | kubectl --as="$REPLICASETS" create --dry-run=server -f - >/dev/null ||
  fail "a gateway Pod as shipped was refused"
echo "  ✓ admitted: a gateway Pod as shipped"
gateway_pod 's/add: \[NET_ADMIN\]/add: [NET_ADMIN, SYS_ADMIN]/' | denied "a gateway Pod adding SYS_ADMIN"
gateway_pod "s|image: .*|image: busybox:1.37|" | denied "a gateway Pod running another image"
gateway_pod 's/allowPrivilegeEscalation: false/privileged: true/' | denied "a privileged gateway Pod"
gateway_pod 's/automountServiceAccountToken: false/hostNetwork: true/' |
  denied "a gateway Pod on the host network with a service-account token"

echo "==> removed nodes stay out"
node() {
  kubectl create --dry-run=server -f - 2>&1 <<YAML
apiVersion: v1
kind: Node
metadata: {name: $1}
YAML
}
removed() {
  kubectl --as="$WORKER" -n superdl patch configmap superdl-removed-nodes --type merge \
    -p "{\"data\":{\"probe-removed\":$1}}" >/dev/null
}
node probe-removed >/dev/null || fail "a node name that was never removed is refused"
removed '"removed"'
refused=""
for _ in $(seq 1 30); do
  if out="$(node probe-removed)"; then
    sleep 1
    continue
  fi
  [[ "$out" == *superdl-node-registration* ]] || fail "the removed node was refused, but not by the registration policy: $out"
  refused=1
  break
done
[[ -n "$refused" ]] || fail "a removed node still registers 30 s after the platform barred it"
echo "  ✓ denied: a removed node registers again"
node probe-other >/dev/null || fail "barring one node refused another"
removed null
admitted=""
for _ in $(seq 1 30); do
  if node probe-removed >/dev/null; then
    admitted=1
    break
  fi
  sleep 1
done
[[ -n "$admitted" ]] || fail "a node installed again is still refused 30 s after the platform admitted it"
echo "  ✓ admitted: a node installed again"
echo "PASS"
