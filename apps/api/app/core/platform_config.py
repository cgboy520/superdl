"""Platform configuration centre: env defaults + DB overrides, one `platform_settings` table, one
`SETTING_SPECS` allow-list and one strongly typed `RuntimeConfig` read surface (channel credentials
/
security switches / compliance info / cluster access / policy parameters). Secrets are stored
AES-GCM encrypted via crypto.py; adminapi returns only the state and a last-4 preview."""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Literal, get_args

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
    load_pem_public_key,
)
from pydantic import create_model
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import String, Text, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core import crypto
from app.core.compliance import ComplianceProfile, profile_for
from app.core.config import get_settings
from app.core.db import Base
from app.core.locks import LockKey, xact_lock
from app.core.logging import get_logger
from app.core.metrics import PLATFORM_CONFIG_WRITE_TOTAL
from app.core.money import as_amount, minor_units, platform_currency
from app.core.registry import effective_image_allowlist

logger = get_logger(__name__)


class PlatformSetting(Base):
    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[int | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


PlatformConfigGroup = Literal[
    "security",
    "payment_wechat",
    "payment_alipay",
    "payment_stripe",
    "sms",
    "email",
    "real_name",
    "captcha",
    "branding",
    "compliance",
    "support",
    "invoice",
    "cluster",
    "registry",
    "storage",
    "observability",
]
SettingGroup = Literal[PlatformConfigGroup, "policy"]
PlatformConfigKind = Literal["str", "text", "bool", "choice", "secret"]
SettingKind = Literal[PlatformConfigKind, "int", "decimal"]
PLATFORM_CONFIG_GROUPS: tuple[str, ...] = get_args(PlatformConfigGroup)
POLICY_GROUP: SettingGroup = "policy"


PemKind = Literal["private_key", "public_key"]


@dataclass(frozen=True)
class SettingSpec:
    """Rule of a setting: its default in string form (the env layer overrides it) and how a value
    is validated; patterns must avoid catastrophic backtracking, numeric kinds must provide lo and
    hi."""

    group: SettingGroup
    kind: SettingKind
    default: str = ""
    choices: tuple[str, ...] = ()
    pattern: str | None = None
    line_pattern: str | None = None
    must_contain: str | None = None
    forbid_contains: str | None = None
    pem: PemKind | None = None
    max_len: int = 8192
    lo: Decimal | None = None
    hi: Decimal | None = None
    prod_forbidden: tuple[str, ...] = field(default=())
    prod_forbidden_profiles: tuple[str, ...] = ()
    prod_gate: bool = False
    hint: str = ""
    prod_hint: str = ""


_SINGLE_LINE = r"[^\x00-\x1f\x7f]*"


def _typed(kind: SettingKind, raw: str) -> Any:
    """String form → the Python type of the kind."""
    if kind == "bool":
        return raw == "true"
    if kind == "int":
        return int(raw)
    if kind == "decimal":
        return Decimal(raw)
    return raw


def _declares[**P](spec_of: Callable[P, SettingSpec]) -> Callable[P, Any]:
    """Field declaration taking the arguments of SettingSpec: the dataclass default is the typed
    default, the spec rides in the field metadata."""

    def declare(*args: P.args, **kwargs: P.kwargs) -> Any:
        spec = spec_of(*args, **kwargs)
        return field(default=_typed(spec.kind, spec.default), metadata={"spec": spec})

    return declare


_setting = _declares(SettingSpec)


def _num(kind: Literal["int", "decimal"], default: str, lo: str, hi: str, hint: str = "") -> Any:
    return _setting(POLICY_GROUP, kind, default=default, lo=Decimal(lo), hi=Decimal(hi), hint=hint)


#: The site's name while the operator has set none.
DEFAULT_SITE_NAME = "SuperDL"


@dataclass(frozen=True)
class RuntimeConfig:
    """The platform settings, each declared once: the field type is the typed view, `_setting`
    carries the group, the kind, the default and the validation rule. An instance is the effective
    configuration (defaults, then the env layer, then DB overrides).
    Secrets are decrypted, so the whole object must never enter logs / responses."""

    captcha_enabled: bool = _setting(
        "security",
        "bool",
        default="false",
        prod_forbidden=("false",),
        prod_forbidden_profiles=("cn",),
        prod_gate=True,
        hint="When on, /auth/verification-code must carry a one-time CAPTCHA token (credentials in"
        " the"
        " CAPTCHA group); off = only IP / handle rate limits guard code sending; switching off"
        " online in"
        " prod is blocked, off in the env layer fails fast at boot",
        prod_hint="CAPTCHA is off in production: /auth/verification-code is open to scripts, only"
        " IP /"
        " handle rate limits remain",
    )
    admin_mfa_enabled: bool = _setting(
        "security",
        "bool",
        default="true",
        prod_forbidden=("false",),
        hint="On = TOTP two-factor mandatory for every admin role (enrolled at first login); off ="
        " password alone signs in, enrolled admins are no longer checked; switching off in"
        " production is"
        " a high-risk operation and blocked online (needs a deployment-layer change)",
        prod_hint="Admin two-factor is off in production: a leaked password is enough to sign in",
    )
    real_name_enabled: bool = _setting(
        "security",
        "bool",
        default="false",
        prod_forbidden=("false",),
        prod_forbidden_profiles=("cn",),
        prod_gate=True,
        hint="When on, users can submit identity verification under Account settings (credentials"
        " in the"
        " identity-verification group, 502 when missing); off = submissions return 409, verified"
        " users"
        " are unaffected; switching off online in prod is blocked, off in the env layer fails fast",
        prod_hint="Identity verification is off in production: the cn compliance profile requires"
        " it"
        " before compute can be used",
    )
    real_name_required_for_recharge: bool = _setting(
        "security",
        "bool",
        default="false",
        prod_forbidden=("false",),
        prod_forbidden_profiles=("cn",),
        prod_gate=True,
        hint="When on, unverified users cannot top up or create instances; requires identity"
        " verification to be on (the combination is rejected in every environment); switching off"
        " online in prod is blocked and fails fast at boot (cn compliance requirement)",
        prod_hint="Top-ups do not require identity verification in production: cn compliance"
        " requirement",
    )
    payment_wechat_enabled: bool = _setting("payment_wechat", "bool", default="false")
    wechat_mchid: str = _setting(
        "payment_wechat", "str", pattern=r"\d{8,12}", hint="Merchant ID is 8-12 digits"
    )
    wechat_appid: str = _setting(
        "payment_wechat", "str", pattern=r"wx[0-9a-zA-Z]{10,30}", hint="AppID starts with wx"
    )
    wechat_cert_serial_no: str = _setting(
        "payment_wechat",
        "str",
        pattern=r"[0-9A-Fa-f]{8,64}",
        hint="Merchant API certificate serial (hex)",
    )
    wechat_private_key: str = _setting(
        "payment_wechat",
        "secret",
        pem="private_key",
        hint="Paste the full PEM (contents of apiclient_key.pem, including -----BEGIN PRIVATE"
        " KEY-----)",
    )
    wechat_apiv3_key: str = _setting(
        "payment_wechat",
        "secret",
        pattern=r"[0-9A-Za-z]{32}",
        hint="The APIv3 key is 32 characters",
    )
    wechat_public_key_id: str = _setting(
        "payment_wechat",
        "str",
        pattern=r"PUB_KEY_ID_[0-9A-Za-z]+",
        hint="WeChat Pay public key ID starts with PUB_KEY_ID_ (merchant platform · API security ·"
        " WeChat Pay public key)",
    )
    wechat_public_key: str = _setting(
        "payment_wechat",
        "text",
        pem="public_key",
        hint="Paste the full WeChat Pay public key PEM (contents of pub_key.pem)",
    )
    payment_alipay_enabled: bool = _setting("payment_alipay", "bool", default="false")
    alipay_app_id: str = _setting(
        "payment_alipay", "str", pattern=r"\d{13,16}", hint="The app APPID is 13-16 digits"
    )
    alipay_private_key: str = _setting(
        "payment_alipay",
        "secret",
        forbid_contains="-----",
        hint="Paste the bare base64 app private key body (no -----BEGIN----- lines, official SDK"
        " format)",
    )
    alipay_public_key: str = _setting(
        "payment_alipay",
        "text",
        forbid_contains="-----",
        hint="Paste the bare base64 Alipay public key body (open platform · signing method · Alipay"
        " public key)",
    )
    alipay_seller_id: str = _setting(
        "payment_alipay",
        "str",
        pattern=r"|2088\d{12}",
        hint="Payee PID (16 digits starting with 2088), found in the open platform account centre;"
        " required in prod when Alipay is enabled",
    )
    payment_stripe_enabled: bool = _setting("payment_stripe", "bool", default="false")
    stripe_secret_key: str = _setting(
        "payment_stripe",
        "secret",
        pattern=r"(sk|rk)_(test|live)_[0-9A-Za-z]{10,}",
        hint="Secret or restricted API key from the Stripe dashboard (sk_live_… in prod; "
        "sk_test_… only for sandbox deployments)",
    )
    stripe_webhook_secret: str = _setting(
        "payment_stripe",
        "secret",
        pattern=r"whsec_[0-9A-Za-z]{10,}",
        hint="Signing secret of the webhook endpoint {public_base_url}/api/v1/webhooks/stripe "
        "(events: checkout.session.*, charge.refunded, charge.dispute.created)",
    )
    sms_provider: str = _setting(
        "sms",
        "choice",
        default="mock",
        choices=("mock", "aliyun", "twilio"),
        prod_forbidden=("mock",),
        hint="mock only logs (development); aliyun needs the sms_* credentials, "
        "twilio the sms_twilio_* credentials",
        prod_hint="The SMS channel is mock in production: verification codes are a fixed value",
    )
    sms_access_key_id: str = _setting(
        "sms",
        "str",
        pattern=r"[0-9A-Za-z]{16,30}",
        hint="AccessKey ID (a least-privilege RAM sub-account)",
    )
    sms_access_key_secret: str = _setting("sms", "secret", max_len=128)
    sms_sign_name: str = _setting("sms", "str", max_len=24, hint="Registered SMS signature name")
    sms_template_verify: str = _setting(
        "sms",
        "str",
        pattern=r"SMS_[0-9]{1,20}",
        hint="Template code of the approved verification-code template (SMS console, starts with"
        " SMS_, e.g. SMS_123456789); its variable must be ${code}. SMS carries verification codes"
        " only",
    )
    sms_twilio_account_sid: str = _setting(
        "sms", "str", pattern=r"AC[0-9a-fA-F]{32}", hint="Twilio Account SID (starts with AC)"
    )
    sms_twilio_auth_token: str = _setting("sms", "secret", max_len=64)
    sms_twilio_from: str = _setting(
        "sms",
        "str",
        pattern=r"\+[1-9]\d{6,14}|MG[0-9a-fA-F]{32}",
        hint="Sender: an E.164 Twilio number (+14155550123) or a Messaging Service SID (MG…)",
    )
    email_provider: str = _setting(
        "email",
        "choice",
        default="mock",
        choices=("mock", "smtp", "aliyun"),
        prod_forbidden=("mock",),
        hint="mock only logs the message (development); smtp delivers through the server below;"
        " aliyun sends a Direct Mail template through its API",
        prod_hint="Email provider is mock in production: verification codes are a fixed value",
    )
    email_notify_enabled: bool = _setting(
        "email",
        "bool",
        default="false",
        hint="When on, notification mails go to users with a verified address through the SMTP"
        " server below (needs smtp_host and email_from)",
    )
    smtp_host: str = _setting(
        "email",
        "str",
        pattern=r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*",
        max_len=253,
        hint="Mail server hostname, e.g. smtp.example.com",
    )
    smtp_port: str = _setting(
        "email",
        "str",
        default="587",
        pattern=r"[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5]",
        hint="TCP port 1-65535: 587 for STARTTLS, 465 for implicit TLS",
    )
    smtp_security: str = _setting(
        "email",
        "choice",
        default="starttls",
        choices=("starttls", "tls", "none"),
        hint="starttls upgrades after connecting (587); tls connects over TLS (465); "
        "none sends in clear (private networks only)",
    )
    smtp_username: str = _setting("email", "str", max_len=128, hint="Leave empty for no auth")
    smtp_password: str = _setting("email", "secret", max_len=256)
    email_access_key_id: str = _setting(
        "email",
        "str",
        pattern=r"[0-9A-Za-z]{16,30}",
        hint="AccessKey ID (a RAM sub-account that may call dm:SingleSendMail)",
    )
    email_access_key_secret: str = _setting("email", "secret", max_len=128)
    email_template_verify: str = _setting(
        "email",
        "str",
        pattern=r"[0-9]{1,20}",
        hint="ID of the verification-code template (Direct Mail console, digits only); its variable"
        " must be VerifyCode. Subject and body come from the template",
    )
    email_from: str = _setting(
        "email",
        "str",
        pattern=r"[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+|[^<>]+ <[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+>",
        max_len=254,
        hint='Sender, e.g. "SuperDL <no-reply@example.com>"',
    )
    email_reply_to: str = _setting(
        "email",
        "str",
        pattern=r"|[^<>@\s]+@[^<>@\s]+\.[^<>@\s]+",
        max_len=254,
        hint="Optional Reply-To address",
    )
    real_name_access_key_id: str = _setting(
        "real_name",
        "str",
        pattern=r"[0-9A-Za-z]{16,30}",
        hint="AccessKey ID (a dedicated RAM sub-account)",
    )
    real_name_access_key_secret: str = _setting("real_name", "secret", max_len=128)
    real_name_scene_id: str = _setting(
        "real_name",
        "str",
        pattern=r"[0-9]{1,20}",
        hint="Scene ID of the financial-grade face verification scene (ID Verification console)",
    )
    kyc_provider: str = _setting(
        "real_name",
        "choice",
        default="aliyun_face",
        choices=("aliyun_face",),
        hint="Identity-verification provider; aliyun_face = Aliyun financial-grade face"
        " verification (needs the real_name_* AccessKey and scene ID)",
    )
    captcha_scene_id: str = _setting(
        "captcha",
        "str",
        max_len=64,
        hint="Scene ID (console · scene management; written into the server-side verification"
        " against tampering)",
    )
    captcha_prefix: str = _setting(
        "captcha",
        "str",
        max_len=64,
        hint="Identity prefix (console · overview; used by the frontend SDK, public information)",
    )
    captcha_access_key_id: str = _setting(
        "captcha",
        "str",
        pattern=r"[0-9A-Za-z]{16,30}",
        hint="AccessKey ID (a dedicated RAM sub-account with only AliyunYundunAFSFullAccess)",
    )
    captcha_access_key_secret: str = _setting("captcha", "secret", max_len=128)
    captcha_provider: str = _setting(
        "captcha",
        "choice",
        default="turnstile",
        choices=("aliyun", "turnstile"),
        hint="turnstile needs the site key and secret key; aliyun needs scene ID, prefix and "
        "AccessKey",
    )
    captcha_turnstile_site_key: str = _setting(
        "captcha",
        "str",
        pattern=r"[0-9A-Za-z_-]{10,128}",
        hint="Turnstile site key (public; the web app renders the widget with it)",
    )
    captcha_turnstile_secret_key: str = _setting("captcha", "secret", max_len=128)
    site_name: str = _setting(
        "branding",
        "str",
        pattern=_SINGLE_LINE,
        max_len=32,
        hint="Site name in the consoles, code emails and SMS, and payment subjects;"
        " empty = SuperDL",
    )
    site_slogan: str = _setting(
        "branding",
        "str",
        pattern=_SINGLE_LINE,
        max_len=64,
        hint="Slogan on the home page and the sign-in page; empty = the built-in copy",
    )
    icp_number: str = _setting(
        "compliance",
        "str",
        max_len=64,
        hint="ICP filing number, e.g. 京ICP备2026012345号-1",  # cjk-ok
    )
    police_record_number: str = _setting(
        "compliance",
        "str",
        max_len=64,
        hint="Public security filing number, e.g. 京公网安备11010502000000号",  # cjk-ok
    )
    company_name: str = _setting(
        "compliance", "str", max_len=128, hint="Full company name as on the business licence"
    )
    company_address: str = _setting(
        "compliance",
        "str",
        max_len=256,
        hint="Registered company address (as on the business licence)",
    )
    company_phone: str = _setting(
        "compliance",
        "str",
        max_len=32,
        hint="Public contact phone, e.g. 010-12345678 or 400-800-1234",
    )
    business_license_url: str = _setting(
        "compliance",
        "str",
        pattern=r"|https?://\S+",
        max_len=256,
        hint="Link to the electronic business licence; empty = not shown",
    )
    invoice_provider: str = _setting(
        "invoice",
        "choice",
        default="manual",
        choices=("manual", "nuonuo", "baiwang"),
        hint="manual = finance issues each invoice in the tax system and records its number and"
        " files here; nuonuo (Nuonuo, also for Aisino customers) / baiwang (Baiwang Cloud) issue"
        " and red-flush through their API",
    )
    invoice_nuonuo_app_key: str = _setting(
        "invoice",
        "str",
        pattern=r"[0-9A-Za-z_-]{1,64}",
        hint="App key of the self-use app on the Nuonuo open platform",
    )
    invoice_nuonuo_app_secret: str = _setting("invoice", "secret", max_len=128)
    invoice_baiwang_app_key: str = _setting(
        "invoice",
        "str",
        pattern=r"[0-9A-Za-z_-]{1,64}",
        hint="App key of the app on the Baiwang Cloud open platform",
    )
    invoice_baiwang_app_secret: str = _setting("invoice", "secret", max_len=128)
    invoice_baiwang_username: str = _setting(
        "invoice",
        "str",
        pattern=_SINGLE_LINE,
        max_len=64,
        hint="Baiwang Cloud account the app signs in with",
    )
    invoice_baiwang_password: str = _setting("invoice", "secret", max_len=128)
    invoice_baiwang_user_salt: str = _setting(
        "invoice", "secret", max_len=128, hint="User salt Baiwang issues with the account"
    )
    invoice_baiwang_terminal_code: str = _setting(
        "invoice",
        "str",
        pattern=r"[0-9A-Za-z_-]{0,64}",
        hint="Invoicing terminal when the seller has several in Baiwang; empty = the default",
    )
    invoice_auto_issue: bool = _setting(
        "invoice",
        "bool",
        default="false",
        hint="With an e-invoice provider, new requests go to it at once instead of waiting for"
        " finance",
    )
    invoice_seller_tax_id: str = _setting(
        "invoice",
        "str",
        pattern=r"|[0-9A-Za-z-]{2,32}",
        max_len=32,
        hint="Seller taxpayer ID; the seller name, address and phone are the company fields of"
        " the compliance group",
    )
    invoice_seller_bank: str = _setting(
        "invoice",
        "str",
        pattern=_SINGLE_LINE,
        max_len=128,
        hint="Seller bank and account as printed on the invoice",
    )
    invoice_item_name: str = _setting(
        "invoice",
        "str",
        pattern=_SINGLE_LINE,
        max_len=64,
        hint="Name of the invoice line (goods or service)",
    )
    invoice_tax_code: str = _setting(
        "invoice",
        "str",
        pattern=r"|\d{19}",
        max_len=19,
        hint="Tax classification code of the invoice line (19 digits)",
    )
    invoice_tax_rate: str = _setting(
        "invoice",
        "str",
        pattern=r"|(0|[1-9]\d?)(\.\d{1,2})?",
        max_len=5,
        hint="VAT rate in percent, e.g. 6; empty = invoices carry no tax breakdown",
    )
    invoice_drawer: str = _setting(
        "invoice", "str", pattern=_SINGLE_LINE, max_len=16, hint="Drawer named on the invoice"
    )
    invoice_payee: str = _setting(
        "invoice", "str", pattern=_SINGLE_LINE, max_len=16, hint="Payee named on the invoice"
    )
    invoice_reviewer: str = _setting(
        "invoice", "str", pattern=_SINGLE_LINE, max_len=16, hint="Reviewer named on the invoice"
    )
    support_email: str = _setting(
        "support",
        "str",
        pattern=r"[^@\s]+@[^@\s]+\.[^@\s]+",
        max_len=128,
        hint="Support email, e.g. support@example.com",
    )
    support_wechat: str = _setting(
        "support",
        "str",
        max_len=64,
        hint="WeCom / WeChat support account (shown as text for users to search)",
    )
    cluster_server_url: str = _setting(
        "cluster",
        "str",
        pattern=r"https://[0-9A-Za-z.\-\[\]:]+:\d{1,5}",
        hint="HA clusters: the control-plane VIP, RKE2 like https://<vip>:9345; single-server k3s:"
        " https://<server-ip>:6443",
    )
    cluster_join_token: str = _setting(
        "cluster",
        "secret",
        # negative lookahead rejects the server node-token shape (K10<64hex>::server:<pw>);
        # node-join.sh
        # applies the same rule
        pattern=r"(?!K10[0-9A-Fa-f]{64}::server:)[A-Za-z0-9:._~+/=\-]{16,512}",
        max_len=512,
        hint="Dedicated agent token (the agent-token value of the server config);"
        " never the server node-token (K10...::server:...), agent token only",
    )
    cluster_agent_version: str = _setting(
        "cluster",
        "str",
        default="v1.36.7+rke2r1",
        pattern=r"v\d+\.\d+\.\d+(\+(rke2r|k3s)\d+)?",
        hint="Version pinned by the install script, e.g. v1.36.7+rke2r1 / v1.36.7+k3s1",
    )
    node_driver_version: str = _setting(
        "cluster",
        "str",
        default="580",
        pattern=r"\d{3}",
        hint="NVIDIA driver major version, e.g. 580 (check the GPU Operator compatibility matrix)",
    )
    node_registries_yaml: str = _setting(
        "cluster",
        "text",
        max_len=8192,
        hint="Advanced override: empty = generated by the platform from the server address (Spegel"
        " P2P +"
        " internal registry mirror)",
    )
    node_install_mirror: str = _setting(
        "cluster",
        "choice",
        default="official",
        choices=("official", "cn"),
        hint="Installer source for node-join: official = get.k3s.io / get.rke2.io (default); "
        "cn = mainland-China mirror rancher-mirror.rancher.cn (opt in when the official hosts "
        "are unreachable)",
    )
    registry_host: str = _setting(
        "registry",
        "str",
        pattern=r"[a-z0-9.-]+(?::\d{1,5})?",
        max_len=253,
        hint="Harbor address without scheme, e.g. harbor.example.com (also fill the CA for an"
        " internal"
        " self-signed certificate)",
    )
    registry_project: str = _setting(
        "registry",
        "str",
        default="superdl",
        pattern=r"[a-z0-9]+(?:[._-][a-z0-9]+)*",
        max_len=255,
        hint="Harbor project holding the platform images (default superdl): tenant instance images"
        " and"
        " prewarm Jobs pull from here",
    )
    registry_robot_name: str = _setting(
        "registry",
        "str",
        pattern=r"robot\$[A-Za-z0-9._+-]+",
        max_len=255,
        hint="Robot account (project-level robot$<project>+<name> or system-level robot$<name>)"
        " with at"
        " least Pull Repository + List Repository; may be empty for a public project",
    )
    registry_robot_secret: str = _setting(
        "registry",
        "secret",
        max_len=256,
        hint="Robot account secret; on rotation save the new value here first and revoke the old"
        " one in"
        " Harbor once new Pods pull successfully",
    )
    registry_ca_pem: str = _setting(
        "registry",
        "text",
        must_contain="-----BEGIN CERTIFICATE-----",
        max_len=16384,
        hint="Paste the PEM of a self-signed / private CA: node-join installs it on the node and"
        " writes"
        " containerd tls.ca_file, the platform verifies the Harbor API with it too; leave empty for"
        " a"
        " public certificate",
    )
    registry_proxy_projects: str = _setting(
        "registry",
        "text",
        line_pattern=r"[a-z0-9.-]+=[a-z0-9]+([._-][a-z0-9]+)*",
        max_len=2048,
        hint="Harbor proxy cache: one <upstream>=<proxy project> per line, e.g."
        " docker.io=dockerhub,"
        " ghcr.io=ghcr (create the project in Harbor as public first); node containerd mirrors the"
        " upstream through it and falls back to the upstream",
    )
    registry_user_project: str = _setting(
        "registry",
        "str",
        default="superdl-users",
        pattern=r"[a-z0-9]+(?:[._-][a-z0-9]+)*",
        max_len=255,
        hint="Harbor project holding the images users upload (default superdl-users), one"
        " repository per user under u<user id>/; the pull robot must read it too",
    )
    registry_push_robot_name: str = _setting(
        "registry",
        "str",
        pattern=r"robot\$[A-Za-z0-9._+-]+",
        max_len=255,
        hint="Robot account the image importer pushes with: Push + Pull Repository and Delete"
        " Artifact on the user project only",
    )
    registry_push_robot_secret: str = _setting(
        "registry",
        "secret",
        max_len=256,
        hint="Secret of the push robot",
    )
    image_allowed_registries: str = _setting(
        "registry",
        "text",
        line_pattern=r"[a-z0-9][a-z0-9.\-:/_]*",
        max_len=4096,
        hint="Image source allow-list for instance creation, one registry prefix per line (e.g."
        " docker.io/); empty = unrestricted; the Harbor address is always allowed, references from"
        " the"
        " platform image catalog always pass",
    )
    ceph_fsid: str = _setting(
        "storage",
        "str",
        pattern=r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        max_len=36,
        hint="fsid of the external Ceph cluster (ceph.conf [global] fsid); also the clusterID of"
        " the ceph-csi configuration on the cluster side",
    )
    ceph_mon_host: str = _setting(
        "storage",
        "str",
        pattern=r"[A-Za-z0-9.:/\[\], _-]+",
        max_len=1024,
        hint="mon_host line copied from ceph.conf, e.g. [v2:10.0.0.1:3300/0,v1:10.0.0.1:6789/0]"
        " [v2:10.0.0.2:3300/0,...]; the platform workers must reach the monitors (3300 / 6789)"
        " and managers (6800-7300)",
    )
    ceph_fs_name: str = _setting(
        "storage",
        "str",
        default="cephfs",
        pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
        max_len=64,
        hint="CephFS file system name (default cephfs)",
    )
    ceph_subvolume_group: str = _setting(
        "storage",
        "str",
        pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
        max_len=64,
        hint="Subvolume group holding every system disk and data disk; the admin key must be"
        " allowed to manage subvolumes in it",
    )
    ceph_pool_layout: str = _setting(
        "storage",
        "str",
        pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}",
        max_len=128,
        hint="Data pool passed as --pool_layout on every subvolume create; empty = the group's"
        " default pool",
    )
    ceph_namespace_isolated: bool = _setting(
        "storage",
        "bool",
        default="true",
        hint="Pass --namespace-isolated on every subvolume create: each subvolume's objects live"
        " in their own RADOS namespace",
    )
    ceph_admin_id: str = _setting(
        "storage",
        "str",
        pattern=r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
        max_len=64,
        hint="cephx id of the restricted admin key without the client. prefix, e.g. cloud-admin;"
        " it creates, resizes, authorizes and removes subvolumes and reads the keys it issued",
    )
    ceph_admin_key: str = _setting(
        "storage",
        "secret",
        pattern=r"[A-Za-z0-9+/]{20,120}={0,2}",
        max_len=128,
        hint="Secret of the admin key (the key = value of its keyring); never handed to tenants",
    )
    ceph_auth_prefix: str = _setting(
        "storage",
        "str",
        default="superdl.",
        pattern=r"[a-z0-9][a-z0-9_-]{0,31}\.",
        max_len=33,
        hint="Prefix of the per-subvolume cephx ids the platform issues, ending with a dot; must be"
        " a prefix the admin key may authorize (e.g. cloud.)",
    )
    ceph_mount_options: str = _setting(
        "storage",
        "str",
        default="ms_mode=prefer-crc",
        pattern=r"[A-Za-z0-9_=,.-]{0,256}",
        max_len=256,
        hint="Kernel client mount options written into every volume (default ms_mode=prefer-crc"
        " for msgr2 monitors on port 3300); empty = kernel defaults",
    )
    grafana_url: str = _setting(
        "observability",
        "str",
        pattern=r"https?://\S+",
        hint='Optional Grafana URL; when set the admin nodes page shows an "Open in Grafana" link',
    )
    disk_price_gb_month: Decimal = _num(
        "decimal",
        "0.0350",
        "0.0010",
        "1.0000",
        "Per GB·month in the platform currency; snapshot price for new disks",
    )
    public_ip_price_month: Decimal = _num(
        "decimal",
        "0.0000",
        "0",
        "100000",
        "Per public IP and month in the platform currency, charged ahead; 0 = no charge",
    )
    recharge_min: Decimal = _num(
        "decimal", "1.00", "0.01", "1000000", "Smallest top-up a user may submit"
    )
    recharge_max: Decimal = _num("decimal", "50000.00", "1", "10000000", "Largest single top-up")
    recharge_presets: str = _setting(
        POLICY_GROUP,
        "str",
        default="50,100,500",
        pattern=r"\d{1,9}(\.\d{1,2})?(,\d{1,9}(\.\d{1,2})?){0,7}",
        max_len=128,
        hint="Comma-separated preset amounts offered in the top-up dialog (1–8 values)",
    )
    invoice_min_amount: Decimal = _num(
        "decimal",
        "0.00",
        "0",
        "1000000",
        "Smallest invoice a user may request; 0 = any positive amount",
    )
    max_custom_images_per_user: int = _num("int", "20", "0", "1000", "Uploaded images per user")
    max_custom_image_gb_per_user: int = _num(
        "int", "200", "1", "100000", "Registry storage of a user's uploaded images, GB"
    )
    custom_image_max_upload_gb: int = _num(
        "int", "50", "1", "1024", "Largest archive one upload may be, GB"
    )
    disk_min_gb: int = _num("int", "10", "1", "1024")
    disk_max_gb: int = _num("int", "4096", "10", "65536")
    disk_grace_days: int = _num("int", "7", "1", "365")
    disk_frozen_days: int = _num("int", "30", "1", "365")
    freeze_grace_hours: int = _num(
        "int", "72", "1", "720", "Hours from arrears freeze to reclamation"
    )
    afford_cover_hours: int = _num(
        "int", "1", "1", "24", "Hours the balance must cover before creation"
    )
    prewarm_min_coverage_pct: int = _num("int", "90", "1", "100")
    prewarm_recheck_hours: int = _num("int", "24", "1", "168")
    max_instances_per_user: int = _num("int", "10", "1", "1000")
    max_gpus_per_user: int = _num("int", "8", "1", "1024")
    max_vcpus_per_user: int = _num("int", "64", "1", "4096")
    max_disks_per_user: int = _num("int", "20", "1", "1000")
    max_disk_gb_per_user: int = _num(
        "int", "8192", "10", "1048576", "Total data-disk capacity per user"
    )
    max_public_ips_per_user: int = _num(
        "int", "8", "0", "1000", "Public IPs bound at once per user"
    )
    gpu_node_cpu_instance_vcpu_cap: int = _num("int", "16", "0", "1024")
    period_discount_day: int = _num("int", "95", "50", "100")
    period_discount_week: int = _num("int", "90", "50", "100")
    period_discount_month: int = _num("int", "80", "50", "100")
    period_discount_year: int = _num("int", "70", "50", "100")
    period_expire_warn_days: int = _num("int", "3", "1", "30")
    spot_discount_pct: int = _num("int", "40", "10", "90")
    spot_grace_seconds: int = _num("int", "60", "30", "600")

    def image_allowlist(self) -> list[str]:
        """Effective image source allow-list (configured lines ∪ Harbor address prefix); empty =
        unrestricted."""
        return effective_image_allowlist(
            allowed_registries=self.image_allowed_registries, registry_host=self.registry_host
        )

    @property
    def brand(self) -> str:
        """The name users read wherever the platform names itself."""
        return self.site_name or DEFAULT_SITE_NAME


