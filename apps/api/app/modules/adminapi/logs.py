"""Runtime log search for the admin console: the platform sources and their selectors, the level
each line is shown at, and the entry the console renders. Queries run through core/logquery."""

import json
from datetime import UTC, datetime
from typing import Any, Literal

from app.core import logquery, loki
from app.core.components import SPLIT_COMPONENTS
from app.core.config import get_settings
from app.core.k8s.base import WORKSPACE_CONTAINER
from app.core.logquery import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    MAX_SPAN,
    MAX_SPAN_REQUEST_ID,
    Q_MAX_LENGTH,
    LogQuery,
    invalid,
)

LogSource = Literal["api", "worker", "gateway", "events"]
LogLevel = Literal["debug", "info", "warning", "error", "critical"]

__all__ = ["DEFAULT_LIMIT", "MAX_LIMIT", "Q_MAX_LENGTH", "LogLevel", "LogQuery", "LogSource"]

APP_NAMESPACE = "superdl"
GATEWAY_NAMESPACE = "envoy-gateway-system"
EVENTS_JOB = "kubernetes-events"

_SELECTORS: dict[str, str] = {
    "api": f'{{namespace="{APP_NAMESPACE}", container="api"}}',
    "worker": f'{{namespace="{APP_NAMESPACE}", container="worker"}}',
    "gateway": f'{{namespace="{GATEWAY_NAMESPACE}"}}',
    "events": f'{{job="{EVENTS_JOB}"}}',
}
_COMPONENTS = frozenset(c.value for c in SPLIT_COMPONENTS)


def _selector(source: str, component: str | None) -> str:
    """Stream selector of the source; a worker component narrows by the `component` field every
    worker line carries."""
    if source not in _SELECTORS:
        raise invalid(f"unknown log source: {source}")
    if source != "worker" or component is None:
        return _SELECTORS[source]
    if component not in _COMPONENTS:
        raise invalid(f"unknown worker component: {component}")
    return f'{_SELECTORS[source]} | json component="component" | component="{component}"'


#: Status classes of a gateway access line and the type of a cluster event that read as a level
#: (parse_entry derives the same levels).
_GATEWAY_STATUS = {"error": "5..", "warning": "4..|0", "info": "[123].."}
_EVENT_TYPE = {"warning": "Warning", "info": "Normal"}


def _level_filter(source: str, level: str) -> str:
    """Stage that keeps the lines shown at that level: the line's own level, or for an access
    line its status class and for a cluster event its type."""
    if source == "gateway" and level in _GATEWAY_STATUS:
        return (
            ' | json level="level", response_code="response_code"'
            f' | level="{level}" or response_code=~"{_GATEWAY_STATUS[level]}"'
        )
    if source == "events" and level in _EVENT_TYPE:
        return (
            f' | json level="level", type="type" | level="{level}" or type="{_EVENT_TYPE[level]}"'
        )
    return f' | json level="level" | level="{level}"'


def build_platform_query(
    *,
    source: str,
    component: str | None = None,
    level: str | None = None,
    q: str | None = None,
    request_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = DEFAULT_LIMIT,
    now: datetime,
) -> LogQuery:
    """Query over the platform's own logs. Only the fixed selectors can be produced."""
    max_span = MAX_SPAN_REQUEST_ID if request_id else MAX_SPAN
    start, end = logquery.window(since, until, now, max_span)
    stages = logquery.line_filters(q, request_id) + (_level_filter(source, level) if level else "")
    return LogQuery(
        logql=_selector(source, component) + stages,
        org=loki.ORG_PLATFORM,
        start=start,
        end=end,
        limit=max(1, min(limit, MAX_LIMIT)),
    )


def build_instance_query(
    *,
    namespace: str,
    pod: str,
    q: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = DEFAULT_LIMIT,
    now: datetime,
) -> LogQuery:
    """Query over one tenant instance's output, in the tenant log scope."""
    prefix = get_settings().k8s_namespace_prefix
    if not namespace.startswith(prefix):
        raise invalid("not a tenant namespace")
    start, end = logquery.window(since, until, now, MAX_SPAN)
    selector = logquery.container_selector(namespace, pod, WORKSPACE_CONTAINER)
    return LogQuery(
        logql=selector + logquery.line_filters(q, None),
        org=loki.ORG_TENANT,
        start=start,
        end=end,
        limit=max(1, min(limit, MAX_LIMIT)),
    )


