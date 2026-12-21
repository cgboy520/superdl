"""The e-invoice provider seam: hand-off through the outbox, the outcome by patrol query (with
backoff and a give-up deadline) or callback, failures back to finance, automatic issue and
red-flush. A fake provider is registered for the test only."""

# pyright: reportPrivateUsage=false

import dataclasses
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import ClassVar

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.core import outbox
from app.core.config import get_settings
from app.core.platform_config import SETTING_SPECS
from app.modules.billing import invoice_dispatch, webhooks_router
from app.modules.billing.invoice_providers import (
    PROVIDERS,
    Action,
    IssueRequest,
    ProviderError,
    ProviderFile,
    ProviderResult,
    ProviderSpec,
    ReverseRequest,
)
from app.modules.billing.models import Invoice, InvoiceFile
from app.modules.notify.models import AdminAlert
from tests.helpers import admin_headers, drain, set_platform_setting
from tests.test_invoices import add_title, apply_invoice, consumer


class FakeProvider:
    issued: ClassVar[list[IssueRequest]] = []
    reversed: ClassVar[list[ReverseRequest]] = []
    queried: ClassVar[list[tuple[str, Action]]] = []
    results: ClassVar[dict[str, ProviderResult]] = {}
    fail: ClassVar[ProviderError | None] = None

    def __init__(self, _cfg) -> None:
        pass

    async def issue(self, req: IssueRequest) -> None:
        if FakeProvider.fail is not None:
            raise FakeProvider.fail
        FakeProvider.issued.append(req)

    async def reverse(self, req: ReverseRequest) -> None:
        FakeProvider.reversed.append(req)

    async def query(self, serial: str, action: Action) -> ProviderResult:
        FakeProvider.queried.append((serial, action))
        return FakeProvider.results.get(serial, ProviderResult(serial=serial, status="processing"))

    async def parse_callback(self, headers: dict[str, str], body: bytes) -> ProviderResult | None:
        if headers.get("x-fake-sign") != "ok":
            raise ValueError("bad signature")
        return FakeProvider.results.get(body.decode())


@pytest.fixture
async def fake_provider(sm, monkeypatch):
    FakeProvider.issued, FakeProvider.reversed, FakeProvider.results = [], [], {}
    FakeProvider.queried = []
    FakeProvider.fail = None
    spec = ProviderSpec(name="fake", factory=FakeProvider, webhook_path="fake")
    monkeypatch.setitem(PROVIDERS, "fake", spec)
    choices = dataclasses.replace(
        SETTING_SPECS["invoice_provider"],
        choices=(*SETTING_SPECS["invoice_provider"].choices, "fake"),
    )
    monkeypatch.setitem(SETTING_SPECS, "invoice_provider", choices)
    for key, value in (
        ("invoice_provider", "fake"),
        ("company_name", "Seller Co."),
        ("invoice_seller_tax_id", "91310000MA1K0000X0"),
        ("invoice_item_name", "Computing service"),
        ("invoice_tax_code", "3040201000000000000"),
        ("invoice_tax_rate", "6"),
    ):
        await set_platform_setting(sm, key, value)
    monkeypatch.setattr(invoice_dispatch, "POLL_AFTER", invoice_dispatch.POLL_AFTER * 0)
    return spec


async def _sent(client: AsyncClient, sm, email: str) -> tuple[dict, dict, int]:
    headers, _uid, title = await consumer(client, sm, email, "100.00", "60.00")
    iid = (await apply_invoice(client, headers, title)).json()["id"]
    finance = await admin_headers(sm, client, role="finance")
    resp = await client.post(f"/api/admin/v1/invoices/{iid}/send", headers=finance)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["status"], resp.json()["provider_pending"]) == ("issuing", True)
    return headers, finance, iid


async def _invoice(sm, iid: int) -> Invoice:
    async with sm() as session:
        inv = await session.get(Invoice, iid)
        assert inv is not None
        return inv


def test_shipped_registry_matches_the_setting_choices():
    """A provider added to one place and not the other cannot be configured or cannot run."""
    assert tuple(PROVIDERS) == SETTING_SPECS["invoice_provider"].choices
    assert tuple(PROVIDERS) == ("manual", "nuonuo", "baiwang")


def test_serial_fits_a_provider_order_number():
    """Nuonuo caps the order number at 20 letters and digits: a longer serial is refused."""
    for action in ("issue", "reverse"):
        serial = invoice_dispatch._serial(action)
        assert len(serial) <= 20 and serial.isalnum()
        assert serial[0] == ("B" if action == "issue" else "R")


