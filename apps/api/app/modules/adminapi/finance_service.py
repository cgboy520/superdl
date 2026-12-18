"""Admin money actions: adjustments, channel reversal handling, adjustment list."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode, conflict, not_found
from app.core.idempotency import request_fingerprint
from app.core.logging import get_logger
from app.core.metrics import (
    PAYMENT_REVERSAL_RESOLVED_TOTAL,
)
from app.core.money import as_amount, money_label, money_str
from app.core.pagination import Page, paginate_by_id
from app.core.servercopy import copy as server_copy
from app.core.timeutil import now_utc
from app.modules.account import service as account_service
from app.modules.adminapi.models import AdminAdjustment
from app.modules.adminapi.schemas import (
    AdjustmentOut,
)
from app.modules.billing import service as billing_service
from app.modules.notify import service as notify_service

logger = get_logger(__name__)

ADJUST_MAX_ABS = Decimal("100000.00")
NOTICE_ADJUSTMENT = "billing.adjustment"
#: Admin role the adjustment notice is addressed to.
NOTICE_AUDIENCE = "admin"


def adjustment_out(adj: AdminAdjustment) -> AdjustmentOut:
    return AdjustmentOut(
        id=adj.id,
        user_id=adj.user_id,
        amount=money_str(adj.amount),
        reason=adj.reason,
        created_by=adj.created_by,
        created_at=adj.created_at.isoformat(),
    )


async def _apply_adjustment(session: AsyncSession, adj: AdminAdjustment) -> None:
    """Move the balance under the wallet row lock and write the ledger row."""
    remark = server_copy("adminapi.adjust.remark", reason=adj.reason)
    if adj.amount > 0:
        await billing_service.credit(
            session,
            adj.user_id,
            adj.amount,
            type_="adjust",
            ref_type="adjustment",
            ref_id=str(adj.id),
            remark=remark,
        )
        return
    await billing_service.debit(
        session,
        adj.user_id,
        -adj.amount,
        type_="adjust",
        ref_type="adjustment",
        ref_id=str(adj.id),
        remark=remark,
        allow_negative=True,
    )


async def _adjustment_replay(
    session: AsyncSession, *, created_by: int, user_id: int, key: str | None, fingerprint: str
) -> AdminAdjustment | None:
    """The adjustment already made with this (initiator, tenant, key); different params → 409."""
    if not key:
        return None
    existing = (
        await session.execute(
            select(AdminAdjustment).where(
                AdminAdjustment.created_by == created_by,
                AdminAdjustment.user_id == user_id,
                AdminAdjustment.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None and existing.request_fingerprint != fingerprint:
        raise conflict(key="common.idempotencyKeyMismatch")
    return existing


async def create_adjustment(
    session: AsyncSession,
    *,
    user_id: int,
    amount,
    reason: str,
    created_by: int,
    created_by_name: str = "",
    idempotency_key: str | None = None,
    audit_writer: Callable[[AsyncSession, AdminAdjustment], Awaitable[None]] | None = None,
) -> tuple["AdminAdjustment", bool]:
    """Apply an adjustment at once, returning (adjustment, created); created=False = idempotent
    replay.

    The adjustment row, the wallet update, the ledger row, the notice to super admins and the
    optional audit row share one transaction. The idempotency key is scoped to (initiator,
    tenant, key); same key with different params → 409. A concurrent request with the same key
    loses the unique constraint, rolls back and returns the winner's adjustment.
    """
    amount = as_amount(Decimal(str(amount)))
    fingerprint = request_fingerprint(user_id, amount, reason)
    scope: dict[str, Any] = {
        "created_by": created_by,
        "user_id": user_id,
        "key": idempotency_key,
        "fingerprint": fingerprint,
    }
    existing = await _adjustment_replay(session, **scope)
    if existing is not None:
        return existing, False

    await account_service.get_user(session, user_id)
    if amount == 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="adminapi.adjustNotZero")
    if abs(amount) > ADJUST_MAX_ABS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="common.validation",
            detail={"field": "amount", "max_abs": money_str(ADJUST_MAX_ABS)},
        )
    adj = AdminAdjustment(
        user_id=user_id,
        amount=amount,
        reason=reason,
        created_by=created_by,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
    )
    session.add(adj)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        winner = await _adjustment_replay(session, **scope)
        if winner is None:
            raise
        return winner, False
    await _apply_adjustment(session, adj)
    await notify_service.admin_notice(
        session,
        NOTICE_ADJUSTMENT,
        severity="info",
        title=server_copy("adminapi.adjust_notice.title"),
        summary=server_copy(
            "adminapi.adjust_notice.content",
            admin=created_by_name or str(created_by),
            user_id=user_id,
            amount=money_label(amount),
            reason=reason,
        ),
        params={"user_id": user_id, "amount": money_str(amount), "created_by": created_by},
        dedup_key=f"adjustment:{adj.id}",
        target_kind="user",
        target_id=str(user_id),
        audience=NOTICE_AUDIENCE,
    )
    if audit_writer is not None:
        await audit_writer(session, adj)
    await session.commit()
    await session.refresh(adj)
    logger.info("adjustment_applied", adjustment_id=adj.id, user_id=user_id, amount=str(amount))
    return adj, True


async def resolve_reversal(
    session: AsyncSession,
    order_no: str,
    *,
    action: Literal["release", "chargeback"],
    reason: str,
    operator_id: int,
    audit_writer: Callable[[AsyncSession], Awaitable[None]] | None = None,
) -> None:
    """Write off a pending reversal under the order row lock; release unfreezes, chargeback
    unfreezes
    and debits the same amount (overdraft allowed).

    channel_reversed_at is kept; the write-off time and action are recorded and the optional
    audit_writer called in the same transaction before commit.
    """
    order = (
        await session.execute(
            select(billing_service.Order)
            .where(billing_service.Order.order_no == order_no)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if order is None:
        raise not_found(key="billing.orderNotFound")
    if not billing_service.reversal_pending(order):
        raise conflict(key="adminapi.reversalNotPending")
    await billing_service.release_freeze(session, order.user_id, order.amount)
    order.channel_reversal_resolved_at = now_utc()
    order.channel_reversal_action = action
    if action != "release":
        await billing_service.debit(
            session,
            order.user_id,
            order.amount,
            type_="adjust",
            ref_type="reversal",
            ref_id=order.order_no,
            remark=server_copy("adminapi.reversal.remark", reason=reason),
            allow_negative=True,
            allow_frozen=True,
        )
    if audit_writer is not None:
        await audit_writer(session)
    await session.commit()
    PAYMENT_REVERSAL_RESOLVED_TOTAL.labels(action=action).inc()
    logger.info(
        "reversal_resolved",
        order_no=order_no,
        action=action,
        operator_id=operator_id,
        amount=str(order.amount),
    )


async def list_adjustments(
    session: AsyncSession,
    *,
    user_id: int | None = None,
    day_range: tuple[datetime, datetime] | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> Page[AdjustmentOut]:
    """Adjustment list (cursor pagination, descending). user_id exact; day_range filters by
    created_at."""
    stmt = select(AdminAdjustment).order_by(AdminAdjustment.id.desc())
    if user_id is not None:
        stmt = stmt.where(AdminAdjustment.user_id == user_id)
    if day_range is not None:
        stmt = stmt.where(
            AdminAdjustment.created_at >= day_range[0], AdminAdjustment.created_at < day_range[1]
        )
    page_items, next_cursor = await paginate_by_id(
        session, stmt, id_col=AdminAdjustment.id, cursor=cursor, limit=limit
    )
    return Page[AdjustmentOut](
        items=[adjustment_out(r) for r in page_items], next_cursor=next_cursor
    )
