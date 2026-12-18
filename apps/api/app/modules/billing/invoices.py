"""Invoices for consumed money: request from a saved title, cancel, issue (by hand or through the
e-invoice provider), reject, red-flush, layout files. The amount rule is `invoice_basis`; every
write that adds to the invoiced total holds the wallet row lock first, then the invoice row.

States: pending → issuing → issued → reversing → reversed; pending → rejected / cancelled.
"""

import secrets
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compliance import current_profile
from app.core.errors import AppError, ErrorCode, conflict, not_found
from app.core.idempotency import find_replay, insert_idempotent, request_fingerprint
from app.core.logging import get_logger
from app.core.money import as_amount, money_label
from app.core.pagination import Page, paginate_by_id
from app.core.platform_config import get_runtime_config
from app.core.sqlutil import get_for_update_or_404, like_escape
from app.core.timeutil import now_utc
from app.modules.billing import (
    invoice_basis,
    invoice_dispatch,
    invoice_files,
    invoice_notices,
    invoice_titles,
    wallet,
)
from app.modules.billing.invoice_providers import MANUAL, provider_spec
from app.modules.billing.models import Invoice
from app.modules.billing.schemas import (
    AdminInvoiceDetailOut,
    AdminInvoiceOut,
    InvoiceCreate,
    InvoiceFileContentOut,
    InvoiceFileUpload,
    InvoiceMonthOut,
    InvoiceOut,
    InvoiceReverseRequest,
    InvoiceSummaryOut,
)

logger = get_logger(__name__)

ACTIVE_STATUSES = invoice_basis.ACTIVE_STATUSES
SUMMARY_MONTHS = 12


def _request_no() -> str:
    return f"I{now_utc():%Y%m%d%H%M%S}{secrets.token_hex(4)}"


async def summary(session: AsyncSession, user_id: int) -> InvoiceSummaryOut:
    basis = await invoice_basis.basis_of(session, user_id)
    cfg = await get_runtime_config(session)
    months = await invoice_basis.monthly_consumption(
        session, user_id, since=now_utc() - timedelta(days=31 * SUMMARY_MONTHS)
    )
    return InvoiceSummaryOut(
        consumed=basis.consumed,
        allocated=basis.allocated,
        paid=basis.paid,
        basis=basis.basis,
        invoiced=basis.invoiced,
        available=basis.available,
        shortfall=basis.shortfall,
        min_amount=as_amount(cfg.invoice_min_amount),
        kinds=list(current_profile().invoice_kinds),
        months=[InvoiceMonthOut(month=m, consumed=v) for m, v in months[:SUMMARY_MONTHS]],
    )


async def _checked_amount(
    session: AsyncSession, user_id: int, requested: Decimal | None
) -> Decimal:
    """The amount to invoice: requested or everything available, within the minimum and the
    invoiceable amount. The caller holds the wallet row lock."""
    basis = await invoice_basis.basis_of(session, user_id)
    if basis.available <= 0:
        raise conflict(
            key="billing.invoiceNothingAvailable",
            params={"shortfall": money_label(basis.shortfall)},
        )
    amount = as_amount(requested) if requested is not None else basis.available
    minimum = as_amount((await get_runtime_config(session)).invoice_min_amount)
    if amount > basis.available:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="billing.invoiceAmountExceeded",
            params={"available": money_label(basis.available)},
        )
    if amount <= 0 or amount < minimum:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="billing.invoiceAmountBelowMinimum",
            params={"min": money_label(minimum)},
        )
    return amount


def _check_kind(kind: str, title_type: str, ready: bool) -> None:
    if kind not in current_profile().invoice_kinds:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="billing.invoiceKindUnavailable")
    if kind == "special" and title_type != "company":
        raise AppError(ErrorCode.VALIDATION_ERROR, key="billing.invoiceSpecialNeedsCompany")
    if kind == "special" and not ready:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="billing.invoiceSpecialTitleIncomplete")


