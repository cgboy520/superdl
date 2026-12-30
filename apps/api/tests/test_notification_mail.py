"""Notification mails: which events queue one, who receives it, the edited copy, failures of the
mail server, and the admin endpoints."""

from datetime import timedelta
from email.message import EmailMessage

import aiosmtplib
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core import email as email_module
from app.core.money import as_amount
from app.core.outbox import OutboxTask
from app.core.timeutil import now_utc
from app.modules.account.models import User
from app.modules.billing import wallet
from app.modules.billing.models import Subscription
from app.modules.billing.patrol import balance_patrol
from app.modules.billing.subscriptions import subscription_patrol
from app.modules.notify import service as notify_service
from app.modules.notify.mail import MAIL_TASK
from tests.helpers import (
    admin_headers,
    create_order,
    drain,
    pay_mock,
    provision_running,
    provision_subscription,
    set_platform_setting,
    user_headers_with_id,
)

pytestmark = pytest.mark.usefixtures("fake")

BASE = "/api/admin/v1/mail-templates"


@pytest.fixture
def outgoing(monkeypatch: pytest.MonkeyPatch) -> list[EmailMessage]:
    """Messages handed to the SMTP server."""
    sent: list[EmailMessage] = []

    async def fake_send(message: EmailMessage, **_kwargs):
        sent.append(message)

    monkeypatch.setattr(email_module.aiosmtplib, "send", fake_send)
    return sent


@pytest.fixture
async def mail_on(sm) -> None:
    for key, value in (
        ("email_notify_enabled", "true"),
        ("smtp_host", "smtp.example.com"),
        ("email_from", "no-reply@example.com"),
        ("site_name", "Acme"),
    ):
        await set_platform_setting(sm, key, value)


def text_of(message: EmailMessage) -> str:
    part = message.get_body(("plain",))
    assert part is not None
    return part.get_content()


def html_of(message: EmailMessage) -> str:
    part = message.get_body(("html",))
    assert part is not None
    return part.get_content()


async def mail_tasks(sm) -> list[OutboxTask]:
    async with sm() as session:
        rows = await session.execute(select(OutboxTask).where(OutboxTask.type == MAIL_TASK))
        return list(rows.scalars())


async def send_queued(sm) -> None:
    await drain(sm, task_types=frozenset({MAIL_TASK}))


async def set_balance(sm, user_id: int, amount: str) -> None:
    async with sm() as session:
        delta = await wallet.get_balance(session, user_id) - as_amount(amount)
        await wallet.debit(session, user_id, delta, type_="adjust", allow_negative=True)
        await session.commit()


async def switch_on(client: AsyncClient, sm, kind: str) -> dict[str, str]:
    admin = await admin_headers(sm, client, role="admin")
    resp = await client.put(f"{BASE}/{kind}", json={"enabled": True}, headers=admin)
    assert resp.status_code == 200 and resp.json()["enabled"] is True, resp.text
    return admin


