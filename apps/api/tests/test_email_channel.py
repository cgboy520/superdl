"""Email channel seam: SMTP message/connection shape, failure mapping, factory credential checks,
verification templates per locale, platform quota, and the admin test-email endpoint."""

import json
from email.headerregistry import Address
from urllib.parse import parse_qsl

import httpx
import pytest
from httpx import AsyncClient

from app.core import email as email_module
from app.core.email import (
    AliyunEmailChannel,
    EmailError,
    MockEmailChannel,
    SmtpEmailChannel,
    build_email_channel,
    sender_of,
)
from app.core.platform_config import runtime_config_from_strings as rc
from app.core.verification import code_email, sms_code_text
from tests.helpers import admin_headers


@pytest.fixture(autouse=True)
def _reset_channel():
    yield
    email_module.set_email_channel(None)


class TestSmtpChannel:
    def _channel(self, security: str = "starttls") -> SmtpEmailChannel:
        return SmtpEmailChannel(
            "smtp.example.com",
            587,
            security,  # type: ignore[arg-type]
            username="mailer",
            password="pw",
            sender=Address("SuperDL", addr_spec="no-reply@example.com"),
            brand="Acme",
            reply_to="support@example.com",
        )

    def test_message_carries_headers_text_and_html(self):
        msg = self._channel().build_message("a@example.com", "Subj", "plain", "<p>plain</p>")
        assert msg["From"] == "SuperDL <no-reply@example.com>" and msg["To"] == "a@example.com"
        assert msg["Subject"] == "Subj" and msg["Reply-To"] == "support@example.com"
        parts = [p.get_content_type() for p in msg.iter_parts()]
        assert parts == ["text/plain", "text/html"]

    @pytest.mark.parametrize(
        "security, use_tls, start_tls",
        [("starttls", False, True), ("tls", True, False), ("none", False, False)],
    )
    def test_connection_kwargs_follow_security_mode(self, security, use_tls, start_tls):
        kwargs = self._channel(security).connect_kwargs()
        assert (kwargs["use_tls"], kwargs["start_tls"]) == (use_tls, start_tls)
        assert (kwargs["hostname"], kwargs["port"], kwargs["username"]) == (
            "smtp.example.com",
            587,
            "mailer",
        )

    async def test_send_passes_message_and_maps_failures(self, monkeypatch):
        calls: list[tuple] = []

        async def fake_send(message, **kwargs):
            calls.append((message["To"], kwargs["hostname"], kwargs["start_tls"]))

        monkeypatch.setattr(email_module.aiosmtplib, "send", fake_send)
        await self._channel().send("a@example.com", "s", "t")
        assert calls == [("a@example.com", "smtp.example.com", True)]

        async def failing_send(message, **kwargs):
            raise email_module.aiosmtplib.SMTPException("535 auth failed")

        monkeypatch.setattr(email_module.aiosmtplib, "send", failing_send)
        with pytest.raises(EmailError, match="535"):
            await self._channel().send_code("a@example.com", "123456", "login")


class TestFactory:
    def test_mock_smtp_and_missing_config(self):
        assert isinstance(build_email_channel(rc({"email_provider": "mock"})), MockEmailChannel)
        with pytest.raises(EmailError, match="smtp_host"):
            build_email_channel(rc({"email_provider": "smtp"}))
        ch = build_email_channel(
            rc(
                {
                    "email_provider": "smtp",
                    "smtp_host": "smtp.example.com",
                    "smtp_port": "465",
                    "smtp_security": "tls",
                    "email_from": "no-reply@example.com",
                }
            )
        )
        assert isinstance(ch, SmtpEmailChannel)
        assert ch.connect_kwargs()["port"] == 465 and ch.connect_kwargs()["use_tls"] is True
        assert "username" not in ch.connect_kwargs()


ALIYUN = {
    "email_provider": "aliyun",
    "email_access_key_id": "LTAI0000000000000000",
    "email_access_key_secret": "sk",
    "email_template_verify": "123456",
    "email_from": "no-reply@example.com",
}


