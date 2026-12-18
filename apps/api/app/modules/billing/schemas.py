from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.money import MoneyOut


class WalletOut(BaseModel):
    balance: MoneyOut

    model_config = {"from_attributes": True}


class LedgerEntryOut(BaseModel):
    id: int
    type: str
    amount: MoneyOut
    balance_after: MoneyOut
    ref_type: str | None
    ref_id: str | None
    remark: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class BillHourlyOut(BaseModel):
    id: int
    instance_id: int
    instance_name: str | None = None
    hour_start: datetime
    seconds_used: int
    unit_price: MoneyOut
    gpu_count: int
    amount: MoneyOut

    model_config = {"from_attributes": True}


class BillSummaryItem(BaseModel):
    instance_id: int
    instance_name: str | None = None
    total_amount: MoneyOut
    total_seconds: int


class BillSummaryOut(BaseModel):
    month: str
    gpu_total: MoneyOut
    disk_total: MoneyOut
    items: list[BillSummaryItem]


class PoliciesOut(BaseModel):
    """Public read-only billing and reclamation policies."""

    disk_price_gb_month: MoneyOut
    disk_min_gb: int
    disk_max_gb: int
    disk_grace_days: int
    disk_frozen_days: int
    freeze_grace_hours: int
    period_discount_day: int
    period_discount_week: int
    period_discount_month: int
    period_discount_year: int
    period_expire_warn_days: int
    spot_discount_pct: int
    spot_grace_seconds: int
    real_name_enabled: bool = False
    real_name_required_for_recharge: bool = False
    currency: str
    billing_timezone: str
    recharge_min: MoneyOut
    recharge_max: MoneyOut
    recharge_presets: list[MoneyOut]
    custom_image_max_count: int
    custom_image_max_total_gb: int
    custom_image_max_upload_gb: int


class SubscriptionQuoteOut(BaseModel):
    """Subscription quote with the server-computed list price, discount and payable amount."""

    period: str
    period_count: int
    hours: int
    discount_pct: int
    base_hourly: MoneyOut
    unit_price: MoneyOut
    list_amount: MoneyOut
    discount_amount: MoneyOut
    amount: MoneyOut


class SubscriptionOut(BaseModel):
    """Subscription detail."""

    id: int
    instance_id: int
    period: str
    period_count: int
    unit_price: MoneyOut
    amount_paid: MoneyOut
    started_at: datetime
    expires_at: datetime
    status: str
    auto_renew: bool

    model_config = {"from_attributes": True}


class DailySummaryOut(BaseModel):
    """Today's consumption summary (local day boundary via tz_offset_minutes, default the billing
    zone's current offset)."""

    date: str
    gpu_total: MoneyOut
    disk_total: MoneyOut
    items: list[BillSummaryItem]


#: Contract-level sanity cap; the business bounds are the `recharge_min` / `recharge_max` policies.
AMOUNT_HARD_CAP = Decimal("100000000")


class RechargeCreate(BaseModel):
    amount: Decimal = Field(gt=0, le=AMOUNT_HARD_CAP)
    channel: str


class RechargeOut(BaseModel):
    """`presentation` tells the console how to show `payment_url`: `qr` renders it as a QR code,
    `redirect` sends the payer to it (checkout page) and resumes on `/billing?recharge=`."""

    order_no: str
    amount: MoneyOut
    currency: str
    channel: str
    presentation: Literal["qr", "redirect"]
    status: str
    payment_url: str | None
    expires_at: datetime
    created_at: datetime


PayoutChannel = Literal["offline", "alipay_transfer", "wechat_transfer"]


class RefundCreate(BaseModel):
    order_no: str = Field(min_length=4, max_length=40)
    amount: Decimal = Field(gt=0, le=AMOUNT_HARD_CAP)
    reason: str = Field(min_length=2, max_length=256)


class RefundOut(BaseModel):
    """User refund request view. review_by/payout_by are not exposed."""

    id: int
    refund_no: str
    order_no: str
    amount: MoneyOut
    reason: str
    status: str
    review_comment: str | None
    payout_channel: str | None
    payout_ref: str | None
    payout_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class RefundableOrderOut(BaseModel):
    """Top-up order under the refund-eligibility definition.

    With refundable=False, reason_code: not_paid / already_applied / fully_refunded / invoiced
    / no_balance.
    An order may be partially refunded several times: max_amount = min(order remainder,
    non-negative available balance, refundable ledger balance).
    Remainder = order amount − Σ paid refunds; available balance = balance − frozen.
    The refundable ledger balance is the net ledger excluding positive adjustments and tenant
    balance moves, floored at zero.
    """

    order_no: str
    amount: MoneyOut
    channel: str
    status: str
    paid_at: datetime | None
    refundable: bool
    reason_code: str | None
    max_amount: MoneyOut