SETTING_SPECS: dict[str, SettingSpec] = {f.name: f.metadata["spec"] for f in fields(RuntimeConfig)}
_KIND_TYPES: dict[str, type] = {"bool": bool, "int": int, "decimal": Decimal}
for _field in fields(RuntimeConfig):
    if _field.type is not _KIND_TYPES.get(SETTING_SPECS[_field.name].kind, str):
        raise RuntimeError(f"RuntimeConfig.{_field.name}: the field type must follow the kind")

POLICY_KEYS: tuple[str, ...] = tuple(k for k, s in SETTING_SPECS.items() if s.group == POLICY_GROUP)

PREEMPT_TIME_RESERVE_SECONDS = 120


def runtime_config_from_strings(values: Mapping[str, str]) -> RuntimeConfig:
    """Merge env defaults and convert types; unknown keys and empty numeric overrides are ignored,
    no value validation."""
    merged = dict(env_layer())
    for key, value in values.items():
        spec = SETTING_SPECS.get(key)
        if spec is None or (value == "" and spec.kind in ("int", "decimal")):
            continue
        merged[key] = value
    return RuntimeConfig(**{k: _typed(SETTING_SPECS[k].kind, v) for k, v in merged.items()})


@dataclass(frozen=True)
class ConfigWarning:
    """Configuration risk (computed server-side): the admin config page badges and the prod lifespan
    boot log share one rule set."""

    key: str
    level: Literal["error", "warning"]
    message: str
    code: str = ""
    params: dict[str, str] = field(default_factory=dict)


