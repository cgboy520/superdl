"""Admin routes (reconciliation / alerts / adjustments / refunds / invoices / orders and purchases
/ revenue / backfill)."""

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import mark_audited_read, set_audit_target, write_audit_sync
from app.core.csvexport import CSV_RESPONSES, csv_response
from app.core.db import DbSession, get_sessionmaker
from app.core.handles import mask_handle
from app.core.http import mark_idempotent_replay
from app.core.metrics import PII_REVEAL_ROWS_TOTAL
from app.core.pagination import Page
from app.core.params import Cursor, IdempotencyKey, Limit, TzOffset
from app.core.ratelimit import check_rate_limit
from app.modules.account import service as account_service
from app.modules.adminapi import auth_service, export as admin_export, finance_service
from app.modules.adminapi.deps import CurrentAdmin, require_roles
from app.modules.adminapi.models import AdminAdjustment, AdminUser
from app.modules.adminapi.router_shared import (
    DayRange,
    ExportLang,
    day_suffix,
    operator_names,
    parse_day,
    with_operator_names,
)
from app.modules.adminapi.schemas import (
    AdjustmentOut,
    AdminAlertOut,
    AdminOrderOut,
    AlertBulkAck,
    AlertBulkAckOut,
    AlertGroupOut,
    AlertSummaryOut,
    OrderBackfillOut,
    OrderVerifyOut,
    PaymentAnomalyOut,
    ReasonBody,
    RevenueReportOut,
)
from app.modules.billing import service as billing_service
from app.modules.billing.schemas import (
    AdminInvoiceDetailOut,
    AdminInvoiceOut,
    AdminPurchaseOut,
    AdminRefundOut,
    AdminSettlementGapOut,
    InvoiceFileContentOut,
    InvoiceFileUpload,
    InvoiceIssue,
    InvoiceReject,
    InvoiceReverse,
    InvoiceReverseDecline,
    PurchaseKind,
    RefundCancel,
    RefundPayout,
    RefundReview,
    SettlementGapResolve,
)
from app.modules.metering import service as metering_service
from app.modules.metering.schemas import ReconciliationOut
from app.modules.notify import service as notify_service
from app.modules.notify.schemas import ALERT_CATALOG, journey_of

if TYPE_CHECKING:
    from app.modules.notify.models import AdminAlert

router = APIRouter(tags=["admin"])


@router.get("/reconciliation", dependencies=[require_roles("finance", "readonly")])
async def reconciliation(session: DbSession, day: str) -> ReconciliationOut:
    """Daily reconciliation: event billing vs metric estimate + diff % (> 2 % lists the divergent
    instances)."""
    day_start, _ = parse_day(day)
    report = await metering_service.reconciliation_report(session, day_start)
    return report


@router.get(
    "/reconciliation/export",
    dependencies=[require_roles("finance", "readonly")],
    responses=CSV_RESPONSES,
)
async def reconciliation_export(
    session: DbSession, day: str, lang: str = ExportLang
) -> StreamingResponse:
    """Daily reconciliation CSV: the same report as GET /reconciliation (total first + instances
    above the diff threshold)."""
    day_start, _ = parse_day(day)
    report = await metering_service.reconciliation_report(session, day_start)
    return csv_response(
        admin_export.stream_reconciliation_csv(report, lang=lang),
        f"superdl-reconciliation-{day}.csv",
    )


