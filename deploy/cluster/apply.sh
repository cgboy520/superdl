#!/usr/bin/env bash
set -euo pipefail

env_name="${1:-}"
[[ "$env_name" == "full" || "$env_name" == "light" ]] || {
  echo "usage: $0 <full|light> [helmfile args...]" >&2
  exit 2
}
shift

cd "$(dirname "$0")"

echo "==> admission policies admission/tenant-restrictions.yaml (all Deny)"
kubectl apply -f admission/tenant-restrictions.yaml
_policies=" superdl-tenant-pod-baseline superdl-dataplane-pod-baseline superdl-node-registration "
for _b in $_policies; do
  kubectl get validatingadmissionpolicy "$_b" > /dev/null
  kubectl get validatingadmissionpolicybinding "$_b" > /dev/null
done
# Policies under the platform's name prefix that the file does not ship are removed: one left
# behind keeps denying what the platform now writes.
for _kind in validatingadmissionpolicybinding validatingadmissionpolicy; do
  for _b in $(kubectl get "$_kind" -o name | sed -n 's#^.*/\(superdl-.*\)$#\1#p'); do
    [[ "$_policies" == *" $_b "* ]] || kubectl delete "$_kind" "$_b"
  done
done

if kubectl get namespace cert-manager > /dev/null 2>&1; then
  kubectl label namespace cert-manager --overwrite \
    pod-security.kubernetes.io/enforce=baseline \
    pod-security.kubernetes.io/audit=restricted \
    pod-security.kubernetes.io/warn=restricted
fi

exec env HELM_DIFF_USE_UPGRADE_DRY_RUN=true \
  helmfile -f helmfile.yaml.gotmpl -e "$env_name" apply --skip-diff-on-install "$@"
