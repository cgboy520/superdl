"""Admin API models; the audit detail never carries credential plaintext, platform config records
key names only."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.platform_config import PlatformConfigGroup, PlatformConfigKind
from app.core.security import PasswordStr
from app.modules.billing.schemas import LedgerEntryOut, RechargeOut
from app.modules.health.schemas import TierOverviewOut
from app.modules.orgs.schemas import OrgRefOut


class AdminLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class AdminOut(BaseModel):
    """password_change_required = signed in with a password another admin set; every endpoint but
    the own account's answers 403 until it is changed."""

    id: int
    username: str
    role: str
    password_change_required: bool = False

    model_config = {"from_attributes": True}


class AdminSiteOut(BaseModel):
    """Deployment facts the console shell reads: the operator's site name and the identity form
    (None = the deployment has none)."""

    site_name: str | None
    kyc_form: str | None


AdminRole = Literal["admin", "ops", "finance", "readonly"]

REASON_MAX_LENGTH = 256


class AdminAccountOut(BaseModel):
    """Admin account (account management list). password_hash / token_version / totp_secret are
    never exposed."""

    id: int
    username: str
    role: str
    status: str
    totp_enabled: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class AdminCreateRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    password: PasswordStr
    role: AdminRole


class AdminUpdateRequest(BaseModel):
    role: AdminRole | None = None
    status: Literal["active", "disabled"] | None = None


class AdminResetPasswordRequest(BaseModel):
    password: PasswordStr


class AdminSelfPasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: PasswordStr


class MfaChallengeOut(BaseModel):
    """Login response, challenge branch (admin_mfa_enabled on): mfa_setup = first enrolment
    (enrolment ticket 10 min);
    mfa_required = enrolled verification (second-factor ticket 5 min)."""

    status: Literal["mfa_setup", "mfa_required"]
    ticket: str


class AdminLoginTokenOut(BaseModel):
    """Login response, direct branch (admin_mfa_enabled off)."""

    status: Literal["ok"]
    access_token: str
    admin: AdminOut


class MfaTicketRequest(BaseModel):
    ticket: str = Field(min_length=1)


class MfaSetupOut(BaseModel):
    """TOTP enrolment material: otpauth_uri renders the QR code; secret for manual entry."""

    secret: str
    otpauth_uri: str


class MfaCodeRequest(BaseModel):
    ticket: str = Field(min_length=1)
    code: str = Field(min_length=6, max_length=16)


class MfaSetupConfirmOut(BaseModel):
    """Enrolment succeeded: recovery codes returned this once, 10 of them."""

    access_token: str
    admin: AdminOut
    recovery_codes: list[str]


class MfaLoginOut(BaseModel):
    """Second factor verified. recovery_codes_left ≤ 2 prompts regeneration."""

    access_token: str
    admin: AdminOut
    recovery_codes_left: int | None = None


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]


class ReasonBody(BaseModel):
    """A required reason: it enters the books or is the answer the user reads."""

    reason: str = Field(min_length=2, max_length=REASON_MAX_LENGTH)


class NoteBody(BaseModel):
    """An optional note on an action that affects a user; kept in the operation record."""

    reason: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)


class AdminRefreshRequest(BaseModel):
    access_token: str = Field(min_length=1)


class AdminRefreshOut(BaseModel):
    access_token: str


class TenantOut(BaseModel):
    """username is set on accounts a tenant created (they have no email or phone)."""

    id: int
    email_masked: str | None
    phone_masked: str | None
    username: str | None = None
    status: str
    balance: str
    total_consumed: str
    instances: int
    disk_gb: int
    created_at: str
    kyc_status: str = "unverified"
    kyc_name: str | None = None
    kyc_identity_masked: str | None = None
    kyc_provider: str | None = None
    kyc_verified_at: str | None = None
    org: OrgRefOut | None = None


class TenantRealNameUpdate(BaseModel):
    """Identity an operator records as verified. The number is validated and digested, never
    stored."""

    full_name: str = Field(min_length=2, max_length=128)
    identity_number: str = Field(min_length=1, max_length=64)


class TenantRealNameOut(BaseModel):
    """Identity state after an admin edit: name and number masked; kyc_provider is manual for an
    identity recorded by an operator."""

    user_id: int
    kyc_status: str
    kyc_name: str | None = None
    kyc_identity_masked: str | None = None
    kyc_provider: str | None = None
    kyc_verified_at: str | None = None


class TenantQuotaOut(BaseModel):
    """Tenant quota overrides and effective values (override → policy → env). An override of None =
    the default chain."""

    user_id: int
    max_gpus: int | None
    max_instances: int | None
    max_disks: int | None
    effective_max_gpus: int
    effective_max_instances: int
    effective_max_disks: int
    note: str | None = None
    updated_by: int | None = None
    updated_by_name: str | None = None
    updated_at: str | None = None


