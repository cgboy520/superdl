from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from app.core.audit import set_audit_target
from app.core.config import get_settings
from app.core.csvexport import CSV_RESPONSES, csv_response
from app.core.db import DbSession
from app.core.http import mark_idempotent_replay
from app.core.money import as_amount
from app.core.pagination import Page
from app.core.params import Cursor, ExportLang, IdempotencyKey, Limit, TzOffset
from app.core.platform_config import get_runtime_config, recharge_presets_of
from app.core.ratelimit import check_rate_limit
from app.core.timeutil import billing_month_range, parse_local_date
from app.modules.account import service as account_service
from app.modules.account.deps import CurrentUser
from app.modules.billing import (
    export as billing_export,
    invoice_titles,
    invoices,
    orders,
    payment_service,
    refunds,
    wallet,
)
from app.modules.billing.schemas import (
    BillHourlyOut,
    BillSummaryOut,
    DailySummaryOut,
    InvoiceCreate,
    InvoiceFileContentOut,
    InvoiceOut,
    InvoiceReverseRequest,
    InvoiceSummaryOut,
    InvoiceTitleIn,
    InvoiceTitleOut,
    LedgerEntryOut,
    PoliciesOut,
    PurchaseOut,
    RechargeCreate,
    RechargeListOut,
    RechargeOut,
    RefundableOrderOut,
    RefundCreate,
    RefundOut,
    WalletOut,
)

router = APIRouter(tags=["billing"])


@router.get("/policies")
async def get_policies(session: DbSession) -> PoliciesOut:
    """Billing / reclamation policies. Public; env defaults + DB overrides, adjusted online in the
    admin console."""
    p = await get_runtime_config(session)
    cfg = p
    settings = get_settings()
    return PoliciesOut(
        disk_price_gb_month=p.disk_price_gb_month,
        disk_min_gb=p.disk_min_gb,
        disk_max_gb=p.disk_max_gb,
        disk_grace_days=p.disk_grace_days,
        disk_frozen_days=p.disk_frozen_days,
        freeze_grace_hours=p.freeze_grace_hours,
        period_discount_day=p.period_discount_day,
        period_discount_week=p.period_discount_week,
        period_discount_month=p.period_discount_month,
        period_discount_year=p.period_discount_year,
        period_expire_warn_days=p.period_expire_warn_days,
        spot_discount_pct=p.spot_discount_pct,
        spot_grace_seconds=p.spot_grace_seconds,
        real_name_enabled=cfg.real_name_enabled,
        real_name_required_for_recharge=cfg.real_name_required_for_recharge,
        currency=settings.platform_currency,
        billing_timezone=settings.billing_timezone,
        recharge_min=as_amount(p.recharge_min),
        recharge_max=as_amount(p.recharge_max),
        recharge_presets=[as_amount(v) for v in recharge_presets_of(p)],
        custom_image_max_count=p.max_custom_images_per_user,
        custom_image_max_total_gb=p.max_custom_image_gb_per_user,
        custom_image_max_upload_gb=p.custom_image_max_upload_gb,
    )


@router.get("/wallet")
async def get_wallet(user: CurrentUser, session: DbSession) -> WalletOut:
    w = await wallet.get_or_create_wallet(session, user.id)
    await session.commit()
    return WalletOut.model_validate(w)


