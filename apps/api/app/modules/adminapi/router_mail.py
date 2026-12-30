"""Admin routes of the notification mails: switch, copy and test of each kind (super admin)."""

from fastapi import APIRouter, Request

from app.core.audit import set_audit_target
from app.core.db import DbSession
from app.core.email import EmailError, ensure_email_platform_quota
from app.core.handles import mask_handle
from app.core.ratelimit import check_rate_limit
from app.modules.adminapi.deps import require_roles
from app.modules.adminapi.models import AdminUser
from app.modules.adminapi.router_shared import email_test_failed
from app.modules.adminapi.schemas import EmailTestOut
from app.modules.notify import service as notify_service
from app.modules.notify.schemas import (
    MailKind,
    MailTemplateOut,
    MailTemplateTest,
    MailTemplateUpdate,
)

router = APIRouter(tags=["admin"])


@router.get("/mail-templates", dependencies=[require_roles()])
async def admin_list_mail_templates(session: DbSession) -> list[MailTemplateOut]:
    """Every notification mail with its switch, the copy in effect, the built-in copy and sample
    values for a preview."""
    return await notify_service.list_mail_templates(session)


@router.put("/mail-templates/{kind}")
async def admin_update_mail_template(
    kind: MailKind,
    body: MailTemplateUpdate,
    session: DbSession,
    request: Request,
    admin: AdminUser = require_roles(),
) -> MailTemplateOut:
    """Switch a mail on or off and edit its copy per locale; a copy equal to the built-in one
    restores it."""
    result = await notify_service.update_mail_template(session, kind, body, admin_id=admin.id)
    set_audit_target(
        request,
        f"mail-template:{kind}",
        detail={"enabled": body.enabled, "locales": [c.locale for c in body.copies]},
    )
    return result


@router.post("/mail-templates/{kind}/test", dependencies=[require_roles()])
async def admin_test_mail_template(
    kind: MailKind, body: MailTemplateTest, session: DbSession, request: Request
) -> EmailTestOut:
    """Send the copy as typed with sample values through the SMTP settings (rate-limited)."""
    await check_rate_limit("admin:test-email", max_attempts=10, window_seconds=3600.0)
    await ensure_email_platform_quota("notify")
    try:
        await notify_service.send_mail_template_test(session, kind, body)
    except EmailError as exc:
        raise email_test_failed(exc) from exc
    set_audit_target(request, f"mail-template:{kind}:{mask_handle(body.email)}")
    return EmailTestOut(ok=True, provider="smtp")
