from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.handles import NormalizedEmail, NormalizedHandle, NormalizedPhone
from app.core.security import PasswordStr

CodeStr = Field(min_length=4, max_length=8)


class VerificationCodeRequest(BaseModel):
    """Send a code to an email address or an E.164 phone number; the channel follows the handle."""

    handle: NormalizedHandle
    purpose: Literal["register", "login", "reset_password"]
    captcha_token: str | None = Field(default=None, max_length=4096)


class RegisterRequest(BaseModel):
    """The compliance profile's primary handle and its code are required (`primary_handle` of
    `GET /site-config`); the other handle is optional and comes with its own code."""

    email: NormalizedEmail | None = None
    email_code: str | None = Field(default=None, min_length=4, max_length=8)
    phone: NormalizedPhone | None = None
    phone_code: str | None = Field(default=None, min_length=4, max_length=8)
    password: PasswordStr | None = None
    accept_terms: bool = False


class LoginRequest(BaseModel):
    """A code for the site's primary handle (`primary_handle` of `GET /site-config`) signs up when
    no account holds it; that needs `accept_terms`, which any sign-in records as the consent to
    the current terms and privacy policy."""

    handle: NormalizedHandle
    code: str | None = Field(default=None, min_length=4, max_length=8)
    password: str | None = Field(default=None, min_length=1, max_length=128)
    accept_terms: bool = False


class PasswordResetRequest(BaseModel):
    """Set / change / recover the password with a verification code; no old password needed."""

    handle: NormalizedHandle
    code: str = CodeStr
    new_password: PasswordStr


class HandleCodeRequest(BaseModel):
    """The handle a signed-in account wants a code sent to: a new contact to bind, or one of its
    own to confirm a deletion."""

    handle: NormalizedHandle


class HandleConfirmRequest(BaseModel):
    handle: NormalizedHandle
    code: str = CodeStr


class UserOut(BaseModel):
    id: int
    email: str | None
    email_verified_at: datetime | None
    phone: str | None
    username: str | None = Field(
        default=None, description="Sign-in name of an account created by a tenant admin"
    )
    managed: bool = Field(
        default=False,
        description="Created by a tenant admin: no identity verification, managed by the tenant",
    )
    password_change_required: bool = False
    status: str
    low_balance_warn_hours: int
    kyc_status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class PasswordChange(BaseModel):
    """Change the password of the signed-in account with the current one."""

    current_password: str = Field(min_length=1, max_length=128)
    new_password: PasswordStr


class TokenPair(BaseModel):
    """Service-layer token pair (refresh_token is only used by the router to set the cookie, never
    in the response body); created = this sign-in made the account."""

    access_token: str
    refresh_token: str
    user: UserOut
    created: bool = False


class TokenPairOut(BaseModel):
    """Auth response: the refresh token travels only in the HttpOnly cookie, never in the body."""

    access_token: str
    user: UserOut


class SshKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    public_key: str = Field(min_length=1, max_length=8192)


class SshKeyOut(BaseModel):
    id: int
    name: str
    public_key: str
    fingerprint: str
    created_at: datetime

    model_config = {"from_attributes": True}


class WarnThresholdUpdate(BaseModel):
    low_balance_warn_hours: int = Field(ge=1, le=168)


class KycStartRequest(BaseModel):
    """Identity verification with the PRC ID card; the face scan happens on a phone through the
    returned QR code."""

    full_name: str = Field(min_length=2, max_length=128)
    identity_number: str = Field(min_length=18, max_length=18)


class KycStartOut(BaseModel):
    """`scan_url` is what the QR code carries; it stops working at `expires_at` or when a new
    one is issued."""

    scan_url: str
    expires_at: datetime


class KycStatusOut(BaseModel):
    """scan = QR code waiting for a phone, face = the phone started, failed = the face check did
    not pass, expired = the attempt timed out. The identity fields are set once verified; the ID
    number only as it is stored, masked."""

    state: Literal["none", "scan", "face", "failed", "expired", "verified"]
    expires_at: datetime | None = None
    full_name: str | None = None
    identity_masked: str | None = None
    verified_at: datetime | None = None


class KycScanStartRequest(BaseModel):
    """Sent by the phone that scanned the QR code: the token from the URL fragment and what the
    provider's browser script `getMetaInfo()` returned on that phone."""

    token: str = Field(min_length=16, max_length=512)
    meta_info: str = Field(min_length=2, max_length=8192)


class KycScanStartOut(BaseModel):
    """The provider's face verification page; it returns to `/kyc/done`."""

    verify_url: str


class KycScanFinishRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)


class KycScanFinishOut(BaseModel):
    state: Literal["passed", "failed", "pending"]


class DeletionRequestCreate(BaseModel):
    """Request deletion: a code sent to one of the account's own handles plus a reason."""

    handle: NormalizedHandle
    code: str = CodeStr
    reason: str = Field(min_length=2, max_length=256)


class DeletionRequestOut(BaseModel):
    """User view of a deletion request. cooldown_ends_at = requested_at + 7 days."""

    id: int
    status: str
    reason: str
    requested_at: datetime
    cooldown_ends_at: datetime
    processed_at: datetime | None
    note: str | None

    model_config = {"from_attributes": True}


class AdminDeletionRequestOut(DeletionRequestOut):
    """Admin view of a deletion request: with the tenant identity and pre-execution check counts."""

    user_id: int
    email_masked: str | None
    phone_masked: str | None
    processed_by: int | None
    instances_active: int
    disks_active: int
    balance: str


class AdminDeletionReject(BaseModel):
    """Reject a deletion request (reason required, written to note and sent to the user)."""

    note: str = Field(min_length=2, max_length=512)