def _active_profile() -> ComplianceProfile:
    return profile_for(getattr(get_settings(), "compliance_profile", None))


def _spec_enforced(spec: SettingSpec) -> bool:
    """A prod_forbidden rule applies to every profile unless the spec narrows it."""
    return (
        not spec.prod_forbidden_profiles or _active_profile().name in spec.prod_forbidden_profiles
    )


def _prod_forbids(spec: SettingSpec, value: str) -> bool:
    """True when writing/effective `value` is refused in prod under the active profile."""
    return (
        bool(spec.prod_forbidden)
        and get_settings().environment == "prod"
        and value in spec.prod_forbidden
        and _spec_enforced(spec)
    )


def _prod_violations(cfg: RuntimeConfig) -> list[tuple[str, SettingSpec]]:
    """Keys whose effective value hits prod_forbidden (same source as the spec declarations; not
    environment-aware, the caller decides);
    only rules that apply to the current compliance profile."""
    out: list[tuple[str, SettingSpec]] = []
    for key, spec in SETTING_SPECS.items():
        if (
            spec.prod_forbidden
            and _to_string(getattr(cfg, key)) in spec.prod_forbidden
            and _spec_enforced(spec)
        ):
            out.append((key, spec))
    return out


def _captcha_credentials_warning(cfg: RuntimeConfig) -> ConfigWarning | None:
    """CAPTCHA on but the selected provider's credentials incomplete → every code request is 502."""
    if not cfg.captcha_enabled:
        return None
    if cfg.captcha_provider == "turnstile":
        complete = bool(cfg.captcha_turnstile_site_key and cfg.captcha_turnstile_secret_key)
        message = (
            "CAPTCHA is on but the Turnstile site key / secret key are missing: "
            "every code request will fail (502)"
        )
    else:
        complete = bool(
            cfg.captcha_scene_id
            and cfg.captcha_prefix
            and cfg.captcha_access_key_id
            and cfg.captcha_access_key_secret
        )
        message = (
            "CAPTCHA is on but the Aliyun CAPTCHA credentials / scene / prefix are incomplete,"
            " code sending will always be 502"
        )
    return (
        None
        if complete
        else ConfigWarning("captcha_enabled", "error", message, "config.captcha_credentials")
    )


