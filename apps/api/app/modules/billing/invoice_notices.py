"""In-app notices of invoice outcomes to the user, and the admin notice of a provider failure;
all rendered in the deployment's locale, none commits."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import money_label
from app.core.servercopy import copy as server_copy
from app.modules.billing.models import Invoice
from app.modules.notify import service as notify_service

_TYPE = "invoice"
#: Platform notice rule (`notify/alert_catalog.py`).
NOTICE_INVOICE_PROVIDER_FAILED = "billing.invoice_provider_failed"


async def issued(session: AsyncSession, inv: Invoice) -> None:
    await notify_service.notify(
        session,
        inv.user_id,
        type_=_TYPE,
        title=server_copy("billing.invoice_issued.title"),
        content=server_copy(
            "billing.invoice_issued.content",
            request_no=inv.request_no,
            amount=money_label(inv.amount),
            invoice_number=inv.invoice_number or "",
            email=inv.email,
        ),
        dedup_key=f"invoice:issued:{inv.id}",
    )


async def rejected(session: AsyncSession, inv: Invoice) -> None:
    await notify_service.notify(
        session,
        inv.user_id,
        type_=_TYPE,
        title=server_copy("billing.invoice_rejected.title"),
        content=server_copy(
            "billing.invoice_rejected.content",
            request_no=inv.request_no,
            reason=inv.reject_reason or "",
        ),
        dedup_key=f"invoice:rejected:{inv.id}",
    )


async def reversed_(session: AsyncSession, inv: Invoice) -> None:
    await notify_service.notify(
        session,
        inv.user_id,
        type_=_TYPE,
        title=server_copy("billing.invoice_reversed.title"),
        content=server_copy(
            "billing.invoice_reversed.content",
            invoice_number=inv.invoice_number or "",
            amount=money_label(inv.amount),
        ),
        dedup_key=f"invoice:reversed:{inv.id}",
    )


async def reverse_declined(session: AsyncSession, inv: Invoice, *, seq: int) -> None:
    await notify_service.notify(
        session,
        inv.user_id,
        type_=_TYPE,
        title=server_copy("billing.invoice_reverse_declined.title"),
        content=server_copy(
            "billing.invoice_reverse_declined.content",
            invoice_number=inv.invoice_number or "",
            reason=inv.reverse_comment or "",
        ),
        dedup_key=f"invoice:reverse-declined:{inv.id}:{seq}",
    )


async def provider_failed(session: AsyncSession, inv: Invoice, *, action: str) -> None:
    """An issue or red-flush the provider refused; one notice per attempt."""
    await notify_service.admin_notice(
        session,
        NOTICE_INVOICE_PROVIDER_FAILED,
        severity="warning",
        title=server_copy("billing.invoice_provider_failed.title"),
        summary=server_copy(
            "billing.invoice_provider_failed.content",
            request_no=inv.request_no,
            action=server_copy(f"billing.invoice_action.{action}"),
            error=inv.last_error or "",
        ),
        params={"invoice_id": inv.id, "request_no": inv.request_no, "action": action},
        dedup_key=f"invoice-provider:{inv.id}:{inv.attempts}:{action}",
        target_kind="invoice",
        target_id=inv.request_no,
    )