#: Username field → id field of the operators a refund names.
_REFUND_OPERATORS = {"review_by_name": "review_by", "payout_by_name": "payout_by"}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _alert_out(r: "AdminAlert", usernames: dict[int, str]) -> AdminAlertOut:
    return AdminAlertOut(
        id=r.id,
        source=r.source,  # type: ignore[arg-type]
        kind=r.kind,  # type: ignore[arg-type]
        rule=r.rule,
        known=r.rule in ALERT_CATALOG,
        journey=journey_of(r.rule),
        severity=r.severity,
        state=r.state,  # type: ignore[arg-type]
        title=r.title,
        summary=r.summary,
        labels=r.labels or {},
        params=r.params or {},
        runbook_url=r.runbook_url,
        target_kind=r.target_kind,
        target_id=r.target_id,
        first_seen_at=r.first_seen_at.isoformat(),
        last_fired_at=r.last_fired_at.isoformat(),
        last_seen_at=r.last_seen_at.isoformat(),
        resolved_at=_iso(r.resolved_at),
        resolved_reason=r.resolved_reason,
        occurrences=r.occurrences,
        acked_by=r.acked_by,
        acked_by_username=usernames.get(r.acked_by) if r.acked_by is not None else None,
        acked_at=_iso(r.acked_at),
    )


async def _ack_usernames(session: AsyncSession, rows: "list[AdminAlert]") -> dict[int, str]:
    """Acknowledger id → username."""
    return await operator_names(session, (r.acked_by for r in rows))


async def _refund_named(session: AsyncSession, refund: AdminRefundOut) -> AdminRefundOut:
    (named,) = await with_operator_names(session, [refund], **_REFUND_OPERATORS)
    return named