async def create_invoice(
    session: AsyncSession,
    user_id: int,
    body: InvoiceCreate,
    *,
    idempotency_key: str | None,
) -> tuple[Invoice, bool]:
    """Request an invoice, returning (invoice, created); a replay has created=False. With an
    e-invoice provider and automatic issue on, it goes to the provider in the same transaction."""
    fingerprint = request_fingerprint(
        user_id, body.kind, body.title_id, body.amount, body.email, body.remark
    )
    if idempotency_key:
        existing = await find_replay(
            session,
            Invoice,
            owner_col=Invoice.user_id,
            owner_id=user_id,
            key=idempotency_key,
            fingerprint=fingerprint,
        )
        if existing is not None:
            return existing, False
    title = await invoice_titles.get_title(session, user_id, body.title_id)
    _check_kind(body.kind, title.title_type, invoice_titles.special_ready(title))
    await wallet.lock_wallet(session, user_id)
    amount = await _checked_amount(session, user_id, body.amount)
    inv = Invoice(
        request_no=_request_no(),
        user_id=user_id,
        kind=body.kind,
        title_type=title.title_type,
        title=title.name,
        tax_id=title.tax_id,
        buyer_address=title.address,
        buyer_phone=title.phone,
        buyer_bank=title.bank_name,
        buyer_account=title.bank_account,
        email=body.email,
        remark=body.remark or None,
        amount=amount,
        title_id=title.id,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
    )
    result = await insert_idempotent(
        session,
        inv,
        model=Invoice,
        owner_col=Invoice.user_id,
        owner_id=user_id,
        key=idempotency_key,
        fingerprint=fingerprint,
    )
    if result is not inv:
        return result, False
    cfg = await get_runtime_config(session)
    if cfg.invoice_auto_issue and not provider_spec(cfg.invoice_provider).manual:
        invoice_dispatch.start_issue(session, inv, provider=cfg.invoice_provider, cfg=cfg)
    await session.commit()
    logger.info("invoice_requested", invoice_id=inv.id, user_id=user_id, amount=str(amount))
    return inv, True


async def _with_files(session: AsyncSession, rows: list[Invoice]) -> list[InvoiceOut]:
    files = await invoice_files.files_by_invoice(session, [r.id for r in rows])
    return [
        InvoiceOut.model_validate(r).model_copy(update={"files": files.get(r.id, [])}) for r in rows
    ]


async def list_my_invoices(
    session: AsyncSession, user_id: int, *, cursor: str | None = None, limit: int | None = None
) -> Page[InvoiceOut]:
    stmt = select(Invoice).where(Invoice.user_id == user_id).order_by(Invoice.id.desc())
    rows, next_cursor = await paginate_by_id(
        session, stmt, id_col=Invoice.id, cursor=cursor, limit=limit
    )
    return Page[InvoiceOut](items=await _with_files(session, rows), next_cursor=next_cursor)


async def _mine(session: AsyncSession, user_id: int, invoice_id: int, *, lock: bool) -> Invoice:
    stmt = select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    inv = (await session.execute(stmt)).scalar_one_or_none()
    if inv is None:
        raise not_found(key="billing.invoiceNotFound")
    return inv


async def get_my_invoice(session: AsyncSession, user_id: int, invoice_id: int) -> InvoiceOut:
    (out,) = await _with_files(session, [await _mine(session, user_id, invoice_id, lock=False)])
    return out


async def my_file(
    session: AsyncSession, user_id: int, invoice_id: int, file_id: int
) -> InvoiceFileContentOut:
    await _mine(session, user_id, invoice_id, lock=False)
    return await invoice_files.file_content(session, invoice_id, file_id)


async def cancel_invoice(session: AsyncSession, user_id: int, invoice_id: int) -> Invoice:
    """pending → cancelled; the amount is available again."""
    inv = await _mine(session, user_id, invoice_id, lock=True)
    if inv.status != "pending":
        raise conflict(key="billing.invoiceStateNotCancellable", params={"status": inv.status})
    inv.status = "cancelled"
    await session.commit()
    logger.info("invoice_cancelled", invoice_id=inv.id)
    return inv


async def request_reverse(
    session: AsyncSession, user_id: int, invoice_id: int, body: InvoiceReverseRequest
) -> Invoice:
    """issued → reversing, waiting for finance; the amount stays invoiced until reversed."""
    inv = await _mine(session, user_id, invoice_id, lock=True)
    if inv.status != "issued":
        raise conflict(key="billing.invoiceStateNotReversible", params={"status": inv.status})
    inv.status = "reversing"
    inv.reverse_code = body.reason
    inv.reverse_reason = body.note or None
    inv.red_confirmation_no = body.red_confirmation_no or None
    inv.reverse_requested_at = now_utc()
    inv.reverse_comment = None
    inv.last_error = None
    await session.commit()
    logger.info("invoice_reverse_requested", invoice_id=inv.id, reason=body.reason)
    return inv


