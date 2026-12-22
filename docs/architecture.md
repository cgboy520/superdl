# SuperDL architecture reference

Stack, module boundaries, data model, core flows and hard constraints.
Module contracts live in [`reference/`](./reference/), the UI/UX spec in [`ui-ux-spec.md`](./ui-ux-spec.md), the documentation map in [`README.md`](./README.md).

## 1. System context

```mermaid
flowchart LR
    U[User browser] --- W[web user console] & NP[SSH and mapped ports via NodePort] & ING["JupyterLab via Caddy and Envoy Gateway <uuid>.app.<domain>"]
    A[Operators / admins] --- AD[admin console]
    W & AD -- REST/OpenAPI --> API[api modular monolith FastAPI]
    ALM[Alertmanager] -- webhook --> API
    PAY[Payment channels: Stripe / WeChat Pay / Alipay] -- callbacks --> API
    API --> PG[(PostgreSQL 18)]
    API -- queries --> PROM[Prometheus + dcgm-exporter]
    API -- reads logs --> LOKI[Loki]
    API -- outbox, async orchestration --> K8S[RKE2 / k3s]
    K8S --> P1[kata pool: whole-GPU passthrough] & P2[hami pool: runc + userns, oversold] & P3[mig pool]
    P1 & P2 & P3 --- CSI[ceph-csi static CephFS volumes: instance disks, data disks, tenant storage]
    CSI --> CEPH[(External Ceph cluster)]
    API -- worker: subvolumes and keys --> CEPH
    API -- worker: image import --> HARBOR[(Harbor)]
```

## 2. Stack

**Backend:** Python 3.13 (uv) + FastAPI + SQLAlchemy 2.0 (async) + asyncpg + Alembic + PostgreSQL 18; APScheduler + transactional outbox; `kubernetes_asyncio` (official models, server-side apply); `stripe`, `wechatpayv3` and `alipay-sdk-python` payment SDKs; structlog + prometheus-client.

**Frontend:** React 19 + Vite + Ant Design 6 + TanStack Router / Query + Zustand + ECharts; i18next + react-i18next (en-US / zh-CN); pnpm + Turborepo. antd 6 primitives wrapped locally, no `@ant-design/pro-components`; admin monitoring charts are drawn in-house (ECharts), Grafana is only linked.

**Platform:** two cluster tiers. **full** = RKE2, multi-node production; **light** = k3s, single machine. Same component set; the only differences are k3s-side value overrides, and the distribution is probed by the platform.

Dependency versions are defined in `apps/api/pyproject.toml`, `package.json` and `deploy/cluster/helmfile.yaml.gotmpl`.

