"""Nuonuo and Baiwang adapters against scripted service answers (httpx MockTransport, no real
service is called): request signing, the fields sent for issue and red-flush, how answers map to
outcomes and retry classes, the token shared through the database and its renewal, layout file
downloads, and the configuration finding for missing credentials."""

# pyright: reportPrivateUsage=false

import dataclasses
import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select

from app.core.platform_config import RuntimeConfig, compute_config_warnings
from app.modules.billing.invoice_providers import (
    InvoiceLine,
    IssueRequest,
    Party,
    ProviderError,
    ReverseRequest,
    baiwang,
    nuonuo,
    shared,
)
from app.modules.billing.models import InvoiceProviderToken
from app.modules.billing.schemas import INVOICE_FILE_MAX_BYTES

PDF = b"%PDF-1.7 blue"
TOO_BIG_OFD = b"PK\x03\x04" + b"x" * INVOICE_FILE_MAX_BYTES
FILES = {"https://files.test/inv.pdf": PDF, "https://files.test/inv.ofd": TOO_BIG_OFD}
SELLER = Party(
    name="Seller Co.",
    tax_id="91310000MA1K0000X0",
    address="Shanghai",
    phone="021-12345678",
    bank="Bank of Seller 6222",
)
BUYER = Party(
    name="Example Tech Co., Ltd.",
    tax_id="91440101327598294H",
    address="Guangzhou",
    phone="020-1234",
    bank="ICBC Guangzhou",
    account="6222000011112222",
)
BLUE = "B261221083015a1b2c3"
RED = "R261221090000d4e5f6"


def issue_req(kind: str = "special") -> IssueRequest:
    return IssueRequest(
        serial=BLUE,
        kind=kind,  # type: ignore[arg-type]
        buyer=BUYER,
        seller=SELLER,
        line=InvoiceLine(
            name="Computing service",
            tax_code="3040201000000000000",
            amount=Decimal("60.00"),
            tax_rate=Decimal("0.0600"),
            tax_amount=Decimal("3.40"),
        ),
        email="buyer@test.local",
        drawer="Clerk",
    )


def reverse_req(**over: Any) -> ReverseRequest:
    fields: dict[str, Any] = {
        "serial": RED,
        "kind": "ordinary",
        "original_number": "26312000000000000042",
        "original_issued_at": datetime(2026, 12, 21, tzinfo=UTC),
        "amount": Decimal("60.00"),
        "reason": "refund",
        "seller": SELLER,
        "buyer": BUYER,
    }
    return ReverseRequest(**(fields | over))


