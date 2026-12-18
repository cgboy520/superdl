"""Invoices for consumed money with saved titles and layout files; prepaid purchase orders; the
ledger accepts the chargeback reference.

Data impact: every invoice_requests row is copied into invoices with the same id (submitted →
pending, invoice_no → invoice_number, issued rows provider `manual`, request_no generated from
the creation time and id), then invoice_requests is dropped; one purchases row is written for each
existing subscription and public IP period (renewals by renewed_from_id, conversions where the
instance predates the subscription by over 10 minutes, unstarted refunds marked refunded);
balance_ledger.ref_type also accepts `reversal`.

Revision ID: 7d6665b6a6a9
Revises: 815901a28499
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7d6665b6a6a9"
down_revision: str | None = "815901a28499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEDGER_REF_TYPES = (
    "'bill_hourly', 'bill_daily_disk', 'order', 'adjustment', 'refund_request', 'subscription',"
    " 'org_transfer', 'bill_public_ip'"
)

_COPY_INVOICES = """
INSERT INTO invoices (
    id, request_no, user_id, kind, title_type, title, tax_id, email, amount, status, provider,
    invoice_number, issued_by, issued_at, reject_reason, period, idempotency_key,
    request_fingerprint, created_at, updated_at
)
SELECT
    id,
    'I' || to_char(created_at AT TIME ZONE 'UTC', 'YYYYMMDDHH24MISS') || lpad(id::text, 8, '0'),
    user_id, 'ordinary', title_type, title, tax_id, email, amount,
    CASE status WHEN 'submitted' THEN 'pending' ELSE status END,
    CASE WHEN status = 'issued' THEN 'manual' END,
    invoice_no, issued_by, issued_at, reject_reason, period, idempotency_key,
    request_fingerprint, created_at, created_at
FROM invoice_requests
"""

_INSTANT = "to_char({col} AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"')"

_SUBSCRIPTION_PURCHASES = f"""
INSERT INTO purchases (
    order_no, user_id, kind, amount, status, refunded_amount, refunded_at, ref_type, ref_id,
    instance_id, instance_name, detail, created_at
)
SELECT
    'P' || to_char(s.created_at AT TIME ZONE 'UTC', 'YYYYMMDDHH24MISS') || 'S'
        || lpad(s.id::text, 7, '0'),
    s.user_id,
    CASE
        WHEN s.renewed_from_id IS NOT NULL THEN 'instance_renew'
        WHEN i.created_at < s.created_at - interval '10 minutes' THEN 'instance_convert'
        ELSE 'instance_new'
    END,
    s.amount_paid,
    CASE WHEN r.amount IS NULL THEN 'paid' ELSE 'refunded' END,
    COALESCE(r.amount, 0),
    r.created_at,
    'subscription',
    s.id::text,
    s.instance_id,
    i.name,
    jsonb_build_object(
        'period', s.period,
        'period_count', s.period_count,
        'unit_price', s.unit_price::text,
        'expires_at', {_INSTANT.format(col="s.expires_at")}
    ),
    s.created_at
FROM subscriptions s
LEFT JOIN instances i ON i.id = s.instance_id
LEFT JOIN (
    SELECT ref_id, SUM(amount) AS amount, MAX(created_at) AS created_at
    FROM balance_ledger
    WHERE type = 'refund' AND ref_type = 'subscription' AND amount > 0
    GROUP BY ref_id
) r ON r.ref_id = s.id::text
"""

_PUBLIC_IP_PURCHASES = f"""
INSERT INTO purchases (
    order_no, user_id, kind, amount, status, ref_type, ref_id, instance_id, instance_name,
    detail, created_at
)
SELECT
    'P' || to_char(b.created_at AT TIME ZONE 'UTC', 'YYYYMMDDHH24MISS') || 'A'
        || lpad(b.id::text, 7, '0'),
    b.user_id,
    CASE
        WHEN EXISTS (
            SELECT 1 FROM bills_public_ip p
            WHERE p.binding_id = b.binding_id AND p.period_start < b.period_start
        ) THEN 'public_ip_renew'
        ELSE 'public_ip_new'
    END,
    b.amount,
    'paid',
    'bill_public_ip',
    b.id::text,
    b.instance_id,
    i.name,
    jsonb_build_object(
        'address', b.address,
        'period_start', {_INSTANT.format(col="b.period_start")},
        'period_end', {_INSTANT.format(col="b.period_end")}
    ),
    b.created_at
