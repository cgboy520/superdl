# Public IPs

A public IPv4 address of its own for a dedicated instance. The bound address is the address of the instance itself: connections from the Internet reach the instance on every port except the ones the deployment blocks, and the instance's own connections to the Internet leave with the same address. The address is taken from a pool the operator fills, stays with the instance while it is stopped, and is paid for a month ahead.

The cluster works with **bind addresses**. A bind address is an address the node network delivers to whichever node answers ARP for it; the site maps it one-to-one to the public address, or routes the public address itself to the node network, in which case both are the same. The mapping is static and made once per address; everything that follows an instance around happens inside the cluster.

An instance takes its address when its Pod is created: binding to a running instance takes effect at its next start, and an address leaves an instance when its Pod is gone.

## Data model

- `public_ips` (the pool): `address` (public, unique), `bind_address` (unique; equals `address` where the site routes the public address itself), `status` (CHECK ∈ {available, disabled}; disabled = not handed out, a live binding stays), `note?`
- `public_ip_bindings`: `uuid` unique, `public_ip_id?` (FK, `ON DELETE SET NULL`), `address` / `bind_address` (copies, so the record outlives the pool row), `instance_id`, `user_id`, `status` (CHECK ∈ {active, releasing, released}), `paid_through`, `warned_for?` (the period end already warned about), `release_reason?` (`user` / `admin` / `instance_released` / `unpaid`), `idempotency_key?`, `request_fingerprint?` (sha256 of `user_id + instance_id`), `released_at?`; partial unique `(public_ip_id)` and `(instance_id)` `WHERE status <> 'released'`; UNIQUE(user_id, idempotency_key). Released rows are kept: they answer who held an address at a given time
- `bills_public_ip`: `binding_id`, `user_id`, `instance_id`, `address`, `period_start`, `period_end`, `unit_price` numeric(12,4), `amount` numeric(14,2) (CHECK > 0), UNIQUE(binding_id, period_start); see [billing.md](./billing.md)

Derived `state` (not stored): `released` / `releasing` (status) → `standby` (the instance is not running: the address is kept, on no node) → `in_effect` (the instance runs and its Pod address, `instances.internal_ip`, is the bind address) → `restart_required` otherwise (the instance runs with a Pod created before the binding).

## Contract

