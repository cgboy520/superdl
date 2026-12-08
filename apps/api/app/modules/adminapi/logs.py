"""Runtime log search for the admin console: LogQL is built here from fixed selectors, the caller
supplies only filter values. Lines are parsed as the JSON the platform logs in and masked again
before they leave."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.core import loki
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.k8s.base import WORKSPACE_CONTAINER
from app.workers.components import SPLIT_COMPONENTS

LogSource = Literal["api", "worker", "gateway", "events"]
LogLevel = Literal["debug", "info", "warning", "error", "critical"]

MAX_LIMIT = 500
DEFAULT_LIMIT = 200
MAX_SPAN = timedelta(hours=24)
#: A request id lookup may reach back through the whole retention.
MAX_SPAN_REQUEST_ID = timedelta(days=7)
DEFAULT_SPAN = timedelta(hours=1)
Q_MAX_LENGTH = 200
LINE_MAX_LENGTH = 4000

APP_NAMESPACE = "superdl"
GATEWAY_NAMESPACE = "envoy-gateway-system"
EVENTS_JOB = "kubernetes-events"

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SECRET_KEY_RE = re.compile(
    r"(password|passwd|secret|token|authorization|api[_-]?key|access[_-]?key|credential)", re.I
)
_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S
)
MASK = "***"

#: Pod name pattern per worker component: core runs as superdl-worker, the rest carry their name.
_WORKER_POD_RE: dict[str, str] = {
    c.value: (
        "superdl-worker-[a-z0-9]+-[a-z0-9]+"
        if c.value == "core"
        else f"superdl-worker-{c.value}-.+"
    )
    for c in SPLIT_COMPONENTS
}


@dataclass(frozen=True)
class LogQuery:
    logql: str
    org: str
    start: datetime
    end: datetime
    limit: int


def _invalid(message: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, message)


def escape_logql(value: str) -> str:
    """Escape a value for a double-quoted LogQL string."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _selector(source: str, component: str | None) -> str:
    if source == "api":
        return f'{{namespace="{APP_NAMESPACE}", container="api"}}'
    if source == "worker":
        base = f'namespace="{APP_NAMESPACE}", container="worker"'
        if component is None:
            return f"{{{base}}}"
        if component not in _WORKER_POD_RE:
            raise _invalid(f"unknown worker component: {component}")
        return f'{{{base}, pod=~"{_WORKER_POD_RE[component]}"}}'
    if source == "gateway":
        return f'{{namespace="{GATEWAY_NAMESPACE}"}}'
    if source == "events":
        return f'{{job="{EVENTS_JOB}"}}'
    raise _invalid(f"unknown log source: {source}")


def _window(
    since: datetime | None, until: datetime | None, now: datetime, max_span: timedelta
) -> tuple[datetime, datetime]:
    end = min(until or now, now)
    start = since or end - DEFAULT_SPAN
    if start >= end:
        raise _invalid("since must be earlier than until")
    if end - start > max_span:
        raise _invalid(f"the time range is capped at {int(max_span.total_seconds() // 3600)} hours")
    return start, end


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


def _filters(source: str, level: str | None, q: str | None, request_id: str | None) -> str:
    out = ""
    if request_id:
        if not _REQUEST_ID_RE.fullmatch(request_id):
            raise _invalid("request_id is malformed")
        out += f' |= "{request_id}"'
    if q:
        if len(q) > Q_MAX_LENGTH or _CONTROL_RE.search(q):
            raise _invalid("q is too long or holds control characters")
        out += f' |= "{escape_logql(q)}"'
    if level:
        out += _level_filter(source, level)
    return out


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
    start, end = _window(since, until, now, max_span)
    return LogQuery(
        logql=_selector(source, component) + _filters(source, level, q, request_id),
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
        raise _invalid("not a tenant namespace")
    start, end = _window(since, until, now, MAX_SPAN)
    selector = (
        f'{{namespace="{escape_logql(namespace)}", pod="{escape_logql(pod)}",'
        f' container="{WORKSPACE_CONTAINER}"}}'
    )
    return LogQuery(
        logql=selector + _filters("instance", None, q, None),
        org=loki.ORG_TENANT,
        start=start,
        end=end,
        limit=max(1, min(limit, MAX_LIMIT)),
    )


def mask_line(line: str) -> str:
    """Hide bearer tokens and private keys in a raw line."""
    line = _BEARER_RE.sub(rf"\1 {MASK}", line)
    return _PRIVATE_KEY_RE.sub(MASK, line)[:LINE_MAX_LENGTH]


def _mask_fields(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if _SECRET_KEY_RE.search(key):
            out[key] = MASK
        elif isinstance(value, str):
            out[key] = mask_line(value)
        else:
            out[key] = value
    return out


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
            fields = _mask_fields(parsed)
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
        "line": mask_line(line),
        "fields": fields,
    }


async def run(query: LogQuery, *, cursor: str | None = None) -> dict[str, Any]:
    """Run the query newest-first; cursor (the last ts_ns of the previous page) pages backwards.
    A missing or unreachable log service yields available=False instead of an error."""
    if not loki.configured():
        return {"available": False, "reason": "not_configured", "items": [], "next_cursor": None}
    end_ns = int(query.end.timestamp() * 1e9)
    if cursor:
        if not cursor.isdigit():
            raise _invalid("cursor is malformed")
        end_ns = min(end_ns, int(cursor))
    try:
        entries = await loki.query_range(
            query.logql,
            org=query.org,
            start_ns=int(query.start.timestamp() * 1e9),
            end_ns=end_ns,
            limit=query.limit,
        )
    except loki.LokiUnavailable:
        return {"available": False, "reason": "unreachable", "items": [], "next_cursor": None}
    items = [parse_entry(ts, line, labels) for ts, line, labels in entries]
    full = len(items) >= query.limit
    return {
        "available": True,
        "reason": None,
        "items": items,
        "next_cursor": items[-1]["ts_ns"] if full and items else None,
    }
