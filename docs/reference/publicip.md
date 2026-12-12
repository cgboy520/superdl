# Public IPs

A public IPv4 address of its own for a dedicated instance: connections to the address reach the instance on the ports its owner opened, and the instance's own connections to the Internet leave with the same address. This page covers the cluster side: the data path, the objects of one binding and who may write them, and the node agent.

The cluster works with **bind addresses**. A bind address is an address the node network delivers to whichever node answers ARP for it; the site maps it one-to-one to the public address, or routes the public address itself to the node network, in which case both are the same. The mapping is static and made once per address; everything that follows an instance around happens inside the cluster.

## Data path

```
in   client → bind address → node holding it (ARP) → Service (LoadBalancer, externalTrafficPolicy Local)
     → instance Pod, client address kept
out  instance Pod → CiliumEgressGatewayPolicy (gateway = the Pod's own node, egress IP = bind address)
     → node uplink, source = bind address
```

Both directions use the Pod's ordinary interface, so the tenant NetworkPolicy, the blocked egress ports, the bandwidth cap and the egress flow log apply unchanged. Destinations in the private ranges (other instances of the account, the platform's registry mirror) are excluded from the egress policy and keep the node's address.

## Objects of one binding

| Where            | Object                                               | Shape                                                                                                                                                                                                                           |
| ---------------- | ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| tenant namespace | Service `pubip-<instance>`                           | `type: LoadBalancer`, `loadBalancerClass: superdl.io/public-ip`, `allocateLoadBalancerNodePorts: false`, `externalTrafficPolicy: Local`, one port per opened port; the bind address is written to `status.loadBalancer.ingress` |
| tenant namespace | NetworkPolicy `pubip-<instance>`                     | the opened ports from `0.0.0.0/0` except the private ranges                                                                                                                                                                     |
| cluster          | CiliumEgressGatewayPolicy `superdl-pubip-<instance>` | selects the instance by `superdl.io/instance` + `io.kubernetes.pod.namespace`; `egressGateway.nodeSelector` = `kubernetes.io/hostname` of the instance's node; `egressIP` = bind address; private ranges in `excludedCIDRs`     |
| `superdl-pubip`  | key `<node>` of ConfigMap `desired`                  | comma-separated bind addresses the node holds                                                                                                                                                                                   |

- No controller serves the load balancer class, so nothing but the platform assigns the address; Cilium answers on every address found in a Service's status. Kubernetes allocates one `healthCheckNodePort` per such Service from the NodePort range.
- An address in `desired` is on the node within seconds; the node's agent confirms it under the same key of ConfigMap `applied` as `<boot id>=<addresses>`. The claim counts only while the boot id equals the node's `status.nodeInfo.bootID`.
- **The egress policy is written after the node confirmed the address.** Cilium resolves `egressIP` when it reads the policy; a policy that arrives first drops the instance's outbound traffic and stays that way until the object changes. Rewriting an annotation is enough to make Cilium read it again.
- An address moves with its key in `desired`: the old node drops it, the new one adds and announces it, and the egress policy is pinned to the new node. An instance without an egress policy leaves with its node's address.

## Node address agent

A DaemonSet on the nodes of the dedicated pool (`node-restriction.kubernetes.io/superdl-pool=kata`), in its own namespace `superdl-pubip`, on the host network. Per node it keeps the `/32`s of `desired` on the dummy device `sdl-pubip`, announces them by gratuitous ARP on the uplink, and guards them with its own nftables table: packets addressed to a bind address that Cilium did not translate (a port the tenant did not open) are dropped instead of reaching the node's own listeners; ping is answered by the node. Runtime contract, gates and build: [deploy/pubip](../../deploy/pubip/README.md).

The agent only adds to the node: it stops without removing anything, and an unreadable or damaged `desired` leaves the node as it is, so neither an agent restart nor an API outage interrupts traffic.

## Boundary

- RBAC: `superdl-tenant-mgr` patches `services/status` and manages `ciliumegressgatewaypolicies` (ClusterRole, `deploy/app/k8s/01-rbac.yaml`); in `superdl-pubip` it reads and patches `desired` and reads `applied`. The agent's service account reads `desired` and patches `applied`. Neither can create or change the DaemonSet; the operator applies it.
- Admission policy ① admits, from platform service accounts, only updates of `desired` in `superdl-pubip`, and only egress gateway policies named `superdl-pubip-*` that select exactly one instance of one `tenant-*` namespace, pin one node by host name and name one egress address (no interface, no gateway list).
- Admission policy ④ lets Pods use the host network in `superdl-pubip` only, and limits Pods there to the digest-pinned `…/superdl-pubip@sha256:` image, `NET_ADMIN` / `NET_RAW`, a read-only root, no escalation, the service account `superdl-pubip-agent` and emptyDir volumes. The namespace is PSA `privileged` and carries no `superdl.io/managed`.
- The bind addresses are node addresses to Cilium (`host` / `remote-node`), not Pod addresses: tenant policies that admit public sources admit clients of a public IP, and the guard table keeps the node's own ports off them.

## Enabling

1. Admission policies and RBAC of this revision (`deploy/cluster/apply.sh`, `deploy/app/k8s/01-rbac.yaml`).
2. Cilium with `egressGateway.enabled: true` (`deploy/cluster/values/cilium.yaml`); the agent DaemonSet restarts node by node.
3. Build and push the agent image, put its digest into `deploy/pubip/agent.yaml` and apply it ([deploy/pubip](../../deploy/pubip/README.md)).
4. Per public address: a bind address outside any DHCP range of the node network, delivered to the nodes of the dedicated pool and mapped to the public address by the site.

Checks on real hardware: `deploy/cluster/runbooks/cluster-validation.md`, section L.

## Limits

- IPv4, nodes of the dedicated pool only.
- A bound address answers ping from its node, whatever the instance's state.
- A bind address is a node address and closed to instances (`superdl-tenant-node-egress-deny`). An instance reaches another instance's public address only where the site maps it: the connection leaves the cluster and returns through the mapping.
