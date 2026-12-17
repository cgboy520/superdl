#!/usr/bin/env bash
# Local end-to-end check of the public IP data path on a throwaway kind cluster running Cilium with
# the repository's values, the admission policies and the agent manifest. Not run in CI.
#
#   docker build -t superdl-pubip:dev deploy/pubip && bash deploy/pubip/tests/integration.sh
#
# Needs docker, kind, kubectl and helm. Topology on bridge 203.0.113.0/24: the kind nodes (address
# assigned by docker), ext .100 (stands in for the Internet: echoes the peer address on TCP 9000 /
# UDP 9001), bind address .200. An instance Pod echoes the peer address on TCP 9080 / UDP 9081 and
# on the blocked TCP 8080, under a policy shaped like the tenant's and the shipped cluster-wide
# policies.
#
# Environment: PUBIP_IMAGE (agent image, default superdl-pubip:dev), KIND_NODE_IMAGE,
# CILIUM_CHART (a local chart archive instead of the Helm repository), SOCAT_IMAGE, KEEP=1 (leave
# the cluster behind).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
IMAGE="${PUBIP_IMAGE:-superdl-pubip:dev}"
NODE_IMAGE="${KIND_NODE_IMAGE:-kindest/node:v1.36.4}"
SOCAT_IMAGE="${SOCAT_IMAGE:-alpine/socat:1.8.0.3}"
CILIUM_VERSION="$(awk '/chart: cilium\/cilium/{getline; gsub(/[^0-9.]/, ""); print; exit}' \
  "$ROOT/deploy/cluster/helmfile.yaml.gotmpl")"
CLUSTER=pubip-it
NET=pubip-it
EXT=203.0.113.100
BIND=203.0.113.200
POOL=pubip-203-0-113-200
WORKER=system:serviceaccount:superdl:superdl-cluster
WORK="$(mktemp -d)"
export KUBECONFIG="$WORK/kubeconfig"
trap 'cleanup' EXIT

cleanup() {
  if [ "${KEEP:-}" = 1 ]; then
    echo "kept: KUBECONFIG=$KUBECONFIG"
    return
  fi
  kind -q delete cluster --name "$CLUSTER" || true
  docker rm -f pubip-it-ext >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}

fail() {
  echo "FAIL: $*" >&2
  echo "--- agent logs ---" >&2
  kubectl -n superdl-pubip logs -l app.kubernetes.io/name=superdl-pubip-agent --prefix --tail 20 >&2 || true
  exit 1
}

# expect <what is broken when it fails> <wanted> <command...>: retried, the path settles in seconds.
expect() {
  local what="$1" want="$2" got=""
  shift 2
  for _ in $(seq 1 15); do
    got="$("$@" 2>/dev/null | tr -d '\r' | head -1 || true)"
    if [ "$got" = "$want" ]; then
      echo "  ok: $what ($got)"
      return 0
    fi
    sleep 1
  done
  fail "$what: wanted '$want', got '$got'"
}

node_ip() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1"; }
node_mac() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.MacAddress}}{{end}}' "$1"; }
from_ext() { docker exec pubip-it-ext sh -c "$1"; }
from_inst() { kubectl -n tenant-a exec inst -- sh -c "$1"; }
ingress_tcp() { from_ext "echo | socat -T2 - TCP:$BIND:9080,connect-timeout=3"; }
ingress_udp() { from_ext "echo | socat -T2 - UDP:$BIND:9081"; }
egress_tcp() { from_inst "echo | socat -T2 - TCP:$EXT:9000,connect-timeout=3"; }
egress_udp() { from_inst "echo | socat -T2 - UDP:$EXT:9001"; }
port_state() { from_ext "nc -z -w2 $1 $2 && echo open || echo closed"; }
ping_bind() { from_ext "ping -c1 -W2 $BIND >/dev/null && echo answered || echo silent"; }
node_port() { from_inst "nc -z -w2 $1 10250 && echo open || echo closed"; }
neighbour() { from_ext "ping -c1 -W1 $BIND >/dev/null; ip neigh show $BIND" | awk '{print $5}'; }
proxied() { docker exec "$1" ip -4 neigh show proxy | awk '{print $1}'; }
pod_ip() { kubectl -n tenant-a get pod inst -o jsonpath='{.status.podIP}'; }

# instance_on <node> [pool]: the instance Pod, naming the address pool when it has a binding.
instance_on() {
  kubectl -n tenant-a delete pod inst --ignore-not-found --wait=true >/dev/null
  kubectl apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: inst
  namespace: tenant-a
  labels: {superdl.io/instance: inst}
  annotations: {${2:+ipam.cilium.io/ip-pool: $2}}
spec:
  nodeSelector: {kubernetes.io/hostname: $1}
  terminationGracePeriodSeconds: 0
  containers:
    - name: c
      image: $SOCAT_IMAGE
      imagePullPolicy: IfNotPresent
      command: ["sh", "-c", "socat UDP-RECVFROM:9081,fork,reuseaddr SYSTEM:'echo \$SOCAT_PEERADDR' & socat TCP-LISTEN:8080,fork,reuseaddr SYSTEM:'echo \$SOCAT_PEERADDR' & exec socat TCP-LISTEN:9080,fork,reuseaddr SYSTEM:'echo \$SOCAT_PEERADDR'"]
EOF
  kubectl -n tenant-a wait --for=condition=Ready pod/inst --timeout=180s >/dev/null
}