class Script:
    """Queued answers per service method (the last one repeats), the calls received and the
    tokens handed out."""

    def __init__(self) -> None:
        self.answers: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, dict[str, Any], str]] = []
        self.tokens = 0
        self.downloads: list[str] = []

    def answer(self, method: str, *bodies: dict[str, Any]) -> None:
        self.answers[method] = list(bodies)

    def next(self, method: str) -> dict[str, Any]:
        queue = self.answers[method]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def methods(self) -> list[str]:
        return [m for m, _, _ in self.calls]

    def file(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if url.startswith("https://files.test/"):
            self.downloads.append(url)
            return httpx.Response(200, content=FILES[url]) if url in FILES else httpx.Response(404)
        return None


def _transport(handle: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
    return httpx.MockTransport(handle)


# Nuonuo ---------------------------------------------------------------------------------------

NUONUO_CFG = dataclasses.replace(
    RuntimeConfig(),
    invoice_nuonuo_app_key="app-key",
    invoice_nuonuo_app_secret="app-secret",
    invoice_seller_tax_id=SELLER.tax_id,
)


def nuonuo_provider(script: Script, cfg: RuntimeConfig = NUONUO_CFG) -> nuonuo.NuonuoProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if (downloaded := script.file(request)) is not None:
            return downloaded
        if str(request.url) == nuonuo.TOKEN_URL:
            form = parse_qs(request.content.decode())
            assert form == {
                "client_id": ["app-key"],
                "client_secret": ["app-secret"],
                "grant_type": ["client_credentials"],
            }
            script.tokens += 1
            return httpx.Response(
                200, json={"access_token": f"token-{script.tokens}", "expires_in": "86400"}
            )
        q = request.url.params
        content = request.content.decode()
        assert request.headers["X-Nuonuo-Sign"] == nuonuo.sign(
            "app-secret", "app-key", q["senid"], q["nonce"], q["timestamp"], content
        )
        assert (q["appkey"], request.headers["userTax"]) == ("app-key", SELLER.tax_id)
        method = request.headers["method"]
        script.calls.append((method, json.loads(content), request.headers["accessToken"]))
        return httpx.Response(200, json=script.next(method))

    return nuonuo.NuonuoProvider(cfg, transport=_transport(handle))


def test_nuonuo_signature_matches_the_official_sdk():
    """Vector computed with Nuonuo's Python SDK function: a different string or key order is
    refused by the gateway (070601)."""
    content = json.dumps({"name": "中文"}, ensure_ascii=False, separators=(",", ":"))  # cjk-ok
    assert (
        nuonuo.sign("secret", "app", "a" * 32, "12345678", "1700000000", content)
        == "4BzcKzrcoqxPis0W/W3X2ae0uIo="
    )


async def test_nuonuo_issue_sends_one_tax_inclusive_line(sm):
    script = Script()
    script.answer(nuonuo.ISSUE, {"code": "E0000", "result": {"invoiceSerialNum": "2026"}})
    await nuonuo_provider(script).issue(issue_req())
    ((method, body, token),) = script.calls
    order = body["order"]
    assert (method, token) == (nuonuo.ISSUE, "token-1")
    assert {
        k: order[k] for k in ("orderNo", "invoiceType", "invoiceLine", "pushMode", "email")
    } == {
        "orderNo": BLUE,
        "invoiceType": "1",
        "invoiceLine": "bs",
        "pushMode": "0",
        "email": "buyer@test.local",
    }
    assert (order["salerTaxNum"], order["buyerTaxNum"], order["clerk"]) == (
        SELLER.tax_id,
        BUYER.tax_id,
        "Clerk",
    )
    assert order["buyerAccount"] == "ICBC Guangzhou 6222000011112222"
    assert "remark" not in order and "payee" not in order
    assert order["invoiceDetail"] == [
        {
            "goodsName": "Computing service",
            "goodsCode": "3040201000000000000",
            "withTaxFlag": "1",
            "taxRate": "0.06",
            "taxIncludedAmount": "60.00",
            "taxExcludedAmount": "56.60",
            "tax": "3.40",
            "invoiceLineProperty": "0",
        }
    ]


async def test_nuonuo_token_is_shared_and_renewed_once_when_rejected(sm):
    """Every process uses the stored token (Nuonuo allows 50 tokens a month and each new one
    revokes the previous); a rejected token is renewed once and the call repeated."""
    script = Script()
    script.answer(nuonuo.ISSUE, {"code": "E0000"})
    await nuonuo_provider(script).issue(issue_req())
    await nuonuo_provider(script).issue(issue_req())
    assert script.tokens == 1
    async with sm() as session:
        row = (await session.execute(select(InvoiceProviderToken))).scalar_one()
        assert row.provider == "nuonuo" and row.token != "token-1"
    script.answer(nuonuo.ISSUE, {"code": "070301", "describe": "token mismatch"}, {"code": "E0000"})
    await nuonuo_provider(script).issue(issue_req())
    assert script.tokens == 2
    assert [t for _, _, t in script.calls[-2:]] == ["token-1", "token-2"]


async def test_nuonuo_answers_map_to_retry_classes(sm):
    """A repeated order number is the accepted call again (no second invoice); a refusal goes
    back to finance at once; service errors are retried."""
    script = Script()
    provider = nuonuo_provider(script)
    script.answer(nuonuo.ISSUE, {"code": "E9106", "describe": "duplicate order"})
    await provider.issue(issue_req())
    script.answer(nuonuo.ISSUE, {"code": "E9302", "describe": "tax ID mismatch"})
    with pytest.raises(ProviderError, match="E9302") as refused:
        await provider.issue(issue_req())
    assert refused.value.permanent
    script.answer(nuonuo.ISSUE, {"code": "040102", "describe": "busy"})
    with pytest.raises(ProviderError) as busy:
        await provider.issue(issue_req())
    assert not busy.value.permanent


async def test_nuonuo_query_maps_rows_and_keeps_good_files(sm):
    script = Script()
    provider = nuonuo_provider(script)
    row = {
        "orderNo": BLUE,
        "status": "2",
        "allElectronicInvoiceNumber": "26312000000000000042",
        "invoiceTime": 1766305815000,
        "pdfUrl": "http://files.test/inv.pdf",
        "ofdUrl": "https://files.test/inv.ofd",
    }
    script.answer(nuonuo.QUERY, {"code": "E0000", "result": [row]})
    result = await provider.query(BLUE, "issue")
    assert (result.status, result.invoice_number) == ("issued", "26312000000000000042")
    assert result.issued_at == datetime(2025, 12, 21, 8, 30, 15, tzinfo=UTC)
    assert [(f.format, f.filename, f.content) for f in result.files] == [
        ("pdf", "26312000000000000042.pdf", PDF)
    ]
    assert "https://files.test/inv.pdf" in script.downloads
    script.answer(
        nuonuo.QUERY,
        {"code": "E0000", "result": [row | {"status": "22", "failCause": "face check due"}]},
    )
    failed = await provider.query(BLUE, "issue")
    assert (failed.status, failed.error) == (
        "failed",
        "face check due (invoice 26312000000000000042)",
    )
    script.answer(nuonuo.QUERY, {"code": "E0000", "result": [row | {"status": "20"}]})
    assert (await provider.query(BLUE, "issue")).status == "processing"
    script.answer(nuonuo.QUERY, {"code": "E9500", "describe": "not found"})
    assert (await provider.query(BLUE, "issue")).status == "processing"


async def test_nuonuo_red_flush_through_a_seller_confirmation(sm):
    script = Script()
    provider = nuonuo_provider(script)
    empty = {"code": "E0000", "result": {"total": 0, "list": []}}
    script.answer(nuonuo.RED_CONFIRM_QUERY, empty)
    script.answer(nuonuo.RED_CONFIRM, {"code": "E0000", "result": RED})
    await provider.reverse(reverse_req())
    assert script.methods()[-2:] == [nuonuo.RED_CONFIRM_QUERY, nuonuo.RED_CONFIRM]
    sent = script.calls[-1][1]
    assert {k: sent[k] for k in ("billId", "orderNo", "blueInvoiceLine", "redReason")} == {
        "billId": RED,
        "orderNo": RED,
        "blueInvoiceLine": "pc",
        "redReason": "3",
    }
    assert (sent["blueElecInvoiceNumber"], sent["applySource"]) == ("26312000000000000042", "0")
    waiting = {"code": "E0000", "result": {"total": 1, "list": [{"billStatus": "02"}]}}
    script.answer(nuonuo.RED_CONFIRM_QUERY, waiting)
    calls = len(script.calls)
    await provider.reverse(reverse_req())
    assert len(script.calls) == calls + 1
    script.answer(nuonuo.QUERY, {"code": "E9500"})
    assert (await provider.query(RED, "reverse")).status == "processing"
    expired = {"billStatus": "07", "billMessage": "buyer did not confirm in 72 hours"}
    script.answer(nuonuo.RED_CONFIRM_QUERY, {"code": "E0000", "result": {"list": [expired]}})
    result = await provider.query(RED, "reverse")
    assert (result.status, result.error) == ("failed", "buyer did not confirm in 72 hours")
    with pytest.raises(ProviderError) as by_buyer:
        await provider.reverse(reverse_req(red_confirmation_no="4403"))
    assert by_buyer.value.permanent


async def test_nuonuo_without_credentials_refuses_for_good(sm):
    provider = nuonuo_provider(
        Script(), dataclasses.replace(NUONUO_CFG, invoice_nuonuo_app_secret="")
    )
    with pytest.raises(ProviderError) as missing:
        await provider.issue(issue_req())
    assert missing.value.permanent


# Baiwang --------------------------------------------------------------------------------------

BAIWANG_CFG = dataclasses.replace(
    RuntimeConfig(),
    invoice_baiwang_app_key="1002948",
    invoice_baiwang_app_secret="bw-secret",
    invoice_baiwang_username="seller-admin",
    invoice_baiwang_password="pw",
    invoice_baiwang_user_salt="salt",
    invoice_seller_tax_id=SELLER.tax_id,
)


def baiwang_provider(script: Script) -> baiwang.BaiwangProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if (downloaded := script.file(request)) is not None:
            return downloaded
        params = dict(request.url.params)
        content = request.content.decode()
        if params["method"] == baiwang.TOKEN:
            assert (params["grant_type"], params["client_id"]) == ("password", "1002948")
            assert json.loads(content) == {
                "username": "seller-admin",
                "password": baiwang.password_digest("pw", "salt"),
                "client_secret": "bw-secret",
            }
            script.tokens += 1
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "response": {"access_token": f"bw-{script.tokens}", "expires_in": 7200},
                },
            )
        signature = params.pop("sign")
        assert signature == baiwang.sign(params, content, "bw-secret")
        assert (params["appKey"], params["version"], params["type"]) == ("1002948", "6.0", "sync")
        script.calls.append((params["method"], json.loads(content), params["token"]))
        answer = script.next(params["method"])
        if "status_code" in answer:
            return httpx.Response(answer["status_code"], text="bad gateway")
        return httpx.Response(200, json=answer)

    return baiwang.BaiwangProvider(BAIWANG_CFG, transport=_transport(handle))