FROM bills_public_ip b
LEFT JOIN instances i ON i.id = b.instance_id
"""


def upgrade() -> None:
    op.create_table(
        "invoice_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("format", sa.String(length=8), nullable=False),
        sa.Column("filename", sa.String(length=128), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("format IN ('pdf', 'ofd', 'xml')", name=op.f("ck_invoice_files_format")),
        sa.CheckConstraint("role IN ('blue', 'red')", name=op.f("ck_invoice_files_role")),
        sa.CheckConstraint("size > 0", name=op.f("ck_invoice_files_size_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_files")),
        sa.UniqueConstraint(
            "invoice_id", "role", "format", name=op.f("uq_invoice_files_invoice_id_role_format")
        ),
    )
    op.create_index(
        op.f("ix_invoice_files_invoice_id"), "invoice_files", ["invoice_id"], unique=False
    )
    op.create_table(
        "invoice_titles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title_type", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=True),
        sa.Column("address", sa.String(length=128), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("bank_name", sa.String(length=128), nullable=True),
        sa.Column("bank_account", sa.String(length=64), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "title_type IN ('personal', 'company')", name=op.f("ck_invoice_titles_title_type")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_titles")),
    )
    op.create_index(op.f("ix_invoice_titles_user_id"), "invoice_titles", ["user_id"], unique=False)
    op.create_index(
        "uq_invoice_titles_default",
        "invoice_titles",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("request_no", sa.String(length=24), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title_type", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=True),
        sa.Column("buyer_address", sa.String(length=128), nullable=True),
        sa.Column("buyer_phone", sa.String(length=32), nullable=True),
        sa.Column("buyer_bank", sa.String(length=128), nullable=True),
        sa.Column("buyer_account", sa.String(length=64), nullable=True),
        sa.Column("email", sa.String(length=128), nullable=False),
        sa.Column("remark", sa.String(length=128), nullable=True),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("item_name", sa.String(length=64), nullable=True),
        sa.Column("tax_rate", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("tax_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=True),
        sa.Column("provider_serial", sa.String(length=40), nullable=True),
        sa.Column("provider_pending", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.String(length=256), nullable=True),
        sa.Column("invoice_number", sa.String(length=64), nullable=True),
        sa.Column("issued_by", sa.Integer(), nullable=True),
        sa.Column("issued_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("reject_reason", sa.String(length=256), nullable=True),
        sa.Column("reverse_code", sa.String(length=16), nullable=True),
        sa.Column("reverse_reason", sa.String(length=256), nullable=True),
        sa.Column("red_confirmation_no", sa.String(length=32), nullable=True),
        sa.Column("reverse_requested_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("reverse_comment", sa.String(length=256), nullable=True),
        sa.Column("red_invoice_number", sa.String(length=64), nullable=True),
        sa.Column("reversed_by", sa.Integer(), nullable=True),
        sa.Column("reversed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("title_id", sa.Integer(), nullable=True),
        sa.Column("period", sa.String(length=7), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind = 'ordinary' OR title_type = 'company'", name=op.f("ck_invoices_special_company")
        ),
        sa.CheckConstraint("kind IN ('ordinary', 'special')", name=op.f("ck_invoices_kind")),
        sa.CheckConstraint(
            "status IN ('pending', 'issuing', 'issued', 'rejected', 'cancelled', 'reversing',"
            " 'reversed')",
            name=op.f("ck_invoices_status"),
        ),
        sa.CheckConstraint(
            "title_type IN ('personal', 'company')", name=op.f("ck_invoices_title_type")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_invoices_amount_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
        sa.UniqueConstraint("provider_serial", name=op.f("uq_invoices_provider_serial")),
        sa.UniqueConstraint("request_no", name=op.f("uq_invoices_request_no")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_invoices_user_id_idempotency_key")
        ),
    )
    op.create_index(op.f("ix_invoices_status"), "invoices", ["status"], unique=False)
    op.create_index(op.f("ix_invoices_user_id"), "invoices", ["user_id"], unique=False)
    op.create_index("ix_invoices_user_id_id", "invoices", ["user_id", "id"], unique=False)
    op.create_table(
        "purchases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_no", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "refunded_amount", sa.Numeric(precision=14, scale=2), server_default="0", nullable=False
        ),
        sa.Column("refunded_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("ref_type", sa.String(length=32), nullable=False),
        sa.Column("ref_id", sa.String(length=64), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=True),
        sa.Column("instance_name", sa.String(length=64), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('instance_new', 'instance_convert', 'instance_renew', 'public_ip_new',"
            " 'public_ip_renew')",
            name=op.f("ck_purchases_kind"),
        ),
        sa.CheckConstraint("status IN ('paid', 'refunded')", name=op.f("ck_purchases_status")),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_purchases_amount_nonneg")),
        sa.CheckConstraint("refunded_amount >= 0", name=op.f("ck_purchases_refunded_nonneg")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchases")),
        sa.UniqueConstraint("order_no", name=op.f("uq_purchases_order_no")),
        sa.UniqueConstraint("ref_type", "ref_id", name=op.f("uq_purchases_ref_type_ref_id")),
    )
    op.create_index(op.f("ix_purchases_created_at"), "purchases", ["created_at"], unique=False)
    op.create_index(op.f("ix_purchases_user_id"), "purchases", ["user_id"], unique=False)
    op.create_index("ix_purchases_user_id_id", "purchases", ["user_id", "id"], unique=False)
    op.execute(_COPY_INVOICES)
    op.execute(
        "SELECT setval(pg_get_serial_sequence('invoices', 'id'),"
        " COALESCE((SELECT MAX(id) FROM invoices), 0) + 1, false)"
    )
    op.drop_index(op.f("ix_invoice_requests_status"), table_name="invoice_requests")
    op.drop_index(op.f("ix_invoice_requests_user_id"), table_name="invoice_requests")
    op.drop_index("uq_invoice_requests_active_period", table_name="invoice_requests")
    op.drop_table("invoice_requests")
    op.execute(_SUBSCRIPTION_PURCHASES)
    op.execute(_PUBLIC_IP_PURCHASES)
    op.drop_constraint(op.f("ck_balance_ledger_ref_type"), "balance_ledger", type_="check")
    op.create_check_constraint(
        op.f("ck_balance_ledger_ref_type"),
        "balance_ledger",
        f"ref_type IS NULL OR ref_type IN ({_LEDGER_REF_TYPES}, 'reversal')",
    )


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