| Component                | Role                                                                                                                                                                                                                                                                                                                                                                          |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| RKE2 / k3s               | Container platform; version pinned to v1.36.7 (inside Cilium's supported range), the validation checklist expects v1.36.x                                                                                                                                                                                                                                                     |
| Cilium                   | Both tiers (CNI + NetworkPolicy + kube-proxy replacement + bandwidth limits + BBR); the light tier keeps the k3s ServiceLB for the north-south LoadBalancer                                                                                                                                                                                                                   |
| GPU Operator             | Both tiers (NFD / GFD / DCGM / MIG / VFIO); the light tier disables the toolkit (the host toolkit is installed by the node baseline)                                                                                                                                                                                                                                          |
| kata-deploy              | Both tiers, lands only on kata-pool nodes                                                                                                                                                                                                                                                                                                                                     |
| Kata                     | RuntimeClass `kata-qemu-nvidia-gpu`, VFIO whole-GPU passthrough                                                                                                                                                                                                                                                                                                               |
| HAMi                     | CUDA-level soft partitioning and limits for the shared tier                                                                                                                                                                                                                                                                                                                   |
| kube-prometheus-stack    | Prometheus keeps 15 days locally; long-term data goes to PostgreSQL                                                                                                                                                                                                                                                                                                           |
| External Ceph + ceph-csi | Every instance disk and data disk is a CephFS subvolume of an external Ceph cluster (quota = size, one cephx key per subvolume) mounted through a static PV by the kernel client; supports idmapped mounts and therefore `hostUsers: false` tenant Pods. GPU nodes keep no tenant data                                                                                        |
| TopoLVM                  | Volumes of the platform's own components (Prometheus, Loki, CloudNativePG) on the infra-storage nodes only                                                                                                                                                                                                                                                                    |
| Harbor                   | Platform images and the images users upload (user project, one repository per user)                                                                                                                                                                                                                                                                                           |
| Envoy Gateway            | Routes and policies behind the TLS entry (Gateway API, `GatewayClass superdl`, plain HTTP, ClusterIP): three platform domains + the instance suffix on two listeners (instances, service endpoints)                                                                                                                                                                           |
| Caddy                    | The only north-south entry (`deploy/app/k8s/05-caddy.yaml`, LoadBalancer 80/443): terminates TLS for every hostname with one certificate per hostname, issued over ACME by ZeroSSL with Let's Encrypt as the second issuer (TLS-ALPN-01 or HTTP-01). Platform hostnames are issued at start; an instance or service hostname at its first handshake, after the API allowed it |

GPU resource request syntax is centralised in `app/core/gpu_adapter`; moving to DRA additionally means changing the PodSpec `resourceClaims` in `core/k8s/orchestrator.py`.

## 3. Modular monolith

```
apps/api/app/
├─ core/            # config, DB, JWT, audit, error body, money, time, outbox, rate limits, policies and platform config,
│  │                # process heartbeats and job run records (workerstate), Loki client (loki), operator copy catalogue (opscopy),
│  │                # advisory locks and worker leadership (locks), lowest-free allocation of addresses and VLANs (allocation)
│  ├─ gpu_adapter/  # GPU resource request abstraction
│  └─ k8s/          # kube (generic access: real / in-memory) / orchestrator (builders and operations) / fake (dev and tests)
├─ modules/
│  ├─ account/      # registration and login, JWT, SSH keys, identity verification
│  ├─ orgs/         # tenants: membership and roles, invitations, read-only member finance, created accounts, balance moves, storage mounts
│  ├─ customimages/ # uploaded Docker images: chunked upload, import into Harbor, sharing
│  ├─ catalog/      # SKUs, image catalog, approximate inventory, image prewarming
│  ├─ orchestrator/ # instance state machine, K8s orchestration, reconciler, mapped ports, data disks and Ceph volumes
│  ├─ services/     # online-service aggregate: deploy / stop / delete / keys, gateway auth callback, derived state
│  ├─ netgw/        # private-network gateways: tenant VPN tunnels, forwards, SOCKS, L3 attachments, gateway patrol
│  ├─ fabric/       # high-speed fabric: account VLANs, instance addresses, the fabric side of a Pod, reclaim patrol
│  ├─ publicip/     # public IPs of dedicated instances: address pool, bindings, monthly prepayment, convergence and renewal patrols
│  ├─ billing/      # wallet, ledger, hourly settlement, daily disk settlement, balance patrol, payment channels and callbacks, fund reconciliation
│  ├─ metering/     # Prometheus proxy queries, admin monitoring panels, usage_hourly aggregation
│  ├─ nodes/        # node enrollment (node-join.sh), node pass and inventory, cluster status
│  ├─ notify/       # SMS / in-app messages / announcements / admin alerts (Alertmanager webhook, platform notices)
│  ├─ health/       # platform verdict: one sweep evaluates every check into a stored snapshot the admin API reads
│  ├─ legal/        # legal document version flow and registration consents
│  ├─ tickets/      # ticket conversation flow and stale-ticket patrol
│  └─ adminapi/     # admin API, separate JWT audience and audit action prefix
└─ workers/         # second entry point of the same image: outbox worker + APScheduler jobs
```

Modules import only each other's public surface (`service.py` / `schemas.py`; `account/deps.py`, `account/deletion.py`; `orchestrator`'s `queries.py` / `transitions.py` / `statemachine.py`). Dependency direction: `orchestrator/service.py → billing/service.py`; billing's settlement and patrols reach orchestration only through `orchestrator/queries.py` (read-only) and `orchestrator/transitions.py` (system-side stop / freeze / reclaim, data-disk arrears chain), neither of which depends on billing. `health` gathers its facts through the other modules' public surfaces; only `adminapi` and the worker import it. Three import-linter contracts (`apps/api/pyproject.toml`) lock this; in-function imports appear only in `wiring.py`, process entry points and the payment adapters' on-demand third-party SDK loading (`payment_channels/alipay.py` / `wechat.py` / `stripe.py`, the only PLC0415 exemptions).

