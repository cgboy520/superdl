"""Email channel for verification codes (Protocol + factory) and the SMTP server of the notification
mails (`build_smtp_channel`). Codes: `mock` logs, `smtp` delivers the built-in copy, `aliyun` sends
the Direct Mail template `email_template_verify` (variable `VerifyCode`) through SingleSendMail.
Settings come from the platform config center."""

import json
from email.headerregistry import Address
from email.message import EmailMessage
from typing import Any, Literal, Protocol

import aiosmtplib
import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.aliyun import rpc_call
from app.core.locale import DEFAULT_LOCALE, Locale
from app.core.logging import get_logger
from app.core.platform_config import RuntimeConfig, get_runtime_config
from app.core.ratelimit import check_rate_limit
from app.core.verification import code_email

logger = get_logger(__name__)

EmailQuotaKind = Literal["verify", "notify"]
SmtpSecurity = Literal["starttls", "tls", "none"]

EMAIL_PLATFORM_LIMITS: dict[EmailQuotaKind, tuple[int, int]] = {
    "verify": (2000, 10000),
    "notify": (1000, 5000),
}
SMTP_TIMEOUT_SECONDS = 10.0


async def ensure_email_platform_quota(kind: EmailQuotaKind = "verify") -> None:
    """Platform-wide email budget per kind (hourly / daily), independent of the SMS budget.
    Raises RATE_LIMITED (429); every `channel.send_code` must pass it first."""
    hourly, daily = EMAIL_PLATFORM_LIMITS[kind]
    await check_rate_limit(
        f"email-platform:{kind}:hourly", max_attempts=hourly, window_seconds=3600.0
    )
    await check_rate_limit(
        f"email-platform:{kind}:daily", max_attempts=daily, window_seconds=86400.0
    )


class EmailError(RuntimeError):
    """The mail server refused or the connection failed."""


class EmailRecipientRefusedError(EmailError):
    """The server refuses the recipient for good; sending again does not help."""


class EmailChannel(Protocol):
    async def send_code(
        self, to: str, code: str, purpose: str, *, locale: Locale = DEFAULT_LOCALE
    ) -> None:
        """Send one verification code. Raises EmailError."""
        ...


class MockEmailChannel:
    async def send_code(
        self, to: str, code: str, purpose: str, *, locale: Locale = DEFAULT_LOCALE
    ) -> None:
        logger.info("mock_email_sent", to=to, purpose=purpose, code=code, locale=locale)