class AdminRefundOut(RefundOut):
    """Admin refund request view: operators (ids, usernames filled in by the admin API) / times
    and the write-off ledger link; `order_payout_channel` is the registry's payout counterpart of
    `order_channel` (None = offline only)."""

    user_id: int
    order_channel: str | None = None
    order_payout_channel: str | None = None
    review_by: int | None
    review_by_name: str | None = None
    review_at: datetime | None
    payout_by: int | None
    payout_by_name: str | None = None
    wallet_entry_id: int | None


class RefundReview(BaseModel):
    approve: bool
    comment: str = Field(min_length=2, max_length=256)


class RefundPayout(BaseModel):
    channel: PayoutChannel
    ref: str = Field(min_length=2, max_length=128)


class RefundCancel(BaseModel):
    reason: str = Field(min_length=2, max_length=256)


InvoiceTitleType = Literal["personal", "company"]
InvoiceKindT = Literal["ordinary", "special"]
InvoiceStatusT = Literal[
    "pending", "issuing", "issued", "rejected", "cancelled", "reversing", "reversed"
]
InvoiceFileFormat = Literal["pdf", "ofd", "xml"]
InvoiceFileRole = Literal["blue", "red"]
ReverseReasonT = Literal["title_error", "amount_error", "refund", "other"]

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
#: Raw size cap of an uploaded invoice file; the base64 body stays under the 1 MiB request cap.
INVOICE_FILE_MAX_BYTES = 700 * 1024


def _strip(v: object) -> object:
    return v.strip() if isinstance(v, str) else v


class InvoiceTitleIn(BaseModel):
    """A saved title. Company titles need a tax ID (format by the compliance profile, checked by
    the service); address, phone, bank and account are optional but a special invoice needs all
    four. Personal titles carry none of them."""

    title_type: InvoiceTitleType
    name: str = Field(min_length=2, max_length=128)
    tax_id: str | None = Field(default=None, max_length=32)
    address: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    bank_name: str | None = Field(default=None, max_length=128)
    bank_account: str | None = Field(default=None, max_length=64)
    is_default: bool = False

    _strip_fields = field_validator(
        "name", "tax_id", "address", "phone", "bank_name", "bank_account", mode="before"
    )(_strip)

    @model_validator(mode="after")
    def _company_needs_tax_id(self) -> "InvoiceTitleIn":
        if self.title_type == "company" and (not self.tax_id or len(self.tax_id) < 2):
            raise ValueError("tax_id (2-32 characters) is required for a company title")
        return self


class InvoiceTitleOut(BaseModel):
    """`special_ready`: a company title with every field a special invoice prints."""

    id: int
    title_type: str
    name: str
    tax_id: str | None
    address: str | None
    phone: str | None
    bank_name: str | None
    bank_account: str | None
    is_default: bool
    special_ready: bool = False
    updated_at: datetime

    model_config = {"from_attributes": True}


class InvoiceCreate(BaseModel):
    """Invoice request from a saved title. amount omitted = everything available; the server
    checks it against the invoiceable amount and the `invoice_min_amount` policy."""

    kind: InvoiceKindT = "ordinary"
    title_id: int
    amount: Decimal | None = Field(default=None, gt=0, le=AMOUNT_HARD_CAP)
    email: str = Field(pattern=EMAIL_PATTERN, max_length=128)
    remark: str | None = Field(default=None, max_length=100)

    _strip_fields = field_validator("email", "remark", mode="before")(_strip)


class InvoiceReverseRequest(BaseModel):
    """Ask for a red-flush of an issued invoice; `red_confirmation_no` is the buyer's red-letter
    confirmation when a special invoice was already used."""

    reason: ReverseReasonT
    note: str | None = Field(default=None, max_length=200)
    red_confirmation_no: str | None = Field(default=None, pattern=r"^[0-9A-Za-z]{8,32}$")


class InvoiceFileOut(BaseModel):
    id: int
    role: InvoiceFileRole
    format: InvoiceFileFormat
    filename: str
    size: int
    created_at: datetime

    model_config = {"from_attributes": True}


class InvoiceFileContentOut(BaseModel):
    """One layout file, base64-encoded."""

    filename: str
    content_type: str
    content_base64: str


