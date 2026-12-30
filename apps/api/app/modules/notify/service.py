"""In-app notifications, the notification mails (mail.py) and the admin alert surface (alerts.py);
dedup_key deduplicates. SMS carries verification codes only, never notifications."""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.constants import ADMIN_LIST_CAP
from app.core.errors import AppError, conflict, not_found
from app.core.idempotency import find_replay, insert_idempotent
from app.core.logging import get_logger
from app.core.pagination import Page, paginate_by_id
from app.core.ratelimit import check_rate_limit
from app.core.servercopy import copy as server_copy
from app.core.timeutil import now_utc
from app.modules.account import service as account_service
from app.modules.account.service import list_active_user_ids
from app.modules.notify import alerts, mail
from app.modules.notify.models import Announcement, Notification
from app.modules.notify.schemas import NotificationOut

if TYPE_CHECKING:
    from app.core.pagination import Page
    from app.modules.notify.schemas import NotificationOut

logger = get_logger(__name__)


def _day_bucket(now: datetime) -> str:
    return f"{now:%Y%m%d}"


async def notify(
    session: AsyncSession,
    user_id: int,
    *,
    type_: str,
    title: str,
    content: str,
    severity: str = "info",
    dedup_key: str | None = None,
    target_id: str | None = None,
    target_kind: str | None = None,
) -> bool:
    """Write a user's in-app notification. Returns False on a dedup_key conflict. No commit.
    target_id: navigation target (instance types = instance uuid, ticket types = ticket id), empty
    without a target.
    """
    result = (
        await session.execute(
            pg_insert(Notification)
            .values(
                user_id=user_id,
                type=type_,
                title=title,
                content=content,
                severity=severity,
                dedup_key=dedup_key,
                target_id=target_id,
                target_kind=target_kind,
            )
            .on_conflict_do_nothing(index_elements=["dedup_key"])
            .returning(Notification.id)
        )
    ).scalar_one_or_none()
    return result is not None


async def send_low_balance_warning(
    session: AsyncSession, user_id: int, *, est_hours: float, balance: str
) -> None:
    """Write the balance notification and queue its mail, deduplicated per user and UTC calendar
    day, then commit."""
    fresh = await notify(
        session,
        user_id,
        type_="balance_warn",
        title=server_copy("notify.low_balance.title"),
        content=server_copy(
            "notify.low_balance.content", balance=balance, hours=f"{est_hours:.1f}"
        ),
        severity="warning",
        dedup_key=f"balance_warn:{user_id}:{_day_bucket(now_utc())}",
    )
    if fresh:
        await mail.queue_mail(
            session,
            user_id,
            "low_balance",
            {"balance": balance, "remaining": mail.remaining_label(est_hours)},
        )
    await session.commit()


async def send_arrears_notice(
    session: AsyncSession, user_id: int, *, action: str, detail: str
) -> bool:
    """Write the arrears notification per action, user and UTC day bucket; False when that day has
    one already. The caller commits."""
    key = action if action in ("auto_stop", "freeze", "reclaim") else "default"
    return await notify(
        session,
        user_id,
        type_="arrears",
        title=server_copy(f"notify.arrears.{key}"),
        content=detail,
        severity="warning",
        dedup_key=f"arrears:{action}:{user_id}:{_day_bucket(now_utc())}",
    )


async def send_subscription_notice(
    session: AsyncSession,
    user_id: int,
    *,
    action: str,
    detail: str,
    dedup_suffix: str,
    target_id: str | None = None,
) -> bool:
    """Write the subscription notification per action, dedup_suffix and UTC day bucket; False when
    that day has one already. The caller commits."""
    key = action if action in ("expiring", "expired", "renewed", "renew_failed") else "default"
    return await notify(
        session,
        user_id,
        type_="subscription",
        title=server_copy(f"notify.subscription.{key}"),
        content=detail,
        severity="info" if action == "renewed" else "warning",
        dedup_key=f"subscription:{action}:{dedup_suffix}:{_day_bucket(now_utc())}",
        target_id=target_id,
    )


