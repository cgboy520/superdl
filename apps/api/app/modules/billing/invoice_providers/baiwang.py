"""Baiwang Cloud open platform, small-business e-invoice methods `baiwang.s.*`: fully digital
special (`01`) and ordinary (`02`) e-invoices issued asynchronously under the platform's serial
as the order number; a full red-flush is the quick red-flush, which applies for the seller's
red-letter confirmation and issues the red invoice under its own order number once no
confirmation is needed. Outcomes are queried by order number. The MD5 / SHA-1 digests are the
ones the service's protocol prescribes."""

import hashlib
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.core import crypto
from app.core.platform_config import RuntimeConfig
from app.core.timeutil import now_utc
from app.modules.billing.invoice_providers import shared
from app.modules.billing.invoice_providers.base import (
    Action,
    IssueRequest,
    ProviderError,
    ProviderResult,
    ReverseRequest,
)

NAME = "baiwang"
BAIWANG_CFG_KEYS = (
    "invoice_baiwang_app_key",
    "invoice_baiwang_app_secret",
    "invoice_baiwang_username",
    "invoice_baiwang_password",
    "invoice_baiwang_user_salt",
    "invoice_baiwang_terminal_code",
)
API_URL = "https://openapi.baiwang.com/router/rest"
VERSION = "6.0"

TOKEN = "baiwang.oauth.token"
ISSUE = "baiwang.s.outputinvoice.invoice"
QUERY = "baiwang.s.outputinvoice.query"
FAST_RED = "baiwang.s.outputinvoice.fastRed"

TOKEN_REJECTED = "100002"
#: Gateway answers worth retrying (throttled, remote or internal error, timeout).
TRANSIENT = frozenset({"100005", "100006", "100008", "100009", "100010"})

TYPE_CODES = {"special": "01", "ordinary": "02"}
#: 1 sales return, 2 issued in error, 3 service stopped, 4 sales allowance.
RED_REASONS = {"title_error": "2", "amount_error": "2", "refund": "3", "other": "2"}
FAILED = {"02": "issue failed", "03": "voided", "04": "being voided"}


def sign(params: dict[str, str], content: str, secret: str) -> str:
    """MD5 of secret + sorted non-empty key/value pairs + body + secret, upper-case hex."""
    pairs = "".join(k + v for k, v in sorted(params.items()) if k and v)
    return hashlib.md5((secret + pairs + content + secret).encode()).hexdigest().upper()


def password_digest(password: str, salt: str) -> str:
    """The password grant's password: SHA-1 hex of the MD5 hex of password + user salt."""
    inner = hashlib.md5((password + salt).encode()).hexdigest()
    return hashlib.sha1(inner.encode()).hexdigest()


def _drop_empty(fields: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in fields.items() if v}


def invoice_of(req: IssueRequest, *, terminal: str) -> dict[str, Any]:
    """outputinvoice.invoice: one tax-inclusive line of quantity 1, mailed to the requester."""
    excluded, tax = shared.split_tax(req.line)
    assert req.line.tax_rate is not None
    payload: dict[str, Any] = _drop_empty(
        {
            "taxNo": req.seller.tax_id,
            "orderNo": req.serial,
            "orderDateTime": shared.cn_time(now_utc()),
            "invoiceTypeCode": TYPE_CODES[req.kind],
            "invoiceType": "1",
            "invoiceSpecialMark": "00",
            "priceTaxMark": "1",
            "buyerName": req.buyer.name,
            "buyerTaxNo": req.buyer.tax_id,
            "buyerAddress": req.buyer.address,
            "buyerTelephone": req.buyer.phone,
            "buyerBankName": req.buyer.bank,
            "buyerBankNumber": req.buyer.account,
            "drawer": req.drawer,
            "payee": req.payee,
            "checker": req.reviewer,
            "remarks": req.remark,
            "pushEmail": req.email,
            "invoiceTerminalCode": terminal,
        }
    )
    payload["invoiceDetailList"] = [
        _drop_empty(
            {
                "goodsName": req.line.name,
                "goodsCode": req.line.tax_code,
                "goodsQuantity": "1",
                "goodsPrice": shared.money(req.line.amount),
                "goodsTaxRate": shared.rate(req.line.tax_rate),
                "goodsTotalPriceTax": shared.money(req.line.amount),
                "goodsTotalPrice": shared.money(excluded),
                "goodsTotalTax": shared.money(tax),
                "invoiceLineNature": "0",
            }
        )
    ]
    return payload


def fast_red_of(req: ReverseRequest, *, terminal: str) -> dict[str, str]:
    """outputinvoice.fastRed of the whole invoice (no lines), entered by the seller; the red
    invoice is issued automatically under the serial as its order number."""
    return _drop_empty(
        {
            "taxNo": req.seller.tax_id,
            "orderNo": req.serial,
            "originalDigitInvoiceNo": req.original_number,
            "invoiceTypeCode": TYPE_CODES[req.kind],
            "fastIssueRedType": "1",
            "redInvoiceLabel": RED_REASONS[req.reason],
            "entryIdentity": "01",
            "invoiceTerminalCode": terminal,
        }
    )


def _error(body: dict[str, Any]) -> dict[str, Any]:
    error = body.get("errorResponse")
    return error if isinstance(error, dict) else {}


def _checked(body: dict[str, Any]) -> dict[str, Any]:
    if body.get("success") is True:
        return body
    error = _error(body)
    code = str(error.get("code") or "")
    detail = error.get("subCode") or code
    text = error.get("subMessage") or error.get("message") or ""
    raise ProviderError(f"Baiwang {detail}: {text}".strip(), permanent=code not in TRANSIENT)


