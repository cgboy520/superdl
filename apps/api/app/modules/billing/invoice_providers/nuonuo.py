"""Nuonuo open platform (the Aisino group's e-invoice service), self-use app, tax SaaS methods
`nuonuo.OpeMplatform.*`: fully digital ordinary (`pc`) and special (`bs`) e-invoices under the
platform's serial as the order number; a full red-flush is a seller red-letter confirmation whose
red invoice the service issues on its own under the same serial. Outcomes are queried; the
callback is not used (its content is not published and carries no signature)."""

import base64
import hashlib
import hmac
import secrets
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
    Party,
    ProviderError,
    ProviderResult,
    ReverseRequest,
)

NAME = "nuonuo"
NUONUO_CFG_KEYS = ("invoice_nuonuo_app_key", "invoice_nuonuo_app_secret")
API_URL = "https://sdk.nuonuo.com/open/v1/services"
TOKEN_URL = "https://open.nuonuo.com/accessToken"

ISSUE = "nuonuo.OpeMplatform.requestBillingNew"
QUERY = "nuonuo.OpeMplatform.queryInvoiceResult"
RED_CONFIRM = "nuonuo.OpeMplatform.saveInvoiceRedConfirm"
RED_CONFIRM_QUERY = "nuonuo.OpeMplatform.queryInvoiceRedConfirm"

OK = "E0000"
DUPLICATE_ORDER = "E9106"
NOT_FOUND = "E9500"
TOKEN_REJECTED = "070301"
#: Service-side and quota answers worth retrying; any other code is a refusal.
TRANSIENT = frozenset({"0202", "0203", "040102", "070201", "070204"})
#: Token answers that new credentials, not a retry, cure.
TOKEN_REFUSED = frozenset({"070304", "070305", "070306", "070307"})

LINES = {"ordinary": "pc", "special": "bs"}
#: 1 sales return, 2 issued in error, 3 service stopped, 4 sales allowance.
RED_REASONS = {"title_error": "2", "amount_error": "2", "refund": "3", "other": "2"}
PROCESSING = frozenset({"20", "21"})
FAILED = {"22": "issue failed", "24": "signing failed", "3": "voided", "31": "being voided"}
#: Red-letter confirmation states after which no red invoice follows (void, refused, timed out).
CONFIRM_DEAD = frozenset({"05", "06", "07", "08", "09", "10", "16"})


