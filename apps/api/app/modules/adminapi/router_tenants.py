"""Admin routes (tenant management / quota overrides / account deletion)."""

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import mark_audited_read, set_audit_target
from app.core.csvexport import CSV_RESPONSES, csv_response
from app.core.db import DbSession
from app.core.errors import AppError
from app.core.handles import mask_handle
from app.core.metrics import PII_REVEAL_ROWS_TOTAL
from app.core.money import as_amount, money_str
from app.core.pagination import Page
from app.core.params import Cursor, Limit, TzOffset
from app.core.servercopy import copy as server_copy
from app.core.timeutil import now_utc
from app.modules.account import deletion as account_deletion, service as account_service
from app.modules.account.schemas import (
    AdminDeletionReject,
    AdminDeletionRequestOut,
)
from app.modules.adminapi import auth_service, overview
from app.modules.adminapi.deps import CurrentAdmin, require_roles
from app.modules.adminapi.models import AdminUser
from app.modules.adminapi.patrol import notify_deletion_rejected
from app.modules.adminapi.router_shared import ExportLang, note_detail, operator_names
from app.modules.adminapi.schemas import (
    AdjustContextOut,
    NoteBody,
    TenantOut,
    TenantQuotaOut,
    TenantQuotaUpdate,
    TenantRealNameOut,
    TenantRealNameUpdate,
    TenantStatusOut,
)
from app.modules.billing import service as billing_service
from app.modules.billing.schemas import (
    BillHourlyOut,
    LedgerEntryOut,
)
from app.modules.notify import service as notify_service
from app.modules.orchestrator import (
    queries as orchestrator_queries,
    transitions as orchestrator_transitions,
)
from app.modules.orgs import service as orgs_service

router = APIRouter(tags=["admin"])


class TenantFreezeRequest(NoteBody):
    pass


