"""Cause codes a health check may report, with the English sentence the consoles show. Every
code a check emits is listed here; scripts/export_ops_copy.py renders the sentences into the
admin locale."""

from app.core.platform_config import SETTING_SPECS

CAUSES: dict[str, str] = {
    "health.snapshot_stale": "The status check has not run for several minutes",
    "config.captcha_credentials": "CAPTCHA is on but its credentials are incomplete:"
    " verification codes cannot be sent",
    "config.captcha_off": "CAPTCHA is off: verification codes rely on rate limits only",
    "config.real_name_credentials": "Identity verification is on but its credentials are"
    " incomplete",
    "config.sms_credentials": "SMS settings are incomplete: verification codes cannot be sent"
    " by SMS",
    "config.email_settings": "Email settings are incomplete: emails cannot be sent",
    "config.email_notify_settings": "Notification mail is on but its SMTP settings are"
    " incomplete: no notification mail is sent",
    "config.registry_secret": "The image registry account has no secret: private images cannot"
    " be pulled",
    "config.image_allowlist_empty": "No image source is allowed: set the registry address",
    "config.payment_currency": "{channel} cannot settle in {currency}: its orders are refused",
    "config.stripe_credentials": "Stripe is enabled but its keys are incomplete",
    "config.stripe_test_key": "Stripe runs on a test key: customers cannot pay",
    "config.invoice_auto_manual": "Automatic invoicing is on without an e-invoice system:"
    " requests still wait for finance",
    "config.invoice_seller_incomplete": "The e-invoice system lacks seller or line details:"
    " invoices cannot be issued",
    "config.invoice_credentials": "The e-invoice system's credentials are incomplete:"
    " invoices cannot be issued",
    "payment.no_channel": "No payment channel is enabled: users cannot top up",
    "signup.error_ratio_high": "{percent}% of sign-in requests failed in the last 15 minutes",
    "signup.code_send_failing": "{count} verification codes failed to send in the last 15 minutes",
    "api.down": "The API has not reported for over 90 seconds",
    "api.never_seen": "The API has not reported yet",
    "job.failing": "Scheduled job {job} fails",
    "job.overdue": "Scheduled job {job} has not run on time",
    "job.never_ran": "Scheduled job {job} has not run yet",
    "gate.no_probe": "The cluster has not been checked yet",
    "gate.probe_stale": "The cluster check is out of date",
    "gate.hami_not_ready": "Shared scheduling is not ready",
    "gate.kata_runtimeclass_missing": "Whole-card passthrough is not installed",
    "gate.gpu_operator_missing": "The GPU driver component is not installed",
    "gate.ceph_csi_missing": "The storage plugin is not running",
    "gate.ceph_unreachable": "The storage cluster is unreachable",
    "sell.not_on_sale": "No spec of this type is on sale",
    "sell.no_ready_node": "No node of this type is online",
    "sell.worker_down": "The task process that creates instances is offline",
    "sell.queue_stuck": "Instance creation has been waiting in the queue for {minutes} minutes",
    "sell.sold_out": "Every spec of this type is sold out",
    "sell.nodes_offline": "{offline} of {total} nodes are offline",
    "sell.nodes_paused": "Every node of this type is off sale",
    "worker.down": "No process has reported for over 90 seconds",
    "worker.never_seen": "No process has reported yet",
    "queue.stuck": "{pending} tasks of {task_type} wait, the oldest for {minutes} minutes",
    "queue.dead": "{dead} tasks of {task_type} failed for good",
    "billing.settlement_behind": "Settlement is behind: {kind}",
    "billing.gaps_unresolved": "{count} billing periods were skipped and need handling",
    "alerts.firing": "{count} alerts are firing",
    "obs.prometheus_unreachable": "The metrics service is unreachable: charts and some checks"
    " are blind",
    "obs.prometheus_url_localhost": "The metrics address still points at the local default",
    "obs.alert_never_seen": "No alert heartbeat has arrived yet",
    "obs.alert_delivery_silent": "No alert heartbeat for {minutes} minutes: alerts may not arrive",
    "obs.alertmanager_token_missing": "The alert webhook token is not set: alerts are refused",
    "obs.loki_not_configured": "Log search is not connected",
    "obs.loki_down": "The log service is not running",
    "certs.expiring": "The site certificate expires in {days} days",
    "certs.no_data": "Certificate expiry is not reported",
    "backup.stale": "The last successful backup is {hours} hours old",
    "backup.no_data": "This backup does not report",
    "component.down": "Not working",
    "component.degraded": "Not ready on every node",
    "component.unknown": "State unknown: the cluster check is missing or out of date",
    "component.disabled": "No node uses it",
    "env.unknown_vars": "Unknown settings in the environment: {names}",
    "env.cluster_config_missing": "Cluster access is not configured: nodes cannot be added",
} | {
    f"config.prod_forbidden.{key}": spec.prod_hint
    for key, spec in SETTING_SPECS.items()
    if spec.prod_forbidden
}
