from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Index,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.money import platform_currency


class Wallet(Base):
    """Balance. Updates must SELECT FOR UPDATE and write the ledger in the same transaction.

    frozen: amount frozen by a channel reversal; available = balance - frozen; freezing writes no
    ledger row,
    the write-off is release or chargeback."""

    __tablename__ = "wallets"
    __table_args__ = (CheckConstraint("frozen >= 0", name="frozen_nonneg"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(unique=True)
    balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    frozen: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class BalanceLedger(Base):
    """Append-only ledger, the reconciliation baseline. amount is signed; balance_after is the
    snapshot after the posting."""

    __tablename__ = "balance_ledger"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_nonzero"),
        CheckConstraint(
            "ref_type IS NULL OR ref_type IN"
            " ('bill_hourly', 'bill_daily_disk', 'order', 'adjustment', 'refund_request',"
            " 'subscription', 'org_transfer', 'bill_public_ip', 'reversal')",
            name="ref_type",
        ),
        Index("ix_balance_ledger_user_id_id", "user_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    type: Mapped[str] = mapped_column(String(16))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    balance_after: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    ref_type: Mapped[str | None] = mapped_column(String(32))
    ref_id: Mapped[str | None] = mapped_column(String(64))
    remark: Mapped[str | None] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BillHourly(Base):
    """Instance hourly bill. UNIQUE(instance_id, hour_start) is the settlement idempotency key."""

    __tablename__ = "bills_hourly"
    __table_args__ = (
        UniqueConstraint("instance_id", "hour_start"),
        CheckConstraint("seconds_used >= 0 AND seconds_used <= 3600", name="seconds_range"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        Index("ix_bills_hourly_user_hour", "user_id", "hour_start"),
        Index("ix_bills_hourly_user_id_id", "user_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instance_id: Mapped[int]
    user_id: Mapped[int] = mapped_column(index=True)
    hour_start: Mapped[datetime] = mapped_column(index=True)
    seconds_used: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    gpu_count: Mapped[int] = mapped_column(default=1)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    detail: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BillDailyDisk(Base):
    """Daily data-disk settlement. UNIQUE(disk_id, day) idempotent; charged even when stopped."""

    __tablename__ = "bills_daily_disk"
    __table_args__ = (
        UniqueConstraint("disk_id", "day"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        CheckConstraint("size_gb >= 0", name="size_nonneg"),
        Index("ix_bills_daily_disk_user_day", "user_id", "day"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    disk_id: Mapped[int]
    user_id: Mapped[int] = mapped_column(index=True)
    day: Mapped[datetime]
    size_gb: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BillPublicIp(Base):
    """Prepayment of one period of a public IP binding. UNIQUE(binding_id, period_start)
    idempotent; no row for a zero price."""

    __tablename__ = "bills_public_ip"
    __table_args__ = (
        UniqueConstraint("binding_id", "period_start"),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    binding_id: Mapped[int]
    user_id: Mapped[int] = mapped_column(index=True)
    instance_id: Mapped[int]
    address: Mapped[str] = mapped_column(String(15))
    period_start: Mapped[datetime]
    period_end: Mapped[datetime]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class SettlementWatermark(Base):
    """Start of the last processed window; hourly for hours, daily_disk for calendar days; unsettled
    windows are recorded as gaps."""

    __tablename__ = "settlement_watermarks"

    key: Mapped[str] = mapped_column(String(16), primary_key=True)
    settled_through: Mapped[datetime]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class SettlementGap(Base):
    """Settlement gap record: a window the watermark passed without the bill being settled.

    Four sources: catchup_truncated (whole window, object_id=0) / dead_letter (single object) /
    watermark_missing (whole window)
    / grace_overlap (single disk). Recorded only, never auto-filled; resolved_at marks handling.
    """

    __tablename__ = "settlement_gaps"
    __table_args__ = (UniqueConstraint("kind", "window_start", "object_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    window_start: Mapped[datetime]
    object_id: Mapped[int] = mapped_column(BigInteger, default=0)
    reason: Mapped[str] = mapped_column(String(32))
    resolved_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ReconcileCheckpoint(Base):
    """Wallet reconciliation cursor: last verified ledger id, balance snapshot and check time."""

    __tablename__ = "reconcile_checkpoints"

    user_id: Mapped[int] = mapped_column(primary_key=True)
    last_ledger_id: Mapped[int] = mapped_column(BigInteger, default=0)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    updated_at: Mapped[datetime]


class Order(Base):
    """Top-up order. Callback idempotency relies on the unique channel_txn_id + status check."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key"),
        UniqueConstraint("backfill_idempotency_key"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("status IN ('pending', 'paid', 'failed', 'closed')", name="status"),
        CheckConstraint(
            "channel_reversal_action IS NULL "
            "OR channel_reversal_action IN ('release', 'chargeback')",
            name="reversal_action",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True)
    user_id: Mapped[int] = mapped_column(index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3), default=platform_currency)
    channel: Mapped[str] = mapped_column(String(16))
    channel_txn_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    backfill_idempotency_key: Mapped[str | None] = mapped_column(String(64))
    payment_url: Mapped[str | None] = mapped_column(String(2048))
    channel_ref: Mapped[str | None] = mapped_column(String(128))
    paid_at: Mapped[datetime | None]
    channel_reversed_at: Mapped[datetime | None]
    channel_reversal_resolved_at: Mapped[datetime | None]
    channel_reversal_action: Mapped[str | None] = mapped_column(String(16))
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BillingIdentity(Base):
    """Single row (id = 1) locking the deployment's currency and billing timezone; written on
    first boot by `billing.identity.assert_billing_identity`."""

    __tablename__ = "billing_identity"
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64))
    locked_at: Mapped[datetime]


def reversal_pending(order: "Order") -> bool:
    """Channel reversal pending handling: a reversal notice arrived and is not written off yet."""
    return order.channel_reversed_at is not None and order.channel_reversal_resolved_at is None


def reversal_blocks_refund(order: "Order") -> bool:
    """Pending or confirmed (chargeback) reversals block any platform-side payout; released orders
    regain eligibility."""
    return order.channel_reversed_at is not None and order.channel_reversal_action != "release"


INVOICE_STATUSES = (
    "pending",
    "issuing",
    "issued",
    "rejected",
    "cancelled",
    "reversing",
    "reversed",
)


class Invoice(Base):
    """An invoice for consumed money, from request to issue and red-flush; the buyer fields are a
    snapshot of the title at request time. Amounts and the shortfall rule: `billing/invoices.py`."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "status IN ('pending', 'issuing', 'issued', 'rejected', 'cancelled', 'reversing',"
            " 'reversed')",
            name="status",
        ),
        CheckConstraint("title_type IN ('personal', 'company')", name="title_type"),
        CheckConstraint("kind IN ('ordinary', 'special')", name="kind"),
        CheckConstraint("kind = 'ordinary' OR title_type = 'company'", name="special_company"),
        Index("ix_invoices_user_id_id", "user_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    request_no: Mapped[str] = mapped_column(String(24), unique=True)
    user_id: Mapped[int] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(16), default="ordinary")
    title_type: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(128))
    tax_id: Mapped[str | None] = mapped_column(String(32))
    buyer_address: Mapped[str | None] = mapped_column(String(128))
    buyer_phone: Mapped[str | None] = mapped_column(String(32))
    buyer_bank: Mapped[str | None] = mapped_column(String(128))
    buyer_account: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str] = mapped_column(String(128))
    remark: Mapped[str | None] = mapped_column(String(128))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    item_name: Mapped[str | None] = mapped_column(String(64))
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    tax_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    provider: Mapped[str | None] = mapped_column(String(16))
    provider_serial: Mapped[str | None] = mapped_column(String(40), unique=True)
    provider_pending: Mapped[bool] = mapped_column(default=False, server_default="false")
    #: When the outstanding call went to the provider, when its outcome was last asked for and
    #: how many times (the patrol backs off with the count).
    provider_sent_at: Mapped[datetime | None]
    provider_polled_at: Mapped[datetime | None]
    provider_polls: Mapped[int] = mapped_column(default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(256))
    invoice_number: Mapped[str | None] = mapped_column(String(64))
    issued_by: Mapped[int | None]
    issued_at: Mapped[datetime | None]
    reject_reason: Mapped[str | None] = mapped_column(String(256))
    reverse_code: Mapped[str | None] = mapped_column(String(16))
    reverse_reason: Mapped[str | None] = mapped_column(String(256))
    red_confirmation_no: Mapped[str | None] = mapped_column(String(32))
    reverse_requested_at: Mapped[datetime | None]
    reverse_comment: Mapped[str | None] = mapped_column(String(256))
    red_invoice_number: Mapped[str | None] = mapped_column(String(64))
    reversed_by: Mapped[int | None]
    reversed_at: Mapped[datetime | None]
    title_id: Mapped[int | None]
    period: Mapped[str | None] = mapped_column(String(7))
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class InvoiceTitle(Base):
    """A saved invoice title (buyer); at most one default per user. Invoices copy the fields, so
    editing or deleting a title never changes an invoice."""

    __tablename__ = "invoice_titles"
    __table_args__ = (
        CheckConstraint("title_type IN ('personal', 'company')", name="title_type"),
        Index(
            "uq_invoice_titles_default",
            "user_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    title_type: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(128))
    tax_id: Mapped[str | None] = mapped_column(String(32))
    address: Mapped[str | None] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(32))
    bank_name: Mapped[str | None] = mapped_column(String(128))
    bank_account: Mapped[str | None] = mapped_column(String(64))
    is_default: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class InvoiceFile(Base):
    """A layout file of an invoice (`blue` = the invoice, `red` = its red-flush); one per role and
    format, a new upload replaces it."""

    __tablename__ = "invoice_files"
    __table_args__ = (
        UniqueConstraint("invoice_id", "role", "format"),
        CheckConstraint("role IN ('blue', 'red')", name="role"),
        CheckConstraint("format IN ('pdf', 'ofd', 'xml')", name="format"),
        CheckConstraint("size > 0", name="size_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(index=True)
    role: Mapped[str] = mapped_column(String(8))
    format: Mapped[str] = mapped_column(String(8))
    filename: Mapped[str] = mapped_column(String(128))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class InvoiceProviderToken(Base):
    """The access token of an e-invoice provider, shared by every process (a provider may revoke
    the previous token on each new one); `fingerprint` is the keyed digest of the credentials it
    was obtained with, `token` is encrypted."""

    __tablename__ = "invoice_provider_tokens"

    provider: Mapped[str] = mapped_column(String(16), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    token: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


PURCHASE_KINDS = (
    "instance_new",
    "instance_convert",
    "instance_renew",
    "public_ip_new",
    "public_ip_renew",
)


class Purchase(Base):
    """A prepaid purchase order (subscription period or public IP period), written in the
    transaction of its debit; UNIQUE(ref_type, ref_id) ties it to the prepaid row."""

    __tablename__ = "purchases"
    __table_args__ = (
        UniqueConstraint("ref_type", "ref_id"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        CheckConstraint("refunded_amount >= 0", name="refunded_nonneg"),
        CheckConstraint("status IN ('paid', 'refunded')", name="status"),
        CheckConstraint(
            "kind IN ('instance_new', 'instance_convert', 'instance_renew', 'public_ip_new',"
            " 'public_ip_renew')",
            name="kind",
        ),
        Index("ix_purchases_user_id_id", "user_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True)
    user_id: Mapped[int] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(24))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(16), default="paid")
    refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), server_default="0"
    )
    refunded_at: Mapped[datetime | None]
    ref_type: Mapped[str] = mapped_column(String(32))
    ref_id: Mapped[str] = mapped_column(String(64))
    instance_id: Mapped[int | None]
    instance_name: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class RefundRequest(Base):
    """Refund request; at most one pending/approved per order, payer and reviewer must differ.

    Registering the payout debits in the same transaction and writes wallet_entry_id back; total
    refunds must not exceed the order amount.
    """

    __tablename__ = "refund_requests"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'paid', 'cancelled')", name="status"
        ),
        CheckConstraint(
            "payout_by IS NULL OR review_by IS NULL OR payout_by <> review_by",
            name="payout_not_reviewer",
        ),
        Index(
            "uq_refund_requests_active_order",
            "order_no",
            unique=True,
            postgresql_where=text("status IN ('pending', 'approved')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    refund_no: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[int] = mapped_column(index=True)
    order_no: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    reason: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    review_by: Mapped[int | None]
    review_at: Mapped[datetime | None]
    review_comment: Mapped[str | None] = mapped_column(String(256))
    payout_channel: Mapped[str | None] = mapped_column(String(32))
    payout_ref: Mapped[str | None] = mapped_column(String(128))
    payout_by: Mapped[int | None]
    payout_at: Mapped[datetime | None]
    wallet_entry_id: Mapped[int | None] = mapped_column(BigInteger)
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    payout_idempotency_key: Mapped[str | None] = mapped_column(String(64))
    payout_request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Subscription(Base):
    """Subscription prepayment order; at most one active per instance, a renewal creates a new row
    linked by renewed_from_id."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key"),
        CheckConstraint("period IN ('day', 'week', 'month', 'year')", name="period"),
        CheckConstraint("period_count >= 1", name="period_count_positive"),
        CheckConstraint("amount_paid >= 0", name="amount_nonneg"),
        CheckConstraint(
            "status IN ('active', 'expired', 'cancelled')",
            name="status",
        ),
        Index(
            "ix_subscriptions_active_expiry",
            "expires_at",
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "uq_subscriptions_active_instance",
            "instance_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    instance_id: Mapped[int] = mapped_column(index=True)
    sku_id: Mapped[int]
    period: Mapped[str] = mapped_column(String(8))
    period_count: Mapped[int] = mapped_column(default=1)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    amount_paid: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    started_at: Mapped[datetime]
    expires_at: Mapped[datetime] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    auto_renew: Mapped[bool] = mapped_column(default=False, server_default="false")
    renewed_from_id: Mapped[int | None]
    warned_for_expiry: Mapped[datetime | None]
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