_INVOICE_PROVIDER_FIELDS = (
    "invoice_seller_tax_id",
    "invoice_item_name",
    "invoice_tax_code",
    "invoice_tax_rate",
)


#: Settings each e-invoice provider needs before it can sign in.
_INVOICE_CREDENTIALS = {
    "nuonuo": ("invoice_nuonuo_app_key", "invoice_nuonuo_app_secret"),
    "baiwang": (
        "invoice_baiwang_app_key",
        "invoice_baiwang_app_secret",
        "invoice_baiwang_username",
        "invoice_baiwang_password",
        "invoice_baiwang_user_salt",
    ),
}


def _invoice_credentials_warning(cfg: RuntimeConfig) -> list[ConfigWarning]:
    keys = _INVOICE_CREDENTIALS.get(cfg.invoice_provider, ())
    if all(getattr(cfg, k) for k in keys):
        return []
    return [
        ConfigWarning(
            "invoice_provider",
            "error",
            "The e-invoice provider's credentials are incomplete: issuing will fail",
            "config.invoice_credentials",
        )
    ]


def _invoice_warnings(cfg: RuntimeConfig) -> list[ConfigWarning]:
    """Automatic issue without an e-invoice provider (warning); a provider without its
    credentials, or without the seller and line fields it must send (errors)."""
    if cfg.invoice_provider in ("", "manual"):
        if not cfg.invoice_auto_issue:
            return []
        return [
            ConfigWarning(
                "invoice_auto_issue",
                "warning",
                "Automatic issue needs an e-invoice provider: requests still wait for finance",
                "config.invoice_auto_manual",
            )
        ]
    out = _invoice_credentials_warning(cfg)
    missing = [k for k in _INVOICE_PROVIDER_FIELDS if not getattr(cfg, k)]
    if not missing and cfg.company_name:
        return out
    return [
        *out,
        ConfigWarning(
            "invoice_provider",
            "error",
            "The e-invoice provider needs the seller name, tax ID, line name, tax code and rate:"
            " issuing will fail",
            "config.invoice_seller_incomplete",
        ),
    ]


