"""Admin alerts: one row per ongoing problem. Alertmanager conditions are keyed by fingerprint and
follow firing / resolved; platform notices stay open until acknowledged."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import conflict, not_found
from app.core.logging import get_logger
from app.core.pagination import RawPage, paginate_by_id
from app.core.timeutil import ensure_utc, now_utc
from app.modules.notify.alert_catalog import WATCHDOG_RULE
from app.modules.notify.models import AdminAlert

logger = get_logger(__name__)

SOURCE_ALERTMANAGER = "alertmanager"
SOURCE_PLATFORM = "platform"
KIND_CONDITION = "condition"
KIND_NOTICE = "notice"
STATE_FIRING = "firing"
STATE_RESOLVED = "resolved"
#: Severity of delivery heartbeats (Watchdog): stored, never listed or counted.
SEVERITY_HEARTBEAT = "none"
VISIBLE_SEVERITIES = ("critical", "warning", "info")

#: A firing condition not repeated by Alertmanager for this long is closed as expired: two
#: repeat intervals (4 h each) plus an hour.
STALE_AFTER = timedelta(hours=9)
#: An acknowledgement younger than this survives a re-fire.
ACK_KEEP = timedelta(hours=24)
BULK_ACK_MAX = 200

LABEL_KEYS: tuple[str, ...] = (
    "namespace",
    "node",
    "hostname",
    "instance",
    "pod",
    "container",
    "daemonset",
    "deployment",
    "statefulset",
    "component",
    "task_type",
    "domain",
    "channel",
    "kind",
    "gpu",
    "name",
    "status",
    "stage",
)
LABEL_VALUE_MAX = 128
#: Labels a scrape stamps with its own target. Only the jobs scraped with honoured labels carry
#: the workload they describe there; for every other job they name the process that reported.
SCRAPE_TARGET_LABELS = frozenset({"namespace", "pod", "container"})
SUBJECT_LABEL_JOBS = frozenset({"kube-state-metrics", "kubelet"})


def _parse_ts(value: Any) -> datetime | None:
    """RFC 3339 timestamp of an Alertmanager payload; the zero time and garbage read as None."""
    if not isinstance(value, str) or not value or value.startswith("0001-"):
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _labels(raw: dict[str, Any]) -> dict[str, str]:
    """The stored labels: the allow-list, without the reporter's own pod, container and namespace
    (an alert without a job label was aggregated by its rule: what is left is the subject)."""
    job = raw.get("job")
    reporter = SCRAPE_TARGET_LABELS if job and job not in SUBJECT_LABEL_JOBS else frozenset[str]()
    return {
        k: str(raw[k])[:LABEL_VALUE_MAX] for k in LABEL_KEYS if raw.get(k) and k not in reporter
    }


def _target(labels: dict[str, Any]) -> tuple[str | None, str | None]:
    """Deep-link target: the node a condition names, else the tenant owning the namespace."""
    node = labels.get("node") or labels.get("hostname")
    if node:
        return "node", str(node)[:128]
    namespace = str(labels.get("namespace") or "")
    prefix = get_settings().k8s_namespace_prefix
    if namespace.startswith(prefix) and namespace.removeprefix(prefix).isdigit():
        return "tenant", namespace.removeprefix(prefix)
    return None, None


async def _apply_firing(session: AsyncSession, alert: dict[str, Any], now: datetime) -> bool:
    """Upsert one firing alert; True when the row was opened or reopened."""
    labels = alert.get("labels") or {}
    annotations = alert.get("annotations") or {}
    rule = str(labels.get("alertname") or "unknown")[:128]
    raw_severity = str(labels.get("severity") or "warning")
    if rule == WATCHDOG_RULE:
        severity = SEVERITY_HEARTBEAT
    else:
        severity = raw_severity if raw_severity in ("critical", "info") else "warning"
    starts_at = _parse_ts(alert.get("startsAt")) or now
    dedup = f"am:{alert.get('fingerprint', '')}"[:160]
    summary = str(annotations.get("summary") or annotations.get("description") or rule)
    kept = _labels(labels)
    target_kind, target_id = _target(kept)
    existing = (
        await session.execute(
            select(AdminAlert).where(AdminAlert.dedup_key == dedup).with_for_update()
        )
    ).scalar_one_or_none()
    if existing is None:
        inserted = (
            await session.execute(
                pg_insert(AdminAlert)
                .values(
                    source=SOURCE_ALERTMANAGER,
                    kind=KIND_CONDITION,
                    dedup_key=dedup,
                    rule=rule,
                    severity=severity,
                    state=STATE_FIRING,
                    title=rule,
                    summary=summary,
                    labels=kept,
                    params={},
                    runbook_url=(str(annotations.get("runbook_url") or "")[:512] or None),
                    target_kind=target_kind,
                    target_id=target_id,
                    first_seen_at=starts_at,
                    last_fired_at=starts_at,
                    last_seen_at=now,
                )
                .on_conflict_do_nothing(index_elements=["dedup_key"])
                .returning(AdminAlert.id)
            )
        ).scalar_one_or_none()
        return inserted is not None
    existing.last_seen_at = now
    existing.summary = summary
    existing.severity = severity
    existing.labels = kept
    existing.target_kind, existing.target_id = target_kind, target_id
    reopened = existing.state == STATE_RESOLVED or starts_at > ensure_utc(existing.last_fired_at)
    if not reopened:
        return False
    existing.state = STATE_FIRING
    existing.resolved_at = None
    existing.resolved_reason = None
    existing.last_fired_at = starts_at
    existing.occurrences += 1
    if existing.acked_at is not None and now - ensure_utc(existing.acked_at) > ACK_KEEP:
        existing.acked_at = None
        existing.acked_by = None
    return True


async def _apply_resolved(session: AsyncSession, alert: dict[str, Any], now: datetime) -> None:
    """Close the firing row of the fingerprint; unknown fingerprints and resolves older than the
    row's latest fire are ignored."""
    dedup = f"am:{alert.get('fingerprint', '')}"[:160]
    row = (
        await session.execute(
            select(AdminAlert).where(AdminAlert.dedup_key == dedup).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or row.state != STATE_FIRING:
        return
    ends_at = _parse_ts(alert.get("endsAt")) or now
    if ends_at < ensure_utc(row.last_fired_at):
        return
    row.state = STATE_RESOLVED
    row.resolved_at = ends_at
    row.resolved_reason = "resolved"
    row.last_seen_at = now


async def apply_alertmanager(
    session: AsyncSession, payload: dict[str, Any], now: datetime
) -> list[dict[str, Any]]:
    """Apply an Alertmanager webhook payload to the alert rows (no commit); returns the alerts
    that opened or reopened a row."""
    opened: list[dict[str, Any]] = []
    for alert in payload.get("alerts", []):
        if not isinstance(alert, dict):
            continue
        if alert.get("status") == "resolved":
            await _apply_resolved(session, alert, now)
        elif await _apply_firing(session, alert, now):
            opened.append(alert)
    return opened


async def admin_notice(
    session: AsyncSession,
    rule: str,
    *,
    severity: str,
    title: str,
    summary: str = "",
    params: dict[str, Any] | None = None,
    dedup_key: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    audience: str | None = None,
) -> bool:
    """Raise a platform notice (no commit); False when the dedup_key already exists. audience
    limits who sees it to one admin role."""
    key = dedup_key or f"notice:{rule}:{now_utc().timestamp():.6f}"
    inserted = (
        await session.execute(
            pg_insert(AdminAlert)
            .values(
                source=SOURCE_PLATFORM,
                kind=KIND_NOTICE,
                dedup_key=key[:160],
                rule=rule,
                severity=severity,
                state=STATE_FIRING,
                title=title[:160],
                summary=summary,
                labels={},
                params=params or {},
                target_kind=target_kind,
                target_id=target_id,
                audience=audience,
            )
            .on_conflict_do_nothing(index_elements=["dedup_key"])
            .returning(AdminAlert.id)
        )
    ).scalar_one_or_none()
    return inserted is not None


async def resolve_notices(
    session: AsyncSession, rule: str, *, target_kind: str, target_id: str
) -> int:
    """Close the open notices of a rule about one object once the matter is dealt with; no
    commit."""
    result = await session.execute(
        update(AdminAlert)
        .where(
            AdminAlert.kind == KIND_NOTICE,
            AdminAlert.rule == rule,
            AdminAlert.target_kind == target_kind,
            AdminAlert.target_id == target_id,
            AdminAlert.state == STATE_FIRING,
        )
        .values(state=STATE_RESOLVED, resolved_at=now_utc(), resolved_reason="resolved")
    )
    return getattr(result, "rowcount", 0) or 0


def _visible(role: str) -> Any:
    """Rows the role may see: not the heartbeat, and addressed to everyone or to that role."""
    return and_(
        AdminAlert.severity.in_(VISIBLE_SEVERITIES),
        or_(AdminAlert.audience.is_(None), AdminAlert.audience == role),
    )


async def list_alerts(
    session: AsyncSession,
    *,
    role: str,
    state: str = "open",
    severity: str | None = None,
    rule: str | None = None,
    source: str | None = None,
    acked: bool | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> RawPage[AdminAlert]:
    """Alert list, newest first. state: open (firing) / resolved / all."""
    stmt = select(AdminAlert).where(_visible(role)).order_by(AdminAlert.id.desc())
    if state == "open":
        stmt = stmt.where(AdminAlert.state == STATE_FIRING)
    elif state == "resolved":
        stmt = stmt.where(AdminAlert.state == STATE_RESOLVED)
    if severity:
        stmt = stmt.where(AdminAlert.severity == severity)
    if rule:
        stmt = stmt.where(AdminAlert.rule == rule)
    if source:
        stmt = stmt.where(AdminAlert.source == source)
    if acked is not None:
        stmt = stmt.where(
            AdminAlert.acked_at.is_not(None) if acked else AdminAlert.acked_at.is_(None)
        )
    items, next_cursor = await paginate_by_id(
        session, stmt, id_col=AdminAlert.id, cursor=cursor, limit=limit
    )
    return RawPage(items=items, next_cursor=next_cursor)


async def alert_groups(session: AsyncSession, *, role: str) -> list[dict[str, Any]]:
    """Open alerts folded by rule and severity, most severe first."""
    rows = (
        await session.execute(
            select(
                AdminAlert.rule,
                AdminAlert.severity,
                func.count(),
                func.count().filter(AdminAlert.acked_at.is_(None)),
                func.min(AdminAlert.first_seen_at),
                func.max(AdminAlert.last_seen_at),
            )
            .where(_visible(role), AdminAlert.state == STATE_FIRING)
            .group_by(AdminAlert.rule, AdminAlert.severity)
        )
    ).all()
    order = {"critical": 0, "warning": 1, "info": 2}
    return [
        {
            "rule": rule,
            "severity": severity,
            "open": int(open_count),
            "unacked": int(unacked),
            "first_seen_at": first_seen,
            "last_seen_at": last_seen,
        }
        for rule, severity, open_count, unacked, first_seen, last_seen in sorted(
            rows, key=lambda r: (order.get(r[1], 9), r[0])
        )
    ]


async def alert_summary(session: AsyncSession, *, role: str) -> dict[str, dict[str, int]]:
    """Open and unacknowledged counts by severity (critical / warning); resolved rows never
    count."""
    rows = (
        await session.execute(
            select(
                AdminAlert.severity,
                func.count(),
                func.count().filter(AdminAlert.acked_at.is_(None)),
            )
            .where(
                _visible(role),
                AdminAlert.state == STATE_FIRING,
                AdminAlert.severity.in_(("critical", "warning")),
            )
            .group_by(AdminAlert.severity)
        )
    ).all()
    out = {"open": {"critical": 0, "warning": 0}, "unacked": {"critical": 0, "warning": 0}}
    for severity, open_count, unacked in rows:
        out["open"][severity] = int(open_count)
        out["unacked"][severity] = int(unacked)
    return out


def _mark_acked(row: AdminAlert, acked_by: int, now: datetime) -> None:
    row.acked_by = acked_by
    row.acked_at = now
    if row.kind == KIND_NOTICE:
        row.state = STATE_RESOLVED
        row.resolved_at = now
        row.resolved_reason = "acked"


async def ack_alert(
    session: AsyncSession, alert_id: int, *, acked_by: int, role: str
) -> AdminAlert:
    """Acknowledge one alert under the row lock and commit; a notice closes with it. Unknown or
    not addressed to the role → 404, already acknowledged → 409."""
    row = (
        await session.execute(
            select(AdminAlert).where(AdminAlert.id == alert_id, _visible(role)).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found()
    if row.acked_at is not None:
        raise conflict(key="adminapi.alertAlreadyAcked")
    _mark_acked(row, acked_by, now_utc())
    await session.commit()
    await session.refresh(row)
    logger.info("admin_alert_acked", alert_id=row.id, acked_by=acked_by)
    return row


async def ack_alerts(
    session: AsyncSession,
    *,
    acked_by: int,
    role: str,
    rule: str | None = None,
    severity: str | None = None,
    ids: list[int] | None = None,
) -> int:
    """Acknowledge every open unacknowledged alert of a rule (optionally one severity) or the
    given ids, and commit; returns how many rows changed."""
    stmt = select(AdminAlert).where(
        _visible(role), AdminAlert.state == STATE_FIRING, AdminAlert.acked_at.is_(None)
    )
    if ids is not None:
        stmt = stmt.where(AdminAlert.id.in_(ids[:BULK_ACK_MAX]))
    else:
        stmt = stmt.where(AdminAlert.rule == rule)
        if severity:
            stmt = stmt.where(AdminAlert.severity == severity)
    rows = list((await session.execute(stmt.with_for_update())).scalars())
    now = now_utc()
    for row in rows:
        _mark_acked(row, acked_by, now)
    await session.commit()
    return len(rows)


async def expire_stale_alerts(session: AsyncSession, now: datetime) -> int:
    """Close firing conditions Alertmanager stopped repeating (a lost resolve); no commit."""
    result = await session.execute(
        update(AdminAlert)
        .where(
            AdminAlert.source == SOURCE_ALERTMANAGER,
            AdminAlert.state == STATE_FIRING,
            AdminAlert.severity != SEVERITY_HEARTBEAT,
            AdminAlert.last_seen_at < now - STALE_AFTER,
        )
        .values(state=STATE_RESOLVED, resolved_at=now, resolved_reason="expired")
    )
    return getattr(result, "rowcount", 0) or 0


async def alert_delivery_last_seen(session: AsyncSession) -> datetime | None:
    """When Alertmanager last reached the platform (any alert, the Watchdog heartbeat included)."""
    return (
        await session.execute(
            select(func.max(AdminAlert.last_seen_at)).where(
                AdminAlert.source == SOURCE_ALERTMANAGER
            )
        )
    ).scalar_one_or_none()


async def firing_rules(session: AsyncSession) -> dict[str, int]:
    """Open condition count per rule (critical and warning)."""
    rows = (
        await session.execute(
            select(AdminAlert.rule, func.count())
            .where(
                AdminAlert.state == STATE_FIRING,
                AdminAlert.kind == KIND_CONDITION,
                AdminAlert.severity.in_(("critical", "warning")),
            )
            .group_by(AdminAlert.rule)
        )
    ).all()
    return {rule: int(count) for rule, count in rows}