class AliyunEmailChannel:
    """Direct Mail SingleSendMail with a console template; the template owns subject and body, so
    purpose and locale do not change the mail. The sender's name is cut to what the API takes."""

    ENDPOINT = "https://dm.aliyuncs.com/"
    ALIAS_MAX = 14

    def __init__(
        self,
        access_key_id: str,
        access_key_secret: str,
        *,
        template_id: str,
        sender: Address,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._ak = access_key_id
        self._secret = access_key_secret
        self._template_id = template_id
        self._sender = sender
        self._transport = transport

    def request_params(self, to: str, code: str) -> dict[str, str]:
        """SingleSendMail business parameters (common parameters and signature: core/aliyun)."""
        template = {"TemplateId": self._template_id, "TemplateData": {"VerifyCode": code}}
        return {
            "Action": "SingleSendMail",
            "Version": "2015-11-23",
            "RegionId": "cn-hangzhou",
            "AccountName": self._sender.addr_spec,
            "AddressType": "1",
            "ReplyToAddress": "false",
            "FromAlias": self._sender.display_name[: self.ALIAS_MAX],
            "ToAddress": to,
            "Template": json.dumps(template, separators=(",", ":")),
        }

    async def send_code(
        self,
        to: str,
        code: str,
        purpose: str,  # noqa: ARG002
        *,
        locale: Locale = DEFAULT_LOCALE,  # noqa: ARG002
    ) -> None:
        body = await rpc_call(
            self.ENDPOINT,
            self.request_params(to, code),
            access_key_id=self._ak,
            access_key_secret=self._secret,
            transport=self._transport,
            error_cls=EmailError,
        )
        if body.get("Code") or not body.get("EnvId"):
            raise EmailError(f"email rejected: {body.get('Code')} {body.get('Message')}")


class SmtpEmailChannel:
    """SMTP submission: `starttls` (587) upgrades after connecting, `tls` (465) connects over
    TLS, `none` sends in clear (private networks only)."""

    def __init__(
        self,
        host: str,
        port: int,
        security: SmtpSecurity,
        *,
        username: str | None,
        password: str | None,
        sender: Address,
        brand: str,
        reply_to: str | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._security = security
        self._username = username
        self._password = password
        self._sender = sender
        self._brand = brand
        self._reply_to = reply_to

    def build_message(self, to: str, subject: str, text: str, html: str | None) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = to
        message["Subject"] = subject
        if self._reply_to:
            message["Reply-To"] = self._reply_to
        message.set_content(text)
        if html:
            message.add_alternative(html, subtype="html")
        return message

    def connect_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "hostname": self._host,
            "port": self._port,
            "use_tls": self._security == "tls",
            "start_tls": self._security == "starttls",
            "timeout": SMTP_TIMEOUT_SECONDS,
        }
        if self._username:
            kwargs["username"] = self._username
            kwargs["password"] = self._password or ""
        return kwargs

    async def send_code(
        self, to: str, code: str, purpose: str, *, locale: Locale = DEFAULT_LOCALE
    ) -> None:
        content = code_email(purpose, code, locale, brand=self._brand)
        await self.send(to, content.subject, content.text, content.html)

    async def send(self, to: str, subject: str, text: str, html: str | None = None) -> None:
        try:
            await aiosmtplib.send(
                self.build_message(to, subject, text, html), **self.connect_kwargs()
            )
        except aiosmtplib.SMTPRecipientsRefused as exc:
            kind = (
                EmailRecipientRefusedError
                if all(r.code >= 500 for r in exc.recipients)
                else EmailError
            )
            raise kind(f"smtp send failed: {exc}") from exc
        except (aiosmtplib.SMTPException, OSError) as exc:
            raise EmailError(f"smtp send failed: {exc}") from exc


_channel: EmailChannel | None = None


def set_email_channel(channel: EmailChannel | None) -> None:
    """Test seam; None restores construction from config."""
    global _channel
    _channel = channel


def sender_of(cfg: RuntimeConfig) -> Address:
    """`email_from`; an address without a name of its own goes out under the site's name."""
    name, _, rest = cfg.email_from.rpartition("<")
    return Address(name.strip() or cfg.brand, addr_spec=rest.rstrip(">").strip())


def build_email_channel(cfg: RuntimeConfig) -> EmailChannel:
    """Channel for the effective `email_provider`; incomplete settings raise EmailError."""
    if cfg.email_provider == "mock":
        return MockEmailChannel()
    if cfg.email_provider == "aliyun":
        if not (
            cfg.email_access_key_id
            and cfg.email_access_key_secret
            and cfg.email_template_verify
            and cfg.email_from
        ):
            raise EmailError(
                "Aliyun email settings incomplete (email_access_key_id / email_access_key_secret /"
                " email_template_verify / email_from)"
            )
        return AliyunEmailChannel(
            cfg.email_access_key_id,
            cfg.email_access_key_secret,
            template_id=cfg.email_template_verify,
            sender=sender_of(cfg),
        )
    return build_smtp_channel(cfg)


def build_smtp_channel(cfg: RuntimeConfig) -> SmtpEmailChannel:
    """The SMTP server of the notification mails, also of the codes with `email_provider=smtp`."""
    if not (cfg.smtp_host and cfg.email_from):
        raise EmailError("SMTP email configuration incomplete (smtp_host / email_from)")
    security: SmtpSecurity = cfg.smtp_security  # type: ignore[assignment]
    return SmtpEmailChannel(
        cfg.smtp_host,
        int(cfg.smtp_port),
        security,
        username=cfg.smtp_username or None,
        password=cfg.smtp_password or None,
        sender=sender_of(cfg),
        brand=cfg.brand,
        reply_to=cfg.email_reply_to or None,
    )


async def get_email_channel(session: AsyncSession) -> EmailChannel:
    if _channel is not None:
        return _channel
    return build_email_channel(await get_runtime_config(session))
