"""Invoices for consumed money: the invoiceable amount (consumption, cash, allocations, reversals),
requests from saved titles, idempotency, issue / reject / red-flush, layout files, IDOR and the
refund interplay."""

import base64
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.modules.billing import service as billing_service
from app.modules.billing.models import BalanceLedger, Invoice
from tests.helpers import (
    admin_headers,
    apply_refund,
    paid_order,
    set_platform_setting,
    user_headers_with_id,
)

COMPANY = {
    "title_type": "company",
    "name": "Example Tech Co., Ltd.",
    "tax_id": "91310000MA1K0000X0",
}
SPECIAL = {
    **COMPANY,
    "address": "1 Example Road, Shanghai",
    "phone": "021-12345678",
    "bank_name": "Example Bank Shanghai Branch",
    "bank_account": "6222000011112222",
}
PDF = base64.b64encode(b"%PDF-1.7\n% test invoice\n").decode()


async def consume(sm, user_id: int, amount: str) -> None:
    """A consumption posting (what settlement writes for an hourly bill)."""
    async with sm() as session:
        await billing_service.debit(
            session,
            user_id,
            Decimal(amount),
            type_="consume",
            ref_type="bill_hourly",
            ref_id="1",
            remark="test",
            allow_negative=True,
        )
        await session.commit()


async def credit(sm, user_id: int, amount: str, *, type_: str, ref_type: str) -> None:
    async with sm() as session:
        await billing_service.credit(
            session, user_id, Decimal(amount), type_=type_, ref_type=ref_type, ref_id="1"
        )
        await session.commit()


