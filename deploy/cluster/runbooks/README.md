# Runbook index

By type: **incident response** (trigger → steps → acceptance / drill), **SOP** (one-off or periodic procedure), **checklist** (tick item by item), **reference** (how to query, definitions).
Write new incident-response runbooks in that structure and add `runbook_url` to the matching alert rule.

| File | Type | Scenario |
|---|---|---|
| [gpu-fault-sop.md](./gpu-fault-sop.md) | Incident response | GPU Xid fatal error: isolate → stop and settle → notify → compensate → return to service |
| [pg-backup-restore.md](./pg-backup-restore.md) | Incident response + SOP | Billing database backup layers, logical backup restore, quarterly drill and RTO log |
| [node-type-switch.md](./node-type-switch.md) | SOP | Moving a GPU node between dedicated and shared: prerequisites, execution, verification |
| [ceph-storage.md](./ceph-storage.md) | SOP + incident response | External Ceph prerequisites, upload volume, cut-over from node-local storage, unreachable cluster, group capacity, tenant mounts |
| [image-prewarm.md](./image-prewarm.md) | SOP | Harbor onboarding and pull credentials, platform image release, Spegel P2P and prewarming |
| [tls-entry.md](./tls-entry.md) | SOP + incident response | TLS entry (Caddy): DNS, credentials and volume, per-hostname certificate issuance, failed orders and renewals |
| [loki-logging.md](./loki-logging.md) | Reference | Log retention definitions, LogQL troubleshooting queries, collection self-check |
| [key-rotation.md](./key-rotation.md) | SOP | Platform master key (crypto) two-key read rotation and the conditions for dropping PREVIOUS |
| [cluster-validation.md](./cluster-validation.md) | Checklist | Real-hardware validation that CI cannot cover and the per-release checklist |
| [r9-fabric.md](./r9-fabric.md) | SOP | High-speed fabric (R9): NVIDIA Network Operator, VFs, leaf ports, enabling accounts, acceptance |
| [hardware-notes.md](./hardware-notes.md) | Reference | Platform-relevant hardware facts: Grace superchips (GB10 / GB200) cannot be passed through and use unified memory, x86 IOMMU arguments per vendor, distribution and installer source baseline |

Releases are in [`../../README.md`](../../README.md); cluster install and token rotation in [`../README.md`](../README.md).

## Alert → first step

The alert rules live in `deploy/cluster/values/kps.yaml` (the `superdl.platform` and GPU rule groups); critical alerts go through the webhook + external SMTP dual channel, the optional Slack / PagerDuty / DingTalk receivers and on-call SMS are in `docs/reference/observability.md`.
Alerts with a dedicated runbook carry a `runbook_url` annotation on the rule; the first step of the others is in the summary and the table below. The `runbook_url` values in `values/kps.yaml` point at the placeholder repository `CHANGE_ME_ORG`; replace it with the repository that hosts these runbooks (`preflight.sh` refuses the placeholder).