def admin_invoices_query(
    *,
    status: str | None = None,
    kind: str | None = None,
    user_id: int | None = None,
    q: str | None = None,
) -> Select[Invoice]:
    """Admin invoice filters (shared by list and CSV): status / kind / user exact, q = request
    number, invoice number or red invoice number (prefix)."""
    stmt = select(Invoice)
    if status:
        stmt = stmt.where(Invoice.status == status)
    if kind:
        stmt = stmt.where(Invoice.kind == kind)
    if user_id is not None:
        stmt = stmt.where(Invoice.user_id == user_id)
    if q:
        pattern = f"{like_escape(q)}%"
        stmt = stmt.where(
            or_(
                Invoice.request_no.like(pattern, escape="\\"),
                Invoice.invoice_number.like(pattern, escape="\\"),
                Invoice.red_invoice_number.like(pattern, escape="\\"),
            )
        )
    return stmt


async def admin_out(session: AsyncSession, rows: list[Invoice]) -> list[AdminInvoiceOut]:
    files = await invoice_files.files_by_invoice(session, [r.id for r in rows])
    return [
        AdminInvoiceOut.model_validate(r).model_copy(update={"files": files.get(r.id, [])})
        for r in rows
    ]


async def admin_list_invoices(
    session: AsyncSession,
    *,
    status: str | None = None,
    kind: str | None = None,
    user_id: int | None = None,
    q: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> Page[AdminInvoiceOut]:
    stmt = admin_invoices_query(status=status, kind=kind, user_id=user_id, q=q).order_by(
        Invoice.id.desc()
    )
    rows, next_cursor = await paginate_by_id(
        session, stmt, id_col=Invoice.id, cursor=cursor, limit=limit
    )
    return Page[AdminInvoiceOut](items=await admin_out(session, rows), next_cursor=next_cursor)


async def admin_invoice_detail(session: AsyncSession, invoice_id: int) -> AdminInvoiceDetailOut:
    inv = await session.get(Invoice, invoice_id)
    if inv is None:
        raise not_found(key="billing.invoiceNotFound")
    (out,) = await admin_out(session, [inv])
    return AdminInvoiceDetailOut(invoice=out, summary=await summary(session, inv.user_id))


async def _lock_for_issue(session: AsyncSession, invoice_id: int) -> Invoice:
    """Wallet → invoice locks; refused unless pending and still within the user's basis."""
    inv = await session.get(Invoice, invoice_id)
    if inv is None:
        raise not_found(key="billing.invoiceNotFound")
    await wallet.lock_wallet(session, inv.user_id)
    inv = await get_for_update_or_404(session, Invoice, invoice_id, key="billing.invoiceNotFound")
    if inv.status != "pending":
        raise conflict(key="billing.invoiceStateNotIssuable", params={"status": inv.status})
    basis = await invoice_basis.basis_of(session, inv.user_id)
    if basis.shortfall > 0:
        raise conflict(
            key="billing.invoiceExceedsBasis",
            params={"shortfall": money_label(basis.shortfall)},
        )
    return inv


async def issue_manual(
    session: AsyncSession,
    invoice_id: int,
    *,
    invoice_number: str,
    issued_at: datetime | None,
    operator_id: int,
) -> Invoice:
    """Record an invoice finance issued in the tax system; the user is notified."""
    inv = await _lock_for_issue(session, invoice_id)
    invoice_dispatch.stamp_tax(inv, await get_runtime_config(session))
    inv.status = "issued"
    inv.provider = MANUAL
    inv.invoice_number = invoice_number
    inv.issued_at = issued_at or now_utc()
    inv.issued_by = operator_id
    inv.last_error = None
    await invoice_notices.issued(session, inv)
    await session.commit()
    logger.info("invoice_issued", invoice_id=inv.id, provider=MANUAL)
    return inv


async def send_to_provider(session: AsyncSession, invoice_id: int, *, operator_id: int) -> Invoice:
    """Hand a pending invoice to the configured e-invoice provider."""
    cfg = await get_runtime_config(session)
    if provider_spec(cfg.invoice_provider).manual:
        raise conflict(key="billing.invoiceProviderManual")
    inv = await _lock_for_issue(session, invoice_id)
    inv.issued_by = operator_id
    invoice_dispatch.start_issue(session, inv, provider=cfg.invoice_provider, cfg=cfg)
    await session.commit()
    logger.info("invoice_sent", invoice_id=inv.id, provider=cfg.invoice_provider)
    return inv


async def reject_invoice(
    session: AsyncSession, invoice_id: int, *, reason: str, operator_id: int
) -> Invoice:
    inv = await get_for_update_or_404(session, Invoice, invoice_id, key="billing.invoiceNotFound")
    if inv.status != "pending":
        raise conflict(key="billing.invoiceStateNotRejectable", params={"status": inv.status})
    inv.status = "rejected"
    inv.reject_reason = reason
    await invoice_notices.rejected(session, inv)
    await session.commit()
    logger.info("invoice_rejected", invoice_id=inv.id, operator_id=operator_id)
    return inv


async def reverse_invoice(
    session: AsyncSession,
    invoice_id: int,
    *,
    reason: str,
    red_invoice_number: str | None,
    operator_id: int,
) -> Invoice:
    """Red-flush an issued invoice, or carry out a user's request: with a red invoice number it
    is recorded as done; without one the invoice's provider is asked."""
    inv = await get_for_update_or_404(session, Invoice, invoice_id, key="billing.invoiceNotFound")
    if inv.status not in ("issued", "reversing") or inv.provider_pending:
        raise conflict(key="billing.invoiceStateNotReversible", params={"status": inv.status})
    if inv.status == "issued":
        inv.reverse_code = "other"
        inv.reverse_requested_at = now_utc()
    inv.reverse_comment = reason
    inv.reversed_by = operator_id
    if red_invoice_number:
        inv.status = "reversed"
        inv.red_invoice_number = red_invoice_number
        inv.reversed_at = now_utc()
        inv.last_error = None
        await invoice_notices.reversed_(session, inv)
    elif inv.provider is None or provider_spec(inv.provider).manual:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="billing.invoiceRedNumberRequired")
    else:
        invoice_dispatch.start_reverse(session, inv)
    await session.commit()
    logger.info("invoice_reverse", invoice_id=inv.id, status=inv.status)
    return inv