def result_of(serial: str, item: dict[str, Any], files: tuple = ()) -> ProviderResult:
    """One outputinvoice.query row; a finished row without its number yet is still processing."""
    status = str(item.get("status") or "")
    number = item.get("digitInvoiceNo") or item.get("invoiceNo")
    if status == "01" and number:
        return ProviderResult(
            serial=serial,
            status="issued",
            invoice_number=str(number),
            issued_at=shared.parse_cn_time(item.get("invoiceTime")),
            files=files,
        )
    if status in FAILED:
        cause = item.get("errorMessage") or item.get("statusMessage") or FAILED[status]
        return ProviderResult(serial=serial, status="failed", error=str(cause))
    return ProviderResult(serial=serial, status="processing")


class BaiwangProvider:
    def __init__(
        self, cfg: RuntimeConfig, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._key = cfg.invoice_baiwang_app_key
        self._secret = cfg.invoice_baiwang_app_secret
        self._username = cfg.invoice_baiwang_username
        self._password = cfg.invoice_baiwang_password
        self._salt = cfg.invoice_baiwang_user_salt
        self._terminal = cfg.invoice_baiwang_terminal_code
        self._tax_id = cfg.invoice_seller_tax_id
        self._transport = transport

    def _configured(self) -> bool:
        return all(
            (self._key, self._secret, self._username, self._password, self._salt, self._tax_id)
        )

    async def _fetch_token(self) -> tuple[str, timedelta]:
        params = {
            "method": TOKEN,
            "grant_type": "password",
            "version": VERSION,
            "client_id": self._key,
            "timestamp": str(int(now_utc().timestamp() * 1000)),
        }
        content = shared.json_body(
            {
                "username": self._username,
                "password": password_digest(self._password, self._salt),
                "client_secret": self._secret,
            }
        )
        body = _checked(
            await shared.post_json(
                "Baiwang",
                self._transport,
                API_URL,
                params=params,
                content=content.encode(),
                headers={"Content-Type": "application/json;charset=UTF-8"},
            )
        )
        response = body.get("response")
        token = response.get("access_token") if isinstance(response, dict) else None
        if not token:
            raise ProviderError("Baiwang token answer without access_token", permanent=False)
        assert isinstance(response, dict)
        return str(token), shared.ttl_of(response.get("expires_in"))

    async def _token(self, rejected: str | None = None) -> str:
        fingerprint = crypto.hash_credentials(
            NAME, self._key, self._secret, self._username, self._password, self._salt
        )
        return await shared.provider_token(NAME, fingerprint, self._fetch_token, rejected=rejected)

    async def _post(self, method: str, content: str, token: str) -> dict[str, Any]:
        params = {
            "method": method,
            "version": VERSION,
            "appKey": self._key,
            "format": "json",
            "timestamp": str(int(now_utc().timestamp() * 1000)),
            "token": token,
            "type": "sync",
            "requestId": uuid4().hex,
        }
        params["sign"] = sign(params, content, self._secret)
        return await shared.post_json(
            "Baiwang",
            self._transport,
            API_URL,
            params=params,
            content=content.encode(),
            headers={"Content-Type": "application/json;charset=UTF-8"},
        )

    async def call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        """One signed call, checked; a rejected token is renewed once (unless another process
        already did) and the call repeated."""
        if not self._configured():
            raise ProviderError(
                "Baiwang app key, secret, account, password, salt or seller tax ID is not"
                " configured",
                permanent=True,
            )
        content = shared.json_body(payload)
        token = await self._token()
        body = await self._post(method, content, token)
        if str(_error(body).get("code") or "") == TOKEN_REJECTED:
            body = await self._post(method, content, await self._token(rejected=token))
        return _checked(body)

    async def _find(self, serial: str) -> dict[str, Any] | None:
        body = await self.call(
            QUERY, {"taxNo": self._tax_id, "orderNos": [serial], "detailMark": "0"}
        )
        rows = body.get("response")
        rows = rows if isinstance(rows, list) else []
        return next((r for r in rows if isinstance(r, dict) and r.get("orderNo") == serial), None)

    async def issue(self, req: IssueRequest) -> None:
        """An order the service already holds under the serial is a repeat of the accepted
        call."""
        if await self._find(req.serial) is not None:
            return
        await self.call(ISSUE, invoice_of(req, terminal=self._terminal))

    async def reverse(self, req: ReverseRequest) -> None:
        """A confirmation the buyer entered is completed in the tax system by hand."""
        if req.red_confirmation_no:
            raise ProviderError(
                "the buyer's red-letter confirmation is completed in the tax system",
                permanent=True,
            )
        if await self._find(req.serial) is not None:
            return
        await self.call(FAST_RED, fast_red_of(req, terminal=self._terminal))

    async def query(self, serial: str, action: Action) -> ProviderResult:
        """The invoice under the serial; none yet is processing (a red invoice waits for its
        confirmation)."""
        del action
        item = await self._find(serial)
        if item is None:
            return ProviderResult(serial=serial, status="processing")
        result = result_of(serial, item)
        if result.status != "issued":
            return result
        assert result.invoice_number is not None
        files = await shared.download_files(
            self._transport,
            {"pdf": item.get("pdfUrl"), "ofd": item.get("ofdUrl"), "xml": item.get("xmlUrl")},
            result.invoice_number,
        )
        return result_of(serial, item, files)

    async def parse_callback(self, headers: dict[str, str], body: bytes) -> ProviderResult | None:
        """Not registered: results are queried."""
        del headers, body
        return None
