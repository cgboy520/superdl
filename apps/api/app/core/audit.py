"""Audit every write request a person makes and explicitly marked read requests; machine calls
(token refresh, payment and alert webhooks, the node installer) are excluded by path.

The middleware commits independently; once consecutive failures reach the threshold, audited write
requests must pass a committed audit insert probe or get 503. Synchronous audits commit in the
caller's business transaction; admin actions carry the admin. prefix.
"""

import re
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from fastapi import Request
from sqlalchemy import Index, String, func
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.db import Base, get_sessionmaker
from app.core.errors import audit_unavailable_response, current_request_id
from app.core.http import client_ip
from app.core.logging import get_logger
from app.core.metrics import AUDIT_WRITE_FAILED_TOTAL

logger = get_logger(__name__)

AUDIT_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
AUDIT_EXCLUDE_PREFIXES = (
    "/healthz",
    "/metrics",
    "/docs",
    "/openapi.json",
    "/api/internal/v1/endpoint-auth",
    "/api/v1/webhooks/",
    "/api/v1/node-enroll/",
)
#: Token refresh of both consoles: a machine call made on the person's behalf.
AUDIT_EXCLUDE_PATHS = frozenset({"/api/v1/auth/refresh", "/api/admin/v1/auth/refresh"})
#: Bookkeeping the console does while a person works: read marks on notifications and the chunks
#: of an image upload (its start and completion are recorded).
AUDIT_EXCLUDE_BOOKKEEPING = re.compile(r"^/api/v1/(notifications/|custom-images/[^/]+/chunks/)")

CATEGORY_OPERATOR = "operator"
CATEGORY_AUTH = "auth"
CATEGORY_TENANT = "tenant"
CATEGORY_SYSTEM = "system"
AUDIT_CATEGORIES = (CATEGORY_OPERATOR, CATEGORY_AUTH, CATEGORY_TENANT, CATEGORY_SYSTEM)


def audit_excluded(path: str) -> bool:
    return (
        path in AUDIT_EXCLUDE_PATHS
        or path.startswith(AUDIT_EXCLUDE_PREFIXES)
        or AUDIT_EXCLUDE_BOOKKEEPING.match(path) is not None
    )


def audit_category(path: str) -> str:
    """auth: sign-in, sign-up, password and two-step routes of either console; operator: every
    other admin route; tenant: the rest."""
    if (
        path.startswith(("/api/admin/v1/auth/", "/api/v1/auth/"))
        or path.endswith("/me/password")
        or "/me/mfa/" in path
    ):
        return CATEGORY_AUTH
    return CATEGORY_OPERATOR if path.startswith("/api/admin/") else CATEGORY_TENANT


AUDIT_FAIL_CLOSED_THRESHOLD = 10
_audit_consecutive_failures = 0


def reset_audit_gate() -> None:
    """Reset the in-process consecutive audit failure counter."""
    global _audit_consecutive_failures
    _audit_consecutive_failures = 0


def audit_gate_open() -> bool:
    """Allow write requests while the consecutive failure count is below the threshold."""
    return _audit_consecutive_failures < AUDIT_FAIL_CLOSED_THRESHOLD


async def audit_probe_ok() -> bool:
    """Commit an audit row on an independent session; leaves the gate state alone.

    Read connectivity cannot prove that audit inserts or commits are permitted. Keep the probe
    row as evidence of recovery rather than relying on rollback or append-only-table deletes.
    """
    try:
        async with get_sessionmaker()() as session:
            session.add(
                AuditLog(
                    actor_type="system",
                    action="audit.recovery_probe",
                    category=CATEGORY_SYSTEM,
                    result=200,
                )
            )
            await session.commit()
        return True
    except Exception:
        return False