async def send_preemption_notice(
    session: AsyncSession,
    user_id: int,
    *,
    instance_name: str,
    grace_seconds: int,
    instance_id: int,
    instance_uuid: str,
) -> None:
    """In-app notification of a preempted spot instance; dedup_key = instance id + minute, not
    bucketed by day."""
    await notify(
        session,
        user_id,
        type_="preempted",
        title=server_copy("notify.preempted.title"),
        content=server_copy("notify.preempted.content", name=instance_name, seconds=grace_seconds),
        severity="warning",
        dedup_key=f"preempt:{instance_id}:{now_utc():%Y%m%d%H%M}",
        target_id=instance_uuid,
    )


_ANNOUNCEMENT_CHUNK = 1000


async def publish_announcement(
    session: AsyncSession, *, title: str, content: str, created_by: int, idempotency_key: str | None
) -> tuple[int, bool]:
    """Announcement broadcast: write the announcements row, then announcement notifications for
    every
    active user in chunked batches
    (dedup_key = ann:{announcement id}:{user_id}, on_conflict_do_nothing).
    Returns (reach count, created); created=False = idempotent replay.
    """
    if idempotency_key:
        existing = await find_replay(
            session, Announcement, owner_col=None, owner_id=None, key=idempotency_key
        )
        if existing is not None:
            return existing.reached, False

    announcement = Announcement(
        title=title,
        content=content,
        created_by=created_by,
        reached=0,
        idempotency_key=idempotency_key,
    )
    result = await insert_idempotent(
        session,
        announcement,
        model=Announcement,
        owner_col=None,
        owner_id=None,
        key=idempotency_key,
    )
    if result is not announcement:
        return result.reached, False
    user_ids = await list_active_user_ids(session)
    announcement.reached = len(user_ids)
    for i in range(0, len(user_ids), _ANNOUNCEMENT_CHUNK):
        await session.execute(
            pg_insert(Notification)
            .values(
                [
                    {
                        "user_id": uid,
                        "type": "announcement",
                        "title": title,
                        "content": content,
                        "severity": "info",
                        "dedup_key": f"ann:{announcement.id}:{uid}",
                    }
                    for uid in user_ids[i : i + _ANNOUNCEMENT_CHUNK]
                ]
            )
            .on_conflict_do_nothing(index_elements=["dedup_key"])
        )
    await session.commit()
    logger.info("announcement_published", title=title, reached=len(user_ids))
    return len(user_ids), True


async def admin_list_announcements(session: AsyncSession) -> list[Announcement]:
    """Announcement history (fixed cap, newest first)."""
    return list(
        (
            await session.execute(
                select(Announcement).order_by(Announcement.id.desc()).limit(ADMIN_LIST_CAP)
            )
        ).scalars()
    )


async def revoke_announcement(
    session: AsyncSession, announcement_id: int, *, revoked_by: int
) -> Announcement:
    """Withdraw an announcement (under the row lock): the announcement becomes revoked and the
    fan-out notifications are revoked in the same transaction; repeating is 409."""
    announcement = await session.get(Announcement, announcement_id, with_for_update=True)
    if announcement is None:
        raise not_found()
    if announcement.status != "published":
        raise conflict(key="adminapi.announcementAlreadyRevoked")
    announcement.status = "revoked"
    announcement.revoked_by = revoked_by
    announcement.revoked_at = now_utc()
    await session.execute(
        update(Notification)
        .where(
            Notification.type == "announcement",
            Notification.dedup_key.like(f"ann:{announcement.id}:%"),
            Notification.status == "published",
        )
        .values(status="revoked")
    )
    await session.commit()
    await session.refresh(announcement)
    logger.info("announcement_revoked", announcement_id=announcement.id, revoked_by=revoked_by)
    return announcement