class TenantQuotaUpdate(BaseModel):
    """Write overrides: numbers may be empty (= that dimension follows the default); all empty =
    clear the override. note optional."""

    max_gpus: int | None = Field(default=None, ge=1, le=100000)
    max_instances: int | None = Field(default=None, ge=1, le=100000)
    max_disks: int | None = Field(default=None, ge=1, le=100000)
    note: str | None = Field(default=None, max_length=200)


class TenantStatusOut(BaseModel):
    id: int
    status: str
    instances_stopped: int | None = None


class OverviewPoolOut(BaseModel):
    """Per-pool GPU inventory: totals include non-Ready nodes."""

    pool: str
    gpu_total: int
    gpu_used: int
    gpu_spot_used: int
    ready_gpu_total: int


class OverviewOut(BaseModel):
    """Overview aggregate: all exact counts."""

    instances_by_status: dict[str, int]
    tenants_total: int
    paying_tenants: int
    subscriptions_active: int
    nodes_total: int
    nodes_ready: int
    nodes_missing: int
    pools: list[OverviewPoolOut]
    tiers: list[TierOverviewOut]


class AdjustContextOut(BaseModel):
    """Adjustment context: echoes the tenant identity and money state."""

    user_id: int
    email_masked: str | None
    phone_masked: str | None
    status: str
    balance: str
    running_instances: int
    recent_ledger: list[LedgerEntryOut]


class AdminAlertOut(BaseModel):
    """One ongoing or closed problem. journey is None for rules outside the catalogue and for
    rules that belong to no journey; known tells the two apart."""

    id: int
    source: Literal["alertmanager", "platform"]
    kind: Literal["condition", "notice"]
    rule: str
    known: bool
    journey: str | None = None
    severity: str
    state: Literal["firing", "resolved"]
    title: str
    summary: str
    labels: dict[str, str] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)
    runbook_url: str | None = None
    target_kind: str | None = None
    target_id: str | None = None
    first_seen_at: str
    last_fired_at: str
    last_seen_at: str
    resolved_at: str | None = None
    resolved_reason: str | None = None
    occurrences: int
    acked_by: int | None = None
    acked_by_username: str | None = None
    acked_at: str | None = None


class AlertGroupOut(BaseModel):
    """Open alerts of one rule and severity."""

    rule: str
    known: bool
    journey: str | None = None
    severity: str
    open: int
    unacked: int
    first_seen_at: str
    last_seen_at: str


class AlertCountsOut(BaseModel):
    critical: int = 0
    warning: int = 0


class AlertSummaryOut(BaseModel):
    """Open and unacknowledged alert counts; resolved alerts never count."""

    open: AlertCountsOut
    unacked: AlertCountsOut


class AlertBulkAck(BaseModel):
    """Acknowledge every open alert of a rule (optionally one severity), or the listed ids."""

    rule: str | None = Field(default=None, min_length=1, max_length=128)
    severity: Literal["critical", "warning", "info"] | None = None
    ids: list[int] | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _one_selector(self) -> "AlertBulkAck":
        if (self.rule is None) == (self.ids is None):
            raise ValueError("give either rule or ids")
        return self


class AlertBulkAckOut(BaseModel):
    acked: int


class AnnouncementOut(BaseModel):
    id: int
    title: str
    content: str
    status: str
    reached: int
    created_by: int
    created_at: str
    revoked_at: str | None = None


class AdjustmentOut(BaseModel):
    """A balance adjustment; it took effect when it was made."""

    id: int
    user_id: int
    amount: str
    reason: str
    created_by: int
    created_by_name: str | None = None
    created_at: str


class AuditLogOut(BaseModel):
    """One audited request. action_key names the operation for the consoles' copy; a row stored
    without one gets the route its method and path match today, None when that route is gone
    (show action). actor_label is the admin username or the user's masked contact."""

    id: int
    actor_type: str
    actor_id: str | None
    actor_label: str | None = None
    action: str
    action_key: str | None = None
    category: Literal["operator", "auth", "tenant", "system"]
    target: str | None
    ip: str | None
    result: int
    detail: dict[str, Any] | None = None
    request_id: str | None = None
    created_at: str


class RevenueReportOut(BaseModel):
    """Revenue definition: `*_revenue` = metered bills (on-demand + disk fees, by bill attribution
    period) + prepayments (subscriptions and public IPs, by payment day);
    `*_prepaid` is the prepaid part of it.
    """

    today_revenue: str
    yesterday_revenue: str
    month_revenue: str
    today_prepaid: str
    month_prepaid: str
    today_signups: int
    yesterday_signups: int


class PolicySpecOut(BaseModel):
    kind: str
    min: str | None
    max: str | None


class PoliciesAdminOut(BaseModel):
    effective: dict[str, str]
    overrides: dict[str, str]
    specs: dict[str, PolicySpecOut]


class UpdatedKeysOut(BaseModel):
    updated: list[str]


class PlatformConfigItemOut(BaseModel):
    key: str
    group: PlatformConfigGroup
    kind: PlatformConfigKind
    choices: list[str]
    hint: str
    source: Literal["override", "env", "unset"]
    configured: bool
    value: str | None
    preview: str | None
    updated_at: str | None