ACTION_MAX_LENGTH = 128
ACTION_KEY_MAX_LENGTH = 96
TARGET_MAX_LENGTH = 256
REQUEST_ID_MAX_LENGTH = 64
USER_AGENT_MAX_LENGTH = 256


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_actor_id_id", "actor_id", "id"),
        Index("ix_audit_log_category_id", "category", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(ACTION_MAX_LENGTH), index=True)
    #: Name of the route function: the stable key the consoles translate. NULL for unmatched
    #: routes and for rows written before the column existed.
    action_key: Mapped[str | None] = mapped_column(String(ACTION_KEY_MAX_LENGTH))
    category: Mapped[str] = mapped_column(
        String(16), default=CATEGORY_TENANT, server_default=CATEGORY_TENANT
    )
    target: Mapped[str | None] = mapped_column(String(TARGET_MAX_LENGTH))
    ip: Mapped[str | None] = mapped_column(INET)
    result: Mapped[int]
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    request_id: Mapped[str | None] = mapped_column(String(REQUEST_ID_MAX_LENGTH))
    user_agent: Mapped[str | None] = mapped_column(String(USER_AGENT_MAX_LENGTH))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


_HTTP_ACTION_RE = re.compile(r"^(?:admin\.)?([A-Z]+) (/\S*)$")
_PATH_PARAM_RE = re.compile(r"\\\{[^/]+?\\\}")

#: (method, path pattern, number of path parameters, route function name)
AuditRoute = tuple[str, re.Pattern[str], int, str]


def audit_route_table(openapi: dict[str, Any]) -> list[AuditRoute]:
    """Every route of the OpenAPI document with the name of its function, read back from the
    operation id (`<name><path>_<method>`, non-word characters as underscores)."""
    table: list[AuditRoute] = []
    for path, operations in openapi.get("paths", {}).items():
        pattern = re.compile(_PATH_PARAM_RE.sub("[^/]+", re.escape(path)) + "$")
        for method, operation in operations.items():
            suffix = re.sub(r"\W", "_", path) + "_" + method
            operation_id = str(operation.get("operationId") or "")
            if operation_id.endswith(suffix) and len(operation_id) > len(suffix):
                name = operation_id[: -len(suffix)]
                table.append((method.upper(), pattern, path.count("{"), name))
    return table


def _sample_path(route: AuditRoute) -> str:
    """One concrete path the route serves."""
    return re.sub(r"\\(.)", r"\1", route[1].pattern.removesuffix("$").replace("[^/]+", "x"))


