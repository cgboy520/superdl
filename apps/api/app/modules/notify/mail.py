"""Notification mails: the kinds, their editable copy, rendering, the outbox hand-off and the send.

A mail is queued in the transaction of the event it reports; the worker sends it through the SMTP
settings to the verified address of an active account. The copy is the built-in one of
core/servercopy.py unless `mail_templates` overrides it, in the deployment's locale."""

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compliance import current_profile
from app.core.components import WorkerComponent
from app.core.config import get_settings
from app.core.email import (
    EmailRecipientRefusedError,
    build_smtp_channel,
    ensure_email_platform_quota,
)
from app.core.errors import AppError, ErrorCode
from app.core.locale import SUPPORTED_LOCALES, Locale
from app.core.logging import get_logger
from app.core.money import money_label
from app.core.outbox import OutboxTask, RetryPolicy, enqueue, outbox_handler
from app.core.platform_config import RuntimeConfig, get_runtime_config
from app.core.servercopy import copy as server_copy, copy_template
from app.core.timeutil import billing_zone, ensure_utc, now_utc
from app.core.verification import EmailContent
from app.modules.account import service as account_service
from app.modules.notify.models import MailTemplate
from app.modules.notify.schemas import (
    MailCopyOut,
    MailKind,
    MailTemplateOut,
    MailTemplateTest,
    MailTemplateUpdate,
)

logger = get_logger(__name__)

MAIL_TASK = "notify.mail"
#: A relay outage of about two hours is ridden out before the task goes dead.
MAIL_RETRY = RetryPolicy(max_retries=8, backoff_base_seconds=30, backoff_max_seconds=3600)
SUBJECT_MAX = 200
SITE = "site"
_VARIABLE = re.compile(r"\{([^{}]*)\}")
_BUTTON_STYLE = (
    "display:inline-block;padding:8px 20px;border-radius:6px;background:#1677ff;color:#ffffff;"
    "text-decoration:none"
)


@dataclass(frozen=True)
class _Kind:
    #: Values the event supplies; `site` is available to every kind.
    variables: tuple[str, ...]
    button: str
    #: Console path the button opens; `{target}` is the instance the mail is about.
    path: str
    enabled: bool = True


_KINDS: dict[MailKind, _Kind] = {
    "low_balance": _Kind(("balance", "remaining"), "top_up", "/billing"),
    "arrears_stop": _Kind(("balance",), "top_up", "/billing"),
    "subscription_expiring": _Kind(
        ("instance", "expires", "days"), "view_instance", "/instances/{target}"
    ),
    "recharge": _Kind(("amount", "balance", "order_no"), "view_billing", "/billing", enabled=False),
    "retention_warn": _Kind(
        ("instance", "stopped_days", "release_days"), "view_instance", "/instances/{target}"
    ),
}


def remaining_label(hours: float, *, locale: str | None = None) -> str:
    return server_copy("mail.value.hours", locale=locale, hours=f"{round(hours, 1):g}")


def expires_label(at: datetime) -> str:
    """An instant in the billing time zone with its offset."""
    return f"{ensure_utc(at).astimezone(billing_zone()):%Y-%m-%d %H:%M (UTC%:z)}"


def _samples(cfg: RuntimeConfig, locale: Locale) -> dict[str, str]:
    settings = get_settings()
    return {
        SITE: cfg.brand,
        "balance": money_label(Decimal("12.50")),
        "remaining": remaining_label(6, locale=locale),
        "instance": "my-instance",
        "expires": expires_label(now_utc() + timedelta(days=3)),
        "days": "3",
        "amount": money_label(Decimal(100)),
        "order_no": "R20270101000001",
        "stopped_days": str(settings.stopped_retention_days - settings.stopped_retention_warn_days),
        "release_days": str(settings.stopped_retention_days),
    }


def _fill(template: str, values: Mapping[str, str]) -> str:
    return _VARIABLE.sub(lambda m: values.get(m[1], m[0]), template)


def _builtin(kind: MailKind, locale: str) -> tuple[str, str]:
    return (
        copy_template(f"mail.{kind}.subject", locale=locale),
        copy_template(f"mail.{kind}.body", locale=locale),
    )


def _copy_of(kind: MailKind, locale: str, row: MailTemplate | None) -> tuple[str, str]:
    edited = row.copies.get(locale) if row else None
    return (edited["subject"], edited["body"]) if edited else _builtin(kind, locale)


def _render(
    kind: MailKind,
    subject: str,
    body: str,
    values: Mapping[str, str],
    *,
    locale: str,
    target: str | None,
) -> EmailContent:
    """Fill the copy and append the button of the kind; values are plain text."""
    spec = _KINDS[kind]
    label = server_copy(f"mail.button.{spec.button}", locale=locale)
    url = get_settings().web_base_url.rstrip("/") + spec.path.format(target=target or "")
    text = _fill(body, values)
    paragraphs = "".join(
        f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in re.split(r"\n\s*\n", text)
    )
    link = f'<p><a href="{html.escape(url)}" style="{_BUTTON_STYLE}">{html.escape(label)}</a></p>'
    return EmailContent(
        subject=" ".join(_fill(subject, values).split())[:SUBJECT_MAX],
        text=f"{text}\n\n{label}: {url}",
        html=paragraphs + link,
    )


