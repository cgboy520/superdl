"""Alert rules the consoles can name: the journey a rule belongs to, an English title and what to
do. Every rule of deploy/cluster/values/kps.yaml and every platform notice has an entry; a rule
without one shows its raw name and summary."""

from dataclasses import dataclass

JOURNEY_SIGNUP = "signup_login"
JOURNEY_PAYMENT = "payment"
JOURNEY_CREATE = "instance_create"
JOURNEY_BILLING = "billing_settlement"
JOURNEY_OBSERVABILITY = "observability"
JOURNEY_CERTS = "certs_backups"
JOURNEYS: tuple[str, ...] = (
    JOURNEY_SIGNUP,
    JOURNEY_PAYMENT,
    JOURNEY_CREATE,
    JOURNEY_BILLING,
    JOURNEY_OBSERVABILITY,
    JOURNEY_CERTS,
)


@dataclass(frozen=True)
class AlertRule:
    journey: str | None
    title: str
    action: str


def _r(journey: str | None, title: str, action: str) -> AlertRule:
    return AlertRule(journey, title, action)


#: Rules shipped in deploy/cluster/values/kps.yaml.
PLATFORM_RULES: dict[str, AlertRule] = {
    "GPUXidCriticalError": _r(
        JOURNEY_CREATE,
        "GPU hardware fault",
        "The node stopped selling. Follow the GPU fault procedure: stop and settle, compensate.",
    ),
    "GPUHighTemperature": _r(
        JOURNEY_CREATE, "GPU running hot", "Check cooling and airflow of the node."
    ),
    "NodeGPUUnavailable": _r(
        JOURNEY_CREATE, "GPU node offline", "Check the machine's power and network."
    ),
    "SharedPoolUtilSaturated": _r(
        JOURNEY_CREATE,
        "Shared node saturated",
        "Lower the slices per card of its specs or add shared nodes.",
    ),
    "CephUnreachable": _r(
        JOURNEY_CREATE,
        "Storage unreachable",
        "Instances cannot start. Check the network path to the storage cluster.",
    ),
    "CephGroupNearlyFull": _r(
        JOURNEY_CREATE, "Storage almost full", "Raise the quota or free space before it fills up."
    ),
    "HamiSchedulerDown": _r(
        JOURNEY_CREATE,
        "Shared scheduling down",
        "Shared instances cannot be created. Check the scheduler under Platform status.",
    ),
    "GpuTelemetryMissing": _r(
        JOURNEY_OBSERVABILITY, "No GPU metrics", "Check the GPU metrics collector on the nodes."
    ),
    "CertExpiringSoon": _r(
        JOURNEY_CERTS, "Certificate expires in 7 days", "Check automatic renewal."
    ),
    "CertExpiringCritical": _r(
        JOURNEY_CERTS, "Certificate expires in 48 hours", "Renew the certificate by hand now."
    ),
    "CertManagerMetricsMissing": _r(
        JOURNEY_CERTS,
        "Certificate monitoring silent",
        "Expiry warnings are blind. Check the certificate component.",
    ),
    "PlatformCertExpiringSoon": _r(
        JOURNEY_CERTS, "Site certificate expires in 14 days", "Check the renewal job on the host."
    ),
    "PlatformCertExpiringCritical": _r(
        JOURNEY_CERTS, "Site certificate expires in 3 days", "Renew the site certificate by hand."
    ),
    "CertNotReady": _r(
        JOURNEY_CERTS, "Certificate not issued", "Check the issuance events and the DNS records."
    ),
    "OutboxTaskDead": _r(
        JOURNEY_CREATE, "Background task failed", "Retry it under Platform status › Failed tasks."
    ),
    "OutboxTaskTimeout": _r(
        JOURNEY_CREATE, "Background task timed out", "Check the runtime logs of the task."
    ),
    "OutboxBacklogStale": _r(
        JOURNEY_CREATE,
        "Task queue not moving",
        "Tasks wait without being picked up. Restart the task process that owns them.",
    ),
    "WorkerDown": _r(
        JOURNEY_CREATE,
        "Task process offline",
        "Check the task processes under Platform status and restart the missing one.",
    ),
    "ApiDown": _r(
        JOURNEY_SIGNUP,
        "API offline",
        "The consoles are unreachable. Check that the API service is running.",
    ),
    "ApiHighErrorRate": _r(
        JOURNEY_SIGNUP, "API error rate high", "Check the runtime logs for errors."
    ),
    "SettlementFailed": _r(
        JOURNEY_BILLING, "Settlement failed", "Check the runtime logs; settlement can be re-run."
    ),
    "SettlementLagging": _r(
        JOURNEY_BILLING, "Settlement behind", "Find the failing instance in the runtime logs."
    ),
    "SettlementGapUnresolved": _r(
        JOURNEY_BILLING, "Unbilled periods", "Handle them under Finance › Settlement gaps."
    ),
    "FundReconcileMismatch": _r(
        JOURNEY_BILLING,
        "Funds do not reconcile",
        "Pause refunds and payouts, then check the wallets by hand.",
    ),
    "PatrolFailed": _r(
        JOURNEY_BILLING, "Balance check failed", "Check the runtime logs of the task process."
    ),
    "WalletNegativeExposure": _r(
        JOURNEY_BILLING, "Negative balances growing", "Check that arrears handling is running."
    ),
    "SubscriptionUnpaidRunning": _r(
        JOURNEY_BILLING,
        "Expired subscription still running",
        "Stop the instance by hand and check the expiry job.",
    ),
    "ScheduleTimeoutOccupiedBurst": _r(
        JOURNEY_BILLING,
        "Services keep failing to start",
        "Check whether a user is using failed starts for free compute.",
    ),
    "PaymentCallbackMismatch": _r(
        JOURNEY_PAYMENT,
        "Payment amount mismatch",
        "Check the order under Finance › Anomalies; suspect tampering.",
    ),
    "PaymentClosedOrderRescued": _r(
        JOURNEY_PAYMENT,
        "Paid after the order closed",
        "The order was credited. Check the order timeout against the channel's.",
    ),
    "PaymentRecoverFailed": _r(
        JOURNEY_PAYMENT, "Order could not be credited", "Credit the order by hand under Finance."
    ),
    "PaymentChannelReversed": _r(
        JOURNEY_PAYMENT,
        "Channel refunded a paid order",
        "Write it off by hand under Finance › Anomalies.",
    ),
    "PaymentReversalReleased": _r(
        JOURNEY_PAYMENT,
        "Refund freeze lifted by hand",
        "Check each one against the channel's refund records.",
    ),
    "PaymentConfigWritten": _r(None, "Payment settings changed", "Confirm the change was planned."),
    "InstanceNodeLost": _r(
        JOURNEY_CREATE,
        "Instances stopped by a node failure",
        "Decide whether to compensate the affected users.",
    ),
    "LeakedPodsReclaimed": _r(
        JOURNEY_CREATE, "Leftover instances cleaned up", "Check the runtime logs if it repeats."
    ),
    "ReconcileStuckInstances": _r(
        JOURNEY_CREATE, "Instance stuck", "Open the instance and force stop or release it."
    ),
    "ReconcileLeakAborted": _r(
        JOURNEY_CREATE,
        "Cleanup held back",
        "Too many unknown workloads on the nodes. Check them by hand.",
    ),
    "OutboxTaskStalled": _r(
        JOURNEY_CREATE,
        "Storage task keeps failing",
        "Check storage; the platform keeps retrying.",
    ),
    "SshPortPoolLow": _r(
        JOURNEY_CREATE, "SSH ports running low", "Release long-stopped instances."
    ),
    "SshPortPoolExhausted": _r(
        JOURNEY_CREATE, "SSH ports used up", "New instances will fail. Release stopped instances."
    ),
    "NodeMigConfigFailed": _r(
        JOURNEY_CREATE,
        "Card could not be split",
        "The node sells nothing. See the help page for shared nodes.",
    ),
    "InstanceCreateFailureRateHigh": _r(
        JOURNEY_CREATE, "Many instances fail to start", "Check Platform status and the events."
    ),
    "VerificationSendFailing": _r(
        JOURNEY_SIGNUP,
        "Verification codes not delivered",
        "Check the SMS or email settings and the provider's balance.",
    ),
    "NodeUnenrolledJoined": _r(
        None, "Unknown node joined", "It was blocked. Check whether the join token leaked."
    ),
    "PgBackupFailed": _r(JOURNEY_CERTS, "Database backup failed", "Run the backup again now."),
    "PgBackupStale": _r(JOURNEY_CERTS, "No database backup for a day", "Check the backup job."),
    "PgBackupStandaloneStale": _r(
        JOURNEY_CERTS, "No database backup for a day", "Check the backup job on the host."
    ),
    "PgBaseBackupStale": _r(
        JOURNEY_CERTS, "No full database backup for a week", "Check the weekly backup job."
    ),
    "PgWalSyncStale": _r(
        JOURNEY_CERTS, "Database log shipping stopped", "Check the off-site sync on the host."
    ),
    "K3sStateBackupStale": _r(
        JOURNEY_CERTS, "No cluster backup for 13 hours", "Check the backup job on the host."
    ),
    "AuditWriteFailed": _r(
        None, "Operation records not saved", "Check the database connection now."
    ),
    "LoginFailureSpike": _r(None, "Many failed logins", "Check the source addresses in the logs."),
    "AdminLoginFailureSpike": _r(
        None, "Admin login under attack", "Check the admin address allow-list."
    ),
    "AuthzDenialSustained": _r(
        None, "Repeated permission denials", "Someone may be probing. Check the logs."
    ),
    "AdminPrivilegeChanged": _r(
        None, "Admin permissions changed", "Confirm the change was planned."
    ),
    "PiiRevealVolumeHigh": _r(
        None, "Many identity records viewed", "Check who viewed them in the operation records."
    ),
    "PiiRevealBurst": _r(
        None, "Identity records viewed in bulk", "Disable the admin account involved and review."
    ),
    "ApiUnauthorizedRateHigh": _r(
        None, "Many unauthenticated requests", "Likely automated probing. Check the logs."
    ),
    "EndpointAuthDenialSustained": _r(
        None, "Service keys being guessed", "Find the service in the logs and rotate its keys."
    ),
    "SignupVelocityHigh": _r(
        JOURNEY_SIGNUP, "Sign-ups surging", "Check for bulk registration; tighten verification."
    ),
    "VerificationBurst": _r(
        JOURNEY_SIGNUP, "Verification codes surging", "Check for abuse; turn on the CAPTCHA."
    ),
    "ApiRateLimitedHigh": _r(None, "Many requests rate-limited", "Check the logs by address."),
    "TenantEgressHigh": _r(
        None, "User sending heavy traffic", "Check the user's instances for abuse."
    ),
}

