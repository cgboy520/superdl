"""What a user may invoice: consumed money paid in cash, less what is already invoiced.

basis = min(net consumption + net allocations out, net cash paid), floored at zero
- net consumption: consume postings − consumption reversals (refund credits: fault corrections,
  unstarted subscriptions)
- net allocations out: tenant balance moves out − moves in (a move counts for the payer, the
  recipient's received money offsets its own consumption)
- net cash paid: paid top-ups (a pending or charged-back channel reversal excluded) − refund
  requests pending, approved or paid
invoiced = invoices pending, issuing, issued or reversing; available = basis − invoiced; a negative
difference is a shortfall later consumption offsets first. Adjustments are neither consumption nor
cash. Callers that write against these figures hold the wallet row lock (`wallet.lock_wallet`).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.money import as_amount
from app.core.sqlutil import sum_decimal, total
from app.modules.billing.models import BalanceLedger, Invoice, Order, RefundRequest

ACTIVE_STATUSES = ("pending", "issuing", "issued", "reversing")
REFUND_WITHHELD_STATUSES = ("pending", "approved", "paid")
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class InvoiceBasis:
    consumed: Decimal
    allocated: Decimal
    paid: Decimal
    invoiced: Decimal

    @property
    def basis(self) -> Decimal:
        return max(ZERO, min(as_amount(self.consumed + self.allocated), self.paid))

    @property
    def available(self) -> Decimal:
        return max(ZERO, as_amount(self.basis - self.invoiced))

    @property
    def shortfall(self) -> Decimal:
        return max(ZERO, as_amount(self.invoiced - self.basis))

    @property
    def uninvoiced_cash(self) -> Decimal:
        """Cash not yet covered by an invoice: the cap of a top-up refund."""
        return max(ZERO, as_amount(self.paid - self.invoiced))


_CONSUMED = case(
    (BalanceLedger.type == "consume", -BalanceLedger.amount),
    ((BalanceLedger.type == "refund") & (BalanceLedger.amount > 0), -BalanceLedger.amount),
    else_=0,
)
_ALLOCATED = case(
    (BalanceLedger.type.in_(("transfer_out", "transfer_in")), -BalanceLedger.amount),
    else_=0,
)


async def _ledger_sums(session: AsyncSession, user_id: int) -> tuple[Decimal, Decimal]:
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(_CONSUMED), 0), func.coalesce(func.sum(_ALLOCATED), 0)
            ).where(BalanceLedger.user_id == user_id)
        )
    ).one()
    return as_amount(Decimal(row[0])), as_amount(Decimal(row[1]))


def counting_order(user_id: int):
    """Paid top-ups of the user that count as cash (no pending or charged-back reversal)."""
    return (
        Order.user_id == user_id,
        Order.status == "paid",
        or_(Order.channel_reversed_at.is_(None), Order.channel_reversal_action == "release"),
    )


async def cash_paid(session: AsyncSession, user_id: int) -> Decimal:
    paid = await sum_decimal(session, select(total(Order.amount)).where(*counting_order(user_id)))
    refunded = await sum_decimal(
        session,
        select(total(RefundRequest.amount)).where(
            RefundRequest.user_id == user_id,
            RefundRequest.status.in_(REFUND_WITHHELD_STATUSES),
        ),
    )
    return as_amount(paid - refunded)


async def invoiced_total(session: AsyncSession, user_id: int) -> Decimal:
    return await sum_decimal(
        session,
        select(total(Invoice.amount)).where(
            Invoice.user_id == user_id, Invoice.status.in_(ACTIVE_STATUSES)
        ),
    )


async def basis_of(session: AsyncSession, user_id: int) -> InvoiceBasis:
    consumed, allocated = await _ledger_sums(session, user_id)
    return InvoiceBasis(
        consumed=consumed,
        allocated=allocated,
        paid=await cash_paid(session, user_id),
        invoiced=await invoiced_total(session, user_id),
    )


async def monthly_consumption(
    session: AsyncSession, user_id: int, *, since: datetime
) -> list[tuple[str, Decimal]]:
    """Net consumption per billing-zone month (YYYY-MM) from `since`, newest first."""
    month = func.to_char(
        func.timezone(get_settings().billing_timezone, BalanceLedger.created_at), "YYYY-MM"
    )
    rows = (
        await session.execute(
            select(month, func.coalesce(func.sum(_CONSUMED), 0))
            .where(BalanceLedger.user_id == user_id, BalanceLedger.created_at >= since)
            .group_by(month)
            .order_by(month.desc())
        )
    ).all()
    return [(m, as_amount(Decimal(v))) for m, v in rows if Decimal(v) != 0]