def test_baiwang_signature_and_password_digest():
    """MD5 over secret + sorted non-empty pairs + body + secret, upper-case; the password grant
    sends SHA-1(MD5(password + salt)). Either wrong is refused (100007 / bad credentials)."""
    expected = hashlib.md5(b"sa1b2{}s").hexdigest().upper()
    assert baiwang.sign({"b": "2", "a": "1", "c": ""}, "{}", "s") == expected
    inner = hashlib.md5(b"pwsalt").hexdigest()
    assert baiwang.password_digest("pw", "salt") == hashlib.sha1(inner.encode()).hexdigest()


async def test_baiwang_issue_checks_for_the_order_first(sm):
    """The order number is looked up before issuing, so a retried call never issues twice."""
    script = Script()
    script.answer(baiwang.QUERY, {"success": True, "response": []})
    script.answer(baiwang.ISSUE, {"success": True, "response": {"serialNo": "2512"}})
    await baiwang_provider(script).issue(issue_req(kind="ordinary"))
    assert script.methods() == [baiwang.QUERY, baiwang.ISSUE]
    body = script.calls[-1][1]
    picked = ("orderNo", "invoiceTypeCode", "invoiceType", "priceTaxMark", "pushEmail", "taxNo")
    assert {k: body[k] for k in picked} == {
        "orderNo": BLUE,
        "invoiceTypeCode": "02",
        "invoiceType": "1",
        "priceTaxMark": "1",
        "pushEmail": "buyer@test.local",
        "taxNo": SELLER.tax_id,
    }
    assert (body["buyerBankName"], body["buyerBankNumber"]) == (BUYER.bank, BUYER.account)
    assert body["invoiceDetailList"] == [
        {
            "goodsName": "Computing service",
            "goodsCode": "3040201000000000000",
            "goodsQuantity": "1",
            "goodsPrice": "60.00",
            "goodsTaxRate": "0.06",
            "goodsTotalPriceTax": "60.00",
            "goodsTotalPrice": "56.60",
            "goodsTotalTax": "3.40",
            "invoiceLineNature": "0",
        }
    ]
    script.answer(baiwang.QUERY, {"success": True, "response": [{"orderNo": BLUE, "status": "00"}]})
    await baiwang_provider(script).issue(issue_req())
    assert script.methods()[-1] == baiwang.QUERY and script.tokens == 1


