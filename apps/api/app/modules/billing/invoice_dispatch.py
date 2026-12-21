"""Hand-off of invoices to their e-invoice provider: issue and red-flush tasks (outbox, core
worker), the outcome read back by the patrol or pushed by callback, both applied by
`apply_result`. `provider_pending` marks an invoice whose call is with the provider."""

import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.components import WorkerComponent
from app.core.logging import get_logger
from app.core.money import tax_included, tax_rate_of
from app.core.outbox import OutboxTask, RetryPolicy, enqueue, outbox_handler
from app.core.platform_config import RuntimeConfig, get_runtime_config
from app.core.timeutil import now_utc
from app.modules.billing import invoice_files, invoice_notices
from app.modules.billing.invoice_providers import (
    Action,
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
#: Age of a pending call before the patrol first asks the provider for its outcome; each later
#: question waits twice as long as the one before, at most POLL_MAX.
POLL_AFTER = timedelta(seconds=60)
POLL_MAX = timedelta(minutes=30)
POLL_BATCH = 100
#: A call still without an outcome after this long goes back to finance (a red-flush may wait
#: 72 hours for the buyer's confirmation).
GIVE_UP_AFTER: dict[Action, timedelta] = {
    "issue": timedelta(hours=24),
    "reverse": timedelta(hours=96),
}
_RETRY = RetryPolicy(max_retries=TASK_ATTEMPTS)
_ERROR_MAX = 256


def stamp_tax(inv: Invoice, cfg: RuntimeConfig) -> None:
    """Line name, rate and contained tax as configured at issue time."""
    rate = tax_rate_of(cfg.invoice_tax_rate)
    inv.item_name = cfg.invoice_item_name or None
    inv.tax_rate = rate
    inv.tax_amount = tax_included(inv.amount, rate) if rate is not None else None


def _serial(action: str) -> str:
    """B (issue) or R (red-flush), the UTC send time and 6 hex: 19 letters and digits, within
    the 20 a provider accepts as order number."""
    return f"{'B' if action == 'issue' else 'R'}{now_utc():%y%m%d%H%M%S}{secrets.token_hex(3)}"


def _send(session: AsyncSession, inv: Invoice, action: str) -> None:
    inv.provider_pending = True
    inv.attempts += 1
    inv.last_error = None
    inv.provider_serial = _serial(action)
    inv.provider_sent_at = now_utc()
    inv.provider_polled_at = None
    inv.provider_polls = 0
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


@dataclass(frozen=True)
class _Outstanding:
    """A call with the provider as the patrol sees it."""

    provider: str
    serial: str
    action: Action
    sent_at: datetime | None
    polled_at: datetime | None
    polls: int

    def due(self, now: datetime) -> bool:
        """First question POLL_AFTER after sending, then twice the previous wait, at most
        POLL_MAX."""
        if self.polled_at is None:
            return self.sent_at is None or self.sent_at <= now - POLL_AFTER
        return self.polled_at <= now - min(POLL_AFTER * 2 ** min(self.polls, 10), POLL_MAX)

    def expired(self, now: datetime) -> bool:
        return self.sent_at is not None and now - self.sent_at > GIVE_UP_AFTER[self.action]


async def _outstanding(session: AsyncSession) -> list[_Outstanding]:
    rows = await session.execute(
        select(
            Invoice.provider,
            Invoice.provider_serial,
            Invoice.status,
            Invoice.provider_sent_at,
            Invoice.provider_polled_at,
            Invoice.provider_polls,
        )
        .where(Invoice.provider_pending)
        .order_by(Invoice.provider_polled_at.asc().nulls_first(), Invoice.id)
        .limit(POLL_BATCH)
    )
    return [
        _Outstanding(
            provider, serial, "issue" if status == "issuing" else "reverse", sent, polled, polls
        )
        for provider, serial, status, sent, polled, polls in rows
        if provider is not None and serial is not None
    ]


async def _mark_polled(session: AsyncSession, serial: str) -> None:
    await session.execute(
        update(Invoice)
        .where(Invoice.provider_serial == serial, Invoice.provider_pending)
        .values(provider_polled_at=func.now(), provider_polls=Invoice.provider_polls + 1)
    )


async def _expire(sm: async_sessionmaker[AsyncSession], call: _Outstanding) -> None:
    hours = int(GIVE_UP_AFTER[call.action].total_seconds() // 3600)
    async with sm() as session:
        await _give_back(
            session,
            call.serial,
            call.action,
            f"no outcome from the e-invoice system after {hours} hours: check the invoice there"
            " before sending it again",
        )
        await session.commit()


async def _poll(
    sm: async_sessionmaker[AsyncSession], cfg: RuntimeConfig, call: _Outstanding
) -> bool | None:
    """Query one call and apply its outcome; True = applied, False = no outcome yet, None = the
    query failed. Both of the latter count as a question for the backoff."""
    try:
        result = await get_provider(call.provider, cfg).query(call.serial, call.action)
    except Exception:
        logger.exception("invoice_provider_query_failed", serial=call.serial)
        result = None
    async with sm() as session:
        applied = result is not None and await apply_result(session, result)
        if not applied:
            await _mark_polled(session, call.serial)
        await session.commit()
    if applied:
        return True
    return None if result is None else False


async def invoice_provider_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Ask the provider for the outcome of every outstanding call that is due; a call past
    GIVE_UP_AFTER goes back to finance instead. One transaction each."""
    counts = {"queried": 0, "applied": 0, "failed": 0, "expired": 0}
    now = now_utc()
    async with sm() as session:
        calls = await _outstanding(session)
        cfg = await get_runtime_config(session)
    for call in calls:
        if not call.due(now):
            continue
        if call.expired(now):
            await _expire(sm, call)
            counts["expired"] += 1
            continue
        counts["queried"] += 1
        outcome = await _poll(sm, cfg, call)
        if outcome is None:
            counts["failed"] += 1
        elif outcome:
            counts["applied"] += 1
    return counts


async def handle_callback(session: AsyncSession, result: ProviderResult) -> str:
    """A verified pushed outcome; commits."""
    applied = await apply_result(session, result)
    await session.commit()
    return "ok" if applied else "ignored"