def _assert_variables(kind: MailKind, *templates: str) -> None:
    known = {SITE, *_KINDS[kind].variables}
    for template in templates:
        for name in _VARIABLE.findall(template):
            if name not in known:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    key="notify.mailVariableUnknown",
                    params={"name": name},
                )


def _template_out(kind: MailKind, row: MailTemplate | None, cfg: RuntimeConfig) -> MailTemplateOut:
    spec = _KINDS[kind]
    variables = [SITE, *spec.variables]
    copies: list[MailCopyOut] = []
    in_use = current_profile().default_locale
    for locale in sorted(SUPPORTED_LOCALES, key=lambda loc: loc != in_use):
        subject, body = _copy_of(kind, locale, row)
        default_subject, default_body = _builtin(kind, locale)
        samples = _samples(cfg, locale)
        copies.append(
            MailCopyOut(
                locale=locale,
                subject=subject,
                body=body,
                default_subject=default_subject,
                default_body=default_body,
                button=server_copy(f"mail.button.{spec.button}", locale=locale),
                samples={name: samples[name] for name in variables},
            )
        )
    return MailTemplateOut(
        kind=kind,
        enabled=row.enabled if row else spec.enabled,
        variables=variables,
        copies=copies,
        updated_at=row.updated_at if row else None,
    )


async def list_mail_templates(session: AsyncSession) -> list[MailTemplateOut]:
    rows = {r.kind: r for r in (await session.execute(select(MailTemplate))).scalars()}
    cfg = await get_runtime_config(session)
    return [_template_out(kind, rows.get(kind), cfg) for kind in _KINDS]


async def update_mail_template(
    session: AsyncSession, kind: MailKind, body: MailTemplateUpdate, *, admin_id: int
) -> MailTemplateOut:
    """Store the switch and the edited copies of one kind, then commit."""
    row = await session.get(MailTemplate, kind, with_for_update=True)
    if row is None:
        row = MailTemplate(kind=kind, enabled=_KINDS[kind].enabled, copies={})
        session.add(row)
    copies = dict(row.copies)
    for item in body.copies:
        _assert_variables(kind, item.subject, item.body)
        if (item.subject, item.body) == _builtin(kind, item.locale):
            copies.pop(item.locale, None)
        else:
            copies[item.locale] = {"subject": item.subject, "body": item.body}
    row.copies = copies
    if body.enabled is not None:
        row.enabled = body.enabled
    row.updated_by = admin_id
    await session.commit()
    await session.refresh(row)
    return _template_out(kind, row, await get_runtime_config(session))


async def send_mail_template_test(
    session: AsyncSession, kind: MailKind, body: MailTemplateTest
) -> None:
    """Send the copy as typed, filled with the sample values. Raises EmailError."""
    _assert_variables(kind, body.subject, body.body)
    cfg = await get_runtime_config(session)
    content = _render(
        kind,
        body.subject,
        body.body,
        _samples(cfg, body.locale),
        locale=body.locale,
        target=None,
    )
    await build_smtp_channel(cfg).send(body.email, content.subject, content.text, content.html)


async def send_smtp_test(session: AsyncSession, email: str) -> None:
    """Send one fixed message through the SMTP settings. Raises EmailError."""
    cfg = await get_runtime_config(session)
    await build_smtp_channel(cfg).send(
        email,
        server_copy("mail.test.subject", site=cfg.brand),
        server_copy("mail.test.body"),
    )


async def queue_mail(
    session: AsyncSession,
    user_id: int,
    kind: MailKind,
    values: Mapping[str, str],
    *,
    target: str | None = None,
) -> None:
    """Queue the mail in the caller's transaction; nothing while notification mail or the kind is
    off."""
    if not (await get_runtime_config(session)).email_notify_enabled:
        return
    row = await session.get(MailTemplate, kind)
    if not (row.enabled if row else _KINDS[kind].enabled):
        return
    enqueue(
        session,
        MAIL_TASK,
        {"user_id": user_id, "kind": kind, "values": dict(values), "target": target},
    )


@outbox_handler(MAIL_TASK, component=WorkerComponent.CORE, retry=MAIL_RETRY)
async def handle_mail(session: AsyncSession, task: OutboxTask) -> None:
    """Render with the copy in effect now and send; an account without a verified address, a switch
    turned off meanwhile and a refused recipient end the task."""
    kind: MailKind = task.payload["kind"]
    cfg = await get_runtime_config(session)
    if not cfg.email_notify_enabled:
        return
    address = await account_service.mail_address(session, task.payload["user_id"])
    if address is None:
        return
    channel = build_smtp_channel(cfg)
    locale = current_profile().default_locale
    subject, body = _copy_of(kind, locale, await session.get(MailTemplate, kind))
    content = _render(
        kind,
        subject,
        body,
        {SITE: cfg.brand, **task.payload["values"]},
        locale=locale,
        target=task.payload["target"],
    )
    await ensure_email_platform_quota("notify")
    try:
        await channel.send(address, content.subject, content.text, content.html)
    except EmailRecipientRefusedError:
        logger.warning("mail_recipient_refused", user_id=task.payload["user_id"], kind=kind)