def sign(secret: str, app_key: str, senid: str, nonce: str, timestamp: str, content: str) -> str:
    """X-Nuonuo-Sign: Base64(HMAC-SHA1(appSecret, path parts, app key, senid, nonce, timestamp,
    body))."""
    message = f"a=services&l=v1&p=open&k={app_key}&i={senid}&n={nonce}&t={timestamp}&f={content}"
    digest = hmac.new(secret.encode(), message.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def _bank(party: Party) -> str:
    return " ".join(p for p in (party.bank, party.account) if p)


def _drop_empty(fields: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in fields.items() if v}


def order_of(req: IssueRequest) -> dict[str, Any]:
    """The `order` of requestBillingNew: one tax-inclusive line, the three amounts given, mailed to
    the requester's address."""
    excluded, tax = shared.split_tax(req.line)
    assert req.line.tax_rate is not None
    order: dict[str, Any] = _drop_empty(
        {
            "buyerName": req.buyer.name,
            "buyerTaxNum": req.buyer.tax_id,
            "buyerTel": req.buyer.phone,
            "buyerAddress": req.buyer.address,
            "buyerAccount": _bank(req.buyer),
            "salerTaxNum": req.seller.tax_id,
            "salerTel": req.seller.phone,
            "salerAddress": req.seller.address,
            "salerAccount": _bank(req.seller),
            "orderNo": req.serial,
            "invoiceDate": shared.cn_time(now_utc()),
            "clerk": req.drawer,
            "payee": req.payee,
            "checker": req.reviewer,
            "pushMode": "0" if req.email else "-1",
            "email": req.email,
            "invoiceType": "1",
            "invoiceLine": LINES[req.kind],
            "remark": req.remark,
        }
    )
    order["invoiceDetail"] = [
        _drop_empty(
            {
                "goodsName": req.line.name,
                "goodsCode": req.line.tax_code,
                "withTaxFlag": "1",
                "taxRate": shared.rate(req.line.tax_rate),
                "taxIncludedAmount": shared.money(req.line.amount),
                "taxExcludedAmount": shared.money(excluded),
                "tax": shared.money(tax),
                "invoiceLineProperty": "0",
            }
        )
    ]
    return order


def red_confirm_of(req: ReverseRequest) -> dict[str, str]:
    """saveInvoiceRedConfirm for the whole invoice, entered by the seller; the serial is both the
    application id and the order number of the red invoice issued from it."""
    return _drop_empty(
        {
            "billId": req.serial,
            "orderNo": req.serial,
            "blueInvoiceLine": LINES[req.kind],
            "applySource": "0",
            "blueElecInvoiceNumber": req.original_number,
            "sellerTaxNo": req.seller.tax_id,
            "sellerName": req.seller.name,
            "buyerName": req.buyer.name,
            "buyerTaxNo": req.buyer.tax_id,
            "redReason": RED_REASONS[req.reason],
        }
    )


def _code(body: dict[str, Any]) -> str:
    return str(body.get("code") or "")


def _refusal(body: dict[str, Any]) -> ProviderError:
    code = _code(body)
    text = body.get("describe") or body.get("message") or ""
    return ProviderError(f"Nuonuo {code}: {text}".strip(), permanent=code not in TRANSIENT)


def _checked(body: dict[str, Any], *accepted: str) -> dict[str, Any]:
    if _code(body) in (OK, *accepted):
        return body
    raise _refusal(body)


def result_of(serial: str, item: dict[str, Any], files: tuple = ()) -> ProviderResult:
    """One queryInvoiceResult row; an issued row without its number yet is still processing."""
    status = str(item.get("status") or "")
    number = item.get("allElectronicInvoiceNumber") or item.get("invoiceNo")
    if status == "2" and number:
        return ProviderResult(
            serial=serial,
            status="issued",
            invoice_number=str(number),
            issued_at=shared.from_epoch_ms(item.get("invoiceTime")),
            files=files,
        )
    if status in FAILED:
        cause = item.get("failCause") or item.get("statusMsg") or FAILED[status]
        suffix = f" (invoice {number})" if number else ""
        return ProviderResult(serial=serial, status="failed", error=f"{cause}{suffix}")
    return ProviderResult(serial=serial, status="processing")


class NuonuoProvider:
    def __init__(
        self, cfg: RuntimeConfig, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._key = cfg.invoice_nuonuo_app_key
        self._secret = cfg.invoice_nuonuo_app_secret
        self._tax_id = cfg.invoice_seller_tax_id
        self._transport = transport

    async def _fetch_token(self) -> tuple[str, timedelta]:
        body = await shared.post_json(
            "Nuonuo",
            self._transport,
            TOKEN_URL,
            data={
                "client_id": self._key,
                "client_secret": self._secret,
                "grant_type": "client_credentials",
            },
        )
        token = body.get("access_token")
        if not token:
            error = str(body.get("error") or "")
            raise ProviderError(
                f"Nuonuo token {error}: {body.get('error_description') or ''}".strip(),
                permanent=error in TOKEN_REFUSED,
            )
        return str(token), shared.ttl_of(body.get("expires_in"))

    async def _token(self, rejected: str | None = None) -> str:
        fingerprint = crypto.hash_credentials(NAME, self._key, self._secret)
        return await shared.provider_token(NAME, fingerprint, self._fetch_token, rejected=rejected)

    async def _post(self, method: str, content: str, token: str) -> dict[str, Any]:
        senid = uuid4().hex
        nonce = str(10_000_000 + secrets.randbelow(90_000_000))
        timestamp = str(int(now_utc().timestamp()))
        headers = {
            "Content-Type": "application/json",
            "X-Nuonuo-Sign": sign(self._secret, self._key, senid, nonce, timestamp, content),
            "accessToken": token,
            "userTax": self._tax_id,
            "method": method,
        }
        params = {"senid": senid, "nonce": nonce, "timestamp": timestamp, "appkey": self._key}
        return await shared.post_json(
            "Nuonuo",
            self._transport,
            API_URL,
            params=params,
            content=content.encode(),
            headers=headers,
        )

    async def call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        """One signed call; a rejected token is renewed once (unless another process already did)
        and the call repeated."""
        if not (self._key and self._secret and self._tax_id):
            raise ProviderError(
                "Nuonuo app key, app secret or seller tax ID is not configured", permanent=True
            )
        content = shared.json_body(payload)
        token = await self._token()
        body = await self._post(method, content, token)
        if _code(body) == TOKEN_REJECTED:
            body = await self._post(method, content, await self._token(rejected=token))
        return body

    async def issue(self, req: IssueRequest) -> None:
        """An order number already taken (E9106) is a repeat of the accepted call."""
        _checked(await self.call(ISSUE, {"order": order_of(req)}), DUPLICATE_ORDER)

    async def _confirmations(self, serial: str) -> list[dict[str, Any]]:
        body = _checked(
            await self.call(
                RED_CONFIRM_QUERY,
                {"identity": "0", "billId": serial, "pageNo": "1", "pageSize": "10"},
            )
        )
        result = body.get("result")
        rows = result.get("list") if isinstance(result, dict) else None
        return [r for r in rows or [] if isinstance(r, dict)]

    async def reverse(self, req: ReverseRequest) -> None:
        """A confirmation the buyer entered is completed in the tax system by hand; a confirmation
        already applied for under the serial is a repeat of the accepted call."""
        if req.red_confirmation_no:
            raise ProviderError(
                "the buyer's red-letter confirmation is completed in the tax system",
                permanent=True,
            )
        if await self._confirmations(req.serial):
            return
        _checked(await self.call(RED_CONFIRM, red_confirm_of(req)))

    async def _red_pending(self, serial: str) -> ProviderResult:
        """No red invoice yet: failed once its confirmation is void, refused or expired."""
        for row in await self._confirmations(serial):
            if str(row.get("billStatus") or "") in CONFIRM_DEAD:
                message = row.get("billMessage") or f"confirmation {row.get('billStatus')}"
                return ProviderResult(serial=serial, status="failed", error=str(message))
        return ProviderResult(serial=serial, status="processing")

    async def query(self, serial: str, action: Action) -> ProviderResult:
        body = _checked(
            await self.call(QUERY, {"orderNos": [serial], "isOfferInvoiceDetail": "0"}), NOT_FOUND
        )
        rows = body.get("result") if _code(body) == OK else None
        item = next(
            (r for r in rows or [] if isinstance(r, dict) and r.get("orderNo") == serial), None
        )
        if item is None:
            if action == "reverse":
                return await self._red_pending(serial)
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