class InvoiceOut(BaseModel):
    """User invoice view; operators are not exposed."""

    id: int
    request_no: str
    kind: InvoiceKindT
    title_type: str
    title: str
    tax_id: str | None
    buyer_address: str | None
    buyer_phone: str | None
    buyer_bank: str | None
    buyer_account: str | None
    email: str
    remark: str | None
    amount: MoneyOut
    tax_rate: Decimal | None
    tax_amount: MoneyOut | None
    status: InvoiceStatusT
    invoice_number: str | None
    issued_at: datetime | None
    reject_reason: str | None
    reverse_reason: str | None
    reverse_comment: str | None
    red_invoice_number: str | None
    reversed_at: datetime | None
    period: str | None
    created_at: datetime
    files: list[InvoiceFileOut] = []

    model_config = {"from_attributes": True}


class AdminInvoiceOut(InvoiceOut):
    """Admin invoice view: owner, provider state and operators (usernames filled in by the admin
    API)."""

    user_id: int
    provider: str | None
    provider_pending: bool
    provider_serial: str | None
    attempts: int
    last_error: str | None
    red_confirmation_no: str | None
    reverse_requested_at: datetime | None
    issued_by: int | None
    issued_by_name: str | None = None
    reversed_by: int | None
    reversed_by_name: str | None = None


class InvoiceMonthOut(BaseModel):
    month: str
    consumed: MoneyOut


class InvoiceSummaryOut(BaseModel):
    """The invoiceable amount and its parts: basis = min(consumed + allocated, paid); available =
    basis − invoiced; shortfall = invoiced − basis when positive (offset by later consumption)."""

    consumed: MoneyOut
    allocated: MoneyOut
    paid: MoneyOut
    basis: MoneyOut
    invoiced: MoneyOut
    available: MoneyOut
    shortfall: MoneyOut
    min_amount: MoneyOut
    kinds: list[InvoiceKindT]
    months: list[InvoiceMonthOut]


class AdminInvoiceDetailOut(BaseModel):
    invoice: AdminInvoiceOut
    summary: InvoiceSummaryOut


class InvoiceIssue(BaseModel):
    """Manual issue: the number from the tax system and, optionally, its date."""

    invoice_number: str = Field(min_length=2, max_length=64)
    issued_at: datetime | None = None


class InvoiceReject(BaseModel):
    reason: str = Field(min_length=2, max_length=256)


class InvoiceReverse(BaseModel):
    """Admin red-flush: with `red_invoice_number` it is recorded as done (manual); without one the
    invoice's provider is asked to red-flush it."""

    reason: str = Field(min_length=2, max_length=256)
    red_invoice_number: str | None = Field(default=None, min_length=2, max_length=64)


class InvoiceReverseDecline(BaseModel):
    reason: str = Field(min_length=2, max_length=256)


class InvoiceFileUpload(BaseModel):
    role: InvoiceFileRole = "blue"
    format: InvoiceFileFormat
    filename: str = Field(min_length=1, max_length=128, pattern=r"^[^/\\\x00-\x1f]+$")
    content_base64: str = Field(min_length=4, max_length=(INVOICE_FILE_MAX_BYTES * 4) // 3 + 4)


PurchaseKind = Literal[
    "instance_new", "instance_convert", "instance_renew", "public_ip_new", "public_ip_renew"
]


class PurchaseOut(BaseModel):
    """A prepaid purchase order. `detail`: period / period_count / unit_price for instances,
    address / period_start / period_end for public IPs."""

    id: int
    order_no: str
    kind: PurchaseKind
    amount: MoneyOut
    status: Literal["paid", "refunded"]
    refunded_amount: MoneyOut
    refunded_at: datetime | None
    instance_id: int | None
    instance_name: str | None
    detail: dict[str, str | int | None]
    created_at: datetime

    model_config = {"from_attributes": True}


class AdminPurchaseOut(PurchaseOut):
    user_id: int


class RechargeListOut(BaseModel):
    """A top-up order in the order list; `refunded` sums its paid refunds."""

    order_no: str
    amount: MoneyOut
    currency: str
    channel: str
    presentation: Literal["qr", "redirect"]
    status: str
    refunded: MoneyOut
    paid_at: datetime | None
    expires_at: datetime
    created_at: datetime


class AdminSettlementGapOut(BaseModel):
    """Admin settlement gap view."""

    id: int
    kind: str
    window_start: datetime
    object_id: int
    reason: str
    resolved_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class SettlementGapResolve(BaseModel):
    """Manual write-off (no replay). A note is required."""

    note: str = Field(min_length=2, max_length=256)