async def add_title(client: AsyncClient, headers: dict, **fields) -> int:
    resp = await client.post(
        "/api/v1/billing/invoice-titles", json={**COMPANY, **fields}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def apply_invoice(
    client: AsyncClient,
    headers: dict,
    title_id: int,
    *,
    amount: str | None = None,
    kind: str = "ordinary",
    idem: str | None = None,
):
    body: dict[str, object] = {"title_id": title_id, "kind": kind, "email": "ap@example.com"}
    if amount is not None:
        body["amount"] = amount
    h = {**headers, **({"Idempotency-Key": idem} if idem else {})}
    return await client.post("/api/v1/billing/invoices", json=body, headers=h)


async def summary(client: AsyncClient, headers: dict) -> dict:
    resp = await client.get("/api/v1/billing/invoices/summary", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def consumer(client: AsyncClient, sm, email: str, paid: str, consumed: str):
    """A user who paid `paid` in cash and consumed `consumed`, with one company title."""
    headers, uid = await user_headers_with_id(client, email)
    await paid_order(client, headers, paid)
    await consume(sm, uid, consumed)
    return headers, uid, await add_title(client, headers)


class TestBasis:
    async def test_top_up_alone_is_not_invoiceable(self, client: AsyncClient, sm):
        """Cash that was not consumed gives nothing to invoice."""
        headers, _uid = await user_headers_with_id(client, "inv-basis-1@test.local")
        await paid_order(client, headers, "100.00")
        title = await add_title(client, headers)
        s = await summary(client, headers)
        assert (s["paid"], s["consumed"], s["available"]) == ("100.00", "0.00", "0.00")
        resp = await apply_invoice(client, headers, title)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.invoiceNothingAvailable"

    async def test_consumption_within_cash_is_invoiceable(self, client: AsyncClient, sm):
        headers, _uid, _t = await consumer(client, sm, "inv-basis-2@test.local", "100.00", "60.00")
        s = await summary(client, headers)
        assert (s["consumed"], s["basis"], s["available"]) == ("60.00", "60.00", "60.00")
        assert s["months"] and s["months"][0]["consumed"] == "60.00"

    async def test_consumption_of_gift_credit_is_capped_by_cash(self, client: AsyncClient, sm):
        """A positive adjustment is spendable but not invoiceable: consumption counts up to the
        cash paid."""
        headers, uid = await user_headers_with_id(client, "inv-basis-3@test.local")
        await paid_order(client, headers, "50.00")
        await credit(sm, uid, "50.00", type_="adjust", ref_type="adjustment")
        await consume(sm, uid, "80.00")
        s = await summary(client, headers)
        assert (s["consumed"], s["paid"], s["available"]) == ("80.00", "50.00", "50.00")

    async def test_consumption_reversal_reduces_basis(self, client: AsyncClient, sm):
        """A fault-correction refund of an hourly bill lowers net consumption."""
        headers, uid, _t = await consumer(client, sm, "inv-basis-4@test.local", "100.00", "60.00")
        await credit(sm, uid, "10.00", type_="refund", ref_type="bill_hourly")
        assert (await summary(client, headers))["available"] == "50.00"

    async def test_allocation_counts_for_the_payer_not_the_recipient(self, client: AsyncClient, sm):
        """Moved money is the payer's to invoice; the recipient's consumption of it is offset by
        what it received."""
        payer, payer_id = await user_headers_with_id(client, "inv-alloc-1@test.local")
        member, member_id = await user_headers_with_id(client, "inv-alloc-2@test.local")
        await paid_order(client, payer, "100.00")
        async with sm() as session:
            await billing_service.transfer_balance(
                session,
                from_user_id=payer_id,
                to_user_id=member_id,
                amount=Decimal("100.00"),
                ref_id="t-1",
                remark_out="out",
                remark_in="in",
            )
            await session.commit()
        await consume(sm, member_id, "80.00")
        assert (await summary(client, payer))["available"] == "100.00"
        m = await summary(client, member)
        assert (m["consumed"], m["allocated"], m["available"]) == ("80.00", "-100.00", "0.00")

    async def test_charged_back_top_up_is_not_cash(self, client: AsyncClient, sm):
        """A confirmed channel chargeback removes the order from cash; the write-off posting is
        accepted by the ledger."""
        headers, uid, _t = await consumer(client, sm, "inv-cb-1@test.local", "100.00", "60.00")
        async with sm() as session:
            order = (
                await session.execute(
                    select(billing_service.Order).where(billing_service.Order.user_id == uid)
                )
            ).scalar_one()
            order_no = order.order_no
        resp = await client.post(
            "/api/v1/webhooks/mock",
            json={"order_no": order_no, "amount": "100.00", "success": False},
        )
        assert resp.status_code == 200, resp.text
        assert (await summary(client, headers))["available"] == "0.00"
        finance = await admin_headers(sm, client, role="finance")
        resp = await client.post(
            f"/api/admin/v1/finance/reversals/{order_no}/resolve",
            json={"action": "chargeback", "reason": "bank confirmed the dispute"},
            headers=finance,
        )
        assert resp.status_code == 200, resp.text
        async with sm() as session:
            row = (
                await session.execute(
                    select(BalanceLedger).where(
                        BalanceLedger.user_id == uid, BalanceLedger.ref_type == "reversal"
                    )
                )
            ).scalar_one()
            assert row.amount == Decimal("-100.00")
        assert (await summary(client, headers))["available"] == "0.00"


class TestCreate:
    async def test_amount_defaults_to_everything_available(self, client: AsyncClient, sm):
        headers, _uid, title = await consumer(client, sm, "inv-c-1@test.local", "100.00", "60.00")
        resp = await apply_invoice(client, headers, title)
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert (body["amount"], body["status"], body["kind"]) == ("60.00", "pending", "ordinary")
        assert body["title"] == COMPANY["name"] and body["tax_id"] == COMPANY["tax_id"]
        assert body["request_no"].startswith("I")
        s = await summary(client, headers)
        assert (s["invoiced"], s["available"]) == ("60.00", "0.00")

    async def test_partial_amount_leaves_the_rest(self, client: AsyncClient, sm):
        headers, _uid, title = await consumer(client, sm, "inv-c-2@test.local", "100.00", "60.00")
        assert (await apply_invoice(client, headers, title, amount="25.00")).status_code == 201
        assert (await summary(client, headers))["available"] == "35.00"
        resp = await apply_invoice(client, headers, title, amount="35.01", idem="inv-c-2b")
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "billing.invoiceAmountExceeded"

    async def test_minimum_amount_policy(self, client: AsyncClient, sm):
        headers, _uid, title = await consumer(client, sm, "inv-c-3@test.local", "100.00", "60.00")
        await set_platform_setting(sm, "invoice_min_amount", "50.00")
        resp = await apply_invoice(client, headers, title, amount="40.00")
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "billing.invoiceAmountBelowMinimum"
        assert (await summary(client, headers))["min_amount"] == "50.00"
        assert (await apply_invoice(client, headers, title, amount="50.00")).status_code == 201

    async def test_special_invoice_follows_profile_and_title(
        self, client: AsyncClient, sm, monkeypatch
    ):
        """Special invoices: offered under cn only, for complete company titles only."""
        headers, _uid, title = await consumer(client, sm, "inv-c-4@test.local", "100.00", "60.00")
        resp = await apply_invoice(client, headers, title, kind="special")
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "billing.invoiceKindUnavailable"
        monkeypatch.setattr(get_settings(), "compliance_profile", "cn")
        assert (await summary(client, headers))["kinds"] == ["ordinary", "special"]
        resp = await apply_invoice(client, headers, title, kind="special")
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "billing.invoiceSpecialTitleIncomplete"
        personal = await add_title(client, headers, title_type="personal", name="Zhang San")
        resp = await apply_invoice(client, headers, personal, kind="special")
        assert resp.json()["message_key"] == "billing.invoiceSpecialNeedsCompany"
        full = await add_title(client, headers, **SPECIAL)
        resp = await apply_invoice(client, headers, full, kind="special")
        assert resp.status_code == 201, resp.text
        assert resp.json()["buyer_bank"] == SPECIAL["bank_name"]

    async def test_idempotent_replay_and_mismatch(self, client: AsyncClient, sm):
        headers, _uid, title = await consumer(client, sm, "inv-c-5@test.local", "100.00", "60.00")
        r1 = await apply_invoice(client, headers, title, amount="10.00", idem="inv-idem")
        r2 = await apply_invoice(client, headers, title, amount="10.00", idem="inv-idem")
        assert (r1.status_code, r2.status_code) == (201, 200)
        assert r2.headers.get("X-Idempotent-Replay") == "true"
        assert r1.json()["id"] == r2.json()["id"]
        r3 = await apply_invoice(client, headers, title, amount="11.00", idem="inv-idem")
        assert r3.status_code == 409
        assert r3.json()["message_key"] == "common.idempotencyKeyMismatch"
        assert (await summary(client, headers))["invoiced"] == "10.00"

    async def test_invoice_keeps_its_copy_of_the_title(self, client: AsyncClient, sm):
        headers, _uid, title = await consumer(client, sm, "inv-c-6@test.local", "100.00", "60.00")
        iid = (await apply_invoice(client, headers, title)).json()["id"]
        resp = await client.put(
            f"/api/v1/billing/invoice-titles/{title}",
            json={**COMPANY, "name": "Renamed Co."},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        got = (await client.get(f"/api/v1/billing/invoices/{iid}", headers=headers)).json()
        assert got["title"] == COMPANY["name"]

    async def test_cancel_releases_the_amount(self, client: AsyncClient, sm):
        headers, _uid, title = await consumer(client, sm, "inv-c-7@test.local", "100.00", "60.00")
        iid = (await apply_invoice(client, headers, title)).json()["id"]
        resp = await client.post(f"/api/v1/billing/invoices/{iid}/cancel", headers=headers)
        assert resp.status_code == 200 and resp.json()["status"] == "cancelled"
        assert (await summary(client, headers))["available"] == "60.00"
        resp = await client.post(f"/api/v1/billing/invoices/{iid}/cancel", headers=headers)
        assert resp.status_code == 409


class TestTitles:
    async def test_default_moves_and_deletion_promotes(self, client: AsyncClient, sm):
        headers, _uid = await user_headers_with_id(client, "inv-t-1@test.local")
        first = await add_title(client, headers)
        second = await add_title(client, headers, name="Second Co.", is_default=True)
        rows = (await client.get("/api/v1/billing/invoice-titles", headers=headers)).json()
        assert [r["id"] for r in rows if r["is_default"]] == [second]
        assert rows[0]["id"] == second
        resp = await client.delete(f"/api/v1/billing/invoice-titles/{second}", headers=headers)
        assert resp.status_code == 204
        rows = (await client.get("/api/v1/billing/invoice-titles", headers=headers)).json()
        assert [(r["id"], r["is_default"]) for r in rows] == [(first, True)]

    async def test_first_title_is_default_and_flags_special_readiness(
        self, client: AsyncClient, sm
    ):
        headers, _uid = await user_headers_with_id(client, "inv-t-2@test.local")
        await add_title(client, headers, **SPECIAL)
        (row,) = (await client.get("/api/v1/billing/invoice-titles", headers=headers)).json()
        assert row["is_default"] is True and row["special_ready"] is True

    async def test_personal_title_drops_company_fields(self, client: AsyncClient, sm):
        headers, _uid = await user_headers_with_id(client, "inv-t-3@test.local")
        await add_title(client, headers, **{**SPECIAL, "title_type": "personal"})
        (row,) = (await client.get("/api/v1/billing/invoice-titles", headers=headers)).json()
        assert (row["tax_id"], row["bank_account"], row["special_ready"]) == (None, None, False)

    async def test_company_needs_tax_id(self, client: AsyncClient, sm):
        headers, _uid = await user_headers_with_id(client, "inv-t-4@test.local")
        resp = await client.post(
            "/api/v1/billing/invoice-titles",
            json={"title_type": "company", "name": "No Tax Co."},
            headers=headers,
        )
        assert resp.status_code == 422

    async def test_tax_id_rule_follows_compliance_profile(
        self, client: AsyncClient, sm, monkeypatch
    ):
        """cn: the 18-character unified social credit code, upper-cased; the generic profile
        stores any 2–32 character ID as typed."""
        headers, _uid = await user_headers_with_id(client, "inv-t-5@test.local")
        monkeypatch.setattr(get_settings(), "compliance_profile", "cn")
        for bad in ("TAX-123", "91310000MA1K0000XI"):
            resp = await client.post(
                "/api/v1/billing/invoice-titles",
                json={**COMPANY, "tax_id": bad},
                headers=headers,
            )
            assert resp.status_code == 400, bad
            assert resp.json()["message_key"] == "billing.invoiceTaxIdInvalidCn"
        await add_title(client, headers, tax_id="91310000ma1k0000x0")
        monkeypatch.setattr(get_settings(), "compliance_profile", None)
        await add_title(client, headers, tax_id="DE123456789", name="Beispiel GmbH")
        rows = (await client.get("/api/v1/billing/invoice-titles", headers=headers)).json()
        assert {r["tax_id"] for r in rows} == {"91310000MA1K0000X0", "DE123456789"}

    async def test_quota(self, client: AsyncClient, sm):
        headers, _uid = await user_headers_with_id(client, "inv-t-6@test.local")
        for i in range(20):
            await add_title(client, headers, name=f"Company {i:02d}")
        resp = await client.post(
            "/api/v1/billing/invoice-titles", json={**COMPANY, "name": "One more"}, headers=headers
        )
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.invoiceTitleQuota"


class TestIdor:
    async def test_other_users_titles_invoices_and_files_are_invisible(
        self, client: AsyncClient, sm
    ):
        ha, _a, title = await consumer(client, sm, "inv-idor-1@test.local", "100.00", "60.00")
        iid = (await apply_invoice(client, ha, title)).json()["id"]
        hb, _b, _tb = await consumer(client, sm, "inv-idor-2@test.local", "100.00", "60.00")
        assert (await apply_invoice(client, hb, title)).status_code == 404
        assert (await client.get(f"/api/v1/billing/invoices/{iid}", headers=hb)).status_code == 404
        resp = await client.post(f"/api/v1/billing/invoices/{iid}/cancel", headers=hb)
        assert resp.status_code == 404
        resp = await client.put(f"/api/v1/billing/invoice-titles/{title}", json=COMPANY, headers=hb)
        assert resp.status_code == 404
        mine = (await client.get("/api/v1/billing/invoices", headers=hb)).json()
        assert mine["items"] == []


class TestAdminFlow:
    async def _pending(self, client: AsyncClient, sm, email: str) -> tuple[dict, int, int]:
        headers, uid, title = await consumer(client, sm, email, "100.00", "60.00")
        resp = await apply_invoice(client, headers, title)
        assert resp.status_code == 201, resp.text
        return headers, uid, resp.json()["id"]

    async def _issue(self, client: AsyncClient, finance: dict, iid: int, number: str = "N-1"):
        return await client.post(
            f"/api/admin/v1/invoices/{iid}/issue",
            json={"invoice_number": number},
            headers=finance,
        )

    async def test_issue_records_number_tax_and_notifies(self, client: AsyncClient, sm):
        headers, _uid, iid = await self._pending(client, sm, "inv-a-1@test.local")
        await set_platform_setting(sm, "invoice_tax_rate", "6")
        await set_platform_setting(sm, "invoice_item_name", "Computing service")
        finance = await admin_headers(sm, client, role="finance")
        resp = await self._issue(client, finance, iid, "26312000000000000001")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert (body["status"], body["provider"]) == ("issued", "manual")
        assert body["invoice_number"] == "26312000000000000001"
        assert body["issued_by_name"] == "finance-user"
        assert (body["tax_rate"], body["tax_amount"]) == ("0.0600", "3.40")
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any("26312000000000000001" in n["content"] for n in notes if n["type"] == "invoice")
        resp = await self._issue(client, finance, iid, "N-2")
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.invoiceStateNotIssuable"

    async def test_issue_refused_once_consumption_was_reversed(self, client: AsyncClient, sm):
        """A consumption reversal after the request leaves it above the basis: finance must
        reject it."""
        _headers, uid, iid = await self._pending(client, sm, "inv-a-2@test.local")
        await credit(sm, uid, "20.00", type_="refund", ref_type="bill_hourly")
        finance = await admin_headers(sm, client, role="finance")
        resp = await self._issue(client, finance, iid)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.invoiceExceedsBasis"

    async def test_reject_releases_amount_and_notifies(self, client: AsyncClient, sm):
        headers, _uid, iid = await self._pending(client, sm, "inv-a-3@test.local")
        finance = await admin_headers(sm, client, role="finance")
        resp = await client.post(
            f"/api/admin/v1/invoices/{iid}/reject",
            json={"reason": "title does not match the contract"},
            headers=finance,
        )
        assert resp.status_code == 200 and resp.json()["status"] == "rejected"
        assert (await summary(client, headers))["available"] == "60.00"
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any("title does not match the contract" in n["content"] for n in notes)

    async def test_user_reverse_request_decline_and_complete(self, client: AsyncClient, sm):
        headers, _uid, iid = await self._pending(client, sm, "inv-a-4@test.local")
        finance = await admin_headers(sm, client, role="finance")
        assert (await self._issue(client, finance, iid)).status_code == 200
        resp = await client.post(
            f"/api/v1/billing/invoices/{iid}/reverse",
            json={"reason": "title_error", "note": "wrong company"},
            headers=headers,
        )
        assert resp.status_code == 200 and resp.json()["status"] == "reversing"
        assert (await summary(client, headers))["available"] == "0.00"
        resp = await client.post(
            f"/api/admin/v1/invoices/{iid}/reverse/decline",
            json={"reason": "the title matches the contract"},
            headers=finance,
        )
        assert resp.status_code == 200 and resp.json()["status"] == "issued"
        await client.post(
            f"/api/v1/billing/invoices/{iid}/reverse",
            json={"reason": "refund"},
            headers=headers,
        )
        resp = await client.post(
            f"/api/admin/v1/invoices/{iid}/reverse",
            json={"reason": "buyer asked for a refund"},
            headers=finance,
        )
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "billing.invoiceRedNumberRequired"
        resp = await client.post(
            f"/api/admin/v1/invoices/{iid}/reverse",
            json={"reason": "buyer asked for a refund", "red_invoice_number": "R-1"},
            headers=finance,
        )
        assert resp.status_code == 200, resp.text
        assert (resp.json()["status"], resp.json()["red_invoice_number"]) == ("reversed", "R-1")
        assert (await summary(client, headers))["available"] == "60.00"
        kinds = [
            n["title"]
            for n in (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        ]
        assert len(kinds) == 3

    async def test_send_needs_a_provider(self, client: AsyncClient, sm):
        _headers, _uid, iid = await self._pending(client, sm, "inv-a-5@test.local")
        finance = await admin_headers(sm, client, role="finance")
        resp = await client.post(f"/api/admin/v1/invoices/{iid}/send", headers=finance)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.invoiceProviderManual"

    async def test_files_upload_download_and_gates(self, client: AsyncClient, sm):
        headers, _uid, iid = await self._pending(client, sm, "inv-a-6@test.local")
        finance = await admin_headers(sm, client, role="finance")
        upload = {"role": "blue", "format": "pdf", "filename": "inv.pdf", "content_base64": PDF}
        url = f"/api/admin/v1/invoices/{iid}/files"
        resp = await client.post(url, json=upload, headers=finance)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.invoiceFileNotAllowed"
        await self._issue(client, finance, iid)
        bad = {**upload, "content_base64": base64.b64encode(b"<html>").decode()}
        resp = await client.post(url, json=bad, headers=finance)
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "billing.invoiceFileInvalid"
        resp = await client.post(url, json={**upload, "role": "red"}, headers=finance)
        assert resp.status_code == 409
        resp = await client.post(url, json=upload, headers=finance)
        assert resp.status_code == 200, resp.text
        (meta,) = resp.json()["files"]
        mine = (await client.get(f"/api/v1/billing/invoices/{iid}", headers=headers)).json()
        assert [f["id"] for f in mine["files"]] == [meta["id"]]
        got = await client.get(
            f"/api/v1/billing/invoices/{iid}/files/{meta['id']}", headers=headers
        )
        assert got.status_code == 200
        assert (got.json()["content_base64"], got.json()["content_type"]) == (
            PDF,
            "application/pdf",
        )
        resp = await client.post(url, json={**upload, "filename": "again.pdf"}, headers=finance)
        assert [f["filename"] for f in resp.json()["files"]] == ["again.pdf"]

    async def test_list_masks_filters_and_pages(self, client: AsyncClient, sm):
        for i in range(3):
            await self._pending(client, sm, f"inv-a-7{i}@test.local")
        finance = await admin_headers(sm, client, role="finance")
        page = (
            await client.get("/api/admin/v1/invoices", params={"limit": 2}, headers=finance)
        ).json()
        assert len(page["items"]) == 2 and page["next_cursor"]
        assert all(r["title"] != COMPANY["name"] for r in page["items"])
        rest = (
            await client.get(
                "/api/admin/v1/invoices", params={"cursor": page["next_cursor"]}, headers=finance
            )
        ).json()
        assert len(rest["items"]) == 1
        plain = (
            await client.get("/api/admin/v1/invoices", params={"reveal": True}, headers=finance)
        ).json()
        assert {r["title"] for r in plain["items"]} == {COMPANY["name"]}
        number = plain["items"][0]["request_no"]
        hit = (
            await client.get("/api/admin/v1/invoices", params={"q": number}, headers=finance)
        ).json()
        assert [r["request_no"] for r in hit["items"]] == [number]
        none = (
            await client.get("/api/admin/v1/invoices", params={"status": "issued"}, headers=finance)
        ).json()
        assert none["items"] == []

    async def test_detail_carries_the_owners_summary(self, client: AsyncClient, sm):
        _headers, _uid, iid = await self._pending(client, sm, "inv-a-8@test.local")
        finance = await admin_headers(sm, client, role="finance")
        resp = await client.get(f"/api/admin/v1/invoices/{iid}", headers=finance)
        assert resp.status_code == 200, resp.text
        assert resp.json()["summary"]["invoiced"] == "60.00"
        assert resp.json()["invoice"]["title"] == COMPANY["name"]

    async def test_readonly_cannot_read_invoices(self, client: AsyncClient, sm):
        readonly = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/invoices", headers=readonly)
        assert resp.status_code == 403


class TestRefundInterplay:
    async def _allocated_and_invoiced(self, client: AsyncClient, sm, prefix: str):
        """A payer who allocated all their cash, invoiced it, then reclaimed it: the balance is
        back but every unit of cash is invoiced."""
        payer, payer_id = await user_headers_with_id(client, f"{prefix}-p@test.local")
        _member, member_id = await user_headers_with_id(client, f"{prefix}-m@test.local")
        order = await paid_order(client, payer, "100.00")
        for src, dst, ref in ((payer_id, member_id, "a"), (member_id, payer_id, "r")):
            async with sm() as session:
                await billing_service.transfer_balance(
                    session,
                    from_user_id=src,
                    to_user_id=dst,
                    amount=Decimal("100.00"),
                    ref_id=f"{prefix}-{ref}",
                    remark_out="out",
                    remark_in="in",
                )
                await session.commit()
            if ref == "a":
                title = await add_title(client, payer)
                assert (await apply_invoice(client, payer, title)).status_code == 201
        return payer, order

    async def test_invoiced_cash_cannot_be_refunded(self, client: AsyncClient, sm):
        payer, order = await self._allocated_and_invoiced(client, sm, "inv-rf-1")
        s = await summary(client, payer)
        assert (s["invoiced"], s["available"], s["shortfall"]) == ("100.00", "0.00", "100.00")
        eligible = (
            await client.get("/api/v1/wallet/refunds/eligible-orders", headers=payer)
        ).json()
        assert eligible[0]["reason_code"] == "invoiced"
        resp = await apply_refund(client, payer, order["order_no"], "50.00")
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.refundInvoiced"

    async def test_refund_possible_after_the_invoice_is_withdrawn(self, client: AsyncClient, sm):
        payer, order = await self._allocated_and_invoiced(client, sm, "inv-rf-2")
        async with sm() as session:
            inv = (await session.execute(select(Invoice))).scalar_one()
            iid = inv.id
        await client.post(f"/api/v1/billing/invoices/{iid}/cancel", headers=payer)
        resp = await apply_refund(client, payer, order["order_no"], "100.00")
        assert resp.status_code == 201, resp.text

    async def test_pending_refund_is_withheld_from_cash(self, client: AsyncClient, sm):
        """A refund in flight lowers the cash an invoice may cover."""
        headers, uid = await user_headers_with_id(client, "inv-rf-3@test.local")
        order = await paid_order(client, headers, "100.00")
        await consume(sm, uid, "30.00")
        assert (await apply_refund(client, headers, order["order_no"], "70.00")).status_code == 201
        s = await summary(client, headers)
        assert (s["paid"], s["available"]) == ("30.00", "30.00")


@pytest.mark.parametrize("path", ["/api/v1/billing/invoices/summary", "/api/v1/billing/invoices"])
async def test_user_endpoints_need_sign_in(client: AsyncClient, path: str):
    assert (await client.get(path)).status_code == 401