| Alert | Meaning | First step | Docs |
|---|---|---|---|
| GPUXidCriticalError | GPU hardware fatal error | `kubectl cordon <node>`, follow the SOP | [gpu-fault-sop.md](./gpu-fault-sop.md) |
| GPUHighTemperature | GPU >85°C for 5 minutes | Check room cooling; cordon and observe if it persists | [gpu-fault-sop.md](./gpu-fault-sop.md) |
| NodeGPUUnavailable | GPU node NotReady | Check the node; running instances are judged node_lost by the reconciler and billing stops | `docs/reference/orchestrator.md`, `docs/reference/nodes.md` |
| SharedPoolUtilSaturated | Shared pool saturated continuously | Review the shares per card of the shared SKUs and the pool's capacity | `docs/reference/catalog.md` |
| CephUnreachable | The platform cannot reach the external Ceph cluster | Cluster › Storage `cephError`; `nc -zv <mon> 3300` from a node and from the cluster worker | [ceph-storage.md](./ceph-storage.md#unreachable) |
| CephGroupNearlyFull | Subvolume group above 85 % of its quota | Ask the Ceph administrators to raise the group quota | [ceph-storage.md](./ceph-storage.md#capacity) |
| OutboxTaskStalled | A storage task that must complete (data disk create / resize / delete, instance disk cleanup) keeps failing | Check the cluster worker logs and Ceph reachability; the task retries without end | [ceph-storage.md](./ceph-storage.md#unreachable) |
| HamiSchedulerDown | Shared pool scheduler metrics missing | Check the `hami-scheduler` Pod; shared-tier orders report CLUSTER_NOT_READY meanwhile | [cluster-validation.md](./cluster-validation.md) section C |
| PlatformCertExpiringSoon / PlatformCertExpiringCritical | The TLS entry has failed to renew a platform certificate for weeks | The entry's log names the issuer's answer | [tls-entry.md](./tls-entry.md#issue) |
| PlatformCertProbeFailing | No TLS handshake with the entry for a platform hostname | `kubectl -n superdl get pod -l app=superdl-caddy`, then its log | [tls-entry.md](./tls-entry.md#probe) |
| InstanceCertIssueFailing | New instance and service hostnames get no certificate | The entry's log; reachability of 80/443 from outside and of the issuers from inside | [tls-entry.md](./tls-entry.md#issue) |
| OutboxTaskDead | Orchestration task dead-lettered | Admin failed-task list: read the error, then replay or discard | `docs/reference/orchestrator.md` |
| OutboxTaskTimeout | Outbox task execution timed out | Find the stuck task type in the worker logs | [loki-logging.md](./loki-logging.md) query 3 |
| SettlementFailed / SettlementLagging | Settlement failed / watermark lagging | Find the failing instances in the worker logs; settlement is idempotent and can be re-run | `docs/reference/billing.md` |
| SettlementGapUnresolved | Settlement gap unresolved for over 15 minutes (DB gauge) | Admin Finance › Settlement gaps: replay or write off manually | `docs/reference/billing.md` |
| PaymentCallbackMismatch | Callback amount differs from the order | Check the finance anomaly list; keep the payload if an attack is suspected | `docs/reference/payment.md` |
| PaymentClosedOrderRescued | Callback credited after the order was closed | Check whether the local close TTL and the channel expiry are aligned | `docs/reference/payment.md` |
| PaymentRecoverFailed | Query-based recovery failed to credit one order | Check that order by hand per the error label | `docs/reference/payment.md` |
| PaymentChannelReversed | A credited order received a channel close / refund notice | The platform does not reverse automatically; write off manually in the finance anomaly list | `docs/reference/payment.md` |
| FundReconcileMismatch | Funds do not reconcile | Freeze outgoing payments (refund payouts) first, then locate the broken link by ledger id | `docs/reference/billing.md` |
| InstanceNodeLost | Instance stopped because its node was lost | Check whether to refund; the user can restart once the node recovers | `docs/reference/orchestrator.md` |
| LeakedPodsReclaimed / ReconcileLeakAborted | Leaked Pods reclaimed in bulk / reclamation circuit broken | Compare leftover Pods on the nodes with the DB records | `docs/reference/orchestrator.md` |
| ReconcileStuckInstances | Instances stuck for over 15 minutes | Intervene from the admin instance detail (force stop / release) | `docs/reference/orchestrator.md` |
| ApiHighErrorRate | API 5xx >5% for 5 minutes | Find the unhandled exceptions by request_id | [loki-logging.md](./loki-logging.md) query 2 |
| WorkerDown | A worker component (`component` label) has no heartbeat for over 2 minutes | `kubectl -n superdl rollout status` on that component's Deployment; the admin status page lists its last heartbeat and the jobs it serves | `../../README.md`, release and migration conventions |
| ApiDown | No API replica answers its metrics scrape; the webhook is down with it, only the mail channel carries this alert | `kubectl -n superdl get pods -l app=superdl-api`, then the API logs | `../../README.md`, release and migration conventions |
| OutboxBacklogStale | The oldest pending task of a type has waited over 10 minutes while its worker is alive | Find `outbox_loop_error` in that component's worker logs; the admin status page shows the queue per task type | [loki-logging.md](./loki-logging.md) query 3 |
| InstanceCreateFailureRateHigh | More than half of the instance creations of the last 30 minutes failed | Admin status page (instance creation), then the failed instances' events | `docs/reference/orchestrator.md` |
| VerificationSendFailing | Verification codes cannot be sent over one channel (`channel` label) | Check the provider credentials and balance; admin `test-sms` / `test-email` | `docs/reference/platform-config.md` |
| PgBackupFailed / PgBackupStale | Daily backup failed / no success for over 28 h | Check the CronJob logs and the S3 credentials; the RPO is growing | [pg-backup-restore.md](./pg-backup-restore.md) |
| AuditWriteFailed | Audit row write failed | Check the DB and the audit write path; fail-open operations may leave no trace meanwhile | `docs/reference/security.md` |
| PatrolFailed | A balance patrol stage failed | Check the stage label in the worker logs | `docs/reference/billing.md` |
