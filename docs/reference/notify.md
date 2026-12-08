# Notifications

In-app notifications, SMS, admin alerts (the Alertmanager webhook and platform notices) and balance warnings.

## Data model

- `notifications`: user_id, type (account/instance/service/balance_warn/arrears/subscription/preempted/gpu_fault/ticket/org/announcement plus the money types recharge/consume/adjust/refund/invoice), title, content, severity, dedup_key?, read_at?, target_id? (navigation target), target_kind?
- `admin_alerts`: one row per ongoing problem. `source` (alertmanager / platform), `kind` (condition / notice), `dedup_key` (unique; `am:<fingerprint>` for conditions), `rule`, `severity` (critical / warning / info; `none` for the delivery heartbeat), `state` (firing / resolved), `title`, `summary`, `labels`, `params`, `runbook_url?`, `target_kind?` / `target_id?`, `audience?` (the admin role that sees the row; NULL = every role that reads alerts), `first_seen_at`, `last_fired_at`, `last_seen_at`, `resolved_at?`, `resolved_reason?` (resolved / expired / acked), `occurrences`, `acked_by?` / `acked_at?`
- The warning threshold is stored in `users.low_balance_warn_hours`

## Contract

| Endpoint                                                                                                  | Role / auth                                                                             | Notes                                                                                                                                                             |
| --------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/v1/notifications?unread=&cursor=&limit=`                                                        | user                                                                                    | Descending cursor pagination                                                                                                                                      |
| `POST /api/v1/notifications/{notification_id}/read`                                                       | user                                                                                    | Mark read → 204                                                                                                                                                   |
| `GET /api/v1/notifications/unread-count`                                                                  | user                                                                                    | Unread count: DB count                                                                                                                                            |
| `POST /api/v1/notifications/read-all`                                                                     | user                                                                                    | Mark all read (idempotent) → 204                                                                                                                                  |
| `POST /api/v1/webhooks/alertmanager`                                                                      | Bearer token (`SUPERDL_ALERTMANAGER_TOKEN` unset → always 401, no environment backdoor) | Applies firing and resolved alerts to `admin_alerts`; a GPU alert in a tenant namespace also notifies that tenant; returns `{ingested}` = rows opened or reopened |
| `GET /api/admin/v1/alerts` `/alerts/groups` `/alerts/summary` `POST /alerts/ack` `/alerts/{alert_id}/ack` | read ops/finance/readonly, acknowledge ops                                              | The admin alert surface, see [admin.md](./admin.md)                                                                                                               |

## Rules and invariants

- Balance warnings are triggered by the 5-minute billing patrol: estimated remaining hours below `users.low_balance_warn_hours` → in-app notification + SMS; warnings of the same type are deduplicated per UTC calendar day.
- **Conditions** (`source=alertmanager`) are keyed by the Alertmanager fingerprint. A firing alert opens the row; a repeat only refreshes `last_seen_at`, summary and severity. A resolve closes the row (`resolved_reason=resolved`); a resolve for an unknown fingerprint, or older than the row's latest fire, is ignored. A fire after a resolve, or with a later `startsAt`, reopens the same row and increments `occurrences`; an acknowledgement older than 24 hours is dropped on reopen.
- Severity is the rule's `severity` label, anything but critical / info stored as warning. `Watchdog` is stored with severity `none`: never listed or counted, it is the delivery heartbeat (the newest `last_seen_at` of any Alertmanager row, read by the `obs.alert_delivery` health check with a 15-minute maximum age, see [observability.md](./observability.md)).
- A firing condition Alertmanager has not repeated for 9 hours (`STALE_AFTER`: two 4-hour repeat intervals plus one hour) is closed by the health sweep with `resolved_reason=expired`.
- Target of a condition: the `node` / `hostname` label → node, otherwise a tenant namespace → tenant. Stored labels are the allow-list `notify/alerts.py::LABEL_KEYS`, values cut at 128 chars.
- When a row opens or reopens (never on repeats): a critical alert texts `oncall_phone`, and an alert whose rule name starts with `GPU` in a tenant namespace notifies that active tenant (type `gpu_fault`, in-app + SMS, 5 per hour per user).
- **Notices** (`source=platform`, `notify/alerts.py::admin_notice`) are written in the caller's transaction, deduplicated by `dedup_key`, and stay open until acknowledged: acknowledging a notice closes it (`resolved_reason=acked`). Acknowledging a condition records who and when and leaves it firing.

  | Rule (`notify/alert_catalog.py::NOTICE_RULES`) | Severity           | Raised when                                                                                        | Audience   |
  | ---------------------------------------------- | ------------------ | -------------------------------------------------------------------------------------------------- | ---------- |
  | `ticket.stale`                                 | warning            | a ticket waits for staff for 24 hours, once per ticket ([tickets.md](./tickets.md))                | every role |
  | `sku.price_move` / `sku.price_move_24h`        | warning / critical | a SKU price moves ≥ 50 % in one step / cumulatively within 24 hours ([catalog.md](./catalog.md))   | every role |
  | `policy.large_move`                            | critical           | a sensitive policy key moves ≥ 50 % ([admin.md](./admin.md))                                       | every role |
  | `fund.reconcile_mismatch`                      | critical           | the daily fund reconciliation does not match, once per day                                         | every role |
  | `admin.mfa_bound`                              | warning            | an admin binds two-step verification                                                               | every role |
  | `billing.adjustment`                           | info               | a balance adjustment is made ([billing.md](./billing.md))                                          | `admin`    |
  | `legacy`                                       | as stored          | platform alert rows the migration moved out of `notifications`; the console shows the stored title | every role |

- A row with an `audience` is visible to that admin role only, in lists, groups, counts and acknowledgement (404 for the others).
- Lists and counts: `state=open` = firing rows; groups (`/alerts/groups`, by rule and severity, most severe first) and the summary (`/alerts/summary`, critical / warning) count open rows only, each with its unacknowledged share. Resolved rows are deleted 90 days after `resolved_at`.
- The catalogue `notify/alert_catalog.py::CATALOG` (rules of `kps.yaml`, named default cluster rules, notices) gives each rule a journey, an English title and an action; a rule outside it is flagged `known=false` and shows its raw name and summary.
- Endpoint hardening values of the webhook are in [limits.md](./limits.md).
- SMS providers: `sms_provider` mock / aliyun / twilio (`app/core/sms.py`); email providers: `email_provider` mock / smtp (`app/core/email.py`, aiosmtplib) carrying verification codes, bodies from `app/core/verification/templates.py`. Both have independent platform budgets (`sms-platform:*`, `email-platform:*`, see [limits.md](./limits.md)); counter `superdl_verification_sent_total{channel, purpose}`.
- Notification SMS is enqueued through the outbox (`notify.sms`) in the same database as the business transaction and delivered asynchronously by the worker: request and patrol transactions make no channel network calls; failures retry with backoff, and exhausting the budget lands in the dead-letter alert. At-least-once: the same notification may arrive more than once; the channel seam is in [security.md](./security.md).
- Tenant notices (type `org`): invitations go through the outbox task `orgs.invite_notify` (deduplicated per invitation, only to an active account with that verified email); removal, dissolution and ownership transfer are written in the same transaction; see [orgs.md](./orgs.md).
- In-app notifications store the rendered copy and do not switch with the language, see [i18n.md](./i18n.md).