@router.get("/alerts", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_alerts(
    session: DbSession,
    admin: CurrentAdmin,
    state: Literal["open", "resolved", "all"] = "open",
    severity: Literal["critical", "warning", "info"] | None = None,
    rule: str | None = Query(default=None, max_length=128),
    source: Literal["alertmanager", "platform"] | None = None,
    acked: bool | None = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[AdminAlertOut]:
    """Alerts, newest first: one row per ongoing problem. state=open lists what is still firing or
    unacknowledged notices; resolved lists what recovered, expired or was acknowledged."""
    page = await notify_service.list_alerts(
        session,
        role=admin.role,
        state=state,
        severity=severity,
        rule=rule,
        source=source,
        acked=acked,
        cursor=cursor,
        limit=limit,
    )
    usernames = await _ack_usernames(session, page.items)
    return Page[AdminAlertOut](
        items=[_alert_out(r, usernames) for r in page.items], next_cursor=page.next_cursor
    )


@router.get("/alerts/groups", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_alert_groups(session: DbSession, admin: CurrentAdmin) -> list[AlertGroupOut]:
    """Open alerts folded by rule and severity, most severe first."""
    return [
        AlertGroupOut(
            rule=g["rule"],
            known=g["rule"] in ALERT_CATALOG,
            journey=journey_of(g["rule"]),
            severity=g["severity"],
            open=g["open"],
            unacked=g["unacked"],
            first_seen_at=g["first_seen_at"].isoformat(),
            last_seen_at=g["last_seen_at"].isoformat(),
        )
        for g in await notify_service.alert_groups(session, role=admin.role)
    ]


@router.get("/alerts/summary", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_alerts_summary(session: DbSession, admin: CurrentAdmin) -> AlertSummaryOut:
    """Open and unacknowledged alert counts by severity (top-bar badge, overview)."""
    return AlertSummaryOut.model_validate(
        await notify_service.alert_summary(session, role=admin.role)
    )


@router.post("/alerts/ack", dependencies=[require_roles("ops")])
async def admin_ack_alerts(
    body: AlertBulkAck, admin: CurrentAdmin, session: DbSession, request: Request
) -> AlertBulkAckOut:
    """Acknowledge every open alert of a rule, or the listed alerts."""
    acked = await notify_service.ack_alerts(
        session,
        acked_by=admin.id,
        role=admin.role,
        rule=body.rule,
        severity=body.severity,
        ids=body.ids,
    )
    target = f"alert_rule:{body.rule}" if body.rule else "alerts"
    set_audit_target(request, target, detail={"acked": acked})
    return AlertBulkAckOut(acked=acked)


@router.post("/alerts/{alert_id}/ack", dependencies=[require_roles("ops")])
async def admin_ack_alert(
    alert_id: int, admin: CurrentAdmin, session: DbSession, request: Request
) -> AdminAlertOut:
    """Acknowledge an alert: records who and when; a platform notice closes with it. Repeating →
    409."""
    row = await notify_service.ack_alert(session, alert_id, acked_by=admin.id, role=admin.role)
    set_audit_target(request, f"alert:{alert_id}")
    usernames = await _ack_usernames(session, [row])
    return _alert_out(row, usernames)


class AdjustmentCreate(BaseModel):
    user_id: int
    amount: str = Field(pattern=r"^-?(0|[1-9]\d{0,11})(\.\d{1,2})?$")
    reason: str = Field(min_length=2, max_length=256)


class ReversalResolve(BaseModel):
    """Channel reversal write-off: release = noise, unfreeze (the order regains refund eligibility);
    chargeback = confirmed reversal, unfreeze + debit the same amount."""

    action: Literal["release", "chargeback"]
    reason: str = Field(min_length=2, max_length=256)


@router.get("/adjustments", dependencies=[require_roles("finance", "readonly")])
async def admin_list_adjustments(
    session: DbSession,
    user_id: int | None = None,
    day_range: DayRange = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[AdjustmentOut]:
    """Adjustment list (cursor pagination, descending). user_id exact filter; day=YYYY-MM-DD
    filters by the day it was made."""
    page = await finance_service.list_adjustments(
        session,
        user_id=user_id,
        day_range=day_range,
        cursor=cursor,
        limit=limit,
    )
    page.items = await with_operator_names(session, page.items, created_by_name="created_by")
    return page


@router.get(
    "/adjustments/export",
    dependencies=[require_roles("finance", "readonly")],
    responses=CSV_RESPONSES,
)
async def admin_adjustments_export(
    session: DbSession,
    user_id: int | None = None,
    day_range: DayRange = None,
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
) -> StreamingResponse:
    """Adjustment CSV (streamed): the same filters as GET /adjustments; hard row cap + truncation
    marker row."""
    return csv_response(
        admin_export.stream_adjustments_csv(
            session,
            user_id=user_id,
            day_range=day_range,
            tz_offset_minutes=tz_offset_minutes,
            lang=lang,
        ),
        f"superdl-adjustments-{day_suffix(day_range)}.csv",
    )


@router.post("/adjustments", status_code=201)
async def admin_create_adjustment(
    body: AdjustmentCreate,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
    admin: AdminUser = require_roles("finance"),
) -> AdjustmentOut:
    """Adjust a balance; it takes effect at once. The ledger row, the notice to super admins and
    the audit row share the transaction (write_audit_sync). An Idempotency-Key replay returns the
    adjustment already made (X-Idempotent-Replay)."""
    await check_rate_limit(f"admin-adjust:{admin.id}", max_attempts=20, window_seconds=3600.0)
    detail: dict[str, Any] = {"amount": body.amount, "reason": body.reason}
    set_audit_target(request, f"user:{body.user_id}", detail=detail)

    async def audit(s: AsyncSession, made: AdminAdjustment) -> None:
        detail["adjustment_id"] = made.id
        await write_audit_sync(request, s)

    adj, created = await finance_service.create_adjustment(
        session,
        user_id=body.user_id,
        amount=body.amount,
        reason=body.reason,
        created_by=admin.id,
        created_by_name=admin.username,
        idempotency_key=idempotency_key,
        audit_writer=audit,
    )
    if not created:
        mark_idempotent_replay(response)
    (made,) = await with_operator_names(
        session, [finance_service.adjustment_out(adj)], created_by_name="created_by"
    )
    return made


@router.post("/finance/reversals/{order_no}/resolve", status_code=200)
async def admin_resolve_reversal(
    order_no: str,
    body: ReversalResolve,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> dict[str, str]:
    """Write off a channel reversal (channel_reversed bucket): unfreeze, or unfreeze + debit the
    same
    amount; audit row and write-off in one transaction."""
    set_audit_target(
        request, f"reversal:{order_no}", detail={"action": body.action, "reason": body.reason}
    )
    await finance_service.resolve_reversal(
        session,
        order_no,
        action=body.action,
        reason=body.reason,
        operator_id=admin.id,
        audit_writer=lambda s: write_audit_sync(request, s),
    )
    return {"status": "resolved", "action": body.action}


@router.get("/refunds", dependencies=[require_roles("finance", "readonly")])
async def admin_list_refunds(
    session: DbSession,
    status: str | None = None,
    day_range: DayRange = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[AdminRefundOut]:
    """Refund list (cursor pagination, descending). day=YYYY-MM-DD filters by request time."""
    page = await billing_service.admin_list_refunds(
        session, status, day_range=day_range, cursor=cursor, limit=limit
    )
    page.items = await with_operator_names(session, page.items, **_REFUND_OPERATORS)
    return page


@router.get(
    "/refunds/export",
    dependencies=[require_roles("finance", "readonly")],
    responses=CSV_RESPONSES,
)
async def admin_refunds_export(
    session: DbSession,
    status: str | None = None,
    day_range: DayRange = None,
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
) -> StreamingResponse:
    """Refund CSV (streamed): the same filters as GET /refunds; hard row cap + truncation marker
    row.
    Must be registered before /refunds/{refund_id}."""
    return csv_response(
        billing_service.stream_admin_refunds_csv(
            session,
            status=status,
            day_range=day_range,
            tz_offset_minutes=tz_offset_minutes,
            lang=lang,
        ),
        f"superdl-refunds-{day_suffix(day_range)}.csv",
    )


@router.post("/refunds/{refund_id}/review")
async def admin_review_refund(
    refund_id: int,
    body: RefundReview,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminRefundOut:
    """Review (approve / reject both need a comment). Approval ≠ payout: only sets approved and
    waits
    for another finance admin to register the payout."""
    req = await billing_service.review_refund(
        session, refund_id, approve=body.approve, comment=body.comment, reviewer_id=admin.id
    )
    set_audit_target(
        request,
        f"refund:{req.id}",
        detail={"refund_no": req.refund_no, "approve": body.approve, "comment": body.comment},
    )
    return await _refund_named(session, await billing_service.admin_refund_out(session, req))


@router.post("/refunds/{refund_id}/payout")
async def admin_payout_refund(
    refund_id: int,
    body: RefundPayout,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
    admin: AdminUser = require_roles("finance"),
) -> AdminRefundOut:
    """Register the payout (the only money-out point): two people enforced (same person as the
    reviewer → 409); insufficient balance → 409.
    Audit row and payout in one transaction (write_audit_sync). Idempotency-Key: same key and params
    replay 200 + X-Idempotent-Replay,
    same key with different params → 409."""
    set_audit_target(
        request,
        f"refund:{refund_id}",
        detail={"channel": body.channel, "ref": body.ref},
    )
    req, replayed = await billing_service.payout_refund(
        session,
        refund_id,
        channel=body.channel,
        ref=body.ref,
        operator_id=admin.id,
        audit_writer=lambda s: write_audit_sync(request, s),
        idempotency_key=idempotency_key,
    )
    if replayed:
        mark_idempotent_replay(response)
    return await _refund_named(session, await billing_service.admin_refund_out(session, req))


@router.post("/refunds/{refund_id}/cancel", dependencies=[require_roles("finance")])
async def admin_cancel_refund(
    refund_id: int,
    body: RefundCancel,
    session: DbSession,
    request: Request,
) -> AdminRefundOut:
    """Cancel a refund request (pending/approved only). The wallet is untouched."""
    req = await billing_service.cancel_refund(session, refund_id)
    set_audit_target(
        request, f"refund:{req.id}", detail={"refund_no": req.refund_no, "reason": body.reason}
    )
    return await _refund_named(session, await billing_service.admin_refund_out(session, req))


InvoiceStatusQ = Literal[
    "pending", "issuing", "issued", "rejected", "cancelled", "reversing", "reversed"
]


def _masked(r: AdminInvoiceOut) -> AdminInvoiceOut:
    return r.model_copy(
        update={
            "title": account_service.mask_id_name(r.title),
            "email": mask_handle(r.email),
            "buyer_address": None,
            "buyer_phone": None,
            "buyer_bank": None,
            "buyer_account": None,
        }
    )


_INVOICE_OPERATORS = {"issued_by_name": "issued_by", "reversed_by_name": "reversed_by"}


async def _invoice_named(session: AsyncSession, invoice_id: int) -> AdminInvoiceOut:
    out = await billing_service.admin_invoice(session, invoice_id)
    (named,) = await with_operator_names(session, [out], **_INVOICE_OPERATORS)
    return named


@router.get("/invoices")
async def admin_list_invoices(
    session: DbSession,
    request: Request,
    status: InvoiceStatusQ | None = None,
    kind: Literal["ordinary", "special"] | None = None,
    user_id: int | None = None,
    q: str | None = Query(default=None, max_length=64),
    reveal: bool = False,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
    admin: AdminUser = require_roles("finance"),
) -> Page[AdminInvoiceOut]:
    """Invoices, newest first (cursor pagination). status / kind / user exact, q = request,
    invoice or red invoice number prefix.

    Title, email and buyer registration fields are masked by default; reveal=true returns them in
    plaintext and writes one audit row with the row count.
    """
    if reveal:
        auth_service.ensure_reveal_allowed(role=admin.role)
    page = await billing_service.admin_list_invoices(
        session, status=status, kind=kind, user_id=user_id, q=q, cursor=cursor, limit=limit
    )
    rows = await with_operator_names(session, page.items, **_INVOICE_OPERATORS)
    if not reveal:
        return Page[AdminInvoiceOut](items=[_masked(r) for r in rows], next_cursor=page.next_cursor)
    PII_REVEAL_ROWS_TOTAL.labels(kind="invoice_identity").inc(len(rows))
    mark_audited_read(
        request,
        "invoice-identity:reveal",
        detail={"rows": len(rows), "status": status, "q": q, "format": "json"},
    )
    return Page[AdminInvoiceOut](items=rows, next_cursor=page.next_cursor)


@router.get(
    "/invoices/export",
    responses=CSV_RESPONSES,
)
async def admin_invoices_export(
    session: DbSession,
    request: Request,
    status: InvoiceStatusQ | None = None,
    kind: Literal["ordinary", "special"] | None = None,
    user_id: int | None = None,
    q: str | None = Query(default=None, max_length=64),
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
    reveal: bool = False,
    admin: AdminUser = require_roles("finance"),
) -> StreamingResponse:
    """Invoice CSV (streamed): the same filters as GET /invoices; hard row cap + truncation marker
    row. Must be registered before /invoices/{invoice_id}. Masked by default, reveal=true exports
    plaintext; every export is audited.
    """
    if reveal:
        auth_service.ensure_reveal_allowed(role=admin.role)
    detail: dict[str, Any] = {"rows": 0, "reveal": reveal, "status": status, "format": "csv"}
    mark_audited_read(request, "invoice-identity:export", detail=detail)
    stream = billing_service.stream_admin_invoices_csv(
        session,
        status=status,
        kind=kind,
        user_id=user_id,
        q=q,
        tz_offset_minutes=tz_offset_minutes,
        lang=lang,
        reveal=reveal,
        row_counter=detail,
    )
    return csv_response(
        _count_revealed_rows(stream, detail) if reveal else stream,
        f"superdl-invoices-{status or 'all'}.csv",
    )


async def _count_revealed_rows(
    stream: AsyncIterator[str], detail: dict[str, Any]
) -> AsyncIterator[str]:
    """Plaintext export rows go into the metric (the number of rows actually sent)."""
    try:
        async for chunk in stream:
            yield chunk
    finally:
        PII_REVEAL_ROWS_TOTAL.labels(kind="invoice_identity").inc(detail["rows"])


@router.get("/invoices/{invoice_id}")
async def admin_get_invoice(
    invoice_id: int,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceDetailOut:
    """One invoice in plaintext (the buyer as it will be printed) with its owner's invoiceable
    amount; audited as a reveal of one row."""
    auth_service.ensure_reveal_allowed(role=admin.role)
    detail = await billing_service.admin_invoice_detail(session, invoice_id)
    (named,) = await with_operator_names(session, [detail.invoice], **_INVOICE_OPERATORS)
    PII_REVEAL_ROWS_TOTAL.labels(kind="invoice_identity").inc(1)
    mark_audited_read(request, f"invoice:{invoice_id}", detail={"rows": 1, "format": "json"})
    return detail.model_copy(update={"invoice": named})


@router.post("/invoices/{invoice_id}/issue")
async def admin_issue_invoice(
    invoice_id: int,
    body: InvoiceIssue,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceOut:
    """Record an invoice issued in the tax system (number, optional date); the user is notified.
    Refused while the owner's invoiced total exceeds what they may invoice."""
    inv = await billing_service.issue_invoice(
        session,
        invoice_id,
        invoice_number=body.invoice_number,
        issued_at=body.issued_at,
        operator_id=admin.id,
    )
    set_audit_target(
        request,
        f"invoice:{inv.id}",
        detail={"request_no": inv.request_no, "invoice_number": body.invoice_number},
    )
    return await _invoice_named(session, inv.id)


@router.post("/invoices/{invoice_id}/send")
async def admin_send_invoice(
    invoice_id: int,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceOut:
    """Hand a pending invoice to the configured e-invoice provider (409 while it is `manual`)."""
    inv = await billing_service.send_invoice_to_provider(session, invoice_id, operator_id=admin.id)
    set_audit_target(request, f"invoice:{inv.id}", detail={"request_no": inv.request_no})
    return await _invoice_named(session, inv.id)


@router.post("/invoices/{invoice_id}/reject")
async def admin_reject_invoice(
    invoice_id: int,
    body: InvoiceReject,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceOut:
    """Reject a pending request (reason required, sent to the user); the amount is available
    again."""
    inv = await billing_service.reject_invoice(
        session, invoice_id, reason=body.reason, operator_id=admin.id
    )
    set_audit_target(
        request, f"invoice:{inv.id}", detail={"request_no": inv.request_no, "reason": body.reason}
    )
    return await _invoice_named(session, inv.id)


@router.post("/invoices/{invoice_id}/reverse")
async def admin_reverse_invoice(
    invoice_id: int,
    body: InvoiceReverse,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceOut:
    """Red-flush an issued invoice or carry out the user's request: with `red_invoice_number` it is
    recorded as done, without one the invoice's e-invoice provider is asked."""
    inv = await billing_service.reverse_invoice(
        session,
        invoice_id,
        reason=body.reason,
        red_invoice_number=body.red_invoice_number,
        operator_id=admin.id,
    )
    set_audit_target(
        request,
        f"invoice:{inv.id}",
        detail={
            "request_no": inv.request_no,
            "reason": body.reason,
            "red_invoice_number": body.red_invoice_number,
        },
    )
    return await _invoice_named(session, inv.id)


@router.post("/invoices/{invoice_id}/reverse/decline")
async def admin_decline_invoice_reverse(
    invoice_id: int,
    body: InvoiceReverseDecline,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceOut:
    """Turn down a red-flush request (reason sent to the user); the invoice stays issued."""
    inv = await billing_service.decline_invoice_reverse(
        session, invoice_id, reason=body.reason, operator_id=admin.id
    )
    set_audit_target(
        request, f"invoice:{inv.id}", detail={"request_no": inv.request_no, "reason": body.reason}
    )
    return await _invoice_named(session, inv.id)


@router.post("/invoices/{invoice_id}/files")
async def admin_upload_invoice_file(
    invoice_id: int,
    body: InvoiceFileUpload,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminInvoiceOut:
    """Attach a layout file (base64, at most 700 KiB): the invoice's once issued, the red-flush's
    once reversed; the same role and format replaces the earlier file."""
    await billing_service.upload_invoice_file(session, invoice_id, body, operator_id=admin.id)
    set_audit_target(
        request,
        f"invoice:{invoice_id}",
        detail={"role": body.role, "format": body.format, "filename": body.filename},
    )
    return await _invoice_named(session, invoice_id)


@router.get("/invoices/{invoice_id}/files/{file_id}", dependencies=[require_roles("finance")])
async def admin_get_invoice_file(
    invoice_id: int, file_id: int, session: DbSession
) -> InvoiceFileContentOut:
    return await billing_service.admin_invoice_file(session, invoice_id, file_id)


@router.delete(
    "/invoices/{invoice_id}/files/{file_id}",
    status_code=204,
    dependencies=[require_roles("finance")],
)
async def admin_delete_invoice_file(
    invoice_id: int, file_id: int, session: DbSession, request: Request
) -> Response:
    await billing_service.delete_invoice_file(session, invoice_id, file_id)
    set_audit_target(request, f"invoice:{invoice_id}", detail={"file_id": file_id})
    return Response(status_code=204)


@router.get("/purchases", dependencies=[require_roles("finance", "readonly")])
async def admin_list_purchases(
    session: DbSession,
    user_id: int | None = None,
    order_no: str | None = Query(default=None, max_length=40),
    kind: PurchaseKind | None = None,
    day_range: DayRange = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[AdminPurchaseOut]:
    """Prepaid purchase orders, newest first (cursor pagination); day=YYYY-MM-DD filters by the
    billing-zone day ordered."""
    return await billing_service.admin_list_purchases(
        session,
        user_id=user_id,
        order_no=order_no,
        kind=kind,
        day_range=day_range,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/purchases/export",
    dependencies=[require_roles("finance", "readonly")],
    responses=CSV_RESPONSES,
)
async def admin_purchases_export(
    session: DbSession,
    user_id: int | None = None,
    order_no: str | None = Query(default=None, max_length=40),
    kind: PurchaseKind | None = None,
    day_range: DayRange = None,
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
) -> StreamingResponse:
    """Purchase order CSV (streamed): the same filters as GET /purchases; hard row cap +
    truncation marker row."""
    return csv_response(
        billing_service.stream_admin_purchases_csv(
            session,
            user_id=user_id,
            order_no=order_no,
            kind=kind,
            day_range=day_range,
            tz_offset_minutes=tz_offset_minutes,
            lang=lang,
        ),
        f"superdl-purchases-{day_suffix(day_range)}.csv",
    )


@router.get("/orders", dependencies=[require_roles("finance", "readonly")])
async def admin_list_orders(
    session: DbSession,
    status: str | None = None,
    order_no: str | None = None,
    user_id: int | None = None,
    day_range: DayRange = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[AdminOrderOut]:
    """Top-up order list (cursor pagination, descending). order_no exact; day=YYYY-MM-DD filters by
    order day (UTC)."""
    page = await billing_service.admin_list_orders(
        session,
        status,
        order_no=order_no,
        user_id=user_id,
        day_range=day_range,
        cursor=cursor,
        limit=limit,
    )
    return Page[AdminOrderOut](
        items=[
            AdminOrderOut(**billing_service.to_recharge_out(r).model_dump(), user_id=r.user_id)
            for r in page.items
        ],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/orders/export",
    dependencies=[require_roles("finance", "readonly")],
    responses=CSV_RESPONSES,
)
async def admin_orders_export(
    session: DbSession,
    status: str | None = None,
    order_no: str | None = None,
    user_id: int | None = None,
    day_range: DayRange = None,
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
) -> StreamingResponse:
    """Top-up order CSV (streamed): the same filters as GET /orders; hard row cap + truncation
    marker
    row."""
    return csv_response(
        billing_service.stream_admin_orders_csv(
            session,
            status=status,
            order_no=order_no,
            user_id=user_id,
            day_range=day_range,
            tz_offset_minutes=tz_offset_minutes,
            lang=lang,
        ),
        f"superdl-orders-{day_suffix(day_range)}.csv",
    )


@router.get("/reports/revenue", dependencies=[require_roles("ops", "finance", "readonly")])
async def revenue_report(session: DbSession, tz_offset_minutes: int = TzOffset) -> RevenueReportOut:
    """Today's / this month's consumption (absolute ledger consume) and new sign-ups. Local day
    boundary via tz_offset."""
    revenue = await billing_service.revenue_summary(session, tz_offset_minutes=tz_offset_minutes)
    signups = await account_service.signup_counts(session, tz_offset_minutes=tz_offset_minutes)
    return RevenueReportOut.model_validate({**revenue, **signups})


@router.get("/finance/anomalies", dependencies=[require_roles("finance", "readonly")])
async def admin_payment_anomalies(session: DbSession) -> list[PaymentAnomalyOut]:
    """Anomaly list: suspected lost callbacks / orders closed in the last 48 h / negative
    wallets."""
    rows = await billing_service.list_payment_anomalies(session)
    return [PaymentAnomalyOut.model_validate(r) for r in rows]


@router.post("/finance/orders/{order_no}/verify", dependencies=[require_roles("finance")])
async def admin_verify_order(order_no: str, session: DbSession, request: Request) -> OrderVerifyOut:
    """Verify the order status and amount with the channel (backfill precondition)."""
    result = await billing_service.verify_order(session, order_no)
    set_audit_target(
        request, f"order:{order_no}", detail={"channel_status": result["channel_status"]}
    )
    return OrderVerifyOut.model_validate(result)


class OrderBackfillRequest(ReasonBody):
    pass


@router.post("/finance/orders/{order_no}/backfill", dependencies=[require_roles("finance")])
async def admin_backfill_order(
    order_no: str,
    body: OrderBackfillRequest,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> OrderBackfillOut:
    """Manual backfill: credits only after a live channel check confirms paid with a matching
    amount.
    A replay with the same idempotency key returns the current state (X-Idempotent-Replay).
    Audit row and credit in one transaction (write_audit_sync)."""
    set_audit_target(request, f"order:{order_no}", detail={"reason": body.reason})
    order, replayed = await billing_service.backfill_order(
        session,
        order_no,
        idempotency_key=idempotency_key,
        audit_writer=lambda s: write_audit_sync(request, s),
    )
    if replayed:
        mark_idempotent_replay(response)
    return OrderBackfillOut(order_no=order.order_no, status=order.status)


@router.get("/finance/settlement-gaps", dependencies=[require_roles("finance", "readonly")])
async def admin_list_settlement_gaps(
    session: DbSession,
    kind: Literal["hourly", "daily_disk"] | None = None,
    reason: str | None = None,
    unresolved: bool = True,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[AdminSettlementGapOut]:
    """Gap list (cursor pagination, descending): unresolved only by default."""
    return await billing_service.admin_list_gaps(
        session, kind=kind, reason=reason, unresolved_only=unresolved, cursor=cursor, limit=limit
    )


@router.post("/finance/settlement-gaps/{gap_id}/replay")
async def admin_replay_settlement_gap(
    gap_id: int,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminSettlementGapOut:
    """Replay the idempotent posting primitive of the gap window (manual trigger): success writes
    resolved_at.
    grace_overlap gaps and vanished objects are 409 and go to manual write-off."""
    out = await billing_service.replay_gap(get_sessionmaker(), gap_id, operator_id=admin.id)
    set_audit_target(
        request,
        f"settlement_gap:{gap_id}",
        detail={"action": "replay", "kind": out.kind, "reason": out.reason},
    )
    return out


@router.post("/finance/settlement-gaps/{gap_id}/resolve")
async def admin_resolve_settlement_gap(
    gap_id: int,
    body: SettlementGapResolve,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles("finance"),
) -> AdminSettlementGapOut:
    """Manual write-off (no replay). A note is required."""
    gap = await billing_service.resolve_gap(session, gap_id, note=body.note, operator_id=admin.id)
    set_audit_target(
        request, f"settlement_gap:{gap_id}", detail={"action": "resolve", "note": body.note}
    )
    return AdminSettlementGapOut.model_validate(gap)