OpenAPI-first: the FastAPI schema is exported to `openapi.json` and orval generates `packages/api-client`. The user API `/api/v1/*` and the admin API `/api/admin/v1/*` are physically separate, with their own JWT audience, rate limits and audit action prefix.

## 4. Outbox and reconciler

**Transactional outbox.** "Change the DB and touch K8s" happens in one transaction: the business write and the `outbox_tasks` insert commit together; the worker claims tasks with `SELECT ... FOR UPDATE SKIP LOCKED` and calls K8s asynchronously (retries, backoff, dead letters; a task type declared with `max_retries=None` must complete and retries without end). A task is claimable once `next_retry_at` has passed; `core/outbox.py`'s `enqueue(delay_seconds=...)` is the delayed-task primitive. The insert notifies the PostgreSQL channel `superdl_outbox` in the same transaction, so a worker that serves the task type claims it when the transaction commits; the 5 s poll picks up delayed tasks, retries and anything a lost notification left behind.

**Reconciler.** It compares the desired state in the DB with the actual state in K8s: Pod gone while the DB says running → `failed`, billing stops and an alert fires; Pod present while the DB says released → force-deleted and alerted; `creating` timed out → failed and refunded. Three triggers share the same comparison: a watch on the instance Pods (the instance of every event, at once), a timer pass every 30 s over the instances waiting for the cluster (each against its own Pod), and a full pass every 5 minutes against one listing of the instance Pods, which also reclaims leaked Pods. The reconciler must never be switched off.

**Nodes.** One node pass reads the cluster's nodes and writes the node inventory: each node's pool (one column, set by an install or a type switch), its labels (always rewritten from the pool), what it offers instances, and the installs waiting to join. A watch on the Nodes runs the pass when a node changes, the node patrol every 60 s; every other job reads the inventory ([reference/nodes.md](./reference/nodes.md)).

Other scheduled worker jobs: stuck-outbox reaping, hourly settlement, daily disk settlement, fund reconciliation, usage aggregation, balance patrol, subscription expiry patrol, payment lookup and order expiry, image prewarm patrol, image size patrol (registry download size of platform images), node patrol and enrollment clock, storage patrol (Ceph reachability and volume usage), uploaded-image patrol, fabric patrol (addresses and VLANs given back), stale-ticket patrol, deletion patrol (account deletion requests past their cooling-off), health sweep (the platform verdict, every 60 s), outbox metrics, data cleanup. A job runs on the process that leads its worker component (one session advisory lock per component, `core/locks.py`), so it runs on one instance; the list and periods are in `apps/api/app/workers/jobs.py` (every job declares its worker component). Every run is recorded in `scheduled_job_runs`, and the API and every worker process write `service_heartbeats` (`core/workerstate.py`, [reference/observability.md](./reference/observability.md)).

## 5. Access layer

