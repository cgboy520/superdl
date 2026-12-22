"""Login handles: an email address, an E.164 phone number, or the username of an account created
by a tenant admin (`<tenant code>.<name>`).

`parse_handle` classifies and normalizes a raw string; the pydantic aliases at the bottom apply the
same normalization inside request schemas. Masking and rate-limit key derivation live here so every
caller shapes handles identically.
"""

import hashlib
import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

E164_RE = r"^\+[1-9][0-9]{6,14}$"
TENANT_CODE_RE = r"^[a-z][a-z0-9-]{1,19}$"
USERNAME_NAME_RE = r"^[a-z0-9][a-z0-9_-]{0,31}$"
USERNAME_RE = r"^[a-z][a-z0-9-]{1,19}\.[a-z0-9][a-z0-9_-]{0,31}$"
EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
EMAIL_MAX_LEN = 254
_RATELIMIT_PLAIN_MAX = 48

_E164 = re.compile(E164_RE)
_USERNAME = re.compile(USERNAME_RE)
_EMAIL = re.compile(EMAIL_RE)
_PHONE_LIKE = re.compile(r"^\+?[0-9]{7,15}$")
_PHONE_MASK_MIN_LEN = 11
_MAINLAND_DIAL_CODE = re.compile(r"^\+86(?=1[0-9]{10}$)")
_PHONE_SEPARATORS = re.compile(r"[\s\-().]")

HandleKind = Literal["email", "phone", "username"]


@dataclass(frozen=True)
class Handle:
    kind: HandleKind
    value: str


def normalize_email(raw: str) -> str:
    """Trim and lower-case; reject anything that is not a single `local@domain.tld` token."""
    value = raw.strip().lower()
    if len(value) > EMAIL_MAX_LEN or not _EMAIL.match(value):
        raise ValueError("invalid email address")
    return value


def normalize_phone(raw: str) -> str:
    """Strip separators (space, dash, dot, parentheses); require E.164: `+` and 7–15 digits."""
    value = _PHONE_SEPARATORS.sub("", raw.strip())
    if not _E164.match(value):
        raise ValueError("phone must be in E.164 format, e.g. +14155550123")
    return value


def parse_handle(raw: str) -> Handle:
    """Classify by shape: `@` means email, a leading `+` means phone, `<tenant>.<name>` means a
    tenant username; anything else is rejected."""
    stripped = raw.strip()
    if "@" in stripped:
        return Handle("email", normalize_email(stripped))
    if stripped.startswith("+"):
        return Handle("phone", normalize_phone(stripped))
    lowered = stripped.lower()
    if _USERNAME.match(lowered):
        return Handle("username", lowered)
    raise ValueError("handle must be an email address, an E.164 phone number or a tenant username")


def mask_handle(value: str | None) -> str:
    """Valid email → first local-part character + `***@domain`; phone (E.164 or bare digits, at
    least 11 characters; a mainland China number without its +86) → first 3 + `****` + last 4;
    anything else or empty → `******`."""
    if not value:
        return "******"
    if _EMAIL.match(value) and len(value) <= EMAIL_MAX_LEN:
        local, _, domain = value.partition("@")
        return f"{local[:1]}***@{domain}"
    if _PHONE_LIKE.match(value) and len(value) >= _PHONE_MASK_MIN_LEN:
        national = _MAINLAND_DIAL_CODE.sub("", value)
        return f"{national[:3]}****{national[-4:]}"
    return "******"


def ratelimit_key(handle: str) -> str:
    """Handle component of a rate-limit key; long values are hashed so `prefix:ip:handle` stays
    inside the 128-character counter key even for maximal-length emails."""
    if len(handle) <= _RATELIMIT_PLAIN_MAX:
        return handle
    return "h:" + hashlib.sha256(handle.encode()).hexdigest()[:32]


def _normalize_handle(raw: str) -> str:
    return parse_handle(raw).value


def _normalize_contact(raw: str) -> str:
    handle = parse_handle(raw)
    if handle.kind == "username":
        raise ValueError("contact must be an email address or an E.164 phone number")
    return handle.value


NormalizedEmail = Annotated[
    str,
    AfterValidator(normalize_email),
    Field(
        max_length=EMAIL_MAX_LEN,
        description="Email address; trimmed and lower-cased",
        examples=["user@example.com"],
    ),
]
NormalizedPhone = Annotated[
    str,
    AfterValidator(normalize_phone),
    Field(
        description="E.164 phone number; spaces, dashes, dots and parentheses are stripped",
        examples=["+14155550123"],
    ),
]
NormalizedHandle = Annotated[
    str,
    AfterValidator(_normalize_handle),
    Field(
        max_length=EMAIL_MAX_LEN,
        description="Login handle: an email address, an E.164 phone number or a tenant username"
        " (<tenant code>.<name>)",
        examples=["user@example.com", "+14155550123", "ailab.student01"],
    ),
]
NormalizedContact = Annotated[
    str,
    AfterValidator(_normalize_contact),
    Field(
        max_length=EMAIL_MAX_LEN,
        description="Email address or E.164 phone number",
        examples=["user@example.com", "+14155550123"],
    ),
]
