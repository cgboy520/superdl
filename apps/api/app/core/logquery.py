"""Log queries over the log store: LogQL is built here from fixed selectors, the caller supplies
filter values only. The admin console reads platform sources and tenant workloads through it, the
user console the output of the caller's own workload."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core import loki
from app.core.errors import AppError, ErrorCode

MAX_LIMIT = 500
DEFAULT_LIMIT = 200
MAX_SPAN = timedelta(hours=24)
#: A request id lookup may reach back through the whole retention.
MAX_SPAN_REQUEST_ID = timedelta(days=7)
DEFAULT_SPAN = timedelta(hours=1)
Q_MAX_LENGTH = 200
LINE_MAX_LENGTH = 4000

#: An owner reads the newest lines of a workload from at most this far back.
TAIL_LOOKBACK = timedelta(days=30)
TAIL_MAX_LINES = 2000

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class LogQuery:
    logql: str
    org: str
    start: datetime
    end: datetime
    limit: int


def invalid(message: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, message)


def escape_logql(value: str) -> str:
    """Escape a value for a double-quoted LogQL string."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def window(
    since: datetime | None, until: datetime | None, now: datetime, max_span: timedelta
) -> tuple[datetime, datetime]:
    end = min(until or now, now)
    start = since or end - DEFAULT_SPAN
    if start >= end:
        raise invalid("since must be earlier than until")
    if end - start > max_span:
        raise invalid(f"the time range is capped at {int(max_span.total_seconds() // 3600)} hours")
    return start, end


def line_filters(q: str | None, request_id: str | None) -> str:
    """Line filter stages for a request id and a keyword."""
    out = ""
    if request_id:
        if not _REQUEST_ID_RE.fullmatch(request_id):
            raise invalid("request_id is malformed")
        out += f' |= "{request_id}"'
    if q:
        if len(q) > Q_MAX_LENGTH or _CONTROL_RE.search(q):
            raise invalid("q is too long or holds control characters")
        out += f' |= "{escape_logql(q)}"'
    return out


def container_selector(namespace: str, pod: str, container: str) -> str:
    """Stream selector of one container of the Pod named `pod`."""
    return (
        f'{{namespace="{escape_logql(namespace)}", pod="{escape_logql(pod)}",'
        f' container="{escape_logql(container)}"}}'
    )


def replica_selector(namespace: str, workload: str, container: str) -> str:
    """Stream selector of one container across the Pods a Deployment named `workload` owns."""
    return (
        f'{{namespace="{escape_logql(namespace)}",'
        f' pod=~"{escape_logql(re.escape(workload))}-.+", container="{escape_logql(container)}"}}'
    )


async def entries(query: LogQuery, *, cursor: str | None = None) -> list[tuple[int, str, dict]]:
    """Newest-first entries of the query; cursor (the last ts_ns of the previous page) pages
    backwards. Raises LokiUnavailable when the log service is not configured or does not answer."""
    if not loki.configured():
        raise loki.LokiUnavailable("not_configured")
    end_ns = int(query.end.timestamp() * 1e9)
    if cursor:
        if not cursor.isdigit():
            raise invalid("cursor is malformed")
        end_ns = min(end_ns, int(cursor))
    return await loki.query_range(
        query.logql,
        org=query.org,
        start_ns=int(query.start.timestamp() * 1e9),
        end_ns=end_ns,
        limit=query.limit,
    )


def clip(line: str) -> str:
    """The line as shown: without the line break the collector stores with it, cut at the cap."""
    return line.rstrip("\r\n")[:LINE_MAX_LENGTH]


def _stamped(ts_ns: int, line: str) -> str:
    """`<RFC 3339 time with nanoseconds> <line>`, the form container runtimes stamp lines in."""
    seconds, nanos = divmod(ts_ns, 1_000_000_000)
    stamp = datetime.fromtimestamp(seconds, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{stamp}.{nanos:09d}Z {clip(line)}"


async def tail(
    selector: str, *, org: str, since: datetime, now: datetime, lines: int
) -> tuple[list[str], bool]:
    """The newest `lines` lines of a stream since `since` (at most TAIL_LOOKBACK back), oldest
    first and time-stamped, and whether older ones were left out."""
    wanted = max(1, min(lines, TAIL_MAX_LINES))
    start = max(since, now - TAIL_LOOKBACK)
    if start >= now:
        return [], False
    found = await entries(LogQuery(logql=selector, org=org, start=start, end=now, limit=wanted + 1))
    truncated = len(found) > wanted
    return [_stamped(entry[0], entry[1]) for entry in reversed(found[:wanted])], truncated