| Channel                  | Mechanism                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| SSH                      | One NodePort Service per instance (SSH and the ports the owner mapped), node ports allocated by the API server and recorded on the instance; key-only login. **SSH and Jupyter are two separate Services** (SSH `NodePort`, Jupyter `ClusterIP`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| JupyterLab               | Port 8888 inside the Pod, **one HTTPRoute per instance** (tenant ns, attached to the `app` listener) routing by host to the ClusterIP Service; the token is injected by the control plane; the hostname `<uuid>.<instance suffix>` has a certificate of its own                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Public service endpoints | Online services (`services`) are reachable at `<slug>.<instance suffix>`; a service owns one `workload_type='service'` revision instance, **one HTTPRoute per instance** on the `svc` listener. API keys are verified at the gateway (one `SecurityPolicy.extAuth` on the listener), user containers implement no auth; **the gateway does not cache auth results** (the API caches a positive result in-process for 5 s), so the control plane is a synchronous dependency of every endpoint — see [reference/services.md](./reference/services.md)                                                                                                                                                                                                                                                                                                                                                                                 |
| Private networks         | Tenant VPN tunnels (WireGuard / IPsec / OpenVPN / openconnect) run in platform gateway Pods in `superdl-netgw`; instances reach the tenant network through named forwards and SOCKS5, the tenant network reaches instances through instance forwards; with whole-subnet access (L3) attached instances get a WireGuard interface to the gateway hub (set up by the platform's `netgw-attach` init container) and route whole subnets both ways, see [reference/netgw.md](./reference/netgw.md)                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Tenant NetworkPolicy     | One CiliumNetworkPolicy per tenant namespace, written by the platform. Other namespaces denied by default; Pods of one namespace (one account's instances) reach each other on every port. Ingress allows `envoy-gateway-system` (the Envoy data-plane ns, not `superdl`) **on any port**; an instance's mapped ports (SSH included) are opened by a policy of its own to whatever reaches its node ports. Egress DNS is pinned to CoreDNS; public addresses are open on every protocol outside an abuse-port blacklist; private and cloud-metadata ranges are closed except the destinations the deployment lists (`SUPERDL_TENANT_EGRESS_ALLOW`); cluster nodes and the API server are denied whatever their address; both directions also admit the tenant's own private-network gateways (`superdl-netgw`, label `superdl.io/tenant`); a tenant gateway adds a `netgw-<uuid>` policy for its attached Pods only, on the hub port |
| Gateway policies         | Source-IP allow-list (admin), edge rate limits (one policy for `/api/v1` on the API and console domains, one for admin routes; the anonymous callback route gets a stricter rate and body limit on both domains), service-endpoint auth and rate limits, tenant Jupyter listener limits, global timeout / connection fallbacks and client-IP detection (`numTrustedHops`): 9 policy objects attached to the Gateway / HTTPRoutes (`deploy/app/k8s/04-gateway.yaml`). Attachment is by listener `sectionName`, **a typo does not error** — the clue is in the policy's `status.ancestors[].conditions`; the 5 listener names are fixed                                                                                                                                                                                                                                                                                                |

One worker component, `cluster`, writes to the cluster; the other two (`core`, `image-ops`) hold no Kubernetes permission. Its reach is RBAC: cluster-scoped objects it manages, a RoleBinding it creates in each tenant namespace, named Roles in the platform's own namespaces, nothing elsewhere. **Three ValidatingAdmissionPolicies (all `Deny`)** in `deploy/cluster/admission/tenant-restrictions.yaml` cover what RBAC cannot express: the tenant Pod security baseline (the enforced baseline: tenant namespaces run PSA `privileged` with `restricted` audit / warn; workspace rights follow the isolation tier), the Pod baseline of the two network-privileged platform namespaces, and the refusal of removed nodes at registration. Mechanics in [`reference/security.md`](./reference/security.md). The number of HTTPRoutes grows linearly with active instances and is the capacity variable of the Envoy data plane's memory.

### The real public path

Every hostname reaches Caddy first; it terminates TLS and hands plain HTTP to the gateway, the instance suffix split by the `svc-` label onto the listener that authenticates service endpoints. The user console, the payment-channel callbacks and the Alertmanager webhook use the console domain, where `/api/v1` is routed by the HTTPRoute `superdl-console-api` straight to the API — the web nginx same-origin proxy only exists in compose / dev.

```mermaid
flowchart LR
    U[User] --> FRONT["Layers in front, if any (CDN, L4 proxy)"]
    FRONT --> CADDY["Caddy (TLS, one certificate per hostname)"]
    CADDY -- "platform domains, <uuid>.<suffix>" --> ENVOY["Envoy (listeners api / console / admin / app)"]
    CADDY -- "svc-<slug>.<suffix>" --> SVC["Envoy (listener svc, extAuth)"]
    ENVOY -- "/api/v1  HTTPRoute superdl-console-api" --> API[superdl-api]
    ENVOY -- "everything else  HTTPRoute superdl-console" --> WEB[superdl-web nginx]
    CADDY -. "may this hostname have a certificate?" .-> API
```

Invariant: the client address is resolved once, by Caddy, and travels as the single `X-Forwarded-For` value it sets. The gateway skips exactly that hop (`ClientTrafficPolicy superdl-gateway`, `numTrustedHops: 1`), the API trusts the Pod range (`FORWARDED_ALLOW_IPS`), and the gateway's listeners accept connections from Caddy's Pods only (`deploy/cluster/cilium-policies.yaml`). A layer in front of Caddy is registered in its Caddyfile and nowhere else; unregistered, the per-IP edge buckets, the admin allow-list and `audit_log.ip` all see that layer's address. The console-domain `/api/v1` route shares the API domain's per-IP limits and 1 MiB body cap (`superdl-api-ratelimit`, one policy on both routes), its edge 404 list (`superdl-edge-deny`) and its callback route (`superdl-api-webhooks`); admin routes carry `superdl-admin-ratelimit`. `deploy/cluster/preflight.sh` checks the hop count, the address list and the Pod range.

## 6. Data model

`users` belong to at most one `organizations` row (a tenant, through `org_members`: funds and resources stay per user; a tenant may create accounts, move balance through `org_transfers` and mount `org_mounts` into its members' instances) and own many `instances` / `data_disks` / `custom_images` / `orders` and exactly one `wallets` row; `skus` define specs; `services` own many `instances` (each an immutable revision); `instances` derive `instance_events`, `bills_hourly`, `usage_hourly` and mount every active data disk of their owner (`data_disks` are billed daily into `bills_daily_disk`).

| Module       | Tables                                                                                                                                                                                                                                                                 |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| account      | `users` `ssh_keys` `used_refresh_tokens` `verification_codes` `user_quota_overrides` `account_deletion_requests`                                                                                                                                                       |
| orgs         | `organizations` `org_members` `org_invitations` `org_transfers` `org_mounts`                                                                                                                                                                                           |
| customimages | `custom_images`                                                                                                                                                                                                                                                        |
| catalog      | `skus` `images` `image_node_cache`                                                                                                                                                                                                                                     |
| orchestrator | `instances` `instance_events` `node_allocations` `data_disks`                                                                                                                                                                                                          |
| services     | `services` `service_api_keys`                                                                                                                                                                                                                                          |
| netgw        | `net_gateways` `net_gateway_forwards` `net_gateway_attachments`                                                                                                                                                                                                        |
| fabric       | `fabric_accounts` `fabric_addresses`                                                                                                                                                                                                                                   |
| publicip     | `public_ips` `public_ip_bindings`                                                                                                                                                                                                                                      |
| billing      | `wallets` `balance_ledger` `bills_hourly` `bills_daily_disk` `bills_public_ip` `subscriptions` `settlement_watermarks` `settlement_gaps` `reconcile_checkpoints` `orders` `purchases` `invoices` `invoice_titles` `invoice_files` `refund_requests` `billing_identity` |
| metering     | `usage_hourly`                                                                                                                                                                                                                                                         |
| nodes        | `node_enrollments` `node_specs` `cluster_status` (`storage_status`, written by the storage patrol, lives in `core/ceph`)                                                                                                                                               |
| notify       | `notifications` `announcements` `admin_alerts`                                                                                                                                                                                                                         |
| health       | `health_checks` `health_transitions`                                                                                                                                                                                                                                   |
| legal        | `legal_doc_versions` `user_consents`                                                                                                                                                                                                                                   |
| tickets      | `tickets` `ticket_messages`                                                                                                                                                                                                                                            |
| adminapi     | `admin_users` `admin_adjustments`                                                                                                                                                                                                                                      |
| core         | `outbox_tasks` `audit_log` `platform_settings` `rate_limit_counters` `service_heartbeats` `scheduled_job_runs`                                                                                                                                                         |

- Money columns are always `numeric`: unit prices `numeric(12,4)`, booked amounts `numeric(14,2)`.
- Settlement idempotency keys: `bills_hourly` UNIQUE(instance_id, hour_start), `bills_daily_disk` UNIQUE(disk_id, day), `usage_hourly` UNIQUE(instance_id, hour_start).
- Payment and creation idempotency: `orders.channel_txn_id` / `order_no` unique; `orders`, `instances`, `data_disks` carry UNIQUE(user_id, idempotency_key).
- `instance_events` and `balance_ledger` are append-only; the latter carries `balance_after`; `balance_ledger.ref_type` has a CHECK allow-list (including `subscription`).
- **`instances.market` (on_demand / subscription / spot) is "how it is bought", `skus.tier` is "which tier is bought"; they are orthogonal** — no separate SKU for subscriptions. Prepaid subscriptions live in `subscriptions`: a renewal **inserts a new row** linked through `renewed_from_id`, the old row becomes expired.
- Subscription rows are UNIQUE(user_id, idempotency_key) for the **convert and renew** paths; replay lookups compare `subscriptions.request_fingerprint` (same key, different params → 409); the row created at order time carries no key and is protected by the `instances` row of the same transaction.
- Service endpoint credentials are stored as digests only: `service_api_keys.key_hash` unique (HMAC-SHA256), the plaintext appears once in the creation response, revocation writes `revoked_at`; `services.public_slug` is unique and is both the left-most public DNS label and the API path identifier; `instances.service_id` and `workload_type='service'` are both set or both unset (CHECK).
- `data_disks.price_gb_month` is a snapshot taken at creation.

## 7. Core flows

### 7.1 Instance state machine

| State     | May move to                                                                                                               |
| --------- | ------------------------------------------------------------------------------------------------------------------------- |
| creating  | running (Pod Ready, billing starts) / failed (scheduling or image-pull timeout, full refund) / releasing (user cancelled) |
| running   | stopping (shutdown / arrears / expiry / spot preemption) / failed (pod_lost, system only)                                 |
| stopping  | stopped (Pod deleted, tail bill issued) / releasing (hang timeout or user gave up)                                        |
| stopped   | starting (balance checked) / frozen (arrears) / releasing (user released)                                                 |
| starting  | running / failed (no capacity)                                                                                            |
| frozen    | stopped (top-up unfreezes) / releasing (grace expired)                                                                    |
| failed    | stopped (recovery restart, reusing the instance disk) / releasing                                                         |
| releasing | released (instance disk removed)                                                                                          |

`released` is the only terminal state. Transitions go only through the transition functions in `orchestrator/service.py` (request path) and `orchestrator/transitions.py` (system side: handlers, reconciler, preemption, patrols), both of which write `instance_events` in the same transaction. `stopped` keeps the instance disk (a Ceph subvolume; the next start may land on any node of the pool) and data disks keep billing.

### 7.2 Creating an instance

`POST /api/v1/instances` (with `Idempotency-Key`) checks, in one transaction, that the balance covers `afford_cover_hours` (default 1) of estimated cost, writes `instances(creating)` + `instance_events` + `outbox_tasks`, and returns 202. The worker ensures Namespace / NetworkPolicy / Quota, creates the Pod (RuntimeClass and GPU resource syntax dispatched by **node pool** through gpu_adapter, public keys and the Jupyter token injected), the SSH and Jupyter Services and the HTTPRoute; once the Pod is Ready the instance becomes `running` with a billing-start event; on timeout it becomes `failed`, is refunded and cleaned up. A subscription order additionally, in the same transaction, pre-debits the whole period and inserts a `subscriptions` row (§7.5).

### 7.3 Hourly settlement

**The billing source of truth is `instance_events`**; Prometheus metrics are for display and reconciliation only.

Triggered at :02 every hour; the settlement window advances through `settlement_watermarks`, missed windows are caught up next round (catch-up is capped; excess windows are recorded as gaps and alerted). Each window rebuilds running seconds from `instance_events` → idempotently upserts `bills_hourly` → debits `wallets` under `FOR UPDATE` and writes `balance_ledger` in the same transaction. Leaving `running` issues the tail bill immediately through the billing-edge listener, in the same transaction as the state transition. Daily disk settlement and fund reconciliation run on the **deployment's billing day** (00:10 / 00:30 in `SUPERDL_BILLING_TIMEZONE`, see `core/timeutil.billing_day_floor`); reconciliation only reports, never corrects. Details in [`reference/billing.md`](./reference/billing.md).

### 7.4 Arrears and reclamation

The balance patrol runs every 5 minutes: estimated remaining runtime below the warning threshold → SMS and in-app warning; balance exhausted → stop with a tail bill → `frozen` countdown → `releasing` → delete K8s resources → `released` → remove the instance disk subvolume. Data disks follow their own clock: grace (read-only) → frozen → purge. Day counts and disk price are online policy parameters (platform config `policy` group); values in [`reference/billing.md`](./reference/billing.md) and [`reference/disks.md`](./reference/disks.md).

### 7.5 Subscriptions (prepaid)

An order with `market='subscription'` pre-debits the whole period up front and is not settled hourly. Periods are **fixed hour counts** (day 24 / week 168 / month 720 / year 8760); discounts are four online policy parameters. Ordering, renewal and expiry live in `app/modules/billing/subscriptions.py`; discount and quote maths have one home, `app/core/pricing.py`.

Two ways into a subscription: buy one at creation, or convert a running or stopped on-demand instance in place (`POST /api/v1/instances/{uuid}/subscribe`). Conversion **first settles the on-demand usage up to now, then flips `market`**, in one transaction.

Expiry is driven by `subscription_patrol` (every 30 minutes): warn before expiry → on expiry, renew and debit if auto-renew is on → otherwise stop → freeze with a `frozen_deadline`; reclamation is done by the balance patrol's frozen branch. The three prepaid semantics (no refund on early release, no automatic fallback to on-demand, zero balance does not stop the instance) and the four matching filters are listed in [`reference/billing.md`](./reference/billing.md).

### 7.6 Spot (preemption and reclamation)

`market='spot'` instances pay a discounted price (on-demand × `spot_discount_pct`, default 40 %) and can be reclaimed by the platform under capacity pressure. The discount lands only in `instances.price_hourly`; everything else matches on-demand instances: hourly settlement, tail bills, the same arrears chain.

When no node has room for an on-demand or subscription instance, admission reclaims spot instances on one node to make it (`orchestrator/placement.py`, rules in [`reference/orchestrator.md`](./reference/orchestrator.md)); if no node can be freed enough, the request gets 409. The state machine moves to `stopping` immediately (the user is notified in-app) and the Pod-deletion outbox task is delayed by `spot_grace_seconds`. The terminal state is `stopped` with the instance disk kept; the user may start it again.

Users may call `POST /api/v1/instances/{uuid}/to-on-demand` while the instance is `running` or `stopped` (409 otherwise) to convert to on-demand without touching the Pod, zero downtime; **the current clock hour is re-billed entirely at the on-demand price**. Details in [`reference/orchestrator.md`](./reference/orchestrator.md) and [`reference/billing.md`](./reference/billing.md).

## 8. Hard constraints

1. **Kata and HAMi never share a set of GPUs; they are separate pools.** The pool label `node-restriction.kubernetes.io/superdl-pool` **is written only by the platform** (NodeRestriction prefix, kubelets cannot set it); an empty GPU node (no unreleased instances) can be switched between dedicated and shared from the admin console without logging in or rebooting; GPU-less nodes do not take part — see `reference/nodes.md`. **Operators pick the type, the platform picks the pool**: `core/gpu_adapter.resolve_pool` maps the type (dedicated / shared / cpu) and the card model to kata / mig / hami / cpu, and `core/gpu_adapter` derives RuntimeClass, resource syntax, userns and scheduler from the pool; nothing stores or accepts a pool chosen by hand.
2. **`gpu_count == 0` (CPU-only instance) is decided before the pool branch.** Billing units are computed in `core/money.billing_units` (GPU instance = GPU count, CPU instance = one machine); never write `unit price × gpu_count` inline.
3. **Admission is placement; nothing is oversold.** An instance is given its node (and, in the shared pool, its cards) from the allocation ledger `node_allocations` in the transaction that creates or starts it, and its Pod is bound to that place: a dedicated card or MIG slice is sold once, a shared card sells exactly its compute, its memory and the containers its device plugin shares it among. HAMi isolation is a software limit, not a security boundary; see the isolation levels in `reference/security.md`.
4. **Pods in the hami / mig / cpu pools must run `hostUsers: false` (userns)**; kata Pods do not.
5. **Tenant data lives only on the external Ceph cluster**: instance disks and data disks are subvolumes with their own cephx keys, the platform's admin key never leaves the worker, and nodes keep nothing. Data disks are independent of the instance lifecycle: releasing an instance never deletes a data disk, and a stopped instance's disks keep billing.
6. **Subscription instances skip hourly settlement in exactly one place: `orchestrator/queries.py::billing_candidates`.** `upsert_hour_bill`, watermarks and the gap mechanism stay untouched.
7. **Spot preemption selects only within the same pool and model, newest `created_at` first, and does nothing unless it can free enough.** The three rules are stated to users in the help centre's billing article (its spot section); changing the ordering or candidate predicate is a copy change and ships in the same commit as the copy. Preemption and the requester's creation share **one transaction**; preempted instances are settled normally for the seconds they ran.

Code-level rules and gates are in `CLAUDE.md`.