async def test_baiwang_query_maps_rows(sm):
    script = Script()
    provider = baiwang_provider(script)
    row = {
        "orderNo": BLUE,
        "status": "01",
        "digitInvoiceNo": "20002946031400006182",
        "invoiceTime": "2025-07-22 12:57:03",
        "pdfUrl": "https://files.test/inv.pdf",
        "ofdUrl": "",
    }
    script.answer(baiwang.QUERY, {"success": True, "response": [row]})
    result = await provider.query(BLUE, "issue")
    assert (result.status, result.invoice_number) == ("issued", "20002946031400006182")
    assert result.issued_at == datetime(2025, 7, 22, 4, 57, 3, tzinfo=UTC)
    assert [f.format for f in result.files] == ["pdf"]
    script.answer(
        baiwang.QUERY,
        {
            "success": True,
            "response": [row | {"status": "02", "errorMessage": "buyer tax ID invalid"}],
        },
    )
    failed = await provider.query(BLUE, "issue")
    assert (failed.status, failed.error) == ("failed", "buyer tax ID invalid")
    script.answer(baiwang.QUERY, {"success": True, "response": None})
    assert (await provider.query(RED, "reverse")).status == "processing"


async def test_baiwang_errors_map_to_retry_classes(sm):
    script = Script()
    provider = baiwang_provider(script)
    script.answer(
        baiwang.QUERY,
        {"success": False, "errorResponse": {"code": 100002, "message": "token expired"}},
        {"success": True, "response": []},
    )
    assert (await provider.query(BLUE, "issue")).status == "processing"
    assert script.tokens == 2
    script.answer(
        baiwang.QUERY, {"success": False, "errorResponse": {"code": 100006, "message": "remote"}}
    )
    with pytest.raises(ProviderError) as remote:
        await provider.query(BLUE, "issue")
    assert not remote.value.permanent
    script.answer(
        baiwang.QUERY,
        {
            "success": False,
            "errorResponse": {"code": "100001", "subCode": "E1001", "subMessage": "bad"},
        },
    )
    with pytest.raises(ProviderError, match="E1001") as refused:
        await provider.query(BLUE, "issue")
    assert refused.value.permanent
    script.answer(baiwang.QUERY, {"status_code": 502})
    with pytest.raises(ProviderError) as gateway:
        await provider.query(BLUE, "issue")
    assert not gateway.value.permanent


