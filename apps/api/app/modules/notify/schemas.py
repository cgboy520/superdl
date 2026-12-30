"""Public schemas of notify."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.core.handles import NormalizedEmail
from app.core.locale import Locale
from app.modules.notify.alert_catalog import (
    CATALOG as ALERT_CATALOG,
    JOURNEYS,
    WATCHDOG_RULE,
    AlertRule,
    journey_of,
)

__all__ = [
    "ALERT_CATALOG",
    "JOURNEYS",
    "WATCHDOG_RULE",
    "AlertRule",
    "MailCopyIn",
    "MailCopyOut",
    "MailKind",
    "MailTemplateOut",
    "MailTemplateTest",
    "MailTemplateUpdate",
    "NotificationOut",
    "UnreadCountOut",
    "journey_of",
]


class NotificationOut(BaseModel):
    id: int
    type: str
    title: str
    content: str
    severity: str
    target_id: str | None = None
    read_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class UnreadCountOut(BaseModel):
    """Lightweight unread badge endpoint (top bar polls every 30 s)."""

    unread_count: int


MailKind = Literal[
    "low_balance", "arrears_stop", "subscription_expiring", "recharge", "retention_warn"
]
MailSubject = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\r\n]*$"),
]
MailBody = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class MailCopyIn(BaseModel):
    locale: Locale
    subject: MailSubject
    body: MailBody


class MailCopyOut(BaseModel):
    """Copy of one locale; `samples` holds a preview value per variable."""

    locale: Locale
    subject: str
    body: str
    default_subject: str
    default_body: str
    button: str
    samples: dict[str, str]


class MailTemplateOut(BaseModel):
    """`copies` starts with the locale the mails go out in."""

    kind: MailKind
    enabled: bool
    variables: list[str]
    copies: list[MailCopyOut]
    updated_at: datetime | None


class MailTemplateUpdate(BaseModel):
    """Omitted fields stay; a copy equal to the built-in one drops the edit."""

    enabled: bool | None = None
    copies: list[MailCopyIn] = Field(default_factory=list, max_length=2)


class MailTemplateTest(MailCopyIn):
    email: NormalizedEmail
