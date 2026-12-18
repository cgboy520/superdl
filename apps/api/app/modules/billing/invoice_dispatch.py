"""Hand-off of invoices to their e-invoice provider: issue and red-flush tasks (outbox, core
worker), the outcome read back by the patrol or pushed by callback, both applied by
`apply_result`. `provider_pending` marks an invoice whose call is with the provider."""

from collections.abc import Awaitable, Callable
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.components import WorkerComponent
from app.core.logging import get_logger
from app.core.money import tax_included, tax_rate_of
from app.core.outbox import OutboxTask, RetryPolicy, enqueue, outbox_handler
from app.core.platform_config import RuntimeConfig, get_runtime_config
from app.core.timeutil import now_utc
from app.modules.billing import invoice_files, invoice_notices
from app.modules.billing.invoice_providers import (
    InvoiceLine,
    IssueRequest,
    Party,
    ProviderError,
    ProviderResult,
    ReverseRequest,
    get_provider,
)
from app.modules.billing.models import Invoice

logger = get_logger(__name__)

ISSUE_TASK = "billing.invoice_issue"
REVERSE_TASK = "billing.invoice_reverse"
#: Attempts of one call before the invoice goes back to finance with the error.
TASK_ATTEMPTS = 5
#: Age of a pending call before the patrol asks the provider for its outcome.
POLL_AFTER = timedelta(seconds=60)
POLL_BATCH = 100
_RETRY = RetryPolicy(max_retries=TASK_ATTEMPTS)
_ERROR_MAX = 256


def stamp_tax(inv: Invoice, cfg: RuntimeConfig) -> None:
    """Line name, rate and contained tax as configured at issue time."""
    rate = tax_rate_of(cfg.invoice_tax_rate)
    inv.item_name = cfg.invoice_item_name or None
    inv.tax_rate = rate
    inv.tax_amount = tax_included(inv.amount, rate) if rate is not None else None


def _serial(inv: Invoice, action: str) -> str:
    return f"{inv.request_no}{'B' if action == 'issue' else 'R'}{inv.attempts}"


def _send(session: AsyncSession, inv: Invoice, action: str) -> None:
    inv.provider_pending = True
    inv.attempts += 1
    inv.last_error = None
    inv.provider_serial = _serial(inv, action)
    enqueue(
        session,
        ISSUE_TASK if action == "issue" else REVERSE_TASK,
        {"invoice_id": inv.id, "serial": inv.provider_serial},
    )


def start_issue(session: AsyncSession, inv: Invoice, *, provider: str, cfg: RuntimeConfig) -> None:
    """pending → issuing with the provider; no commit."""
    stamp_tax(inv, cfg)
    inv.status = "issuing"
    inv.provider = provider
    _send(session, inv, "issue")


def start_reverse(session: AsyncSession, inv: Invoice) -> None:
    """issued / reversing → reversing with the invoice's provider; no commit."""
    inv.status = "reversing"
    _send(session, inv, "reverse")


def seller_of(cfg: RuntimeConfig) -> Party:
    return Party(
        name=cfg.company_name,
        tax_id=cfg.invoice_seller_tax_id,
        address=cfg.company_address,
        phone=cfg.company_phone,
        bank=cfg.invoice_seller_bank,
    )


def buyer_of(inv: Invoice) -> Party:
    return Party(
        name=inv.title,
        tax_id=inv.tax_id or "",
        address=inv.buyer_address or "",
        phone=inv.buyer_phone or "",
        bank=inv.buyer_bank or "",
        account=inv.buyer_account or "",
    )


def issue_request(inv: Invoice, cfg: RuntimeConfig) -> IssueRequest:
    assert inv.provider_serial is not None
    return IssueRequest(
        serial=inv.provider_serial,
        kind=inv.kind,  # type: ignore[arg-type]
        buyer=buyer_of(inv),
        seller=seller_of(cfg),
        line=InvoiceLine(
            name=inv.item_name or cfg.invoice_item_name,
            tax_code=cfg.invoice_tax_code,
            amount=inv.amount,
            tax_rate=inv.tax_rate,
            tax_amount=inv.tax_amount,
        ),
        email=inv.email,
        remark=inv.remark or "",
        drawer=cfg.invoice_drawer,
        payee=cfg.invoice_payee,
        reviewer=cfg.invoice_reviewer,
    )


def reverse_request(inv: Invoice, cfg: RuntimeConfig) -> ReverseRequest:
    assert inv.provider_serial is not None
    assert inv.invoice_number is not None and inv.issued_at is not None
    return ReverseRequest(
        serial=inv.provider_serial,
        kind=inv.kind,  # type: ignore[arg-type]
        original_number=inv.invoice_number,
        original_issued_at=inv.issued_at,
        amount=inv.amount,
        reason=inv.reverse_code or "other",  # type: ignore[arg-type]
        seller=seller_of(cfg),
        buyer=buyer_of(inv),
        red_confirmation_no=inv.red_confirmation_no or "",
    )


async def _pending_call(session: AsyncSession, task: OutboxTask, status: str) -> Invoice | None:
    """The invoice the task still speaks for (same serial, call outstanding), else None."""
    inv = await session.get(Invoice, int(task.payload["invoice_id"]))
    if (
        inv is None
        or inv.status != status
        or not inv.provider_pending
        or inv.provider_serial != task.payload.get("serial")
    ):
        return None
    return inv


