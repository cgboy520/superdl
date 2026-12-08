"""Filter, masking and audit contracts of the admin CSV exports."""

from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import csvexport
from app.core.timeutil import billing_offset_minutes, now_utc
from tests.helpers import admin_headers, fund_wallet, register

pytestmark = pytest.mark.usefixtures("fake")


async def _make_orders(sm: async_sessionmaker[AsyncSession], count: int = 2) -> None:
    from app.modules.billing.models import Order

    async with sm() as session:
        for i in range(count):
            session.add(
                Order(
                    order_no=f"SDL-EXP-{i}",
                    user_id=1,
                    amount=Decimal("10.00"),
                    channel="mock",
                    status="paid" if i == 0 else "pending",
                    expires_at=now_utc() + timedelta(minutes=30),
                )
            )
        await session.commit()


class TestOrdersExport:
    async def test_csv_rows_and_filters(self, client: AsyncClient, sm):
        await _make_orders(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-exp")
        resp = await client.get("/api/admin/v1/orders/export", headers=fin)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/csv")
        text = resp.text
        assert text.startswith("﻿")
        lines = text.splitlines()
        assert lines[0].lstrip("﻿").startswith("Order no")
        assert csvexport.utc_suffix(billing_offset_minutes()) in text
        assert any("SDL-EXP-0" in line and "Paid" in line for line in lines)
        resp = await client.get(
            "/api/admin/v1/orders/export", params={"status": "pending"}, headers=fin
        )
        only_pending = resp.text
        assert "SDL-EXP-1" in only_pending and "SDL-EXP-0" not in only_pending

    async def test_lang_defaults_to_profile_locale(self, client: AsyncClient, sm, monkeypatch):
        """cn profile + omitted lang → Chinese headers; an explicit lang always wins."""
        from app.core.config import get_settings

        await _make_orders(sm, 1)
        fin = await admin_headers(sm, client, role="finance", username="fin-lang")
        monkeypatch.setattr(get_settings(), "compliance_profile", "cn")
        zh = await client.get("/api/admin/v1/orders/export", headers=fin)
        assert zh.text.lstrip("\ufeff").startswith("订单号")  # cjk-ok
        en = await client.get("/api/admin/v1/orders/export", params={"lang": "en-US"}, headers=fin)
        assert en.text.lstrip("\ufeff").startswith("Order no")
        monkeypatch.setattr(get_settings(), "compliance_profile", None)
        zh_explicit = await client.get(
            "/api/admin/v1/orders/export", params={"lang": "zh-CN"}, headers=fin
        )
        assert zh_explicit.text.lstrip("\ufeff").startswith("订单号")  # cjk-ok


async def _make_refunds(sm: async_sessionmaker[AsyncSession], count: int = 2) -> None:
    from app.modules.billing.models import RefundRequest

    async with sm() as session:
        for i in range(count):
            session.add(
                RefundRequest(
                    refund_no=f"R20260101-E{i}",
                    user_id=1,
                    order_no=f"SDL-EXP-RF{i}",
                    amount=Decimal("10.00"),
                    reason="duplicate charge",
                    status="pending" if i == 0 else "paid",
                    payout_channel=None if i == 0 else "offline",
                    payout_ref=None if i == 0 else "PAY-REF-1",
                )
            )
        await session.commit()


class TestRefundsExport:
    async def test_csv_rows_and_filters(self, client: AsyncClient, sm):
        await _make_refunds(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-exp-rf")
        resp = await client.get("/api/admin/v1/refunds/export", headers=fin)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/csv")
        text = resp.text
        assert text.startswith("﻿")
        lines = text.splitlines()
        assert lines[0].lstrip("﻿").startswith("Refund no")
        assert csvexport.utc_suffix(billing_offset_minutes()) in text
        assert any("R20260101-E0" in line and "Pending review" in line for line in lines)
        assert any(
            "R20260101-E1" in line and "Offline transfer" in line and "PAY-REF-1" in line
            for line in lines
        )
        resp = await client.get(
            "/api/admin/v1/refunds/export", params={"status": "paid"}, headers=fin
        )
        only_paid = resp.text
        assert "R20260101-E1" in only_paid and "R20260101-E0" not in only_paid
        today = now_utc().date().isoformat()
        by_day = (
            await client.get("/api/admin/v1/refunds/export", params={"day": today}, headers=fin)
        ).text
        assert "R20260101-E0" in by_day
        yesterday = (now_utc() - timedelta(days=1)).date().isoformat()
        by_yday = (
            await client.get("/api/admin/v1/refunds/export", params={"day": yesterday}, headers=fin)
        ).text
        assert "R20260101-E0" not in by_yday


async def _make_invoices(sm: async_sessionmaker[AsyncSession], count: int = 2) -> None:
    from app.modules.billing.models import InvoiceRequest

    async with sm() as session:
        for i in range(count):
            session.add(
                InvoiceRequest(
                    user_id=1,
                    period=f"2026-{7 + i:02d}",
                    title_type="company",
                    title=f"示例科技(深圳)有限公司{i}号",  # CJK title: exercises masking  # cjk-ok
                    tax_id="91440300MA5F000000",
                    email=f"ap{i}@example.com",
                    amount=Decimal("100.00"),
                    status="submitted" if i == 0 else "issued",
                    invoice_no=None if i == 0 else f"INV-2026-000{i}",
                )
            )
        await session.commit()


class TestInvoicesExport:
    async def test_csv_rows_and_filters(self, client: AsyncClient, sm):
        await _make_invoices(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-exp-iv")
        resp = await client.get("/api/admin/v1/invoices/export", headers=fin)
        assert resp.status_code == 200
        text = resp.text
        assert text.startswith("﻿")
        lines = text.splitlines()
        assert lines[0].lstrip("﻿").startswith("Invoice no")
        assert any("2026-07" in line and "In review" in line for line in lines)
        assert any("INV-2026-0001" in line and "Issued" in line for line in lines)
        by_status = (
            await client.get(
                "/api/admin/v1/invoices/export", params={"status": "issued"}, headers=fin
            )
        ).text
        assert "INV-2026-0001" in by_status and "2026-07" not in by_status
        by_period = (
            await client.get(
                "/api/admin/v1/invoices/export", params={"period": "2026-07"}, headers=fin
            )
        ).text
        assert "2026-07" in by_period and "INV-2026-0001" not in by_period


class TestInvoicePiiGate:
    """Invoice export: finance only, masked by default, plaintext on request, every export leaves
    a trace."""

    async def test_masked_by_default(self, client: AsyncClient, sm):
        """Title and email masked unless reveal is asked for."""
        await _make_invoices(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-mask-iv")

        csv_text = (await client.get("/api/admin/v1/invoices/export", headers=fin)).text
        assert "示例科技(深圳)有限公司0号" not in csv_text  # cjk-ok
        assert "ap0@example.com" not in csv_text
        assert "示***********" in csv_text  # cjk-ok
        assert "91440300MA5F000000" in csv_text

        rows = (await client.get("/api/admin/v1/invoices", headers=fin)).json()
        assert all(r["title"].startswith("示*") and "***@" in r["email"] for r in rows), (  # cjk-ok
            rows
        )  # cjk-ok

    async def test_readonly_cannot_reveal(self, client: AsyncClient, sm):
        await _make_invoices(sm)
        ro = await admin_headers(sm, client, role="readonly", username="ro-reveal-iv")
        for path in ("/api/admin/v1/invoices", "/api/admin/v1/invoices/export"):
            resp = await client.get(path, params={"reveal": True}, headers=ro)
            assert resp.status_code == 403, path
            assert "ap0@example.com" not in resp.text

    async def test_reveal_is_audited_with_row_count(self, client: AsyncClient, sm):
        """A plaintext export writes one audit row with the filters and the actual row count."""
        from app.core.audit import AuditLog

        await _make_invoices(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-reveal-iv")
        resp = await client.get(
            "/api/admin/v1/invoices/export",
            params={"reveal": True, "status": "submitted"},
            headers=fin,
        )
        assert resp.status_code == 200
        assert "示例科技(深圳)有限公司0号" in resp.text and "ap0@example.com" in resp.text  # cjk-ok

        async with sm() as session:
            row = (
                await session.execute(
                    select(AuditLog).where(AuditLog.target == "invoice-identity:export")
                )
            ).scalar_one()
        assert row.actor_type == "admin"
        assert row.detail == {
            "rows": 1,
            "reveal": True,
            "status": "submitted",
            "period": None,
            "format": "csv",
        }
        assert row.request_id == resp.headers["x-request-id"]

    async def test_json_reveal_is_audited(self, client: AsyncClient, sm):
        """The JSON list and the CSV share the level: a plaintext read is audited alike."""
        from app.core.audit import AuditLog

        await _make_invoices(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-reveal-json")
        resp = await client.get("/api/admin/v1/invoices", params={"reveal": True}, headers=fin)
        assert resp.status_code == 200
        assert any(r["title"] == "示例科技(深圳)有限公司0号" for r in resp.json())  # cjk-ok
        async with sm() as session:
            row = (
                await session.execute(
                    select(AuditLog).where(AuditLog.target == "invoice-identity:reveal")
                )
            ).scalar_one()
        assert row.detail == {"rows": 2, "status": None, "period": None, "format": "json"}


async def _make_adjustments(sm: async_sessionmaker[AsyncSession], count: int = 2) -> None:
    from app.modules.adminapi.models import AdminAdjustment

    async with sm() as session:
        for i in range(count):
            session.add(
                AdminAdjustment(
                    user_id=i + 1,
                    amount=Decimal("5.00") if i == 0 else Decimal("-3.00"),
                    reason=f"compensation ticket T2026{i}",
                    created_by=1,
                )
            )
        await session.commit()


class TestAdjustmentsExport:
    async def test_csv_rows_and_filters(self, client: AsyncClient, sm):
        await _make_adjustments(sm)
        fin = await admin_headers(sm, client, role="finance", username="fin-exp-adj")
        resp = await client.get("/api/admin/v1/adjustments/export", headers=fin)
        assert resp.status_code == 200
        text = resp.text
        assert text.startswith("﻿")
        lines = text.splitlines()
        assert lines[0].lstrip("﻿") == "ID,User ID,Amount (USD),Reason,Created by,Created at"
        assert any(line.startswith("1,1,5.00,compensation ticket T20260,1,") for line in lines)
        assert any(line.startswith("2,2,-3.00,compensation ticket T20261,1,") for line in lines)
        by_uid = (
            await client.get("/api/admin/v1/adjustments/export", params={"user_id": 2}, headers=fin)
        ).text
        assert "compensation ticket T20261" in by_uid and "compensation ticket T20260" not in by_uid


class TestTenantLedgerExport:
    async def test_rows_match_ledger(self, client: AsyncClient, sm):
        data = await register(client, "u13688880001@test.local")
        uid = data["user"]["id"]
        await fund_wallet(sm, uid, "66.00")
        ops = await admin_headers(sm, client, role="ops", username="ops-exp-ledger")
        resp = await client.get(f"/api/admin/v1/tenants/{uid}/ledger/export", headers=ops)
        assert resp.status_code == 200
        text = resp.text
        assert "Recharge" in text and "66.00" in text and "test-fund" in text
        assert csvexport.TRUNCATED_MARKER not in text
        user_headers = {"Authorization": f"Bearer {data['access_token']}"}
        mine_resp = await client.get("/api/v1/billing/export?dataset=ledger", headers=user_headers)
        assert len(mine_resp.text.splitlines()) == len(text.splitlines())


class TestAuditExport:
    async def test_filtered_rows_new_columns_and_audited(self, client: AsyncClient, sm):
        """The export follows the list filters, carries action key / category / request id, and
        the export itself is audited."""
        from app.core.audit import AuditLog

        h = await admin_headers(sm, client)
        user = await register(client, "u13688880002@test.local")
        uid = user["user"]["id"]
        frozen = await client.post(f"/api/admin/v1/tenants/{uid}/freeze", headers=h)
        assert frozen.status_code == 200, frozen.text

        resp = await client.get(
            "/api/admin/v1/audit/export", params={"category": "operator"}, headers=h
        )
        assert resp.status_code == 200
        lines = resp.text.lstrip("﻿").splitlines()
        assert lines[0].endswith("Action key,Category,Request ID")
        freeze_row = next(line for line in lines if "admin_freeze_tenant" in line)
        assert f",user:{uid}," in freeze_row and ",operator," in freeze_row
        assert frozen.headers["x-request-id"] in freeze_row
        assert "admin_login" not in resp.text
        assert csvexport.TRUNCATED_MARKER not in resp.text

        auth_only = (
            await client.get("/api/admin/v1/audit/export", params={"category": "auth"}, headers=h)
        ).text
        assert "admin_login" in auth_only and "admin_freeze_tenant" not in auth_only
        by_key = (
            await client.get(
                "/api/admin/v1/audit/export",
                params={"action_key": "admin_freeze_tenant"},
                headers=h,
            )
        ).text
        assert len(by_key.strip().splitlines()) == 2
        async with sm() as session:
            hits = (
                (await session.execute(select(AuditLog).where(AuditLog.target == "audit:export")))
                .scalars()
                .all()
            )
        assert len(hits) == 3


class TestReconciliationExport:
    async def test_totals_row_and_bad_day(self, client: AsyncClient, sm):
        fin = await admin_headers(sm, client, role="finance", username="fin-exp-recon")
        day = now_utc().date().isoformat()
        resp = await client.get(
            "/api/admin/v1/reconciliation/export", params={"day": day}, headers=fin
        )
        assert resp.status_code == 200
        assert resp.text.splitlines()[1].startswith("TOTAL,")
        bad = await client.get(
            "/api/admin/v1/reconciliation/export", params={"day": "bad"}, headers=fin
        )
        assert bad.status_code == 400