async def decline_reverse(
    session: AsyncSession, invoice_id: int, *, reason: str, operator_id: int
) -> Invoice:
    """reversing (not with the provider) → issued; the user is told why."""
    inv = await get_for_update_or_404(session, Invoice, invoice_id, key="billing.invoiceNotFound")
    if inv.status != "reversing" or inv.provider_pending:
        raise conflict(key="billing.invoiceStateNotReversing", params={"status": inv.status})
    inv.status = "issued"
    inv.reverse_comment = reason
    inv.last_error = None
    await invoice_notices.reverse_declined(session, inv, seq=inv.attempts)
    inv.attempts += 1
    await session.commit()
    logger.info("invoice_reverse_declined", invoice_id=inv.id, operator_id=operator_id)
    return inv


_FILE_ROLE_STATUSES = {
    "blue": ("issued", "reversing", "reversed"),
    "red": ("reversed",),
}


async def upload_file(
    session: AsyncSession, invoice_id: int, body: InvoiceFileUpload, *, operator_id: int
) -> Invoice:
    """Attach a layout file: the invoice's once issued, the red-flush's once reversed."""
    content = invoice_files.decode_upload(body.content_base64, body.format)
    inv = await get_for_update_or_404(session, Invoice, invoice_id, key="billing.invoiceNotFound")
    if inv.status not in _FILE_ROLE_STATUSES[body.role]:
        raise conflict(key="billing.invoiceFileNotAllowed", params={"status": inv.status})
    await invoice_files.store_file(
        session,
        invoice_id=inv.id,
        role=body.role,
        fmt=body.format,
        filename=body.filename,
        content=content,
        uploaded_by=operator_id,
    )
    await session.commit()
    return inv


async def admin_file(session: AsyncSession, invoice_id: int, file_id: int) -> InvoiceFileContentOut:
    return await invoice_files.file_content(session, invoice_id, file_id)


async def delete_file(session: AsyncSession, invoice_id: int, file_id: int) -> None:
    await invoice_files.delete_file(session, invoice_id, file_id)


async def admin_invoice(session: AsyncSession, invoice_id: int) -> AdminInvoiceOut:
    inv = await session.get(Invoice, invoice_id)
    if inv is None:
        raise not_found(key="billing.invoiceNotFound")
    await session.refresh(inv)
    (out,) = await admin_out(session, [inv])
    return out