#: Default cluster rules worth naming; every other default rule shows its raw text.
CLUSTER_RULES: dict[str, AlertRule] = {
    "KubeNodeNotReady": _r(JOURNEY_CREATE, "Node offline", "Check the machine and its network."),
    "KubeNodeUnreachable": _r(
        JOURNEY_CREATE, "Node unreachable", "Check the machine and its network."
    ),
    "KubePodCrashLooping": _r(
        None, "Platform component keeps restarting", "Check the component under Platform status."
    ),
    "KubePodNotReady": _r(
        None, "Platform component not ready", "Check the component under Platform status."
    ),
    "KubeDaemonSetRolloutStuck": _r(
        None, "Component not on every node", "Usually follows a node going offline."
    ),
    "KubeDaemonSetNotScheduled": _r(
        None, "Component missing on some nodes", "Check the nodes it should run on."
    ),
    "KubeDaemonSetMisScheduled": _r(
        None, "Component on nodes it should not use", "Check the labels of the nodes named."
    ),
    "KubePersistentVolumeFillingUp": _r(
        JOURNEY_OBSERVABILITY, "Platform disk filling up", "Free space or grow the volume."
    ),
    "NodeFilesystemAlmostOutOfSpace": _r(
        JOURNEY_CREATE, "Node disk almost full", "Free disk space on the node."
    ),
    "NodeFilesystemSpaceFillingUp": _r(
        JOURNEY_CREATE, "Node disk filling up", "Free disk space on the node."
    ),
    "TargetDown": _r(
        JOURNEY_OBSERVABILITY, "Metrics source unreachable", "Check the component it belongs to."
    ),
    "KubeAPIDown": _r(JOURNEY_CREATE, "Cluster API offline", "Check the control-plane machines."),
    "KubeletDown": _r(JOURNEY_CREATE, "Node agent offline", "Check the node's services."),
    "KubeletInstanceUnreachable": _r(
        JOURNEY_CREATE, "Node agent unreachable", "Check the machine and its network."
    ),
    "AlertmanagerFailedToSendAlerts": _r(
        JOURNEY_OBSERVABILITY,
        "Alert channel failing",
        "Check the on-call mail or chat settings of the cluster.",
    ),
    "AlertmanagerClusterFailedToSendAlerts": _r(
        JOURNEY_OBSERVABILITY,
        "Alert channel failing",
        "Check the on-call mail or chat settings of the cluster.",
    ),
}