class TestAliyun:
    def _channel(self, handler) -> AliyunEmailChannel:
        return AliyunEmailChannel(
            "ak",
            "sk",
            template_id="123456",
            sender=Address("A brand of many letters", addr_spec="no-reply@example.com"),
            transport=httpx.MockTransport(handler),
        )

    async def test_code_goes_into_the_template(self):
        """Fails = the mail leaves without its code, from another address, or under a sender name
        the API refuses."""
        seen: list[dict[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(dict(parse_qsl(request.content.decode())))
            return httpx.Response(200, json={"EnvId": "1", "RequestId": "r"})

        await self._channel(handler).send_code("a@example.com", "654321", "login")
        form = seen[0]
        assert (form["Action"], form["Version"]) == ("SingleSendMail", "2015-11-23")
        assert (form["AccountName"], form["ToAddress"]) == ("no-reply@example.com", "a@example.com")
        assert json.loads(form["Template"]) == {
            "TemplateId": "123456",
            "TemplateData": {"VerifyCode": "654321"},
        }
        assert len(form["FromAlias"]) < 15 and form["Signature"]

    async def test_refusal_is_an_error_with_the_reason(self):
        """Fails = a refused mail counts as sent and the user waits for a code."""

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, json={"Code": "Forbidden", "Message": "not authorized"})

        with pytest.raises(EmailError, match="Forbidden not authorized"):
            await self._channel(handler).send_code("a@example.com", "654321", "login")

    def test_factory_needs_every_setting(self):
        assert isinstance(build_email_channel(rc(ALIYUN)), AliyunEmailChannel)
        for key in ALIYUN.keys() - {"email_provider"}:
            with pytest.raises(EmailError, match="email_template_verify"):
                build_email_channel(rc({**ALIYUN, key: ""}))


class TestSender:
    def test_bare_address_goes_out_under_the_site_name(self):
        """Fails = the inbox shows another name than the site's, or a name the operator wrote into
        the sender is overridden."""
        cfg = {"email_provider": "smtp", "smtp_host": "smtp.example.com"}
        bare = {**cfg, "email_from": "no-reply@example.com"}
        assert str(sender_of(rc(bare))) == "SuperDL <no-reply@example.com>"
        assert str(sender_of(rc({**bare, "site_name": "Acme"}))) == "Acme <no-reply@example.com>"
        named = {**cfg, "email_from": "Billing <b@example.com>", "site_name": "Acme"}
        assert str(sender_of(rc(named))) == "Billing <b@example.com>"


class TestTemplates:
    def test_code_email_per_locale_and_unknown_purpose(self):
        en = code_email("register", "123456", brand="Acme")
        assert en.subject == "Confirm your Acme sign-up" and "123456" in en.text
        assert "<strong>123456</strong>" in en.html
        zh = code_email("reset_password", "654321", "zh-CN", brand="Acme")
        assert zh.subject == "重置 Acme 密码" and "654321" in zh.text  # cjk-ok
        unknown = code_email("unknown", "1", "en-US", brand="Acme")
        assert unknown.subject == code_email("login", "1", brand="Acme").subject

    def test_sms_text_locale_fallback(self):
        fallback = sms_code_text("42", "fr-FR", brand="Acme")  # type: ignore[arg-type]
        english = sms_code_text("42", brand="Acme")
        chinese = sms_code_text("42", "zh-CN", brand="Acme")
        assert fallback == english != chinese and "42" in chinese


class TestQuotaAndEndpoint:
    async def test_code_mail_names_the_site(self, client: AsyncClient, sm, monkeypatch):
        """Fails = users of a branded site get a code mail that names the built-in brand."""
        from tests.helpers import set_platform_setting

        subjects: list[str] = []

        async def fake_send(message, **_kwargs):
            subjects.append(message["Subject"])

        monkeypatch.setattr(email_module.aiosmtplib, "send", fake_send)
        for key, value in (
            ("site_name", "Acme GPU"),
            ("email_provider", "smtp"),
            ("smtp_host", "smtp.example.com"),
            ("email_from", "no-reply@example.com"),
        ):
            await set_platform_setting(sm, key, value)
        resp = await client.post(
            "/api/v1/auth/verification-code",
            json={"handle": "brand@test.local", "purpose": "register"},
            headers={"Accept-Language": "en-US"},
        )
        assert resp.status_code == 204, resp.text
        assert subjects == ["Confirm your Acme GPU sign-up"]

    async def test_email_quota_is_separate_from_sms(self, sm, monkeypatch):
        from app.core import sms as sms_module
        from app.core.errors import AppError

        monkeypatch.setitem(email_module.EMAIL_PLATFORM_LIMITS, "verify", (1, 10))
        await email_module.ensure_email_platform_quota("verify")
        with pytest.raises(AppError):
            await email_module.ensure_email_platform_quota("verify")
        await sms_module.ensure_sms_platform_quota()

    async def test_admin_test_email_uses_effective_provider(self, client: AsyncClient, sm):
        sent: list[tuple[str, str]] = []

        class _Recording:
            async def send_code(self, to, code, purpose, *, locale="en-US"):
                sent.append((to, purpose))

        email_module.set_email_channel(_Recording())
        headers = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/platform-config/test-email",
            json={"email": "Ops@Example.com"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"ok": True, "provider": "mock"}
        assert sent == [("ops@example.com", "test")]
        bad = await client.post(
            "/api/admin/v1/platform-config/test-email", json={"email": "nope"}, headers=headers
        )
        assert bad.status_code == 422

    async def test_admin_test_email_incomplete_smtp_config_is_502(self, client: AsyncClient, sm):
        """SMTP selected without a host: the documented 502 with emailTestFailed, not a 500."""
        from tests.helpers import set_platform_setting

        await set_platform_setting(sm, "email_provider", "smtp")
        headers = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/platform-config/test-email",
            json={"email": "ops@example.com"},
            headers=headers,
        )
        assert resp.status_code == 502, resp.text
        assert resp.json()["message_key"] == "adminapi.emailTestFailed"
        assert "smtp_host" in resp.json()["params"]["message"]

    async def test_admin_test_email_reports_channel_failure(self, client: AsyncClient, sm):
        class _Failing:
            async def send_code(self, to, code, purpose, *, locale="en-US"):
                raise EmailError("smtp send failed: 535")

        email_module.set_email_channel(_Failing())
        headers = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/platform-config/test-email",
            json={"email": "ops@example.com"},
            headers=headers,
        )
        assert resp.status_code == 502
        assert resp.json()["message_key"] == "adminapi.emailTestFailed"