def legacy_action_patterns(
    table: Sequence[AuditRoute], action_key: str
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Patterns over the stored action of rows written without action_key: such a row names
    action_key when it matches one of the first and none of the second (routes that win the same
    method and path, ranked as action_key_resolver ranks them). None when no route has the key."""

    def named(route: AuditRoute) -> str:
        return _clip(route[3], ACTION_KEY_MAX_LENGTH) or ""

    def stored(route: AuditRoute) -> str:
        return rf"^(admin\.)?{route[0]} {route[1].pattern}"

    own = [route for route in table if named(route) == action_key]
    if not own:
        return None
    shadowing = {
        stored(other)
        for route in own
        for other in table
        if other[0] == route[0]
        and (other[2], other[3]) < (route[2], route[3])
        and named(other) != action_key
        and (route[1].match(_sample_path(other)) or other[1].match(_sample_path(route)))
    }
    return tuple(sorted({stored(route) for route in own})), tuple(sorted(shadowing))


def action_key_resolver(table: Sequence[AuditRoute]) -> Callable[[AuditLog], str | None]:
    """The operation a row names: its stored action_key, or for a row written without one the
    route its method and path match today (the route with the fewest path parameters wins).
    None when no route matches any more."""
    cache: dict[str, str | None] = {}

    def from_action(action: str) -> str | None:
        parsed = _HTTP_ACTION_RE.match(action)
        if parsed is None:
            return None
        hits = [
            (params, name)
            for method, pattern, params, name in table
            if method == parsed[1] and pattern.match(parsed[2])
        ]
        return _clip(min(hits)[1], ACTION_KEY_MAX_LENGTH) if hits else None

    def resolve(row: AuditLog) -> str | None:
        if row.action_key:
            return row.action_key
        if row.action not in cache:
            cache[row.action] = from_action(row.action)
        return cache[row.action]

    return resolve


class AuditActor:
    """Attached to request.state.audit_actor once the auth dependency has run."""

    def __init__(self, actor_type: str, actor_id: str | None) -> None:
        self.actor_type = actor_type
        self.actor_id = actor_id


class AuditMiddleware:
    """Does not buffer the response; audits with the captured status when downstream exits, 500 when
    no response headers were seen."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        status_holder = {"status": 500}

        if (
            request.method in AUDIT_METHODS
            and not audit_excluded(request.url.path)
            and not audit_gate_open()
        ):
            if await audit_probe_ok():
                reset_audit_gate()
            else:
                await audit_unavailable_response()(scope, receive, send)
                return

        async def send_capture(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                request.state.audit_request_id = Headers(scope=message).get("x-request-id")
            await send(message)

        try:
            await self.app(scope, receive, send_capture)
        finally:
            await _write_audit_row(request, status_holder["status"])


def _clip(value: str | None, limit: int) -> str | None:
    return value[:limit] if value is not None else None


def _audit_request_id(request: Request) -> str | None:
    """request_id of the audit row: copied from the response header on the middleware path, read
    from the contextvar on the synchronous path."""
    return getattr(request.state, "audit_request_id", None) or current_request_id()


def _build_audit_row(request: Request, result: int) -> AuditLog:
    """Build the audit row; action, target, request_id and user_agent are truncated to column
    width."""
    actor: AuditActor | None = getattr(request.state, "audit_actor", None)
    path = request.url.path
    action_prefix = "admin." if path.startswith("/api/admin/") else ""
    route_name = getattr(request.scope.get("route"), "name", None)
    return AuditLog(
        actor_type=actor.actor_type if actor else "anonymous",
        actor_id=actor.actor_id if actor else None,
        action=f"{action_prefix}{request.method} {path}"[:ACTION_MAX_LENGTH],
        action_key=_clip(route_name, ACTION_KEY_MAX_LENGTH),
        category=audit_category(path),
        target=_clip(getattr(request.state, "audit_target", None), TARGET_MAX_LENGTH),
        ip=client_ip(request),
        result=result,
        detail=getattr(request.state, "audit_detail", None),
        request_id=_clip(_audit_request_id(request), REQUEST_ID_MAX_LENGTH),
        user_agent=_clip(request.headers.get("user-agent"), USER_AGENT_MAX_LENGTH),
    )


async def _write_audit_row(request: Request, result: int) -> None:
    if request.method not in AUDIT_METHODS and not getattr(request.state, "audit_force", False):
        return
    if getattr(request.state, "audit_synced", False):
        return
    path = request.url.path
    if audit_excluded(path):
        return
    try:
        async with get_sessionmaker()() as session:
            session.add(_build_audit_row(request, result))
            await session.commit()
        reset_audit_gate()
    except Exception:
        global _audit_consecutive_failures
        _audit_consecutive_failures += 1
        AUDIT_WRITE_FAILED_TOTAL.inc()
        logger.exception("audit_write_failed", path=path)


async def write_audit_sync(request: Request, session: AsyncSession, *, result: int = 200) -> None:
    """Add the audit row to the business session and mark the middleware to skip; the caller flushes
    and commits."""
    session.add(_build_audit_row(request, result))
    request.state.audit_synced = True


def set_audit_target(request: Request, target: str, detail: dict[str, Any] | None = None) -> None:
    """Business code marks the audit target inside a write (e.g. instance:uuid). detail must never
    carry credential plaintext, key names only."""
    request.state.audit_target = target
    if detail is not None:
        request.state.audit_detail = detail


def set_audit_actor(request: Request, actor_type: str, actor_id: str | int) -> None:
    """Name the actor of a request that authenticates in its own handler (sign-in, two-step
    verification); requests behind the auth dependencies get it from there."""
    request.state.audit_actor = AuditActor(actor_type, str(actor_id))


def mark_audited_read(request: Request, target: str, detail: dict[str, Any] | None = None) -> None:
    """Record a **read** in the audit as well (for sensitive lookups)."""
    request.state.audit_force = True
    set_audit_target(request, target, detail)
