"""Saved invoice titles: add, edit, delete, choose the default. A company tax ID follows the
compliance profile's rule; a special invoice needs the four registration fields as well."""

import re

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compliance import current_profile
from app.core.errors import AppError, ErrorCode, conflict, not_found
from app.core.regions import cn
from app.modules.billing.models import InvoiceTitle
from app.modules.billing.schemas import InvoiceTitleIn, InvoiceTitleOut

MAX_TITLES_PER_USER = 20

#: Tax-ID format per `ComplianceProfile.invoice_tax_id_rule`: (regex, error key). Profiles without
#: a rule accept any 2–32 character identifier as typed.
TAX_ID_RULES: dict[str, tuple[str, str]] = {
    "cn_uscc": (cn.USCC_RE, "billing.invoiceTaxIdInvalidCn"),
}

_COMPANY_ONLY = ("tax_id", "address", "phone", "bank_name", "bank_account")


def normalize_tax_id(tax_id: str) -> str:
    """Apply the profile's tax-ID rule (the PRC code is upper-cased before the check)."""
    rule = current_profile().invoice_tax_id_rule
    if rule is None:
        return tax_id
    pattern, key = TAX_ID_RULES[rule]
    candidate = tax_id.upper()
    if not re.fullmatch(pattern, candidate):
        raise AppError(ErrorCode.VALIDATION_ERROR, key=key)
    return candidate


def special_ready(title: InvoiceTitle) -> bool:
    """A company title carrying everything a special invoice prints."""
    return title.title_type == "company" and all(
        getattr(title, k) for k in ("tax_id", "address", "phone", "bank_name", "bank_account")
    )


def title_out(title: InvoiceTitle) -> InvoiceTitleOut:
    return InvoiceTitleOut.model_validate(title).model_copy(
        update={"special_ready": special_ready(title)}
    )


def _apply(title: InvoiceTitle, body: InvoiceTitleIn) -> None:
    title.title_type = body.title_type
    title.name = body.name
    if body.title_type == "personal":
        for k in _COMPANY_ONLY:
            setattr(title, k, None)
        return
    assert body.tax_id is not None
    title.tax_id = normalize_tax_id(body.tax_id)
    title.address = body.address or None
    title.phone = body.phone or None
    title.bank_name = body.bank_name or None
    title.bank_account = body.bank_account or None


async def list_titles(session: AsyncSession, user_id: int) -> list[InvoiceTitleOut]:
    rows = (
        await session.execute(
            select(InvoiceTitle)
            .where(InvoiceTitle.user_id == user_id)
            .order_by(InvoiceTitle.is_default.desc(), InvoiceTitle.id.desc())
        )
    ).scalars()
    return [title_out(r) for r in rows]


async def get_title(session: AsyncSession, user_id: int, title_id: int) -> InvoiceTitle:
    row = (
        await session.execute(
            select(InvoiceTitle).where(InvoiceTitle.id == title_id, InvoiceTitle.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found(key="billing.invoiceTitleNotFound")
    return row


async def _clear_default(session: AsyncSession, user_id: int) -> None:
    await session.execute(
        update(InvoiceTitle)
        .where(InvoiceTitle.user_id == user_id, InvoiceTitle.is_default)
        .values(is_default=False)
    )
    await session.flush()


async def create_title(session: AsyncSession, user_id: int, body: InvoiceTitleIn) -> InvoiceTitle:
    """The first title becomes the default; `is_default` moves the default to the new one."""
    count = (
        await session.execute(
            select(func.count()).select_from(InvoiceTitle).where(InvoiceTitle.user_id == user_id)
        )
    ).scalar_one()
    if count >= MAX_TITLES_PER_USER:
        raise conflict(key="billing.invoiceTitleQuota", params={"max": MAX_TITLES_PER_USER})
    title = InvoiceTitle(user_id=user_id)
    _apply(title, body)
    if body.is_default or count == 0:
        await _clear_default(session, user_id)
        title.is_default = True
    session.add(title)
    await session.commit()
    await session.refresh(title)
    return title


async def update_title(
    session: AsyncSession, user_id: int, title_id: int, body: InvoiceTitleIn
) -> InvoiceTitle:
    title = await get_title(session, user_id, title_id)
    _apply(title, body)
    if body.is_default and not title.is_default:
        await _clear_default(session, user_id)
        title.is_default = True
    await session.commit()
    await session.refresh(title)
    return title


async def delete_titles_of(session: AsyncSession, user_id: int) -> None:
    """Every saved title of a deleted account; invoices keep their copies. No commit."""
    await session.execute(delete(InvoiceTitle).where(InvoiceTitle.user_id == user_id))


async def delete_title(session: AsyncSession, user_id: int, title_id: int) -> None:
    """Deleting the default promotes the newest remaining title."""
    title = await get_title(session, user_id, title_id)
    was_default = title.is_default
    await session.delete(title)
    await session.flush()
    if was_default:
        newest = (
            await session.execute(
                select(InvoiceTitle)
                .where(InvoiceTitle.user_id == user_id)
                .order_by(InvoiceTitle.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if newest is not None:
            newest.is_default = True
    await session.commit()