#: Notices the platform raises itself (source=platform).
NOTICE_TICKET_STALE = "ticket.stale"
NOTICE_SKU_PRICE_MOVE = "sku.price_move"
NOTICE_SKU_PRICE_MOVE_24H = "sku.price_move_24h"
NOTICE_FUND_RECONCILE = "fund.reconcile_mismatch"
NOTICE_ADMIN_MFA_BOUND = "admin.mfa_bound"
NOTICE_POLICY_MOVE = "policy.large_move"
NOTICE_ADJUSTMENT = "billing.adjustment"
NOTICE_NODE_BOOT_FAILED = "node.boot_failed"
NOTICE_LEGACY = "legacy"

NOTICE_RULES: dict[str, AlertRule] = {
    NOTICE_TICKET_STALE: _r(None, "Ticket waiting over 24 hours", "Reply to the ticket."),
    NOTICE_SKU_PRICE_MOVE: _r(None, "Price changed sharply", "Confirm the new price is intended."),
    NOTICE_SKU_PRICE_MOVE_24H: _r(
        None, "Price changed sharply within 24 hours", "Confirm the new price is intended."
    ),
    NOTICE_FUND_RECONCILE: _r(
        JOURNEY_BILLING, "Funds do not reconcile", "Check the wallets listed in the notice."
    ),
    NOTICE_ADMIN_MFA_BOUND: _r(
        None, "Admin bound two-step verification", "Confirm with the account owner."
    ),
    NOTICE_POLICY_MOVE: _r(
        None, "Billing setting changed sharply", "Confirm the new value is intended."
    ),
    NOTICE_ADJUSTMENT: _r(None, "Balance adjusted", "Review the adjustment under Finance."),
    NOTICE_NODE_BOOT_FAILED: _r(
        JOURNEY_CREATE,
        "Instance could not start on a node",
        "Check the node's GPUs and container runtime; stop selling it if it keeps failing.",
    ),
    NOTICE_LEGACY: _r(None, "Notice", ""),
}

WATCHDOG_RULE = "Watchdog"

CATALOG: dict[str, AlertRule] = {**PLATFORM_RULES, **CLUSTER_RULES, **NOTICE_RULES}


def journey_of(rule: str) -> str | None:
    entry = CATALOG.get(rule)
    return entry.journey if entry else None