class TestEvents:
    async def test_nothing_is_queued_while_notification_mail_is_off(self, client, sm, outgoing):
        """Fails = a deployment that never turned the feature on starts mailing its users."""
        headers, _ = await user_headers_with_id(client, "a@example.com")
        order = await create_order(client, headers)
        assert (await pay_mock(client, order["order_no"], "50.00")).status_code == 200
        assert await mail_tasks(sm) == [] and outgoing == []

    @pytest.mark.usefixtures("mail_on")
    async def test_low_balance_is_mailed_once_a_day(self, client, sm, fake, outgoing):
        """Fails = the warning does not arrive, or every patrol round sends another one."""
        _headers, _uuid, user_id = await provision_running(client, sm, fake, "low@example.com")
        await set_balance(sm, user_id, "20.00")
        assert (await balance_patrol(sm))["warned"] == 1
        await balance_patrol(sm)
        await send_queued(sm)
        (message,) = outgoing
        assert message["To"] == "low@example.com"
        assert message["Subject"] == "Your Acme balance is running low"
        assert "Your balance is 20.00" in text_of(message) and "hours" in text_of(message)
        assert 'href="http://localhost:5173/billing"' in html_of(message)

    @pytest.mark.usefixtures("mail_on")
    async def test_stop_for_arrears_is_mailed(self, client, sm, fake, outgoing):
        """Fails = instances stop for lack of balance and the owner hears nothing by mail."""
        _headers, _uuid, user_id = await provision_running(client, sm, fake, "stop@example.com")
        await set_balance(sm, user_id, "0.00")
        assert (await balance_patrol(sm))["stopped"] == 1
        await send_queued(sm)
        assert [m["Subject"] for m in outgoing] == ["Your Acme instances have stopped"]

    @pytest.mark.usefixtures("mail_on")
    async def test_expiring_subscription_names_the_instance(self, client, sm, fake, outgoing):
        """Fails = the reminder names no instance or no expiry, or its button opens nothing."""
        _headers, uuid, user_id, _, _ = await provision_subscription(
            client, sm, fake, "sub@example.com"
        )
        async with sm() as session:
            await session.execute(
                update(Subscription)
                .where(Subscription.user_id == user_id)
                .values(expires_at=now_utc() + timedelta(hours=30))
            )
            await session.commit()
        await subscription_patrol(sm)
        await subscription_patrol(sm)
        await send_queued(sm)
        (message,) = outgoing
        assert "(UTC+00:00)" in text_of(message) and "1 days from now" in text_of(message)
        assert f"/instances/{uuid}" in html_of(message)

    @pytest.mark.usefixtures("mail_on")
    async def test_top_up_is_mailed_once_and_only_when_switched_on(self, client, sm, outgoing):
        """Fails = the receipt is on without being asked for, or a repeated channel callback sends
        it twice."""
        headers, _ = await user_headers_with_id(client, "pay@example.com")
        order = await create_order(client, headers)
        await pay_mock(client, order["order_no"], "50.00")
        assert await mail_tasks(sm) == []

        await switch_on(client, sm, "recharge")
        order = await create_order(client, headers)
        for _ in range(2):
            await pay_mock(client, order["order_no"], "50.00")
        await send_queued(sm)
        (message,) = outgoing
        assert order["order_no"] in text_of(message)
        assert "top-up of 50.00" in text_of(message) and "balance is 100.00" in text_of(message)


@pytest.mark.usefixtures("mail_on")
class TestDelivery:
    async def _queue(self, sm, user_id: int, **values: str) -> None:
        async with sm() as session:
            await notify_service.queue_mail(
                session,
                user_id,
                "retention_warn",
                {"instance": "box", "stopped_days": "23", "release_days": "30", **values},
                target="abc",
            )
            await session.commit()

    async def test_only_a_verified_address_of_an_active_account_receives(
        self, client, sm, outgoing
    ):
        """Fails = mail goes to an address nobody confirmed, or an account without one leaves a
        dead task behind."""
        _, user_id = await user_headers_with_id(client, "x@example.com")
        for change in ({"email_verified_at": None}, {"status": "disabled"}):
            async with sm() as session:
                await session.execute(
                    update(User)
                    .where(User.id == user_id)
                    .values(**{"email_verified_at": now_utc(), "status": "active", **change})
                )
                await session.commit()
            await self._queue(sm, user_id)
            await send_queued(sm)
        assert outgoing == []
        assert {t.status for t in await mail_tasks(sm)} == {"done"}

    async def test_values_are_text_not_markup(self, client, sm, outgoing):
        """Fails = an instance name injects markup into the mail or breaks its headers."""
        admin = await admin_headers(sm, client, role="admin")
        copy = {"locale": "en-US", "subject": "About {instance}", "body": "{instance}\nsecond"}
        resp = await client.put(f"{BASE}/retention_warn", json={"copies": [copy]}, headers=admin)
        assert resp.status_code == 200, resp.text
        _, user_id = await user_headers_with_id(client, "x@example.com")
        await self._queue(sm, user_id, instance="<b>box</b>\r\nBcc: y@example.com {site}")
        await send_queued(sm)
        (message,) = outgoing
        assert message["Subject"] == "About <b>box</b> Bcc: y@example.com {site}"
        assert message["Bcc"] is None
        assert "&lt;b&gt;box" in html_of(message) and "<b>" not in html_of(message)

    async def test_a_server_failure_is_retried_and_a_refused_address_is_not(
        self, client, sm, monkeypatch
    ):
        """Fails = an outage of the mail server loses mails, or a mailbox that does not exist is
        tried again and again."""
        _, user_id = await user_headers_with_id(client, "x@example.com")
        failures: list[Exception] = [
            aiosmtplib.SMTPServerDisconnected("gone"),
            aiosmtplib.SMTPRecipientsRefused(
                [aiosmtplib.SMTPRecipientRefused(550, "no such user", "x@example.com")]
            ),
        ]

        async def failing(_message, **_kwargs):
            raise failures.pop(0)

        monkeypatch.setattr(email_module.aiosmtplib, "send", failing)
        for _ in range(2):
            await self._queue(sm, user_id)
        await send_queued(sm)
        assert sorted(t.status for t in await mail_tasks(sm)) == ["done", "pending"]