# The objects of one binding, written the way the cluster worker writes them.
desired() {
  kubectl --as="$WORKER" -n superdl-pubip patch configmap desired --type=merge -p "$1" >/dev/null
}

address_pool() {
  kubectl --as="$WORKER" apply -f - >/dev/null <<EOF
apiVersion: cilium.io/v2alpha1
kind: CiliumPodIPPool
metadata:
  name: $POOL
  labels: {superdl.io/public-ip: $BIND}
  annotations: {ipam.cilium.io/skip-masquerade: "true"}
spec:
  ipv4:
    cidrs: ["$BIND/32"]
    maskSize: 32
EOF
}

binding_policy() {
  kubectl --as="$WORKER" apply -f - >/dev/null <<EOF
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata:
  name: pubip-inst
  namespace: tenant-a
  labels: {superdl.io/public-ip: inst}
spec:
  endpointSelector:
    matchLabels: {superdl.io/instance: inst}
  ingress:
    - fromEntities: [world]
  ingressDeny:
    - fromEntities: [world]
      toPorts:
        - ports:
            - {port: "8080", protocol: TCP}
            - {port: "8080", protocol: UDP}
EOF
}

# Stands in for the tenant's policy: same namespace in; same namespace, DNS and public addresses
# out, never a node.
tenant_policy() {
  kubectl --as="$WORKER" apply -f - >/dev/null <<EOF
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata:
  name: tenant-default
  namespace: tenant-a
spec:
  endpointSelector: {}
  ingress:
    - fromEndpoints: [{}]
  egress:
    - toEndpoints: [{}]
    - toEndpoints:
        - matchLabels: {"k8s:io.kubernetes.pod.namespace": kube-system, k8s-app: kube-dns}
      toPorts:
        - ports:
            - {port: "53", protocol: UDP}
            - {port: "53", protocol: TCP}
    - toCIDRSet:
        - {cidr: 0.0.0.0/0, except: ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]}
  egressDeny:
    - toEntities: [host, remote-node, kube-apiserver]
EOF
}

data_path() {
  local node="$1"
  expect "the instance Pod does not have the bound address" "$BIND" pod_ip
  expect "inbound TCP loses the client address or the port" "$EXT" ingress_tcp
  expect "inbound UDP loses the client address or the port" "$EXT" ingress_udp
  expect "a blocked port is open to the outside" closed port_state "$BIND" 8080
  expect "outbound TCP does not leave with the bound address" "$BIND" egress_tcp
  expect "outbound UDP does not leave with the bound address" "$BIND" egress_udp
  expect "the node's own listeners answer on the bound address" closed port_state "$BIND" 10250
  expect "this check no longer sees an open node listener" open port_state "$(node_ip "$node")" 10250
  expect "ping to the bound address is dropped" answered ping_bind
  expect "the instance reaches its node's listeners" closed node_port "$(node_ip "$node")"
  expect "the uplink does not learn the node answering for the address" "$(node_mac "$node")" neighbour
}

echo "== cluster (Cilium $CILIUM_VERSION)"
docker network create --subnet 203.0.113.0/24 --ip-range 203.0.113.0/26 --gateway 203.0.113.1 "$NET" >/dev/null
cat >"$WORK/kind.yaml" <<EOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
networking:
  disableDefaultCNI: true
  kubeProxyMode: none
  podSubnet: 10.42.0.0/16
  serviceSubnet: 10.43.0.0/16
nodes:
  - role: control-plane
  - role: worker
  - role: worker
EOF
KIND_EXPERIMENTAL_DOCKER_NETWORK="$NET" kind -q create cluster --name "$CLUSTER" \
  --config "$WORK/kind.yaml" --image "$NODE_IMAGE" --wait 0s
A="$CLUSTER-worker"
B="$CLUSTER-worker2"
for image in "quay.io/cilium/cilium:v$CILIUM_VERSION" "quay.io/cilium/operator-generic:v$CILIUM_VERSION"; do
  if docker image inspect "$image" >/dev/null 2>&1; then
    kind -q load docker-image "$image" --name "$CLUSTER"
  fi
