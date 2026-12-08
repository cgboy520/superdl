"""Loki query client. Queries are built by the caller from fixed selectors; this module only sends
them with the tenant header and returns the stream entries."""

from typing import Any

import httpx

from app.core.config import get_settings

#: Tenant ids set by the collectors (X-Scope-OrgID): platform components and tenant workloads.
ORG_PLATFORM = "platform"
ORG_TENANT = "tenant"

_client: httpx.AsyncClient | None = None


class LokiUnavailable(Exception):
    pass


def configured() -> bool:
    return bool(get_settings().loki_url.strip())


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.AsyncClient(
            base_url=settings.loki_url.strip(), timeout=settings.loki_timeout_seconds
        )
    return _client


def set_client(client: httpx.AsyncClient | None) -> None:
    """Replace the global HTTP client; after None the next access rebuilds it."""
    global _client
    _client = client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def query_range(
    logql: str, *, org: str, start_ns: int, end_ns: int, limit: int
) -> list[tuple[int, str, dict[str, str]]]:
    """Newest-first entries [(ts_ns, line, stream labels)] of a range query; network, status and
    payload-shape errors all become LokiUnavailable."""
    params: dict[str, Any] = {
        "query": logql,
        "start": str(start_ns),
        "end": str(end_ns),
        "limit": str(limit),
        "direction": "backward",
    }
    try:
        resp = await get_client().get(
            "/loki/api/v1/query_range", params=params, headers={"X-Scope-OrgID": org}
        )
        resp.raise_for_status()
        streams = resp.json()["data"]["result"]
        entries = [
            (int(ts), str(line), dict(stream.get("stream") or {}))
            for stream in streams
            for ts, line in stream.get("values", [])
        ]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise LokiUnavailable(str(exc)) from exc
    entries.sort(key=lambda e: -e[0])
    return entries[:limit]