@router.get("/wallet/ledger")
async def get_ledger(
    user: CurrentUser,
    session: DbSession,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[LedgerEntryOut]:
    return await wallet.ledger_page(session, user.id, cursor=cursor, limit=limit)


@router.get("/bills/hourly")
async def list_hourly_bills(
    user: CurrentUser,
    session: DbSession,
    instance_id: int | None = None,
    month: str | None = None,
    tz_offset_minutes: int = TzOffset,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[BillHourlyOut]:
    return await wallet.hourly_bills_page(
        session,
        user.id,
        instance_id=instance_id,
        month_range=billing_month_range(month, tz_offset_minutes=tz_offset_minutes)
        if month is not None
        else None,
        cursor=cursor,
        limit=limit,
    )


@router.get("/bills/summary")
async def bill_summary(
    user: CurrentUser, session: DbSession, month: str, tz_offset_minutes: int = TzOffset
) -> BillSummaryOut:
    """Monthly summary + cost attribution per instance. Window cut at the local month boundary."""
    start, end = billing_month_range(month, tz_offset_minutes=tz_offset_minutes)
    s = await wallet.consumption_summary(session, user.id, start, end)
    return BillSummaryOut(
        month=month, gpu_total=s.gpu_total, disk_total=s.disk_total, items=s.items
    )


@router.get("/bills/daily-summary")
async def bill_daily_summary(
    user: CurrentUser,
    session: DbSession,
    date: str,
    tz_offset_minutes: int = TzOffset,
) -> DailySummaryOut:
    """Today's consumption, local day boundary via tz_offset (default: the billing zone's current
    offset)."""
    start, end = parse_local_date(date, tz_offset_minutes)
    s = await wallet.consumption_summary(session, user.id, start, end)
    return DailySummaryOut(date=date, gpu_total=s.gpu_total, disk_total=s.disk_total, items=s.items)


@router.get(
    "/billing/export",
    responses=CSV_RESPONSES,
)
async def export_billing(
    user: CurrentUser,
    session: DbSession,
    dataset: Literal["hourly", "ledger"] = "hourly",
    month: str | None = None,
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
) -> StreamingResponse:
    """Billing CSV export (streamed). month applies to hourly only; hard row cap, when hit the file
    ends with the
    #SUPERDL_EXPORT_TRUNCATED# marker row."""
    if dataset == "hourly":
        stream = billing_export.stream_hourly_csv(
            session,
            user.id,
            month_range=billing_month_range(month, tz_offset_minutes=tz_offset_minutes)
            if month is not None
            else None,
            tz_offset_minutes=tz_offset_minutes,
            lang=lang,
        )
    else:
        stream = billing_export.stream_ledger_csv(
            session, user.id, tz_offset_minutes=tz_offset_minutes, lang=lang
        )
    return csv_response(stream, f"superdl-{dataset}-{month or 'all'}.csv")


@router.post("/wallet/recharges", status_code=201)
async def create_recharge(
    body: RechargeCreate,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> RechargeOut:
    await account_service.require_real_name_if_required(
        session, user, key="billing.realNameRequiredForRecharge"
    )
    await check_rate_limit(f"billing-recharge:{user.id}", max_attempts=10, window_seconds=3600.0)
    order, created = await payment_service.create_recharge(
        session, user.id, body.amount, body.channel, idempotency_key
    )
    if not created:
        mark_idempotent_replay(response)
    set_audit_target(request, f"order:{order.order_no}")
    return payment_service.to_recharge_out(order)


@router.get("/wallet/recharges/{order_no}")
async def get_recharge(order_no: str, user: CurrentUser, session: DbSession) -> RechargeOut:
    order = await payment_service.get_order(session, user.id, order_no)
    return payment_service.to_recharge_out(order)


@router.get("/wallet/refunds/eligible-orders")
async def list_refundable_orders(user: CurrentUser, session: DbSession) -> list[RefundableOrderOut]:
    """Refund form candidates: recent top-up orders each marked refundable or not (with a reason
    code)."""
    rows = await refunds.refundable_orders(session, user.id)
    return [RefundableOrderOut.model_validate(r) for r in rows]


@router.post("/wallet/refunds", status_code=201)
async def create_refund(
    body: RefundCreate,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> RefundOut:
    """Request a refund. An Idempotency-Key replay returns the existing request (200 +
    X-Idempotent-Replay);
    an active request on the same order is caught by the partial unique index."""
    await check_rate_limit(f"billing-refund:{user.id}", max_attempts=10, window_seconds=3600.0)
    req, created = await refunds.create_refund(
        session,
        user.id,
        order_no=body.order_no,
        amount=body.amount,
        reason=body.reason,
        idempotency_key=idempotency_key,
    )
    if not created:
        mark_idempotent_replay(response)
    set_audit_target(request, f"refund:{req.id}", detail={"refund_no": req.refund_no})
    return RefundOut.model_validate(req)


@router.get("/wallet/refunds")
async def list_my_refunds(
    user: CurrentUser,
    session: DbSession,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[RefundOut]:
    """The caller's refund requests (cursor pagination)."""
    return await refunds.list_my_refunds(session, user.id, cursor=cursor, limit=limit)


@router.get("/wallet/recharges")
async def list_recharges(
    user: CurrentUser,
    session: DbSession,
    status: Literal["pending", "paid", "closed", "failed"] | None = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[RechargeListOut]:
    """The caller's top-up orders, newest first, with the amount refunded from each."""
    return await orders.list_recharges(session, user.id, status=status, cursor=cursor, limit=limit)


@router.post("/wallet/recharges/{order_no}/close")
async def close_recharge(
    order_no: str, user: CurrentUser, session: DbSession, request: Request
) -> RechargeListOut:
    """Close an unpaid top-up order (pending only)."""
    set_audit_target(request, f"order:{order_no}")
    return await orders.close_recharge(session, user.id, order_no)


@router.get("/orders/purchases")
async def list_purchases(
    user: CurrentUser,
    session: DbSession,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[PurchaseOut]:
    """The caller's prepaid purchase orders (subscription and public IP periods), newest first."""
    return await orders.list_purchases(session, user.id, cursor=cursor, limit=limit)


@router.get("/billing/invoices/summary")
async def invoice_summary(user: CurrentUser, session: DbSession) -> InvoiceSummaryOut:
    """The invoiceable amount and its parts, the offered kinds and the monthly consumption."""
    return await invoices.summary(session, user.id)


@router.post("/billing/invoices", status_code=201)
async def create_invoice(
    body: InvoiceCreate,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> InvoiceOut:
    """Request an invoice from a saved title for consumed money (amount omitted = everything
    available). An Idempotency-Key replay returns the existing request (200 +
    X-Idempotent-Replay)."""
    await check_rate_limit(f"billing-invoice:{user.id}", max_attempts=20, window_seconds=3600.0)
    inv, created = await invoices.create_invoice(
        session, user.id, body, idempotency_key=idempotency_key
    )
    if not created:
        mark_idempotent_replay(response)
    set_audit_target(request, f"invoice:{inv.id}", detail={"request_no": inv.request_no})
    return await invoices.get_my_invoice(session, user.id, inv.id)


@router.get("/billing/invoices")
async def list_my_invoices(
    user: CurrentUser,
    session: DbSession,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[InvoiceOut]:
    """The caller's invoices (cursor pagination) with their layout files."""
    return await invoices.list_my_invoices(session, user.id, cursor=cursor, limit=limit)


@router.get("/billing/invoices/{invoice_id}")
async def get_my_invoice(invoice_id: int, user: CurrentUser, session: DbSession) -> InvoiceOut:
    return await invoices.get_my_invoice(session, user.id, invoice_id)


@router.post("/billing/invoices/{invoice_id}/cancel")
async def cancel_invoice(
    invoice_id: int, user: CurrentUser, session: DbSession, request: Request
) -> InvoiceOut:
    """Withdraw a request finance has not handled yet."""
    await invoices.cancel_invoice(session, user.id, invoice_id)
    set_audit_target(request, f"invoice:{invoice_id}")
    return await invoices.get_my_invoice(session, user.id, invoice_id)


@router.post("/billing/invoices/{invoice_id}/reverse")
async def request_invoice_reverse(
    invoice_id: int,
    body: InvoiceReverseRequest,
    user: CurrentUser,
    session: DbSession,
    request: Request,
) -> InvoiceOut:
    """Ask for an issued invoice to be red-flushed (to reissue it, or before a refund)."""
    await invoices.request_reverse(session, user.id, invoice_id, body)
    set_audit_target(request, f"invoice:{invoice_id}", detail={"reason": body.reason})
    return await invoices.get_my_invoice(session, user.id, invoice_id)


@router.get("/billing/invoices/{invoice_id}/files/{file_id}")
async def get_invoice_file(
    invoice_id: int, file_id: int, user: CurrentUser, session: DbSession
) -> InvoiceFileContentOut:
    """One layout file of the caller's invoice, base64-encoded."""
    return await invoices.my_file(session, user.id, invoice_id, file_id)


@router.get("/billing/invoice-titles")
async def list_invoice_titles(user: CurrentUser, session: DbSession) -> list[InvoiceTitleOut]:
    """Saved titles, the default first."""
    return await invoice_titles.list_titles(session, user.id)


@router.post("/billing/invoice-titles", status_code=201)
async def create_invoice_title(
    body: InvoiceTitleIn, user: CurrentUser, session: DbSession, request: Request
) -> InvoiceTitleOut:
    """Save a title; the first one becomes the default. At most 20 per user."""
    title = await invoice_titles.create_title(session, user.id, body)
    set_audit_target(request, f"invoice_title:{title.id}")
    return invoice_titles.title_out(title)


@router.put("/billing/invoice-titles/{title_id}")
async def update_invoice_title(
    title_id: int,
    body: InvoiceTitleIn,
    user: CurrentUser,
    session: DbSession,
    request: Request,
) -> InvoiceTitleOut:
    """Replace a title's fields; invoices already requested keep their copy."""
    title = await invoice_titles.update_title(session, user.id, title_id, body)
    set_audit_target(request, f"invoice_title:{title_id}")
    return invoice_titles.title_out(title)


@router.delete("/billing/invoice-titles/{title_id}", status_code=204)
async def delete_invoice_title(
    title_id: int, user: CurrentUser, session: DbSession, request: Request
) -> Response:
    """Delete a title; deleting the default makes the newest remaining one the default."""
    await invoice_titles.delete_title(session, user.id, title_id)
    set_audit_target(request, f"invoice_title:{title_id}")
    return Response(status_code=204)