async def test_baiwang_quick_red_flush_of_the_whole_invoice(sm):
    script = Script()
    script.answer(baiwang.QUERY, {"success": True, "response": []})
    script.answer(baiwang.FAST_RED, {"success": True, "response": {"redConfirmSerialNo": "13979"}})
    await baiwang_provider(script).reverse(reverse_req(reason="title_error"))
    assert script.methods() == [baiwang.QUERY, baiwang.FAST_RED]
    assert script.calls[-1][1] == {
        "taxNo": SELLER.tax_id,
        "orderNo": RED,
        "originalDigitInvoiceNo": "26312000000000000042",
        "invoiceTypeCode": "02",
        "fastIssueRedType": "1",
        "redInvoiceLabel": "2",
        "entryIdentity": "01",
    }


# Shared pieces --------------------------------------------------------------------------------


async def test_stored_token_follows_credentials_and_rejection(sm):
    fetched: list[str] = []

    async def fetch():
        fetched.append("t")
        return f"tok-{len(fetched)}", shared.TOKEN_FOREVER

    assert await shared.provider_token("p", "fp-1", fetch) == "tok-1"
    assert await shared.provider_token("p", "fp-1", fetch) == "tok-1"
    assert await shared.provider_token("p", "fp-2", fetch) == "tok-2"
    assert await shared.provider_token("p", "fp-2", fetch, rejected="tok-1") == "tok-2"
    assert await shared.provider_token("p", "fp-2", fetch, rejected="tok-2") == "tok-3"
    assert len(fetched) == 3


def test_amounts_rates_and_times_as_the_services_write_them():
    assert (shared.money(Decimal("56.6")), shared.rate(Decimal("0.1300"))) == ("56.60", "0.13")
    at = datetime(2026, 12, 21, 16, 30, tzinfo=UTC)
    assert shared.cn_time(at) == "2026-12-22 00:30:00"
    assert shared.parse_cn_time("2026-12-22 00:30:00") == at
    assert shared.parse_cn_time("") is None
    assert shared.ttl_of("-1") == shared.TOKEN_FOREVER


def test_provider_without_credentials_is_flagged():
    """The settings page lists the missing credentials before the first invoice fails."""
    cfg = dataclasses.replace(
        RuntimeConfig(),
        invoice_provider="baiwang",
        company_name="Seller Co.",
        invoice_seller_tax_id=SELLER.tax_id,
        invoice_item_name="Computing service",
        invoice_tax_code="3040201000000000000",
        invoice_tax_rate="6",
    )
    codes = [w.code for w in compute_config_warnings(cfg, "dev")]
    assert "config.invoice_credentials" in codes
    complete = dataclasses.replace(
        cfg,
        invoice_baiwang_app_key="k",
        invoice_baiwang_app_secret="s",
        invoice_baiwang_username="u",
        invoice_baiwang_password="p",
        invoice_baiwang_user_salt="salt",
    )
    assert "config.invoice_credentials" not in [
        w.code for w in compute_config_warnings(complete, "dev")
    ]