async def list_notifications(
    session: AsyncSession,
    user_id: int,
    *,
    unread_only: bool = False,
    cursor: str | None = None,
    limit: int | None = None,
) -> "Page[NotificationOut]":
    """Notification list: descending cursor pagination, published only."""
    stmt = (
        select(Notification)
        .where(Notification.user_id == user_id, Notification.status == "published")
        .order_by(Notification.id.desc())
    )
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    page_items, next_cursor = await paginate_by_id(
        session, stmt, id_col=Notification.id, cursor=cursor, limit=limit
    )
    return Page[NotificationOut](
        items=[NotificationOut.model_validate(r) for r in page_items], next_cursor=next_cursor
    )


async def unread_count(session: AsyncSession, user_id: int) -> int:
    """Unread notification count (top-bar badge)."""
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.user_id == user_id,
                    Notification.status == "published",
                    Notification.read_at.is_(None),
                )
            )
        ).scalar_one()
    )


async def mark_read(session: AsyncSession, user_id: int, notification_id: int) -> None:
    row = await session.get(Notification, notification_id)
    if row is not None and row.user_id == user_id and row.read_at is None:
        row.read_at = now_utc()
        await session.commit()


async def mark_all_read(session: AsyncSession, user_id: int) -> None:
    """Mark all read (idempotent)."""
    await session.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.status == "published",
            Notification.read_at.is_(None),
        )
        .values(read_at=now_utc())
    )
    await session.commit()


async def _notify_tenant_gpu_fault(session: AsyncSession, alert: dict[str, Any]) -> None:
    """A GPU alert in a tenant namespace reaches the verified active tenant, rate-limited per
    user."""
    labels = alert.get("labels") or {}
    namespace = str(labels.get("namespace") or "")
    prefix = get_settings().k8s_namespace_prefix
    if not str(labels.get("alertname") or "").startswith("GPU") or not namespace.startswith(prefix):
        return
    try:
        user_id = int(namespace.removeprefix(prefix))
    except ValueError:
        return
    if not await account_service.is_active_user(session, user_id):
        return
    try:
        await check_rate_limit(f"am-gpu-tenant:{user_id}", max_attempts=5, window_seconds=3600.0)
    except AppError:
        return
    await notify(
        session,
        user_id,
        type_="gpu_fault",
        title=server_copy("notify.gpu_fault.title"),
        content=server_copy("notify.gpu_fault.content"),
        severity="critical",
        dedup_key=f"am:{alert.get('fingerprint', '')}:{alert.get('startsAt', '')}:tenant:{user_id}",
        target_id=str(user_id),
        target_kind="tenant",
    )


async def ingest_alertmanager(session: AsyncSession, payload: dict[str, Any]) -> int:
    """Apply an Alertmanager webhook payload and commit; returns how many alerts opened or
    reopened a row.

    A GPU alert in a tenant namespace also notifies that tenant when its row opens.
    """
    opened = await alerts.apply_alertmanager(session, payload, now_utc())
    for alert in opened:
        await _notify_tenant_gpu_fault(session, alert)
    await session.commit()
    return len(opened)


admin_notice = alerts.admin_notice
resolve_notices = alerts.resolve_notices
list_alerts = alerts.list_alerts
alert_groups = alerts.alert_groups
alert_summary = alerts.alert_summary
ack_alert = alerts.ack_alert
ack_alerts = alerts.ack_alerts
expire_stale_alerts = alerts.expire_stale_alerts
alert_delivery_last_seen = alerts.alert_delivery_last_seen
firing_rules = alerts.firing_rules

queue_mail = mail.queue_mail
expires_label = mail.expires_label
list_mail_templates = mail.list_mail_templates
update_mail_template = mail.update_mail_template
send_mail_template_test = mail.send_mail_template_test
send_smtp_test = mail.send_smtp_test