def compute_config_warnings(cfg: RuntimeConfig, environment: str) -> list[ConfigWarning]:
    """Combined risks of security switches and credentials. Badges for prod-forbidden values derive
    from SettingSpec.prod_forbidden."""
    prod = environment == "prod"
    out: list[ConfigWarning] = []
    if prod:
        out.extend(
            ConfigWarning(
                key,
                "error" if spec.prod_gate else "warning",
                spec.prod_hint,
                f"config.prod_forbidden.{key}",
            )
            for key, spec in _prod_violations(cfg)
        )
        if not cfg.captcha_enabled and not _spec_enforced(SETTING_SPECS["captcha_enabled"]):
            out.append(
                ConfigWarning(
                    "captcha_enabled",
                    "warning",
                    "CAPTCHA is off: the verification-code endpoint is protected only by "
                    "IP and account rate limits",
                    "config.captcha_off",
                )
            )
    captcha_warning = _captcha_credentials_warning(cfg)
    if captcha_warning is not None:
        out.append(captcha_warning)
    out.extend(_invoice_warnings(cfg))
    if cfg.real_name_enabled and not (
        cfg.real_name_access_key_id and cfg.real_name_access_key_secret and cfg.real_name_scene_id
    ):
        out.append(
            ConfigWarning(
                "real_name_enabled",
                "error",
                "Identity verification is on but the Aliyun AccessKey or scene ID is missing,"
                " user submissions will always be 502",
                "config.real_name_credentials",
            )
        )
    if cfg.sms_provider == "aliyun" and not (
        cfg.sms_access_key_id
        and cfg.sms_access_key_secret
        and cfg.sms_sign_name
        and cfg.sms_template_verify
    ):
        out.append(
            ConfigWarning(
                "sms_provider",
                "error",
                "SMS provider is Aliyun but the AccessKey, signature or verification template is"
                " missing: verification codes cannot be sent by SMS",
                "config.sms_credentials",
            )
        )
    if cfg.sms_provider == "twilio" and not (
        cfg.sms_twilio_account_sid and cfg.sms_twilio_auth_token and cfg.sms_twilio_from
    ):
        out.append(
            ConfigWarning(
                "sms_provider",
                "error",
                "SMS provider is Twilio but its credentials are incomplete: verification codes"
                " cannot be sent by SMS",
                "config.sms_credentials",
            )
        )
    if cfg.email_provider == "smtp" and not (cfg.smtp_host and cfg.email_from):
        out.append(
            ConfigWarning(
                "email_provider",
                "error",
                "Email provider is SMTP but smtp_host / email_from are missing: "
                "every email will fail",
                "config.email_settings",
            )
        )
    if cfg.email_notify_enabled and not (cfg.smtp_host and cfg.email_from):
        out.append(
            ConfigWarning(
                "email_notify_enabled",
                "error",
                "Notification mail is on but smtp_host / email_from are missing: no notification"
                " mail is sent",
                "config.email_notify_settings",
            )
        )
    if cfg.email_provider == "aliyun" and not (
        cfg.email_access_key_id
        and cfg.email_access_key_secret
        and cfg.email_template_verify
        and cfg.email_from
    ):
        out.append(
            ConfigWarning(
                "email_provider",
                "error",
                "Email provider is Aliyun but the AccessKey, verification template or sender is"
                " missing: every email will fail",
                "config.email_settings",
            )
        )
    if cfg.registry_host and cfg.registry_robot_name and not cfg.registry_robot_secret:
        out.append(
            ConfigWarning(
                "registry_robot_name",
                "error",
                "The registry has a robot account but no secret: pulls from private projects will"
                " fail",
                "config.registry_secret",
            )
        )
    if prod and not cfg.image_allowlist():
        out.append(
            ConfigWarning(
                "image_allowed_registries",
                "error",
                "The production image source allow-list is empty and no Harbor address is set:"
                " tenants"
                " can pull images from any registry into the cluster",
                "config.image_allowlist_empty",
            )
        )
    return out