def _cluster_event(fields: dict[str, Any], labels: dict[str, str]) -> tuple[str, str]:
    """Level and one readable line of a cluster event (collector JSON: type, reason, kind, name,
    msg); the event's namespace joins the remaining fields."""
    level = "warning" if fields.pop("type", None) == "Warning" else "info"
    reason, kind, name, msg = (fields.pop(key, None) for key in ("reason", "kind", "name", "msg"))
    subject = "/".join(str(part) for part in (kind, name) if part)
    head = " · ".join(str(part) for part in (reason, subject) if part)
    if labels.get("namespace"):
        fields["namespace"] = labels["namespace"]
    return level, f"{head}: {msg}" if head else str(msg)


def _gateway_access(fields: dict[str, Any]) -> tuple[str, str]:
    """Level and one readable line of a gateway access line (Envoy Gateway's default JSON):
    method, path, status and duration. 5xx reads as error, 4xx and a request that got no response
    as warning; the request id moves to its own field and empty fields are dropped."""
    method, path, code, duration = (
        fields.pop(key, None)
        for key in ("method", "x-envoy-origin-path", "response_code", "duration")
    )
    fields.pop("start_time", None)
    fields["request_id"] = fields.pop("x-request-id", None)
    for key in [key for key, value in fields.items() if value in (None, "", "-")]:
        del fields[key]
    status = int(code) if str(code).isdigit() else 0
    level = "error" if status >= 500 else "warning" if status >= 400 or status == 0 else "info"
    parts = [method, path, status, f"{duration} ms" if duration is not None else None]
    return level, " ".join(str(part) for part in parts if part is not None)


def parse_entry(ts_ns: int, line: str, labels: dict[str, str]) -> dict[str, Any]:
    """One log entry for the console: structured lines yield level, event, request id and the
    remaining fields, a cluster event or a gateway access line yields its level and one readable
    line; anything else is returned as text."""
    fields: dict[str, Any] = {}
    stripped = line.strip()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            fields = parsed
    gateway = labels.get("namespace") == GATEWAY_NAMESPACE
    if labels.get("job") == EVENTS_JOB and "msg" in fields:
        level, event = _cluster_event(fields, labels)
    elif gateway and "response_code" in fields and "method" in fields:
        level, event = _gateway_access(fields)
    else:
        level = fields.pop("level", None)
        event = fields.pop("event", None)
        if event is None and gateway:
            event = fields.pop("msg", None)
    request_id = fields.pop("request_id", None)
    fields.pop("timestamp", None)
    return {
        "ts": datetime.fromtimestamp(ts_ns / 1e9, tz=UTC).isoformat(),
        "ts_ns": str(ts_ns),
        "pod": labels.get("pod"),
        "container": labels.get("container"),
        "level": str(level).lower() if level else None,
        "event": str(event) if event is not None else None,
        "request_id": str(request_id) if request_id else None,
        "line": logquery.clip(line),
        "fields": fields,
    }


async def run(query: LogQuery, *, cursor: str | None = None) -> dict[str, Any]:
    """Run the query newest-first; cursor (the last ts_ns of the previous page) pages backwards.
    A missing or unreachable log service yields available=False instead of an error."""
    try:
        found = await logquery.entries(query, cursor=cursor)
    except loki.LokiUnavailable:
        reason = "unreachable" if loki.configured() else "not_configured"
        return {"available": False, "reason": reason, "items": [], "next_cursor": None}
    items = [parse_entry(ts, line, labels) for ts, line, labels in found]
    full = len(items) >= query.limit
    return {
        "available": True,
        "reason": None,
        "items": items,
        "next_cursor": items[-1]["ts_ns"] if full and items else None,
    }
