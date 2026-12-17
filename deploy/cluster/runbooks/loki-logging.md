# Logs and audit retention (Loki)

Components: the helmfile releases `loki` (grafana-community/loki, single-replica Monolithic) + `alloy` (grafana/alloy, DaemonSet) + `alloy-events` (grafana/alloy, one-replica Deployment on the infra nodes).
Collection surface: container logs of every namespace (each collector follows the Pods of its own node: `discovery.kubernetes` with a `spec.nodeName` selector) + the apiserver audit file on control-plane nodes (`/var/lib/rancher/{rke2,k3s}/server/logs/audit.log`) + Kubernetes events (`alloy-events`, `loki.source.kubernetes_events`, `job="kubernetes-events"`, tenant `platform`) + the tenant egress flow log every Cilium agent writes on its node (`/var/run/cilium/hubble/events.log`, `job="tenant-egress-flows"`, tenant `platform`).

Multi-tenancy (`auth_enabled: true`): Alloy assigns the tenant by namespace, platform components and the apiserver audit go to `platform`, `tenant-*` workloads to `tenant`; ingestion limits count per tenant. One `stage.replace` step runs before ingestion: the credential after `token=` or `Bearer ` (8 characters or more) is replaced with `<redacted>` in every line, tenant output included. The consoles read both tenants through the API: operators the platform sources and one instance at a time, tenants their own instance, service and gateway output. The tenant header is self-declared; the network boundary is `../monitoring-netpol.yaml` (`loki-access`: only alloy / grafana / prometheus in `monitoring` and the `superdl-api` Pods of the `superdl` namespace can reach loki:3100).

RBAC: Alloy's ClusterRole has only read on pods / pods/log / namespaces / services / endpoints / endpointslices / nodes (`rbac.rules` / `rbac.clusterRules` in `values/alloy.yaml`), no secrets / configmaps; `alloy-events` has get / list / watch on events only (`values/alloy-events.yaml`); Loki turns the ruler sidecar off (`sidecar.rules.enabled: false`) and neither the SA nor the Pod mounts a token. Both are guarded by the helm render assertion in the CI `monitoring-rbac` job and by `../preflight.sh`.

## Retention (compliance baseline)

- **Loki `retention_period: 4320h` (180 days)**, `values/loki.yaml` (compactor `retention_enabled`); disk 50Gi on the full tier, 10Gi on light, both TopoLVM on the infra-storage nodes.
- DB `audit_log` table: 365 days (`SUPERDL_AUDIT_RETENTION_DAYS`), the primary source of structured audit; Loki is the second retention path for request chains / exceptions / apiserver audit.

## Querying

Grafana (full tier) → Explore → the `Loki (platform)` / `Loki (tenant)` data sources (kps.yaml additionalDataSources); or `logcli` with `--org-id`: after `kubectl -n monitoring port-forward svc/loki 3100:3100` run `logcli --addr=http://localhost:3100 --org-id=platform query ...` (the queries below use the platform tenant; for tenant instance logs use `--org-id=tenant`).

The six queries below are, in order: full chain by request ID, API unhandled exceptions, outbox dead letters / retries, audit events, apiserver delete operations, apiserver operations by platform ServiceAccounts.

```logql
{namespace="superdl"} |~ `"request_id":"<request-id>"`

{namespace="superdl", container="api"} |~ "unhandled_exception"

{namespace="superdl", container="worker"} |~ "outbox_task_(dead|failed)"

{namespace="superdl", container="api"} |~ "audit"

{job="kube-apiserver-audit"} |~ `"verb":"delete"`
{job="kube-apiserver-audit"} |~ `"user":{"username":"system:serviceaccount:superdl`
```

## Tracing an abuse report to an instance

Outbound traffic of an instance leaves with its node's address, or with the bind address of its public IP when one is bound (`docs/reference/publicip.md`), so a report names such an address, a destination and a time. The tenant egress flow log (`hubble.export.static` in `values/cilium.yaml`) holds one line per connection an instance opened to an address outside the cluster, forwarded or dropped: time, node, tenant namespace, Pod name (the instance uuid), Pod address, destination address, protocol and ports.

```logql
{job="tenant-egress-flows"} |= `"destination":"<reported address>"` | json | flow_l4_TCP_destination_port="<port>"

sum by (flow_source_namespace, flow_source_pod_name) (count_over_time({job="tenant-egress-flows"} | json | flow_verdict="FORWARDED" [1h]))
```

The first query names the instances that reached the reported destination; the second ranks instances by new outbound connections in the last hour (scans and floods stand out). The namespace is `tenant-<user id>`; the admin console's instance page takes the uuid. Lines are kept for the Loki retention period.

A report that names a public IP needs no flow log to find its holder: `GET /api/admin/v1/public-ips/bindings?address=<address>` lists every binding of the address, live and released, with the account, the instance and the time span (`created_at` to `released_at`); the rows are kept after the address returns to the pool.

Platform logs in prod are JSON lines (structlog; `request_id` / `level` / `event` are keys); filter by key after `| json`, e.g. `{namespace="superdl"} | json | level="error"`.

## Admin console read-through

The admin console's runtime-log page and the instance output view read Loki through the API (`SUPERDL_LOKI_URL` in `../../app/k8s/00-namespace-config.yaml`, default `http://loki.monitoring.svc:3100`; empty switches both off). The API builds the LogQL itself from fixed selectors; sources, filters, limits and masking are in `docs/reference/observability.md`. The path needs both policies: egress `api-egress` (`../../app/k8s/09-networkpolicy.yaml`, TCP 3100 to `monitoring`) and ingress `loki-access` (`../monitoring-netpol.yaml`).

The page answers "unreachable" when either policy is missing or Loki is down:

```bash
kubectl -n monitoring get networkpolicy loki-access -o yaml | grep -A3 superdl-api
kubectl -n superdl exec deploy/superdl-api -- python -c "import urllib.request; print(urllib.request.urlopen('http://loki.monitoring.svc:3100/ready', timeout=5).read())"
```

## Alerting

Unhandled exceptions, outbox dead letters and the like already alert through Prometheus metrics (the `superdl.platform` rule group in the kps values: `ApiHighErrorRate` / `OutboxTaskDead` etc.). To alert on log content, build `count_over_time(...) > 0` rules in the Loki ruler over the API exception and outbox dead-letter / retry queries above and route them to the same Alertmanager.

## Collection self-check

Alloy should run one Pod per node, control-plane nodes included; when the apiserver audit stream is missing, first confirm the Alloy Pod on the server is ready, then check the tolerations and the audit file mount in `values/alloy.yaml`.

The cluster-events source is empty when `alloy-events` is not running; it holds one replica so that each event is stored once.

The tenant egress flow log is empty when the Cilium agents run without `hubble.export.static` (`kubectl -n kube-system get cm cilium-config -o jsonpath='{.data.hubble-export-allowlist}'`) or Alloy lacks the `cilium-hubble` mount; `{job="tenant-egress-flows"}` must show a line within seconds of a `curl` from any instance.

```bash
kubectl -n monitoring get pods -l app.kubernetes.io/name=alloy
kubectl -n monitoring get deploy alloy-events
kubectl -n monitoring logs deploy/loki --tail=5
```