def assert_prod_image_allowlist(cfg: RuntimeConfig, environment: str) -> None:
    """In prod the effective image allow-list (configured lines ∪ Harbor address) must not be empty,
    otherwise refuse to boot."""
    if environment == "prod" and not cfg.image_allowlist():
        raise RuntimeError(
            "production image source allow-list is empty and no Harbor address is set, refusing to"
            " boot: set registry_host or image_allowed_registries (env or platform configuration)"
        )


def assert_prod_compliance_gates(cfg: RuntimeConfig, environment: str) -> None:
    """In prod the effective values of prod_gate keys must not hit prod_forbidden (CAPTCHA / KYC /
    KYC-before-top-up),
    otherwise refuse to boot."""
    if environment != "prod":
        return
    gated = [key for key, spec in _prod_violations(cfg) if spec.prod_gate]
    if gated:
        raise RuntimeError(
            "production compliance gates are not all on, refusing to boot: "
            + ",".join(gated)
            + " (cn compliance requirement; turn them on via env or the platform configuration"
            " first)"
        )


def validate_setting_value(key: str, value: str) -> str:
    """Validate and normalise (strip; numeric kinds normalised by kind; PEM keys re-serialised).
    Unknown keys / malformed values raise ValueError (the caller converts to AppError)."""
    spec = SETTING_SPECS.get(key)
    if spec is None:
        raise ValueError(f"unknown setting key: {key}")
    value = value.strip()
    if len(value) > spec.max_len:
        raise ValueError(f"{key} too long (at most {spec.max_len} characters)")
    if spec.kind == "bool" and value not in ("true", "false"):
        raise ValueError(f"{key} accepts only true/false")
    if spec.kind == "choice" and value not in spec.choices:
        raise ValueError(f"{key} accepts only: {'/'.join(spec.choices)}")
    if spec.kind in ("int", "decimal"):
        value = _validate_number(key, value, spec)
    if _prod_forbids(spec, value):
        raise ValueError(f"{key} value {value} is forbidden in production{_hint_suffix(spec)}")
    _validate_shape(key, value, spec)
    if spec.pem is not None:
        try:
            value = canonical_pem(value, spec.pem)
        except ValueError as exc:
            raise ValueError(f"{key} is malformed{_hint_suffix(spec)}") from exc
    return value