async def _give_back(session: AsyncSession, serial: str, action: str, error: str) -> None:
    """The provider refused the call for good: the invoice returns to finance with the error."""
    inv = (
        await session.execute(
            select(Invoice).where(Invoice.provider_serial == serial).with_for_update()
        )
    ).scalar_one_or_none()
    if inv is None or not inv.provider_pending:
        return
    inv.provider_pending = False
    inv.last_error = error[:_ERROR_MAX]
    if action == "issue":
        inv.status = "pending"
    await invoice_notices.provider_failed(session, inv, action=action)
    logger.warning("invoice_provider_refused", invoice_id=inv.id, action=action, error=error)


async def _call(
    session: AsyncSession,
    task: OutboxTask,
    serial: str,
    action: str,
    call: Callable[[], Awaitable[None]],
) -> None:
    """Transient failures retry; a permanent one, or the last attempt, gives the invoice back."""
    try:
        await call()
    except ProviderError as exc:
        if not exc.permanent and task.retries + 1 < TASK_ATTEMPTS:
            raise
        await _give_back(session, serial, action, str(exc))
    except Exception as exc:
        if task.retries + 1 < TASK_ATTEMPTS:
            raise
        await _give_back(session, serial, action, f"{type(exc).__name__}: {exc}")


@outbox_handler(ISSUE_TASK, component=WorkerComponent.CORE, retry=_RETRY)
async def handle_issue(session: AsyncSession, task: OutboxTask) -> None:
    inv = await _pending_call(session, task, "issuing")
    if inv is None or inv.provider is None:
        return
    cfg = await get_runtime_config(session)
    provider = get_provider(inv.provider, cfg)
    req = issue_request(inv, cfg)
    await _call(session, task, req.serial, "issue", lambda: provider.issue(req))


@outbox_handler(REVERSE_TASK, component=WorkerComponent.CORE, retry=_RETRY)
async def handle_reverse(session: AsyncSession, task: OutboxTask) -> None:
    inv = await _pending_call(session, task, "reversing")
    if inv is None or inv.provider is None:
        return
    cfg = await get_runtime_config(session)
    provider = get_provider(inv.provider, cfg)
    req = reverse_request(inv, cfg)
    await _call(session, task, req.serial, "reverse", lambda: provider.reverse(req))


async def _store_files(
    session: AsyncSession, inv: Invoice, result: ProviderResult, role: str
) -> None:
    for f in result.files:
        await invoice_files.store_file(
            session,
            invoice_id=inv.id,
            role=role,
            fmt=f.format,
            filename=f.filename,
            content=f.content,
            uploaded_by=None,
        )


async def _issued(session: AsyncSession, inv: Invoice, result: ProviderResult) -> None:
    if result.status == "issued" and result.invoice_number:
        inv.status = "issued"
        inv.invoice_number = result.invoice_number
        inv.issued_at = result.issued_at or now_utc()
        await _store_files(session, inv, result, "blue")
        await invoice_notices.issued(session, inv)
        return
    inv.status = "pending"
    inv.last_error = (result.error or "failed")[:_ERROR_MAX]
    await invoice_notices.provider_failed(session, inv, action="issue")


async def _reversed(session: AsyncSession, inv: Invoice, result: ProviderResult) -> None:
    if result.status == "issued" and result.invoice_number:
        inv.status = "reversed"
        inv.red_invoice_number = result.invoice_number
        inv.reversed_at = result.issued_at or now_utc()
        await _store_files(session, inv, result, "red")
        await invoice_notices.reversed_(session, inv)
        return
    inv.last_error = (result.error or "failed")[:_ERROR_MAX]
    await invoice_notices.provider_failed(session, inv, action="reverse")


async def apply_result(session: AsyncSession, result: ProviderResult) -> bool:
    """Apply an outcome to the invoice whose call it answers; False when nothing changed (unknown
    or stale serial, still processing). No commit."""
    if result.status == "processing":
        return False
    inv = (
        await session.execute(
            select(Invoice).where(Invoice.provider_serial == result.serial).with_for_update()
        )
    ).scalar_one_or_none()
    if inv is None or not inv.provider_pending or inv.status not in ("issuing", "reversing"):
        return False
    inv.provider_pending = False
    if inv.status == "issuing":
        await _issued(session, inv, result)
    else:
        await _reversed(session, inv, result)
    logger.info("invoice_provider_result", invoice_id=inv.id, status=inv.status)
    return True


async def invoice_provider_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Ask the provider for the outcome of calls older than POLL_AFTER; one transaction each."""
    counts = {"queried": 0, "applied": 0, "failed": 0}
    async with sm() as session:
        rows = (
            await session.execute(
                select(Invoice.provider, Invoice.provider_serial)
                .where(Invoice.provider_pending, Invoice.updated_at < now_utc() - POLL_AFTER)
                .order_by(Invoice.updated_at)
                .limit(POLL_BATCH)
            )
        ).all()
        cfg = await get_runtime_config(session)
    for name, serial in rows:
        if name is None or serial is None:
            continue
        counts["queried"] += 1
        try:
            result = await get_provider(name, cfg).query(serial)
            async with sm() as session:
                if await apply_result(session, result):
                    counts["applied"] += 1
                await session.commit()
        except Exception:
            counts["failed"] += 1
            logger.exception("invoice_provider_query_failed", serial=serial)
    return counts


async def handle_callback(session: AsyncSession, result: ProviderResult) -> str:
    """A verified pushed outcome; commits."""
    applied = await apply_result(session, result)
    await session.commit()
    return "ok" if applied else "ignored"