async def test_issue_through_provider_and_patrol(client: AsyncClient, sm, fake_provider):
    headers, _finance, iid = await _sent(client, sm, "prov-1@test.local")
    await drain(sm)
    (req,) = FakeProvider.issued
    assert (req.buyer.name, req.seller.name, req.line.amount) == (
        "Example Tech Co., Ltd.",
        "Seller Co.",
        Decimal("60.00"),
    )
    assert (req.line.tax_rate, req.line.tax_amount) == (Decimal("0.0600"), Decimal("3.40"))
    assert await invoice_dispatch.invoice_provider_patrol(sm) == {
        "queried": 1,
        "applied": 0,
        "failed": 0,
        "expired": 0,
    }
    assert FakeProvider.queried == [(req.serial, "issue")]
    issued_at = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    FakeProvider.results[req.serial] = ProviderResult(
        serial=req.serial,
        status="issued",
        invoice_number="26310000000000000042",
        issued_at=issued_at,
        files=(ProviderFile("pdf", "inv.pdf", b"%PDF-1.7 x"),),
    )
    assert (await invoice_dispatch.invoice_provider_patrol(sm))["applied"] == 1
    inv = await _invoice(sm, iid)
    assert (inv.status, inv.invoice_number, inv.provider_pending) == (
        "issued",
        "26310000000000000042",
        False,
    )
    got = (await client.get(f"/api/v1/billing/invoices/{iid}", headers=headers)).json()
    assert [f["format"] for f in got["files"]] == ["pdf"]
    assert (await invoice_dispatch.invoice_provider_patrol(sm))["queried"] == 0


async def test_permanent_refusal_returns_to_finance(client: AsyncClient, sm, fake_provider):
    FakeProvider.fail = ProviderError("buyer tax id rejected", permanent=True)
    _headers, _finance, iid = await _sent(client, sm, "prov-2@test.local")
    await drain(sm)
    inv = await _invoice(sm, iid)
    assert (inv.status, inv.provider_pending, inv.last_error) == (
        "pending",
        False,
        "buyer tax id rejected",
    )
    async with sm() as session:
        alert = (
            await session.execute(
                select(AdminAlert).where(AdminAlert.rule == "billing.invoice_provider_failed")
            )
        ).scalar_one()
        assert alert.target_id == inv.request_no


async def test_transient_failures_retry_then_return(client: AsyncClient, sm, fake_provider):
    """A provider that keeps timing out gets TASK_ATTEMPTS tries, then finance gets the invoice
    back instead of a dead task."""
    FakeProvider.fail = ProviderError("timeout", permanent=False)
    _headers, _finance, iid = await _sent(client, sm, "prov-3@test.local")
    for _ in range(invoice_dispatch.TASK_ATTEMPTS):
        async with sm() as session:
            await session.execute(update(outbox.OutboxTask).values(next_retry_at=datetime.now(UTC)))
            await session.commit()
        await drain(sm)
    inv = await _invoice(sm, iid)
    assert (inv.status, inv.last_error) == ("pending", "timeout")


async def test_stale_serial_is_ignored(client: AsyncClient, sm, fake_provider):
    _headers, _finance, iid = await _sent(client, sm, "prov-4@test.local")
    async with sm() as session:
        changed = await invoice_dispatch.apply_result(
            session, ProviderResult(serial="unknown", status="issued", invoice_number="X")
        )
        assert changed is False
    assert (await _invoice(sm, iid)).status == "issuing"