def _hint_suffix(spec: SettingSpec) -> str:
    return f"({spec.hint})" if spec.hint else ""


_PEM_BLOCK = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END \1-----", re.DOTALL)
_PEM_LINE = 64


def canonical_pem(value: str, kind: PemKind) -> str:
    """The key in a PEM text, re-serialised as PKCS#8 / SubjectPublicKeyInfo with LF line ends:
    line breaks a paste lost or changed come back in the form the SDKs load. ValueError when the
    text holds no unencrypted key of that kind."""
    block = _PEM_BLOCK.search(value)
    if block is None:
        raise ValueError("no PEM block")
    label, body = block.group(1), "".join(block.group(2).split())
    lines = [body[i : i + _PEM_LINE] for i in range(0, len(body), _PEM_LINE)]
    pem = "\n".join([f"-----BEGIN {label}-----", *lines, f"-----END {label}-----", ""]).encode()
    try:
        if kind == "private_key":
            canonical = load_pem_private_key(pem, password=None).private_bytes(
                Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
            )
        else:
            canonical = load_pem_public_key(pem).public_bytes(
                Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
            )
    except (TypeError, UnsupportedAlgorithm) as exc:
        raise ValueError(str(exc)) from exc
    return canonical.decode().strip()


def _validate_shape(key: str, value: str, spec: SettingSpec) -> None:
    """Shape allow-list: whole-string fullmatch / per-line fullmatch / required substring /
    forbidden
    substring."""
    suffix = _hint_suffix(spec)
    if spec.pattern and not re.fullmatch(spec.pattern, value):
        raise ValueError(f"{key} is malformed{suffix}")
    if spec.line_pattern is not None:
        for line in value.replace(",", "\n").splitlines():
            line = line.strip()
            if line and not re.fullmatch(spec.line_pattern, line):
                raise ValueError(f"{key} has an invalid line: {line[:64]!r}{suffix}")
    if spec.must_contain and spec.must_contain not in value:
        raise ValueError(f"{key} is malformed{suffix}")
    if spec.forbid_contains and spec.forbid_contains in value:
        raise ValueError(f"{key} is malformed{suffix}")
    if key == "recharge_presets":
        for part in value.split(","):
            if part and Decimal(part) != as_amount(part):
                raise ValueError(
                    f"recharge preset {part} is not a whole {platform_currency()} amount"
                    f" ({minor_units()} decimals)"
                )


_RECHARGE_AMOUNT_KEYS = frozenset({"recharge_min", "recharge_max", "invoice_min_amount"})


def _validate_number(key: str, value: str, spec: SettingSpec) -> str:
    assert spec.lo is not None and spec.hi is not None
    try:
        num = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{key} is not a valid number: {value}") from exc
    if spec.kind == "int" and num != num.to_integral_value():
        raise ValueError(f"{key} must be an integer: {value}")
    if not spec.lo <= num <= spec.hi:
        raise ValueError(f"{key} must be between {spec.lo} and {spec.hi}")
    if key in _RECHARGE_AMOUNT_KEYS and num != as_amount(num):
        raise ValueError(
            f"{key} must be a whole {platform_currency()} amount ({minor_units()} decimals)"
        )
    if key == "spot_grace_seconds":
        budget = get_settings().creating_timeout_seconds - PREEMPT_TIME_RESERVE_SECONDS
        if num > budget:
            raise ValueError(
                f"spot_grace_seconds must not exceed {budget} seconds"
                f" (creating timeout {get_settings().creating_timeout_seconds}s minus the"
                f" {PREEMPT_TIME_RESERVE_SECONDS}s scheduling margin)"
            )
    return str(int(num)) if spec.kind == "int" else str(num)