@router.get("/tenants", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_list_tenants(
    session: DbSession,
    request: Request,
    admin: CurrentAdmin,
    q: str | None = None,
    status: str | None = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
    order: Literal["asc", "desc"] = "desc",
    reveal: bool = False,
) -> Page[TenantOut]:
    """Tenants (cursor paged). q = email (exact when it contains `@`, prefix otherwise), E.164
    phone (exact with `+`, suffix for bare digits); bare digits also hit the tenant id exactly and
    are pinned first on the first page. Handles are masked.
    order = id ascending / descending; aggregate columns are assembled per page, no sorting.
    The verified name is masked by default; reveal=true returns it in full (not for readonly) and
    writes one audit row with the row count.
    """
    if reveal:
        auth_service.ensure_reveal_allowed(role=admin.role)
    page = await account_service.admin_list_users(
        session, q=q, status=status, cursor=cursor, limit=limit, order=order
    )
    users = list(page.items)
    q_digits = (q or "").strip()
    if cursor is None and q_digits.isdigit() and len(q_digits) <= 9:
        by_id = None
        try:
            by_id = await account_service.get_user(session, int(q_digits))
        except AppError:
            by_id = None
        if (
            by_id is not None
            and (not status or by_id.status == status)
            and all(u.id != by_id.id for u in users)
        ):
            users.insert(0, by_id)
    page_user_ids = [u.id for u in users]
    balances = await billing_service.balances_by_user(session, page_user_ids)
    consumed = await billing_service.consumed_by_user(session, page_user_ids)
    stats = await orchestrator_queries.instance_disk_stats_by_user(session, page_user_ids)
    orgs = await orgs_service.orgs_of_users(session, page_user_ids)
    mask_realname = not reveal
    realname_hits = 0
    out = []
    for u in users:
        st = stats.get(u.id, {"instances": 0, "disk_gb": 0})
        kyc_status, kyc_name = account_service.realname_view(u, masked=mask_realname)
        if not mask_realname and u.kyc_name:
            realname_hits += 1
        out.append(
            TenantOut(
                id=u.id,
                email_masked=mask_handle(u.email) if u.email else None,
                phone_masked=mask_handle(u.phone) if u.phone else None,
                username=u.username,
                status=u.status,
                balance=money_str(as_amount(balances.get(u.id, 0))),
                total_consumed=money_str(as_amount(consumed.get(u.id, 0))),
                instances=st["instances"],
                disk_gb=st["disk_gb"],
                created_at=u.created_at.isoformat(),
                kyc_status=kyc_status,
                kyc_name=kyc_name,
                kyc_identity_masked=u.kyc_identity_masked,
                kyc_provider=u.kyc_provider,
                kyc_verified_at=u.kyc_verified_at.isoformat() if u.kyc_verified_at else None,
                org=orgs.get(u.id),
            )
        )
    if realname_hits:
        PII_REVEAL_ROWS_TOTAL.labels(kind="tenant_realname").inc(realname_hits)
        mark_audited_read(request, "tenant-realname:reveal", detail={"rows": realname_hits})
    return Page[TenantOut](items=out, next_cursor=page.next_cursor)


@router.get("/tenants/{user_id}/ledger", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_tenant_ledger(
    user_id: int,
    session: DbSession,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[LedgerEntryOut]:
    """Tenant ledger drill-down. Same implementation and cursor semantics as the user side."""
    return await billing_service.ledger_page(session, user_id, cursor=cursor, limit=limit)


@router.get(
    "/tenants/{user_id}/ledger/export",
    dependencies=[require_roles("ops", "finance", "readonly")],
    responses=CSV_RESPONSES,
)
async def admin_tenant_ledger_export(
    user_id: int,
    session: DbSession,
    tz_offset_minutes: int = TzOffset,
    lang: str = ExportLang,
) -> StreamingResponse:
    """Tenant ledger CSV (streamed): the same data source as the Ledger tab, hard row cap +
    truncation marker row."""
    return csv_response(
        billing_service.stream_ledger_csv(
            session, user_id, tz_offset_minutes=tz_offset_minutes, lang=lang
        ),
        f"superdl-tenant-{user_id}-ledger.csv",
    )


@router.get("/tenants/{user_id}/bills", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_tenant_bills(
    user_id: int,
    session: DbSession,
    instance_id: int | None = None,
    cursor: str | None = Cursor,
    limit: int | None = Limit,
) -> Page[BillHourlyOut]:
    """Tenant hourly bill drill-down (optionally filtered by instance)."""
    return await billing_service.hourly_bills_page(
        session, user_id, instance_id=instance_id, cursor=cursor, limit=limit
    )


async def _tenant_quota_out(session: AsyncSession, user_id: int) -> TenantQuotaOut:
    override = await account_service.get_quota_override(session, user_id)
    limits = await account_service.get_user_limits(session, user_id)
    names = await operator_names(session, [override.updated_by] if override else [])
    return TenantQuotaOut(
        user_id=user_id,
        max_gpus=override.max_gpus if override else None,
        max_instances=override.max_instances if override else None,
        max_disks=override.max_disks if override else None,
        effective_max_gpus=limits.max_gpus,
        effective_max_instances=limits.max_instances,
        effective_max_disks=limits.max_disks,
        note=override.note if override else None,
        updated_by=override.updated_by if override else None,
        updated_by_name=names.get(override.updated_by)
        if override and override.updated_by
        else None,
        updated_at=override.updated_at.isoformat() if override and override.updated_at else None,
    )


@router.get("/tenants/{user_id}/quota", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_get_tenant_quota(user_id: int, session: DbSession) -> TenantQuotaOut:
    """Quota overrides and effective values."""
    return await _tenant_quota_out(session, user_id)


@router.put("/tenants/{user_id}/quota", dependencies=[require_roles("ops")])
async def admin_set_tenant_quota(
    user_id: int, body: TenantQuotaUpdate, session: DbSession, request: Request, admin: CurrentAdmin
) -> TenantQuotaOut:
    """Write quota overrides (an empty number = that dimension follows the default chain; all empty
    = clear the override). The note is optional; the record keeps old and new values."""
    note = (body.note or "").strip()
    before = await account_service.get_quota_override(session, user_id)
    await account_service.set_quota_override(
        session,
        user_id,
        max_gpus=body.max_gpus,
        max_instances=body.max_instances,
        max_disks=body.max_disks,
        note=note,
        updated_by=admin.id,
    )
    await session.commit()
    set_audit_target(
        request,
        f"user:{user_id}",
        detail={
            **({"note": note} if note else {}),
            "before": (
                None
                if before is None
                else {
                    "max_gpus": before.max_gpus,
                    "max_instances": before.max_instances,
                    "max_disks": before.max_disks,
                }
            ),
            "after": {
                "max_gpus": body.max_gpus,
                "max_instances": body.max_instances,
                "max_disks": body.max_disks,
            },
        },
    )
    return await _tenant_quota_out(session, user_id)


@router.get(
    "/tenants/{user_id}/adjust-context", dependencies=[require_roles("ops", "finance", "readonly")]
)
async def admin_adjust_context(user_id: int, session: DbSession) -> AdjustContextOut:
    """Adjustment context (read-only): masked handles / current balance / last 3 ledger rows.
    Missing → 404."""
    return AdjustContextOut.model_validate(await overview.adjust_context(session, user_id))


@router.post("/tenants/{user_id}/freeze", dependencies=[require_roles("ops")])
async def admin_freeze_tenant(
    user_id: int, session: DbSession, request: Request, body: TenantFreezeRequest | None = None
) -> TenantStatusOut:
    user = await account_service.admin_set_user_status(session, user_id, "frozen")
    stopped = await orchestrator_transitions.stop_all_for_user(
        session, user_id, reason="tenant_frozen"
    )
    await session.commit()
    set_audit_target(
        request, f"user:{user_id}", detail=note_detail(body, instances_stopped=stopped)
    )
    return TenantStatusOut(id=user.id, status=user.status, instances_stopped=stopped)


@router.post("/tenants/{user_id}/unfreeze", dependencies=[require_roles("ops")])
async def admin_unfreeze_tenant(
    user_id: int, session: DbSession, request: Request, body: TenantFreezeRequest | None = None
) -> TenantStatusOut:
    user = await account_service.admin_set_user_status(session, user_id, "active")
    await notify_service.notify(
        session,
        user_id,
        type_="account",
        title=server_copy("adminapi.unfrozen.title"),
        content=server_copy("adminapi.unfrozen.content"),
        severity="info",
        dedup_key=f"unfrozen:{user_id}:{now_utc():%Y%m%d}",
    )
    await session.commit()
    set_audit_target(request, f"user:{user_id}", detail=note_detail(body))
    return TenantStatusOut(id=user.id, status=user.status)


async def _notify_real_name(session: AsyncSession, user_id: int, event: str) -> None:
    await notify_service.notify(
        session,
        user_id,
        type_="account",
        title=server_copy(f"adminapi.real_name_{event}.title"),
        content=server_copy(f"adminapi.real_name_{event}.content"),
        severity="info" if event == "set" else "warning",
    )


@router.put("/tenants/{user_id}/real-name", dependencies=[require_roles("ops")])
async def admin_set_tenant_real_name(
    user_id: int,
    body: TenantRealNameUpdate,
    session: DbSession,
    request: Request,
    admin: CurrentAdmin,
) -> TenantRealNameOut:
    """Record the user's identity as verified by hand, without the provider: the name and the
    identity number are validated as on the user's own form, the per-identity account limit
    applies, only the masked number and its digest are stored. The user is notified; the audit
    row carries the masked state before and after."""
    before = account_service.kyc_audit_view(await account_service.get_user(session, user_id))
    user = await account_service.admin_set_kyc(
        session,
        user_id,
        full_name=body.full_name,
        identity_number=body.identity_number,
        admin_id=admin.id,
    )
    await _notify_real_name(session, user_id, "set")
    await session.commit()
    set_audit_target(
        request,
        f"user:{user_id}",
        detail={"before": before, "after": account_service.kyc_audit_view(user)},
    )
    return TenantRealNameOut(user_id=user.id, **account_service.kyc_admin_view(user))


@router.delete("/tenants/{user_id}/real-name", dependencies=[require_roles("ops")])
async def admin_clear_tenant_real_name(
    user_id: int, session: DbSession, request: Request, admin: CurrentAdmin
) -> TenantRealNameOut:
    """Withdraw the user's verification: the account reads unverified again and the identity's
    account slot is freed. The user is notified."""
    before = account_service.kyc_audit_view(await account_service.get_user(session, user_id))
    user = await account_service.admin_clear_kyc(session, user_id, admin_id=admin.id)
    await _notify_real_name(session, user_id, "cleared")
    await session.commit()
    set_audit_target(
        request,
        f"user:{user_id}",
        detail={"before": before, "after": account_service.kyc_audit_view(user)},
    )
    return TenantRealNameOut(user_id=user.id, **account_service.kyc_admin_view(user))


@router.get("/deletion-requests", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_list_deletion_requests(
    session: DbSession, status: str | None = None
) -> list[AdminDeletionRequestOut]:
    """Deletion request list (fixed cap 200), each row with the leftover counts that decide it. A
    pending request is completed or rejected by the deletion patrol once its cooling-off ends."""
    return await account_deletion.admin_list_deletion_requests(session, status)


@router.post("/deletion-requests/{request_id}/reject")
async def admin_reject_deletion(
    request_id: int,
    body: AdminDeletionReject,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles(),
) -> AdminDeletionRequestOut:
    """Reject a deletion request (reason required, not bound by the cooling-off period); the user
    is told the reason."""
    req = await account_deletion.reject_deletion(
        session, request_id, admin_id=admin.id, note=body.note
    )
    await notify_deletion_rejected(session, req.user_id, body.note)
    await session.commit()
    set_audit_target(
        request,
        f"user:{req.user_id}",
        detail={"action": "account_deletion_reject", "request_id": req.id, "note": body.note},
    )
    return await account_deletion.admin_get_deletion_out(session, req.id)