class TestAdminTemplates:
    async def test_only_the_super_admin(self, client, sm):
        """Fails = another console role reads or rewrites what users receive."""
        assert (await client.get(BASE)).status_code == 401
        for role in ("ops", "finance", "readonly"):
            headers = await admin_headers(sm, client, role=role)
            assert (await client.get(BASE, headers=headers)).status_code == 403
            resp = await client.put(f"{BASE}/recharge", json={"enabled": True}, headers=headers)
            assert resp.status_code == 403

    async def test_edit_and_restore(self, client, sm):
        """Fails = an edit is lost, touches the other language, or the built-in copy cannot be
        brought back."""
        admin = await admin_headers(sm, client, role="admin")
        listed = {t["kind"]: t for t in (await client.get(BASE, headers=admin)).json()}
        assert {k: t["enabled"] for k, t in listed.items()} == {
            "low_balance": True,
            "arrears_stop": True,
            "subscription_expiring": True,
            "recharge": False,
            "retention_warn": True,
        }
        english, chinese = listed["low_balance"]["copies"]
        assert (english["locale"], chinese["locale"]) == ("en-US", "zh-CN")
        assert set(english["samples"]) == set(listed["low_balance"]["variables"])

        edit = {"locale": "zh-CN", "subject": "{site}: {balance}", "body": "{remaining}"}
        resp = await client.put(f"{BASE}/low_balance", json={"copies": [edit]}, headers=admin)
        saved_en, saved_zh = resp.json()["copies"]
        assert (saved_zh["subject"], saved_zh["body"]) == ("{site}: {balance}", "{remaining}")
        assert saved_en["subject"] == english["subject"] and resp.json()["enabled"] is True

        builtin = {
            "locale": "zh-CN",
            "subject": chinese["default_subject"],
            "body": chinese["default_body"],
        }
        resp = await client.put(f"{BASE}/low_balance", json={"copies": [builtin]}, headers=admin)
        assert resp.json()["copies"][1]["subject"] == chinese["subject"]

    @pytest.mark.parametrize("text", ["{order_no}", "{balance.__class__}", "{}"])
    async def test_a_variable_the_mail_does_not_have_is_refused(self, client, sm, text):
        """Fails = users receive a raw placeholder."""
        admin = await admin_headers(sm, client, role="admin")
        copy = {"locale": "en-US", "subject": "s", "body": text}
        resp = await client.put(f"{BASE}/low_balance", json={"copies": [copy]}, headers=admin)
        assert resp.status_code in (400, 422)
        assert resp.json()["message_key"] == "notify.mailVariableUnknown"

    @pytest.mark.usefixtures("mail_on")
    async def test_tests_go_through_the_smtp_server(self, client, sm, outgoing):
        """Fails = the test button checks another channel than the one the notifications use, or
        sends the saved copy instead of the one on screen."""
        admin = await admin_headers(sm, client, role="admin")
        copy = {"locale": "zh-CN", "subject": "draft {site}", "body": "{balance}"}
        resp = await client.post(
            f"{BASE}/recharge/test", json={**copy, "email": "me@example.com"}, headers=admin
        )
        assert resp.status_code == 200, resp.text
        resp = await client.post(
            "/api/admin/v1/platform-config/test-email",
            json={"email": "me@example.com", "channel": "notify"},
            headers=admin,
        )
        assert resp.json() == {"ok": True, "provider": "smtp"}
        assert [m["Subject"] for m in outgoing] == ["draft Acme", "Acme notification mail test"]
        assert text_of(outgoing[0]).startswith("12.50")
