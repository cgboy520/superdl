from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Notification(Base):
    """In-app notification of one user."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(index=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(String(64))
    target_kind: Mapped[str | None] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16), default="info")
    status: Mapped[str] = mapped_column(String(16), default="published", server_default="published")
    dedup_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    read_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AdminAlert(Base):
    """One row per ongoing problem. source=alertmanager rows are conditions keyed by the alert
    fingerprint: firing until a resolve arrives or the row expires. source=platform rows are
    notices raised by the platform: open until acknowledged."""

    __tablename__ = "admin_alerts"
    __table_args__ = (
        CheckConstraint("source IN ('alertmanager', 'platform')", name="source"),
        CheckConstraint("kind IN ('condition', 'notice')", name="kind"),
        CheckConstraint("state IN ('firing', 'resolved')", name="state"),
        Index("ix_admin_alerts_state_severity_id", "state", "severity", "id"),
        Index("ix_admin_alerts_rule", "rule"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    dedup_key: Mapped[str] = mapped_column(String(160), unique=True)
    rule: Mapped[str] = mapped_column(String(128))
    severity: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="firing")
    title: Mapped[str] = mapped_column(String(160))
    summary: Mapped[str] = mapped_column(Text, default="")
    labels: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    runbook_url: Mapped[str | None] = mapped_column(String(512))
    target_kind: Mapped[str | None] = mapped_column(String(16))
    target_id: Mapped[str | None] = mapped_column(String(128))
    #: Admin role that sees the row; NULL = every role with access to alerts.
    audience: Mapped[str | None] = mapped_column(String(16))
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_fired_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime | None]
    resolved_reason: Mapped[str | None] = mapped_column(String(16))
    occurrences: Mapped[int] = mapped_column(default=1, server_default="1")
    acked_by: Mapped[int | None]
    acked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Announcement(Base):
    """Announcement publication, reach count and withdrawal record; the publish idempotency key is
    globally unique."""

    __tablename__ = "announcements"
    __table_args__ = (CheckConstraint("status IN ('published', 'revoked')", name="status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="published")
    reached: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[int]
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_by: Mapped[int | None]
    revoked_at: Mapped[datetime | None]


class MailTemplate(Base):
    """What the console changed about one notification mail kind; a kind without a row uses the
    built-in switch and copy. `copies`: locale → {subject, body}, only the edited locales."""

    __tablename__ = "mail_templates"

    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool]
    copies: Mapped[dict[str, dict[str, str]]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_by: Mapped[int | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