def _to_string(value: object) -> str:
    """Field value → configuration-centre string form (bool as true/false, None as empty)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class _EnvSource(BaseSettings):
    """Where the env layer is read: SUPERDL_<KEY> from the environment or .env."""

    model_config = SettingsConfigDict(env_prefix="SUPERDL_", env_file=".env", extra="ignore")


_ENV_TYPES: dict[str, type] = {"bool": bool, "int": int}


def _env_field(spec: SettingSpec) -> tuple[type, Any]:
    """Type and default the environment value of a setting is parsed with."""
    parsed = _ENV_TYPES.get(spec.kind, str)
    return parsed, spec.default if parsed is str else _typed(spec.kind, spec.default)


@lru_cache
def env_layer() -> dict[str, str]:
    """Deployment-layer value of every setting in string form (the default where the environment
    does not set it), read once per process."""
    definitions: dict[str, Any] = {key: _env_field(spec) for key, spec in SETTING_SPECS.items()}
    source = create_model("PlatformEnv", __base__=_EnvSource, **definitions)
    return {key: _to_string(value) for key, value in source().model_dump().items()}


#: Provider selectors delivered by the cloud Secret domain: a worker that mounts it checks them
#: at boot.
CLOUD_PROVIDER_KEYS: tuple[str, ...] = ("sms_provider", "email_provider")


def env_layer_problems(keys: Iterable[str] | None = None) -> list[str]:
    """Problems of the env layer: format, range and prod-forbidden values of its non-empty
    settings (every setting, or only `keys`), and the cross-key rules when every setting is
    checked."""
    env = env_layer()
    problems: list[str] = []
    for key in SETTING_SPECS if keys is None else keys:
        if env[key] == "":
            continue
        try:
            validate_setting_value(key, env[key])
        except ValueError as exc:
            problems.append(str(exc))
    if keys is None:
        problems.extend(_env_invariant_problems(env))
    return problems


def _env_invariant_problems(env: Mapping[str, str]) -> list[str]:
    """The cross-key rules on the env layer; a malformed number is reported under its own key."""
    problems: list[str] = []
    try:
        check_real_name_invariant(
            enabled=env["real_name_enabled"] == "true",
            required_for_recharge=env["real_name_required_for_recharge"] == "true",
        )
    except ValueError as exc:
        problems.append(str(exc))
    try:
        check_recharge_policy_invariant(
            minimum=Decimal(env["recharge_min"]),
            maximum=Decimal(env["recharge_max"]),
            presets=env["recharge_presets"],
        )
    except InvalidOperation:
        pass
    except ValueError as exc:
        problems.append(str(exc))
    if (
        get_settings().environment == "prod"
        and env["payment_alipay_enabled"] == "true"
        and not env["alipay_seller_id"]
    ):
        problems.append(
            "alipay_seller_id is required when payment_alipay_enabled=true"
            " (payee PID starting with 2088; without it callbacks cannot verify the payee)"
        )
    return problems


def assert_env_layer(environment: str, keys: Iterable[str] | None = None) -> None:
    """Boot check of the env layer: prod refuses to start on a problem, elsewhere it is logged."""
    problems = env_layer_problems(keys)
    if not problems:
        return
    if environment == "prod":
        raise RuntimeError(
            "deployment-layer platform settings are malformed, refusing to boot: "
            + "; ".join(problems)
        )
    logger.error("config_env_invalid", problems=problems)


def _decrypt_row(key: str, value: str, *, aad: str) -> str:
    """Decrypt one row, fail-closed: corrupt ciphertext / mismatched master key raises, no fallback
    to env."""
    try:
        return crypto.decrypt_str(value, aad=aad)
    except Exception as exc:
        logger.error("platform_setting_decrypt_failed", key=key)
        raise ValueError(
            f"platform setting {key}: decryption failed (master key mismatch or corrupt ciphertext)"
        ) from exc


async def effective_strings(session: AsyncSession) -> dict[str, str]:
    """String map of the effective configuration (secrets decrypted; shared by the admin config page
    and the RuntimeConfig build), not cached."""
    eff = dict(env_layer())
    for row in (await session.execute(select(PlatformSetting))).scalars():
        spec = SETTING_SPECS.get(row.key)
        if spec is None:
            continue
        eff[row.key] = (
            _decrypt_row(row.key, row.value, aad=row.key) if spec.kind == "secret" else row.value
        )
    return eff


async def get_runtime_config(session: AsyncSession) -> RuntimeConfig:
    """Effective configuration (strongly typed); read in full every time, writes take effect at
    once."""
    return runtime_config_from_strings(await effective_strings(session))


async def set_platform_settings(
    session: AsyncSession,
    updates: dict[str, str],
    *,
    updated_by: int | None,
    allowed_groups: frozenset[str] | None = None,
) -> None:
    """Write overrides (no commit; the caller commits together with the audit). Empty string =
    clear the override, back to the env default.
    allowed_groups limits the groups this entry point may write: /policies only the policy group,
    /platform-config never the policy group. Writes touching a cross-key invariant take a
    transaction-scoped advisory lock so concurrent writers cannot commit an invalid pair.
    """
    if updates.keys() & _CROSS_KEY_INVARIANT_KEYS:
        await xact_lock(session, LockKey.PLATFORM_CONFIG_WRITE)
    for key, raw in updates.items():
        spec = SETTING_SPECS.get(key)
        if spec is None or (allowed_groups is not None and spec.group not in allowed_groups):
            raise ValueError(f"unknown setting key: {key}")
        PLATFORM_CONFIG_WRITE_TOTAL.labels(domain=spec.group).inc()
        if raw.strip() == "":
            fallback = env_layer()[key]
            if _prod_forbids(spec, fallback):
                raise ValueError(
                    f"{key} cannot clear the override: it would fall back to the deployment value"
                    f" {fallback!r}, which is forbidden in production (write a compliant value"
                    " explicitly, or change the deployment env and clear afterwards)"
                )
            await session.execute(delete(PlatformSetting).where(PlatformSetting.key == key))
            continue
        value = validate_setting_value(key, raw)
        if spec.kind == "secret":
            value = crypto.encrypt_str(value, aad=key)
        await session.execute(
            pg_insert(PlatformSetting)
            .values(key=key, value=value, updated_by=updated_by)
            .on_conflict_do_update(
                index_elements=["key"],
                set_={"value": value, "updated_by": updated_by, "updated_at": func.now()},
            )
        )
    if updates.keys() & _CROSS_KEY_INVARIANT_KEYS:
        rows = await list_platform_overrides(session)

        def effective(key: str) -> str:
            return rows[key].value if key in rows else env_layer()[key]

        if updates.keys() & {"real_name_enabled", "real_name_required_for_recharge"}:
            check_real_name_invariant(
                enabled=effective("real_name_enabled") == "true",
                required_for_recharge=effective("real_name_required_for_recharge") == "true",
            )
        if updates.keys() & {"recharge_min", "recharge_max", "recharge_presets"}:
            check_recharge_policy_invariant(
                minimum=Decimal(effective("recharge_min")),
                maximum=Decimal(effective("recharge_max")),
                presets=effective("recharge_presets"),
            )


_CROSS_KEY_INVARIANT_KEYS = frozenset(
    {
        "real_name_enabled",
        "real_name_required_for_recharge",
        "recharge_min",
        "recharge_max",
        "recharge_presets",
    }
)


def recharge_presets_of(cfg: "RuntimeConfig") -> list[Decimal]:
    """Preset top-up amounts in configured order (`recharge_presets` is a comma list)."""
    return [Decimal(part) for part in cfg.recharge_presets.split(",") if part]


def check_real_name_invariant(*, enabled: bool, required_for_recharge: bool) -> None:
    """required_for_recharge=true ⇒ enabled=true, on the env layer and on every write."""
    if required_for_recharge and not enabled:
        raise ValueError(
            "real_name_required_for_recharge=true requires real_name_enabled=true"
            " (users could never verify, so top-ups and instance creation would stay blocked)"
        )


def check_recharge_policy_invariant(*, minimum: Decimal, maximum: Decimal, presets: str) -> None:
    """recharge_min ≤ recharge_max and every preset inside [min, max]; a preset outside the
    bounds would render a chip the API always rejects."""
    if minimum > maximum:
        raise ValueError(f"recharge_min ({minimum}) must not exceed recharge_max ({maximum})")
    for part in presets.split(","):
        if part and not minimum <= Decimal(part) <= maximum:
            raise ValueError(f"recharge preset {part} is outside {minimum}~{maximum}")


async def list_platform_overrides(session: AsyncSession) -> dict[str, PlatformSetting]:
    return {r.key: r for r in (await session.execute(select(PlatformSetting))).scalars()}


def secret_preview(plaintext: str) -> str | None:
    """Masked preview: last 4 characters (meaningless for structured text such as PEM, then None and
    only "configured" is shown)."""
    plaintext = plaintext.strip()
    if len(plaintext) < 8 or "-----" in plaintext:
        return None
    return f"****{plaintext[-4:]}"
