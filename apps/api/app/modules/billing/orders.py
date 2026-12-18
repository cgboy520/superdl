"""Orders: prepaid purchases (subscription and public IP periods), recorded in the transaction of
their debit, and the user's view of top-up orders. Pay-as-you-go use has bills, not orders."""

import secrets
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import conflict, not_found
from app.core.logging import get_logger
from app.core.money import as_amount, as_price
from app.core.pagination import Page, paginate_by_id
from app.core.timeutil import now_utc
from app.modules.billing.models import Order, Purchase, RefundRequest
from app.modules.billing.payment_channels import CHANNELS
from app.modules.billing.schemas import AdminPurchaseOut, PurchaseOut, RechargeListOut

logger = get_logger(__name__)

REF_SUBSCRIPTION = "subscription"
REF_PUBLIC_IP = "bill_public_ip"


def _order_no() -> str:
    return f"P{now_utc():%Y%m%d%H%M%S}{secrets.token_hex(4)}"


async def record_purchase(
    session: AsyncSession,
    *,
    user_id: int,
    kind: str,
    amount: Decimal,
    ref_type: str,
    ref_id: str,
    instance_id: int | None,
    instance_name: str | None,
    detail: dict[str, Any],
) -> None:
    """One order per prepaid row (UNIQUE(ref_type, ref_id), a repeat is a no-op); no commit."""
    await session.execute(
        pg_insert(Purchase)
        .values(
            order_no=_order_no(),
            user_id=user_id,
            kind=kind,
            amount=as_amount(amount),
            status="paid",
            ref_type=ref_type,
            ref_id=ref_id,
            instance_id=instance_id,
            instance_name=instance_name,
            detail=detail,
        )
        .on_conflict_do_nothing(index_elements=["ref_type", "ref_id"])
    )


def subscription_detail(
    *, period: str, period_count: int, unit_price: Decimal, expires_at: datetime
) -> dict[str, Any]:
    return {
        "period": period,
        "period_count": period_count,
        "unit_price": str(as_price(unit_price)),
        "expires_at": expires_at.isoformat(),
    }


async def mark_refunded(
    session: AsyncSession, *, ref_type: str, ref_id: str, amount: Decimal
) -> None:
    """The prepaid row was returned in full to the balance; no commit."""
    await session.execute(
        update(Purchase)
        .where(Purchase.ref_type == ref_type, Purchase.ref_id == ref_id)
        .values(status="refunded", refunded_amount=as_amount(amount), refunded_at=now_utc())
    )


async def list_purchases(
    session: AsyncSession, user_id: int, *, cursor: str | None = None, limit: int | None = None
) -> Page[PurchaseOut]:
    stmt = select(Purchase).where(Purchase.user_id == user_id).order_by(Purchase.id.desc())
    rows, next_cursor = await paginate_by_id(
        session, stmt, id_col=Purchase.id, cursor=cursor, limit=limit
    )
    return Page[PurchaseOut](
        items=[PurchaseOut.model_validate(r) for r in rows], next_cursor=next_cursor
    )


def admin_purchases_query(
    *,
    user_id: int | None = None,
    order_no: str | None = None,
    kind: str | None = None,
    day_range: tuple[datetime, datetime] | None = None,
) -> Select[Purchase]:
    stmt = select(Purchase)
    if user_id is not None:
        stmt = stmt.where(Purchase.user_id == user_id)
    if order_no:
        stmt = stmt.where(Purchase.order_no == order_no)
    if kind:
        stmt = stmt.where(Purchase.kind == kind)
    if day_range is not None:
        stmt = stmt.where(Purchase.created_at >= day_range[0], Purchase.created_at < day_range[1])
    return stmt


async def admin_list_purchases(
    session: AsyncSession,
    *,
    user_id: int | None = None,
    order_no: str | None = None,
    kind: str | None = None,
    day_range: tuple[datetime, datetime] | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> Page[AdminPurchaseOut]:
    stmt = admin_purchases_query(
        user_id=user_id, order_no=order_no, kind=kind, day_range=day_range
    ).order_by(Purchase.id.desc())
    rows, next_cursor = await paginate_by_id(
        session, stmt, id_col=Purchase.id, cursor=cursor, limit=limit
    )
    return Page[AdminPurchaseOut](
        items=[AdminPurchaseOut.model_validate(r) for r in rows], next_cursor=next_cursor
    )


async def _refunded_by_order(session: AsyncSession, order_nos: list[str]) -> dict[str, Decimal]:
    if not order_nos:
        return {}
    rows = await session.execute(
        select(RefundRequest.order_no, func.coalesce(func.sum(RefundRequest.amount), 0))
        .where(RefundRequest.order_no.in_(order_nos), RefundRequest.status == "paid")
        .group_by(RefundRequest.order_no)
    )
    return {order_no: Decimal(total) for order_no, total in rows.all()}


def _recharge_row(o: Order, refunded: Decimal) -> RechargeListOut:
    spec = CHANNELS.get(o.channel)
    return RechargeListOut(
        order_no=o.order_no,
        amount=o.amount,
        currency=o.currency,
        channel=o.channel,
        presentation=spec.presentation if spec is not None else "qr",
        status=o.status,
        refunded=as_amount(refunded),
        paid_at=o.paid_at,
        expires_at=o.expires_at,
        created_at=o.created_at,
    )


async def list_recharges(
    session: AsyncSession,
    user_id: int,
    *,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> Page[RechargeListOut]:
    stmt = select(Order).where(Order.user_id == user_id)
    if status:
        stmt = stmt.where(Order.status == status)
    rows, next_cursor = await paginate_by_id(
        session, stmt.order_by(Order.id.desc()), id_col=Order.id, cursor=cursor, limit=limit
    )
    refunded = await _refunded_by_order(session, [r.order_no for r in rows])
    return Page[RechargeListOut](
        items=[_recharge_row(r, refunded.get(r.order_no, Decimal("0"))) for r in rows],
        next_cursor=next_cursor,
    )


async def close_recharge(session: AsyncSession, user_id: int, order_no: str) -> RechargeListOut:
    """Close an unpaid top-up; a payment the channel still reports later is credited as for any
    closed order."""
    order = (
        await session.execute(
            select(Order)
            .where(Order.order_no == order_no, Order.user_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if order is None:
        raise not_found(key="billing.orderNotFound")
    if order.status != "pending":
        raise conflict(key="billing.orderNotPending", params={"status": order.status})
    order.status = "closed"
    await session.commit()
    logger.info("recharge_closed_by_user", order_no=order_no)
    return _recharge_row(order, Decimal("0"))
