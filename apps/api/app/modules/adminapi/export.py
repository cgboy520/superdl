"""Audit, daily reconciliation and adjustment CSV exports; timestamps shifted by the caller's time
zone offset."""

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditLog
from app.core.csvexport import (
    TRUNCATED_NOTES,
    csv_line,
    fmt_money,
    fmt_ts,
    header_row,
    stream_rows,
)
from app.core.sqlutil import like_escape
from app.modules.adminapi.models import AdminAdjustment
from app.modules.metering.schemas import ReconciliationOut

_HEADERS: dict[tuple[str, str], list[str]] = {
    ("audit", "zh-CN"): [
        "ID",
        "操作者类型",  # cjk-ok
        "操作者",  # cjk-ok
        "动作",  # cjk-ok
        "目标",  # cjk-ok
        "IP",
        "结果",  # cjk-ok
        "详情",  # cjk-ok
        "时间",  # cjk-ok
        "动作键",  # cjk-ok
        "类别",  # cjk-ok
        "请求号",  # cjk-ok
    ],
    ("audit", "en-US"): [
        "ID",
        "Actor type",
        "Actor",
        "Action",
        "Target",
        "IP",
        "Result",
        "Detail",
        "Time",
        "Action key",
        "Category",
        "Request ID",
    ],
    ("reconciliation", "zh-CN"): [
        "实例ID",  # cjk-ok
        "事件计费({currency})",  # cjk-ok
        "指标估算({currency})",  # cjk-ok
        "diff%",
    ],
    ("reconciliation", "en-US"): [
        "Instance ID",
        "Billed ({currency})",
        "Estimated ({currency})",
        "diff%",
    ],
    ("adjustments", "zh-CN"): [
        "ID",
        "用户ID",  # cjk-ok
        "金额({currency})",  # cjk-ok
        "事由",  # cjk-ok
        "操作人",  # cjk-ok
        "创建时间",  # cjk-ok
    ],
    ("adjustments", "en-US"): [
        "ID",
        "User ID",
        "Amount ({currency})",
        "Reason",
        "Created by",
        "Created at",
    ],
}

_TOTAL_LABEL = {"zh-CN": "合计", "en-US": "TOTAL"}  # cjk-ok


@dataclass(frozen=True)
class AuditFilters:
    """Audit search filters shared by the list and the CSV. category: any of the listed;
    result: ok = 2xx / 3xx, failed = the rest. legacy_actions: the patterns that find the rows
    stored without action_key for the same operation (core/audit.legacy_action_patterns)."""

    actor_type: str | None = None
    actor_id: str | None = None
    q: str | None = None
    since: datetime | None = None
    until: datetime | None = None
    category: tuple[str, ...] = ()
    action_key: str | None = None
    legacy_actions: tuple[tuple[str, ...], tuple[str, ...]] | None = None
    result: str | None = None
    request_id: str | None = None


def audit_filters(stmt: Select[Any], f: AuditFilters) -> Select[Any]:
    """Apply the filters; q matches the action or target as a substring, %/_ literally."""
    if f.actor_type:
        stmt = stmt.where(AuditLog.actor_type == f.actor_type)
    if f.actor_id:
        stmt = stmt.where(AuditLog.actor_id == f.actor_id)
    if f.q:
        pattern = f"%{like_escape(f.q)}%"
        stmt = stmt.where(
            AuditLog.action.ilike(pattern, escape="\\")
            | AuditLog.target.ilike(pattern, escape="\\")
        )
    if f.since:
        stmt = stmt.where(AuditLog.created_at >= f.since)
    if f.until:
        stmt = stmt.where(AuditLog.created_at < f.until)
    if f.category:
        stmt = stmt.where(AuditLog.category.in_(f.category))
    if f.action_key:
        named = AuditLog.action_key == f.action_key
        if f.legacy_actions:
            matching, shadowing = f.legacy_actions
            named = named | and_(
                AuditLog.action_key.is_(None),
                or_(*(AuditLog.action.regexp_match(pattern) for pattern in matching)),
                *(~AuditLog.action.regexp_match(pattern) for pattern in shadowing),
            )
        stmt = stmt.where(named)
    if f.result == "ok":
        stmt = stmt.where(AuditLog.result < 400)
    elif f.result == "failed":
        stmt = stmt.where(AuditLog.result >= 400)
    if f.request_id:
        stmt = stmt.where(AuditLog.request_id == f.request_id)
    return stmt


def stream_audit_csv(
    session: AsyncSession,
    filters: AuditFilters,
    *,
    tz_offset_minutes: int,
    lang: str = "zh-CN",
    action_key: Callable[[AuditLog], str | None],
) -> AsyncIterator[str]:
    """Audit log CSV (descending, newest first; pulled by id in batches until the cap or the end, a
    truncation marker row when the cap is hit). action_key names the operation of a row."""
    stmt = audit_filters(select(AuditLog), filters)

    def row(r: AuditLog) -> list[object]:
        return [
            r.id,
            r.actor_type,
            r.actor_id or "",
            r.action,
            r.target or "",
            str(r.ip) if r.ip else "",
            r.result,
            json.dumps(r.detail, ensure_ascii=False) if r.detail else "",
            fmt_ts(r.created_at, tz_offset_minutes),
            action_key(r) or "",
            r.category,
            r.request_id or "",
        ]

    return stream_rows(
        session,
        stmt,
        AuditLog.id,
        row,
        header_row(_HEADERS[("audit", lang)]),
        truncated_note=TRUNCATED_NOTES[lang],
    )


async def stream_reconciliation_csv(
    report: ReconciliationOut,
    *,
    lang: str = "zh-CN",
) -> AsyncIterator[str]:
    """Daily reconciliation CSV: the total first, then the instances above the diff threshold."""
    yield "\ufeff" + csv_line(header_row(_HEADERS[("reconciliation", lang)]))
    yield csv_line(
        [
            _TOTAL_LABEL[lang],
            report.billed_total,
            report.estimated_total,
            report.diff_pct,
        ]
    )
    for o in report.outliers:
        yield csv_line([o.instance_id, o.billed, o.estimated, o.diff_pct])


def stream_adjustments_csv(
    session: AsyncSession,
    *,
    user_id: int | None = None,
    day_range: tuple[datetime, datetime] | None = None,
    tz_offset_minutes: int,
    lang: str = "zh-CN",
) -> AsyncIterator[str]:
    """Export adjustments as CSV filtered by user and creation-day window, by id descending."""
    stmt = select(AdminAdjustment)
    if user_id is not None:
        stmt = stmt.where(AdminAdjustment.user_id == user_id)
    if day_range is not None:
        stmt = stmt.where(
            AdminAdjustment.created_at >= day_range[0],
            AdminAdjustment.created_at < day_range[1],
        )

    def row(r: AdminAdjustment) -> list[object]:
        return [
            r.id,
            r.user_id,
            fmt_money(r.amount),
            r.reason,
            r.created_by,
            fmt_ts(r.created_at, tz_offset_minutes),
        ]

    return stream_rows(
        session,
        stmt,
        AdminAdjustment.id,
        row,
        header_row(_HEADERS[("adjustments", lang)]),
        truncated_note=TRUNCATED_NOTES[lang],
    )