class PlatformConfigWarningOut(BaseModel):
    """code names the finding for the consoles' copy; message is the English log sentence."""

    key: str
    level: Literal["error", "warning"]
    message: str
    code: str = ""
    params: dict[str, str] = Field(default_factory=dict)


class DeploymentIdentityOut(BaseModel):
    """Deployment-level identity set by env, shown read-only on the platform-config page;
    environment drives the console's environment badge."""

    environment: Literal["dev", "test", "prod"]
    compliance_profile: str
    currency: str
    billing_timezone: str


class PlatformConfigOut(BaseModel):
    items: list[PlatformConfigItemOut]
    warnings: list[PlatformConfigWarningOut]
    deployment: DeploymentIdentityOut


class SmsTestOut(BaseModel):
    ok: bool
    provider: str


class EmailTestOut(BaseModel):
    ok: bool
    provider: str


class RegistryTestOut(BaseModel):
    """Harbor connectivity probe result: step names the failing step (health = DNS/TLS/CA or the
    Harbor health check,
    project = robot auth / permission / project existence)."""

    ok: bool
    step: Literal["health", "project", "done"]
    detail: str
    harbor_version: str | None
    repositories: int | None


class AnnouncementResultOut(BaseModel):
    reached: int


class TaskSubjectOut(BaseModel):
    """What a task acts on, read from its payload."""

    kind: str
    id: str


class DeadTaskOut(BaseModel):
    """A task that exhausted its retries. error_* summarise last_error; payload and last_error
    stay for the diagnostics view."""

    id: int
    type: str
    component: str | None = None
    subject: TaskSubjectOut | None = None
    error_kind: Literal["timeout", "worker_lost", "no_handler", "exception"] | None = None
    error_type: str | None = None
    error_summary: str | None = None
    request_id: str | None = None
    payload: dict
    retries: int
    last_error: str | None
    created_at: str
    updated_at: str


class WorkerInstanceOut(BaseModel):
    instance_id: str
    started_at: str
    last_seen_at: str
    alive: bool
    startup_warnings: list[dict[str, Any]] = Field(default_factory=list)


class WorkerComponentOut(BaseModel):
    """Liveness of the API or one worker component: alive counts processes seen within the
    heartbeat window."""

    component: str
    role: Literal["api", "worker"]
    alive: int
    state: Literal["ok", "down", "never_seen"]
    last_seen_at: str | None = None
    instances: list[WorkerInstanceOut] = Field(default_factory=list)


class ScheduledJobOut(BaseModel):
    job_id: str
    component: str
    period_seconds: int
    state: Literal["ok", "failing", "overdue", "never_ran"]
    last_started_at: str | None = None
    last_finished_at: str | None = None
    last_success_at: str | None = None
    last_error_at: str | None = None
    last_error_type: str | None = None
    last_error: str | None = None
    last_duration_ms: int | None = None
    consecutive_failures: int = 0


class WorkersOut(BaseModel):
    components: list[WorkerComponentOut]
    jobs: list[ScheduledJobOut]


class OutboxTypeOut(BaseModel):
    type: str
    component: str | None = None
    pending: int
    retrying: int
    running: int
    dead: int
    oldest_pending_age_seconds: float
    state: Literal["ok", "stuck", "dead"]


class OutboxTotalsOut(BaseModel):
    pending: int = 0
    running: int = 0
    dead: int = 0


class OutboxSummaryOut(BaseModel):
    """Queue level per task type; types without live rows are listed with zeros."""

    generated_at: str
    totals: OutboxTotalsOut
    types: list[OutboxTypeOut]


class OutboxTaskStatusOut(BaseModel):
    id: int
    status: str


class PaymentAnomalyOut(BaseModel):
    kind: Literal[
        "lost_callback", "closed_order", "failed_order", "channel_reversed", "negative_balance"
    ]
    order_no: str | None
    user_id: int
    amount: str
    detail: str
    created_at: datetime


class OrderVerifyOut(BaseModel):
    order_no: str
    order_status: str
    order_amount: str
    order_currency: str
    channel_status: str
    channel_txn_id: str | None
    channel_amount: str | None
    channel_currency: str | None
    matches: bool


class OrderBackfillOut(BaseModel):
    order_no: str
    status: str


class AdminOrderOut(RechargeOut):
    user_id: int


class LogEntryOut(BaseModel):
    """One log line. Structured lines carry level, event, request_id and fields; line is the raw
    text with bearer tokens and private keys hidden."""

    ts: str
    ts_ns: str
    pod: str | None = None
    container: str | None = None
    level: str | None = None
    event: str | None = None
    request_id: str | None = None
    line: str
    fields: dict[str, Any] = Field(default_factory=dict)


class LogsOut(BaseModel):
    """Newest-first log lines. available=False with reason not_configured / unreachable when the
    log service cannot answer; next_cursor pages to older lines."""

    available: bool
    reason: Literal["not_configured", "unreachable"] | None = None
    items: list[LogEntryOut] = Field(default_factory=list)
    next_cursor: str | None = None
