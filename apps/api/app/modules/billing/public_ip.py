"""Public IP prepayments: one bill row per binding and period, debited in the same transaction."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import as_amount, as_price
from app.modules.billing import orders, wallet
from app.modules.billing.models import BillPublicIp

REF_TYPE = "bill_public_ip"


async def charge_public_ip(
    session: AsyncSession,
    *,
    user_id: int,
    binding_id: int,
    instance_id: int,
    address: str,
    period_start: datetime,
    period_end: datetime,
    price_month: Decimal,
    remark: str,
    instance_name: str,
    renewal: bool,
) -> Decimal:
    """Prepay one period: bill row + debit + ledger + purchase order, no commit; returns the amount
    debited.

    Zero for a price that rounds to nothing and for a period already billed
    (UNIQUE(binding_id, period_start)). Pay first: insufficient balance raises
    INSUFFICIENT_BALANCE and the caller's transaction must not commit.
    """
    amount = as_amount(price_month)
    if amount <= 0:
        return Decimal("0.00")
    bill_id = (
        await session.execute(
            pg_insert(BillPublicIp)
            .values(
                binding_id=binding_id,
                user_id=user_id,
                instance_id=instance_id,
                address=address,
                period_start=period_start,
                period_end=period_end,
                unit_price=as_price(price_month),
                amount=amount,
            )
            .on_conflict_do_nothing(index_elements=["binding_id", "period_start"])
            .returning(BillPublicIp.id)
        )
    ).scalar_one_or_none()
    if bill_id is None:
        return Decimal("0.00")
    await wallet.debit(
        session,
        user_id,
        amount,
        type_="consume",
        ref_type=REF_TYPE,
        ref_id=str(bill_id),
        remark=remark,
        allow_negative=False,
    )
    await orders.record_purchase(
        session,
        user_id=user_id,
        kind="public_ip_renew" if renewal else "public_ip_new",
        amount=amount,
        ref_type=REF_TYPE,
        ref_id=str(bill_id),
        instance_id=instance_id,
        instance_name=instance_name,
        detail={
            "address": address,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
        },
    )
    return amount