| Endpoint                                                | Role / auth              | Notes                                                                                                                                                                                                                                                                  |
| ------------------------------------------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/v1/public-ips/config`                         | user                     | `enabled` (= the pool has rows), `available` (free addresses), `price_month`, `max_per_user`, `blocked_ports`                                                                                                                                                          |
| `GET /api/v1/public-ips`                                | user                     | Own unreleased bindings, newest first                                                                                                                                                                                                                                  |
| `POST /api/v1/instances/{uuid}/public-ip`               | user                     | 201, no body; `state=restart_required` for a running instance, `standby` otherwise; charges the first month; Idempotency-Key (replay 200 + `X-Idempotent-Replay`); identity verification where the deployment requires it (`publicip.realNameRequired`); 20/h per user |
| `DELETE /api/v1/instances/{uuid}/public-ip`             | user                     | 202, `state=releasing`; no refund; 60/h per user                                                                                                                                                                                                                       |
| `GET /api/admin/v1/public-ips`                          | ops / finance / readonly | The pool in address order (at most 500), each address with its live binding                                                                                                                                                                                            |
| `POST /api/admin/v1/public-ips`                         | ops                      | `{address, bind_address?, note?}`; unicast IPv4 hosts only, the bind address outside the cluster's Pod and Service ranges (`publicip.addressInvalid`); neither value in use as an address or bind address (`publicip.addressTaken`)                                    |
| `PATCH /api/admin/v1/public-ips/{ip_id}`                | ops                      | `status`, `note`                                                                                                                                                                                                                                                       |
| `DELETE /api/admin/v1/public-ips/{ip_id}`               | ops                      | 204; refused while bound (`publicip.addressInUse`)                                                                                                                                                                                                                     |
| `GET /api/admin/v1/public-ips/bindings`                 | ops / finance / readonly | Bindings live and past, newest first, cursor pagination; `?address=`, `?user_id=`, `?status=`; `node` = the node whose Pod has the address                                                                                                                             |
| `POST /api/admin/v1/public-ips/bindings/{uuid}/release` | ops                      | Takes the address back, restarting a running instance that has it; the owner is notified; no refund                                                                                                                                                                    |

`InstanceOut.public_ip` carries the instance's unreleased binding; `InstanceOut.internal_ip` is the bind address while the binding is `in_effect`; `GET /api/v1/instances/{uuid}/access` returns `public_ssh_command` (`ssh root@<address>`) while the binding is `in_effect` and TCP 22 is not a blocked port. User writes are audited with target `instance:<uuid>`, admin writes with `public_ip:<address>`.

## Rules and invariants

### Eligibility and limits

- Dev instances of the dedicated pool (`spec.pool_label = kata`) that are not releasing or released (`publicip.instanceNotEligible`); one address per instance (`publicip.alreadyBound`); policy `max_public_ips_per_user` unreleased bindings per user (`publicip.quota`).
- Ports: every TCP and UDP port of the instance is open to the Internet except the blocked ones, and ICMP reaches it. The blocked list is the deployment setting `SUPERDL_PUBLIC_IP_BLOCKED_PORTS` (comma-separated, default `53,80,443,445,8080,8443`, each closed for TCP and UDP; empty closes none), read when a binding's policy is written. The instance's port mappings and its SSH node port keep working beside the address.
- The lowest free pool row is handed out; address allocation, pool edits and deletions are serialised by one advisory lock, so two requests never get the same address (`publicip.noneAvailable` for the loser). Lock order: instance → wallet → binding.
- The address follows the instance: kept while it is stopped, frozen or failed; released with it. A binding is released by its owner, by an operator, with its instance, or when a renewal is not covered; the address is free again once no Pod has it (`released`).
- A release waits for the instance's Pod to go: an instance that is not running lets go at once; a running instance that has the address keeps it (`releasing`) until it stops or restarts. The platform restarts it itself (`system_restart`: an `instance_events` row with reason `restart`, actor `system`, metadata `cause=public_ip_released`) when the release is an operator's or an unpaid renewal's, and for the owner's own release once the paid period has ended. The instance comes back with an ordinary Pod address.

### Billing

- Prepaid by the period: `period_delta("month")` (720 h) at policy `public_ip_price_month`, rounded to 2 decimals half-even. A price that rounds to zero writes no bill and no ledger entry; periods still advance.
- Binding charges `[now, now + period)` in the binding's transaction under the wallet row lock: bill row + `consume` ledger entry (`ref_type = bill_public_ip`, `ref_id` = bill id). A balance that does not cover it refuses the binding (`INSUFFICIENT_BALANCE`); the wallet never goes negative for a public IP.
- The renewal patrol (30 min, worker `core`) handles every active binding whose period ends within `period_expire_warn_days`, one transaction each, wallet → binding: before the end, one warning per period when the available balance is below the price; at or after the end, the next period `[paid_through, paid_through + period)` is charged at the price of that moment, or, when the available balance does not cover it, the binding is released (`unpaid`) and the owner notified. UNIQUE(binding_id, period_start) makes a repeated charge a no-op.
- No refund: unbinding, an operator's release and releasing the instance keep the paid period. A stopped instance keeps its address and its periods keep running.
- Reconciliation and the revenue report count these bills as prepayments by `created_at` ([billing.md](./billing.md)). `assert_can_afford` is unchanged.

### Convergence

- Binding and release enqueue `publicip.converge` in the same transaction; every transition of a dedicated instance with an unreleased binding enqueues it too (listener registered from `app/wiring.py`; it only enqueues, so a transition never waits for a binding row). Adding or removing a pool row enqueues `publicip.pool`. Both tasks must complete: they retry with backoff (10 s to 5 min) and never dead-letter.
- `publicip.converge` (cluster worker, one task per binding at a time by advisory lock, the binding row unlocked while the cluster is written) works on the rows as they are when it runs. An active binding whose instance is not being released: address pool → policy → `desired`. Anything else is a release: while the instance's Pod has the address or may yet get it (a Pod being created or deleted counts) the task restarts a running instance whose release is due and otherwise leaves; once the Pod is gone it deletes the policy, rewrites `desired` and records `released`.
- `publicip.pool` writes the address pool while a pool row or an unreleased binding names the bind address and deletes it otherwise.
- Provisioning (`instance.provision`) reads the instance's active binding, writes the address pool and names it on the Pod (`ipam.cilium.io/ip-pool`); the Pod starts with the bind address as its only address. Such a start takes some 15 s longer than one with an ordinary address.
- `desired` is always rewritten as a whole from the committed rows (unreleased bindings whose instance has a node and a Pod that has the address or may yet get it), one writer at a time across workers.
- The convergence patrol (30 s, cluster worker; no cluster call on a deployment without pool rows or bindings) re-enqueues for bindings no pending or running task is working on: an active binding whose policy or address pool is missing, a release whose Pod is gone, a release that is due on a running instance. It rewrites `desired`, deletes policies whose instance has no unreleased binding and address pools nothing names.

## Data path

```
in   client → bind address → node of the instance (answers ARP for it) → instance Pod, client address kept
out  instance Pod → node uplink, source = bind address (never masqueraded)
```

The bind address is the Pod's address, so the tenant policy, the blocked egress ports, the bandwidth cap and the egress flow log apply unchanged, and nothing of the node listens on it. Other instances of the account reach it on any port, like any instance address of the account.

## Objects of one binding

| Where            | Object                                 | Shape                                                                                                                                                                                 |
| ---------------- | -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| cluster          | CiliumPodIPPool `pubip-<a-b-c-d>`      | `spec.ipv4.cidrs: [<bind address>/32]`, `maskSize: 32`; annotation `ipam.cilium.io/skip-masquerade: "true"`; label `superdl.io/public-ip: <bind address>`                             |
| tenant namespace | CiliumNetworkPolicy `pubip-<instance>` | selects the instance by `superdl.io/instance`; `ingress` from entity `world`; `ingressDeny` from `world` to the blocked ports (TCP and UDP); label `superdl.io/public-ip: <instance>` |
| tenant namespace | annotation on the instance Pod         | `ipam.cilium.io/ip-pool: pubip-<a-b-c-d>`, set at Pod creation                                                                                                                        |
| `superdl-pubip`  | key `<node>` of ConfigMap `desired`    | comma-separated bind addresses the node answers for                                                                                                                                   |

- Cilium runs with multi-pool IPAM (`ipam.mode: multi-pool`, `deploy/cluster/values/cilium.yaml`): nodes draw `/24` blocks for ordinary Pods from the pool `default`; a Pod that names another pool gets its address from that pool, and a single-address pool has exactly one to give. The node of the Pod is handed the `/32` when the Pod is created and returns it after the Pod is deleted.
- The address pool exists while a pool row or an unreleased binding names the bind address, so it is there before any Pod asks for it and outlives the Pod that has it.
- Traffic from a Pod whose address comes from a `skip-masquerade` pool leaves the node with the Pod's address.
- A stopped instance has no Pod: its address is on no node and unanswered.

## Node address agent

A DaemonSet on the nodes of the dedicated pool (`node-restriction.kubernetes.io/superdl-pool=kata`), in its own namespace `superdl-pubip`, on the host network. The Pod address of a bound instance is an address of the node network, and nothing on that network knows which node the Pod is on. Per node the agent keeps one proxy neighbour entry on the uplink for every address of `desired`, so the node answers ARP for it, and announces the address by gratuitous ARP when it arrives and every minute. Runtime contract, gates and build: [deploy/pubip](../../deploy/pubip/README.md).

The agent stops without removing anything, and an unreadable or damaged `desired` leaves the node as it is, so neither an agent restart nor an API outage interrupts traffic.

## Boundary

- RBAC: `superdl-cluster` manages `ciliumpodippools` and lists `ciliumnetworkpolicies` across namespaces (`deploy/app/k8s/01-rbac.yaml`), writes the policy through the tenant namespace's binding, and in `superdl-pubip` reads and patches the ConfigMap `desired` only (`deploy/pubip/agent.yaml`). The agent's service account reads `desired` and nothing else. Neither can create or change the DaemonSet; the operator applies it.
- The admission policy `superdl-tenant-pod-baseline` admits `ipam.cilium.io/ip-pool` on a Kata Pod only, and only naming a `pubip-` pool; every other Cilium annotation stays refused on tenant Pods.
- The admission policy `superdl-dataplane-pod-baseline` lets Pods use the host network in `superdl-pubip` only, and limits Pods there to the digest-pinned `…/superdl-pubip@sha256:` image, `NET_ADMIN` / `NET_RAW`, a read-only root, no escalation, the service account `superdl-pubip-agent` and emptyDir volumes. The namespace is PSA `privileged` and carries no `superdl.io/managed`.

## Enabling

1. Admission policies and RBAC of this revision (`deploy/cluster/apply.sh`, `deploy/app/k8s/01-rbac.yaml`).
2. Cilium with `ipam.mode: multi-pool` (`deploy/cluster/values/cilium.yaml`). A cluster installed with another IPAM mode is switched in a maintenance window: [deploy/cluster/README.md](../../deploy/cluster/README.md), Cilium notes.
3. Build and push the agent image, put its digest into `deploy/pubip/agent.yaml` and apply it ([deploy/pubip](../../deploy/pubip/README.md)).
4. Per public address: a bind address outside any DHCP range of the node network and outside the Pod and Service ranges, delivered to the nodes of the dedicated pool and mapped to the public address by the site.
5. Set the price (policy `public_ip_price_month`, default 0 = free) and the blocked ports (`SUPERDL_PUBLIC_IP_BLOCKED_PORTS`), and enter the addresses in the admin console; the feature is offered as soon as the pool has a row.

Checks on real hardware: `deploy/cluster/runbooks/cluster-validation.md`, section L.

## Limits

- IPv4, dev instances on nodes of the dedicated pool only; no per-instance port list, no source allow-list.
- Binding and unbinding act on the instance's next Pod: a running instance is restarted by its owner to take an address, and keeps a released one until it stops, restarts or is restarted by the platform.
- Instances of other accounts do not reach a bound address from inside the cluster: the tenant policy of the bound instance admits its own account and the Internet only.
- A bind address must not be a node's own address; one inside the Pod or Service range (`SUPERDL_TENANT_POD_CIDR`, `SUPERDL_TENANT_SERVICE_CIDR`) is refused when it is added.
