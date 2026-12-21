"""What the e-invoice adapters share: the JSON text that is sent and signed, amounts and times as
the Chinese services write them, the POST of one call, the provider token kept in the database for
every process, and downloads of the layout files a provider links to."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core import crypto
from app.core.db import get_sessionmaker
from app.core.logging import get_logger
from app.core.money import tax_included
from app.core.timeutil import now_utc
from app.modules.billing import invoice_files
from app.modules.billing.invoice_providers.base import (
    FileFormat,
    InvoiceLine,
    ProviderError,
    ProviderFile,
)
from app.modules.billing.models import InvoiceProviderToken
from app.modules.billing.schemas import INVOICE_FILE_MAX_BYTES

logger = get_logger(__name__)

CN_TZ = ZoneInfo("Asia/Shanghai")
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
#: A token is renewed this long (at most a quarter of its lifetime) before it expires.
TOKEN_MARGIN = timedelta(hours=1)
#: Lifetime taken for a token the provider gives without one, or as never expiring.
TOKEN_FOREVER = timedelta(days=365)

TokenFetch = Callable[[], Awaitable[tuple[str, timedelta]]]


def json_body(data: dict[str, Any]) -> str:
    """Compact JSON with characters unescaped: the exact text sent and signed."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):f}"


def rate(value: Decimal) -> str:
    """A tax rate as a fraction without trailing zeros: 0.0600 → "0.06"."""
    return f"{value.normalize():f}"


def split_tax(line: InvoiceLine) -> tuple[Decimal, Decimal]:
    """(amount before tax, tax) of the tax-inclusive line; a provider needs the rate."""
    if line.tax_rate is None:
        raise ProviderError("invoice_tax_rate is not configured", permanent=True)
    tax = (
        line.tax_amount if line.tax_amount is not None else tax_included(line.amount, line.tax_rate)
    )
    return line.amount - tax, tax


def cn_time(at: datetime) -> str:
    return at.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def parse_cn_time(value: Any) -> datetime | None:
    """ "yyyy-MM-dd HH:mm:ss" in Beijing time → aware UTC; None when absent or malformed."""
    try:
        return (
            datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN_TZ).astimezone(UTC)
        )
    except ValueError:
        return None


def from_epoch_ms(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def ttl_of(expires_in: Any) -> timedelta:
    """A token's `expires_in` seconds; absent, malformed or not positive = TOKEN_FOREVER."""
    try:
        seconds = int(expires_in)
    except (TypeError, ValueError):
        return TOKEN_FOREVER
    return timedelta(seconds=seconds) if seconds > 0 else TOKEN_FOREVER


async def post_json(
    name: str, transport: httpx.AsyncBaseTransport | None, url: str, **kwargs: Any
) -> dict[str, Any]:
    """POST and decode the JSON object answered. Unreachable, 5xx or undecodable answers are
    transient; a 4xx answer that is not JSON is permanent. The URL never enters the message (it
    may carry a token)."""
    try:
        async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT) as client:
            resp = await client.post(url, **kwargs)
    except httpx.HTTPError as exc:
        raise ProviderError(f"{name} unreachable ({type(exc).__name__})", permanent=False) from exc
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ProviderError(
            f"{name} answered HTTP {resp.status_code} without a JSON object",
            permanent=400 <= resp.status_code < 500,
        )
    return body


def _usable(row: InvoiceProviderToken, fingerprint: str, aad: str) -> str | None:
    if row.fingerprint != fingerprint or not row.token or row.expires_at <= now_utc():
        return None
    try:
        return crypto.decrypt_str(row.token, aad=aad)
    except Exception:
        return None


async def provider_token(
    provider: str, fingerprint: str, fetch: TokenFetch, *, rejected: str | None = None
) -> str:
    """The stored token while it comes from the same credentials, has not reached its renewal
    time and is not the one the provider just rejected; otherwise a new one from `fetch`, stored
    for every process. The row lock makes concurrent renewals wait for a single one."""
    aad = f"invoice_provider_tokens:{provider}"
    async with get_sessionmaker()() as session:
        await session.execute(
            pg_insert(InvoiceProviderToken)
            .values(provider=provider, fingerprint="", token="", expires_at=now_utc())
            .on_conflict_do_nothing()
        )
        row = (
            await session.execute(
                select(InvoiceProviderToken)
                .where(InvoiceProviderToken.provider == provider)
                .with_for_update()
            )
        ).scalar_one()
        current = _usable(row, fingerprint, aad)
        if current is not None and current != rejected:
            await session.commit()
            return current
        token, ttl = await fetch()
        row.fingerprint = fingerprint
        row.token = crypto.encrypt_str(token, aad=aad)
        row.expires_at = now_utc() + ttl - min(TOKEN_MARGIN, ttl / 4)
        await session.commit()
    logger.info("invoice_provider_token_renewed", provider=provider)
    return token


async def _download(client: httpx.AsyncClient, url: str) -> bytes | None:
    async with client.stream("GET", url) as resp:
        if resp.status_code != 200:
            return None
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.aiter_bytes():
            size += len(chunk)
            if size > INVOICE_FILE_MAX_BYTES:
                return None
            chunks.append(chunk)
    return b"".join(chunks)


async def download_files(
    transport: httpx.AsyncBaseTransport | None,
    links: dict[FileFormat, Any],
    stem: str,
) -> tuple[ProviderFile, ...]:
    """The linked layout files, fetched over HTTPS (an http link is upgraded), that pass the size
    and format checks; a file that fails is left out for finance to upload."""
    files: list[ProviderFile] = []
    async with httpx.AsyncClient(
        transport=transport, timeout=TIMEOUT, follow_redirects=True
    ) as client:
        for fmt, link in links.items():
            if not isinstance(link, str) or not link.startswith(("https://", "http://")):
                continue
            url = "https://" + link.split("://", 1)[1]
            try:
                content = await _download(client, url)
            except httpx.HTTPError as exc:
                logger.warning("invoice_file_download_failed", format=fmt, error=type(exc).__name__)
                continue
            if content is None or not invoice_files.acceptable(content, fmt):
                logger.warning("invoice_file_rejected", format=fmt)
                continue
            files.append(ProviderFile(fmt, f"{stem}.{fmt}", content))
    return tuple(files)
