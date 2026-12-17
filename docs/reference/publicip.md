# Public IPs

A public IPv4 address of its own for a dedicated instance: connections to the address reach the instance on the ports its owner opened, and the instance's own connections to the Internet leave with the same address. The address is taken from a pool the operator fills, stays with the instance while it is stopped, and is paid for a month ahead.

The cluster works with **bind addresses**. A bind address is an address the node network delivers to whichever node answers ARP for it; the site maps it one-to-one to the public address, or routes the public address itself to the node network, in which case both are the same. The mapping is static and made once per address; everything that follows an instance around happens inside the cluster.

## Data model

- `public_ips` (the pool): `address` (public, unique), `bind_address` (unique; equals `address` where the site routes the public address itself), `status` (CHECK ∈ {available, disabled}; disabled = not handed out, a live binding stays), `note?`
- `public_ip_bindings`: `uuid` unique, `public_ip_id?` (FK, `ON DELETE SET NULL`), `address` / `bind_address` (copies, so the record outlives the pool row), `instance_id`, `user_id`, `ports` (jsonb list of `{protocol, port}`), `status` (CHECK ∈ {active, releasing, released}), `generation` / `applied_generation`, `applied_node?` (the node the address was last put on), `paid_through`, `warned_for?` (the period end already warned about), `release_reason?` (`user` / `admin` / `instance_released` / `unpaid`), `idempotency_key?`, `request_fingerprint?` (sha256 of `user_id + instance_id + ports`), `released_at?`; partial unique `(public_ip_id)` and `(instance_id)` `WHERE status <> 'released'`; UNIQUE(user_id, idempotency_key). Released rows are kept: they answer who held an address at a given time
- `bills_public_ip`: `binding_id`, `user_id`, `instance_id`, `address`, `period_start`, `period_end`, `unit_price` numeric(12,4), `amount` numeric(14,2) (CHECK > 0), UNIQUE(binding_id, period_start); see [billing.md](./billing.md)