done
docker image inspect "$SOCAT_IMAGE" >/dev/null 2>&1 || docker pull -q "$SOCAT_IMAGE" >/dev/null
kind -q load docker-image "$SOCAT_IMAGE" "$IMAGE" --name "$CLUSTER"
chart=(cilium --repo https://helm.cilium.io --version "$CILIUM_VERSION")
[ -z "${CILIUM_CHART:-}" ] || chart=("$CILIUM_CHART")
# The overrides are what a three-container cluster cannot run; everything else is the shipped file.
helm upgrade --install cilium "${chart[@]}" -n kube-system \
  -f "$ROOT/deploy/cluster/values/cilium.yaml" \
  --set k8sServiceHost="$(node_ip "$CLUSTER-control-plane")" --set k8sServicePort=6443 \
  --set image.useDigest=false --set operator.image.useDigest=false --set envoy.enabled=false \
  --set hubble.relay.enabled=false --set bandwidthManager.bbr=false \
  --set l2announcements.enabled=false >/dev/null
kubectl -n kube-system rollout status daemonset/cilium --timeout=600s >/dev/null
kubectl wait --for=condition=Ready nodes --all --timeout=300s >/dev/null
kubectl label node "$A" "$B" node-restriction.kubernetes.io/superdl-pool=kata >/dev/null

echo "== platform objects, admission policies, agent"
kubectl apply -f "$ROOT/deploy/app/k8s/00-namespace-config.yaml" -f "$ROOT/deploy/app/k8s/01-rbac.yaml" >/dev/null
kubectl apply -f "$ROOT/deploy/cluster/admission/tenant-restrictions.yaml" >/dev/null
kubectl apply -f "$ROOT/deploy/cluster/cilium-policies.yaml" >/dev/null
kubectl create namespace tenant-a >/dev/null
kubectl --as="$WORKER" -n tenant-a create rolebinding superdl-tenant --clusterrole=superdl-tenant \
  --serviceaccount=superdl:superdl-cluster >/dev/null
digest=""
for node in "$A" "$B"; do
  digest="$(docker exec "$node" ctr -n k8s.io images ls | awk -v ref="$IMAGE" 'index($1, ref){d = $3} END{print d}')"
  docker exec "$node" ctr -n k8s.io images tag "docker.io/library/$IMAGE" \
    "registry.invalid/superdl/superdl-pubip@$digest" >/dev/null
done
sed "s#CHANGE_ME/superdl-pubip@sha256:CHANGE_ME#registry.invalid/superdl/superdl-pubip@$digest#" \
  "$ROOT/deploy/pubip/agent.yaml" | kubectl apply -f - >/dev/null
kubectl -n superdl-pubip rollout status daemonset/superdl-pubip-agent --timeout=120s >/dev/null
docker run -d --name pubip-it-ext --network "$NET" --ip "$EXT" --entrypoint sh "$SOCAT_IMAGE" -c \
  "socat UDP-RECVFROM:9001,fork,reuseaddr SYSTEM:'echo \$SOCAT_PEERADDR' & exec socat TCP-LISTEN:9000,fork,reuseaddr SYSTEM:'echo \$SOCAT_PEERADDR'" >/dev/null

echo "== bind on $A"
tenant_policy
instance_on "$A"
expect "an instance without a binding leaves with something else than its node address" "$(node_ip "$A")" egress_tcp
address_pool
binding_policy
expect "a binding changes a running instance's address" "$(node_ip "$A")" egress_tcp
instance_on "$A" "$POOL"
desired "{\"data\":{\"$A\":\"$BIND\"}}"
expect "the node does not answer for the address" "$BIND" proxied "$A"
data_path "$A"

echo "== instance moves to $B"
instance_on "$B" "$POOL"
desired "{\"data\":{\"$A\":null,\"$B\":\"$BIND\"}}"
expect "the new node does not answer for the address" "$BIND" proxied "$B"
expect "the old node keeps answering for the address" "" proxied "$A"
data_path "$B"

echo "== agent absent, entry removed, agent back"
kubectl -n superdl-pubip delete daemonset superdl-pubip-agent >/dev/null
kubectl -n superdl-pubip wait --for=delete pod -l app.kubernetes.io/name=superdl-pubip-agent --timeout=60s >/dev/null
expect "inbound traffic depends on a running agent" "$EXT" ingress_tcp
expect "outbound traffic depends on a running agent" "$BIND" egress_tcp
docker exec "$B" ip neigh del proxy "$BIND" dev eth0
expect "this check no longer sees a removed entry" "" proxied "$B"
sed "s#CHANGE_ME/superdl-pubip@sha256:CHANGE_ME#registry.invalid/superdl/superdl-pubip@$digest#" \
  "$ROOT/deploy/pubip/agent.yaml" | kubectl apply -f - >/dev/null
kubectl -n superdl-pubip rollout status daemonset/superdl-pubip-agent --timeout=120s >/dev/null
expect "a restarted agent does not restore the entry" "$BIND" proxied "$B"
data_path "$B"

echo "== released"
kubectl -n tenant-a delete pod inst --wait=true >/dev/null
kubectl --as="$WORKER" -n tenant-a delete ciliumnetworkpolicy pubip-inst >/dev/null
desired "{\"data\":{\"$B\":null}}"
kubectl --as="$WORKER" delete ciliumpodippool "$POOL" >/dev/null
expect "a node keeps answering for a released address" "" proxied "$B"
instance_on "$B"
expect "an instance without a binding leaves with something else than its node address" "$(node_ip "$B")" egress_tcp

echo "PASS"