async def test_callback_applies_the_outcome(client: AsyncClient, sm, fake_provider, asgi_app):
    _headers, _finance, iid = await _sent(client, sm, "prov-5@test.local")
    await drain(sm)
    serial = FakeProvider.issued[0].serial
    FakeProvider.results[serial] = ProviderResult(
        serial=serial, status="issued", invoice_number="CB-1"
    )
    app = FastAPI()
    app.include_router(webhooks_router.build_router(get_settings()), prefix="/api/v1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as hook:
        resp = await hook.post(
            "/api/v1/webhooks/invoice/fake", content=serial, headers={"x-fake-sign": "ok"}
        )
    assert resp.status_code == 200 and resp.json() == {"status": "ok"}
    assert (await _invoice(sm, iid)).invoice_number == "CB-1"


async def test_auto_issue_sends_on_request(client: AsyncClient, sm, fake_provider):
    await set_platform_setting(sm, "invoice_auto_issue", "true")
    headers, _uid, title = await consumer(client, sm, "prov-6@test.local", "100.00", "60.00")
    resp = await apply_invoice(client, headers, title)
    assert resp.status_code == 201 and resp.json()["status"] == "issuing"
    await drain(sm)
    assert len(FakeProvider.issued) == 1


async def test_red_flush_through_provider(client: AsyncClient, sm, fake_provider):
    headers, finance, iid = await _sent(client, sm, "prov-7@test.local")
    await drain(sm)
    serial = FakeProvider.issued[0].serial
    FakeProvider.results[serial] = ProviderResult(
        serial=serial, status="issued", invoice_number="B-1", issued_at=datetime.now(UTC)
    )
    await invoice_dispatch.invoice_provider_patrol(sm)
    resp = await client.post(
        f"/api/admin/v1/invoices/{iid}/reverse", json={"reason": "wrong title"}, headers=finance
    )
    assert resp.status_code == 200 and resp.json()["status"] == "reversing"
    await drain(sm)
    (red,) = FakeProvider.reversed
    assert red.original_number == "B-1" and red.serial != serial
    FakeProvider.results[red.serial] = ProviderResult(
        serial=red.serial,
        status="issued",
        invoice_number="H-1",
        files=(ProviderFile("pdf", "red.pdf", b"%PDF-1.7 r"),),
    )
    await invoice_dispatch.invoice_provider_patrol(sm)
    inv = await _invoice(sm, iid)
    assert (inv.status, inv.red_invoice_number) == ("reversed", "H-1")
    async with sm() as session:
        roles = set(
            (
                await session.execute(select(InvoiceFile.role).where(InvoiceFile.invoice_id == iid))
            ).scalars()
        )
    assert roles == {"red"}
    summary = (await client.get("/api/v1/billing/invoices/summary", headers=headers)).json()
    assert summary["available"] == "60.00"
    assert await add_title(client, headers, name="Reissue Co.")


async def test_patrol_backs_off_between_questions(
    client: AsyncClient, sm, fake_provider, monkeypatch
):
    """A call without an outcome is asked about after 60 s, then after twice the previous wait;
    asking every round would spend the provider's quota on a 72-hour confirmation."""
    monkeypatch.setattr(invoice_dispatch, "POLL_AFTER", timedelta(seconds=60))
    _headers, _finance, iid = await _sent(client, sm, "prov-8@test.local")
    await drain(sm)
    assert (await invoice_dispatch.invoice_provider_patrol(sm))["queried"] == 0
    sent = (await _invoice(sm, iid)).provider_sent_at
    assert sent is not None
    async with sm() as session:
        await session.execute(
            update(Invoice)
            .where(Invoice.id == iid)
            .values(provider_sent_at=sent - timedelta(seconds=61))
        )
        await session.commit()
    assert (await invoice_dispatch.invoice_provider_patrol(sm))["queried"] == 1
    inv = await _invoice(sm, iid)
    assert (inv.provider_polls, inv.provider_polled_at is not None) == (1, True)
    assert (await invoice_dispatch.invoice_provider_patrol(sm))["queried"] == 0
    async with sm() as session:
        await session.execute(
            update(Invoice)
            .where(Invoice.id == iid)
            .values(provider_polled_at=datetime.now(UTC) - timedelta(seconds=121))
        )
        await session.commit()
    assert (await invoice_dispatch.invoice_provider_patrol(sm))["queried"] == 1


async def test_call_without_outcome_goes_back_to_finance(client: AsyncClient, sm, fake_provider):
    """An issue still open after 24 hours returns to pending with the error and a notice, so the
    invoice is not stuck with no action left to finance."""
    _headers, _finance, iid = await _sent(client, sm, "prov-9@test.local")
    await drain(sm)
    async with sm() as session:
        await session.execute(
            update(Invoice)
            .where(Invoice.id == iid)
            .values(provider_sent_at=datetime.now(UTC) - timedelta(hours=25))
        )
        await session.commit()
    counts = await invoice_dispatch.invoice_provider_patrol(sm)
    assert (counts["expired"], counts["queried"]) == (1, 0)
    inv = await _invoice(sm, iid)
    assert (inv.status, inv.provider_pending) == ("pending", False)
    assert inv.last_error is not None and "24 hours" in inv.last_error