Derived `state` (not stored): `released` / `releasing` (status) → `standby` (the instance is not running: the address is kept, on no node) → `in_effect` (`applied_generation ≥ generation` and `applied_node` = the instance's node) → `applying` otherwise.

## Contract

| Endpoint                                                | Role / auth              | Notes                                                                                                                                                                                                                                          |
| ------------------------------------------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/v1/public-ips/config`                         | user                     | `enabled` (= the pool has rows), `available` (free addresses), `price_month`, `max_per_user`, `max_ports`                                                                                                                                      |
| `GET /api/v1/public-ips`                                | user                     | Own unreleased bindings, newest first                                                                                                                                                                                                          |
| `POST /api/v1/instances/{uuid}/public-ip`               | user                     | 201, `state=applying`; optional `{ports}` (default TCP 22); charges the first month; Idempotency-Key (replay 200 + `X-Idempotent-Replay`); identity verification where the deployment requires it (`publicip.realNameRequired`); 20/h per user |
| `PUT /api/v1/instances/{uuid}/public-ip`                | user                     | Replaces the opened ports; connections on ports that stay open are kept                                                                                                                                                                        |
| `DELETE /api/v1/instances/{uuid}/public-ip`             | user                     | 202, `state=releasing`; no refund                                                                                                                                                                                                              |
| `GET /api/admin/v1/public-ips`                          | ops / finance / readonly | The pool in address order (at most 500), each address with its live binding                                                                                                                                                                    |
| `POST /api/admin/v1/public-ips`                         | ops                      | `{address, bind_address?, note?}`; unicast IPv4 hosts only (`publicip.addressInvalid`), neither value in use as an address or bind address (`publicip.addressTaken`)                                                                           |
| `PATCH /api/admin/v1/public-ips/{ip_id}`                | ops                      | `status`, `note`                                                                                                                                                                                                                               |
| `DELETE /api/admin/v1/public-ips/{ip_id}`               | ops                      | 204; refused while bound (`publicip.addressInUse`)                                                                                                                                                                                             |
| `GET /api/admin/v1/public-ips/bindings`                 | ops / finance / readonly | Bindings live and past, newest first, cursor pagination; `?address=`, `?user_id=`, `?status=`                                                                                                                                                  |
| `POST /api/admin/v1/public-ips/bindings/{uuid}/release` | ops                      | Takes the address back; the owner is notified; no refund                                                                                                                                                                                       |

`InstanceOut.public_ip` carries the instance's unreleased binding; `GET /api/v1/instances/{uuid}/access` returns `public_ssh_command` (`ssh root@<address>`) while the binding is `in_effect` with TCP 22 open. Port changes and unbinding share a 60/h per-user bucket. User writes are audited with target `instance:<uuid>`, admin writes with `public_ip:<address>`.

## Rules and invariants

### Eligibility and limits

- Dev instances of the dedicated pool (`spec.pool_label = kata`) that are not releasing or released (`publicip.instanceNotEligible`); one address per instance (`publicip.alreadyBound`); policy `max_public_ips_per_user` unreleased bindings per user (`publicip.quota`).
- Ports: 1–32 distinct `{protocol: TCP | UDP, port: 1–65535}`; the Service forwards each to the same port of the instance.
- The lowest free pool row is handed out; address allocation, pool edits and deletions are serialised by one advisory lock, so two requests never get the same address (`publicip.noneAvailable` for the loser). Lock order: instance → wallet → binding.
- The address follows the instance: kept while it is stopped, frozen or failed; released with it. A binding is released by its owner, by an operator, with its instance, or when a renewal is not covered; the address is free again once the cluster let go of it (`released`).

### Billing

- Prepaid by the period: `period_delta("month")` (720 h) at policy `public_ip_price_month`, rounded to 2 decimals half-even. A price that rounds to zero writes no bill and no ledger entry; periods still advance.
- Binding charges `[now, now + period)` in the binding's transaction under the wallet row lock: bill row + `consume` ledger entry (`ref_type = bill_public_ip`, `ref_id` = bill id). A balance that does not cover it refuses the binding (`INSUFFICIENT_BALANCE`); the wallet never goes negative for a public IP.
- The renewal patrol (30 min, worker `core`) handles every active binding whose period ends within `period_expire_warn_days`, one transaction each, wallet → binding: before the end, one warning per period when the available balance is below the price; at or after the end, the next period `[paid_through, paid_through + period)` is charged at the price of that moment, or, when the available balance does not cover it, the binding is released (`unpaid`) and the owner notified. UNIQUE(binding_id, period_start) makes a repeated charge a no-op.
- No refund: unbinding, an operator's release and releasing the instance keep the paid period. A stopped instance keeps its address and its periods keep running.
- Reconciliation and the revenue report count these bills as prepayments by `created_at` ([billing.md](./billing.md)). `assert_can_afford` is unchanged.

### Convergence

- Binding, a port change and release bump `generation` and enqueue `publicip.apply` / `publicip.release` in the same transaction. Every instance transition into or out of `running`, and into `releasing` / `released`, enqueues `publicip.apply` for the instance's binding (listener registered from `app/wiring.py`; it only enqueues, so a transition never waits for a binding row).
- `publicip.apply` (cluster worker, one task per binding at a time by advisory lock, the binding row unlocked while the cluster is written) renders the current rows: a binding whose instance is releasing or released is released; otherwise delete the egress policy when the address moves to another node or leaves → rewrite `desired` → Service, its status and the NetworkPolicy → for a running instance, wait for the node's confirmation and write the egress policy, annotated with the node's boot id. A node that does not confirm within a few seconds fails the task (retried with backoff, up to 20 times). It records `applied_generation = max(applied, rendered)` and `applied_node`.
- `publicip.release`: egress policy → `desired` → Service and NetworkPolicy → `released`. The instance leaves with its node's address from the first step on.
- `desired` is always rewritten as a whole from the committed rows (active bindings whose instance is `running`, by node), one writer at a time across workers.
- The convergence patrol (30 s, cluster worker; no cluster call on a deployment without pool rows or bindings) re-enqueues for bindings no pending or running task is working on: unapplied generations, instances that are gone, `releasing` rows, and drift — a missing Service, an address not confirmed by its node, an egress policy on another node or written for another boot of the node. It rewrites `desired` and deletes Services, NetworkPolicies and egress policies whose instance has no unreleased binding.
- After the instance starts, its address is in effect within seconds to tens of seconds; until then inbound connections fail and outbound traffic carries the node's address.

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

- RBAC: `superdl-cluster` patches `services/status` in tenant namespaces and manages `ciliumegressgatewaypolicies` (`deploy/app/k8s/01-rbac.yaml`); in `superdl-pubip` it reads and patches `desired` and reads `applied`. The agent's service account reads `desired` and patches `applied`. Neither can create or change the DaemonSet; the operator applies it.
- The cluster worker's Role in `superdl-pubip` covers the ConfigMap `desired` only (`deploy/pubip/agent.yaml`); the egress gateway policies it writes are named `superdl-pubip-*`, select exactly one instance of one tenant namespace, pin one node by host name and name one egress address (`core/k8s/publicip.py`).
- The admission policy `superdl-dataplane-pod-baseline` lets Pods use the host network in `superdl-pubip` only, and limits Pods there to the digest-pinned `…/superdl-pubip@sha256:` image, `NET_ADMIN` / `NET_RAW`, a read-only root, no escalation, the service account `superdl-pubip-agent` and emptyDir volumes. The namespace is PSA `privileged` and carries no `superdl.io/managed`.
- The bind addresses are node addresses to Cilium (`host` / `remote-node`), not Pod addresses: tenant policies that admit public sources admit clients of a public IP, and the guard table keeps the node's own ports off them.

## Enabling

1. Admission policies and RBAC of this revision (`deploy/cluster/apply.sh`, `deploy/app/k8s/01-rbac.yaml`).
2. Cilium with `egressGateway.enabled: true` (`deploy/cluster/values/cilium.yaml`); the agent DaemonSet restarts node by node.
3. Build and push the agent image, put its digest into `deploy/pubip/agent.yaml` and apply it ([deploy/pubip](../../deploy/pubip/README.md)).
4. Per public address: a bind address outside any DHCP range of the node network, delivered to the nodes of the dedicated pool and mapped to the public address by the site.
5. Set the price (policy `public_ip_price_month`, default 0 = free) and enter the addresses in the admin console; the feature is offered as soon as the pool has a row.

Checks on real hardware: `deploy/cluster/runbooks/cluster-validation.md`, section L.

## Limits

- IPv4, dev instances on nodes of the dedicated pool only; single ports, no ranges, no source allow-list.
- A bind address that is a node's own address is never confirmed by the agent: its bindings stay `applying`.
- A bound address answers ping from its node, whatever the instance's state.
- A bind address is a node address and closed to instances (`superdl-tenant-node-egress-deny`). An instance reaches another instance's public address only where the site maps it: the connection leaves the cluster and returns through the mapping.
