"""Verification-code copy for SMS bodies and emails, per locale (en-US, zh-CN).

Not part of the error-message catalog: these strings leave the platform through a carrier, so
they are rendered server-side from the caller's negotiated locale.
"""

import html
from dataclasses import dataclass

from app.core.locale import DEFAULT_LOCALE, Locale

DEFAULT_BRAND = "SuperDL"

_SMS: dict[str, str] = {
    "en-US": "[SuperDL] Your verification code is {code}. Do not share it with anyone.",
    "zh-CN": "【SuperDL】您的验证码是 {code},请勿泄露给他人。",  # cjk-ok
}

_EMAIL_SUBJECT: dict[str, dict[str, str]] = {
    "en-US": {
        "register": "Confirm your {brand} sign-up",
        "login": "Your {brand} sign-in code",
        "reset_password": "Reset your {brand} password",
        "bind_handle": "Confirm your new {brand} contact",
        "delete_account": "Confirm the deletion of your {brand} account",
        "test": "{brand} email channel test",
    },
    "zh-CN": {
        "register": "确认注册 {brand}",  # cjk-ok
        "login": "您的 {brand} 登录验证码",  # cjk-ok
        "reset_password": "重置 {brand} 密码",  # cjk-ok
        "bind_handle": "确认新的 {brand} 联系方式",  # cjk-ok
        "delete_account": "确认注销 {brand} 账号",  # cjk-ok
        "test": "{brand} 邮件渠道测试",  # cjk-ok
    },
}

_EMAIL_BODY: dict[str, str] = {
    "en-US": (
        "Your verification code is {code}.\n\n"
        "It can be used once and expires shortly. If you did not request it, ignore this email."
    ),
    "zh-CN": (
        "您的验证码是 {code}。\n\n"  # cjk-ok
        "验证码仅可使用一次并很快过期;如非本人操作,请忽略本邮件。"  # cjk-ok
    ),
}


@dataclass(frozen=True)
class EmailContent:
    subject: str
    text: str
    html: str


def _pick(table: dict[str, dict[str, str]], locale: str) -> dict[str, str]:
    return table.get(locale, table[DEFAULT_LOCALE])


def sms_code_text(code: str, locale: Locale = DEFAULT_LOCALE) -> str:
    """Body of a verification-code SMS (Twilio; Aliyun renders its own approved template)."""
    return _SMS.get(locale, _SMS[DEFAULT_LOCALE]).format(code=code)


def code_email(
    purpose: str, code: str, locale: Locale = DEFAULT_LOCALE, *, site_name: str = ""
) -> EmailContent:
    """Subject, text and HTML for a verification-code email; unknown purposes use the login copy.
    The subject names the site, without a site name the built-in brand."""
    subjects = _pick(_EMAIL_SUBJECT, locale)
    subject = subjects.get(purpose, subjects["login"]).format(brand=site_name or DEFAULT_BRAND)
    text = _EMAIL_BODY.get(locale, _EMAIL_BODY[DEFAULT_LOCALE]).format(code=code)
    paragraphs = "".join(f"<p>{html.escape(p)}</p>" for p in text.split("\n\n"))
    return EmailContent(
        subject=subject,
        text=text,
        html=paragraphs.replace(html.escape(code), f"<strong>{html.escape(code)}</strong>", 1),
    )
