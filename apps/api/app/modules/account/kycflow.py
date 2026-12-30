"""Identity verification by QR handoff: the console submits name and ID number and shows a QR code;
the phone that scans it starts the provider's face verification with its own MetaInfo and reports
back; the console polls the state. The QR token carries the ID number encrypted (AES-GCM, server
key), so the database holds only the masked number and its digest. Attempt states on the account
(`users.kyc_pending_state`): scan (QR shown) → face (phone started) → verified, or failed."""

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from cryptography.exceptions import InvalidTag
from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compliance import current_profile
from app.core.config import get_settings
from app.core.crypto import decrypt_str, encrypt_str, hash_kyc_identity_candidates
from app.core.errors import AppError, ErrorCode, conflict
from app.core.logging import get_logger
from app.core.platform_config import get_runtime_config
from app.core.ratelimit import check_rate_limit
from app.core.regions import cn
from app.core.timeutil import billing_local_date, ensure_utc, now_utc
from app.modules.account.kyc import (
    KycError,
    KycOutcome,
    KycSubject,
    KycSubjectInvalid,
    get_kyc_provider,
    mask_identity,
)
from app.modules.account.models import User

logger = get_logger(__name__)

#: How long the QR code can be scanned.
#: Full years of age identity verification requires.
KYC_MIN_AGE = 14
KYC_SCAN_TTL = timedelta(minutes=10)
#: How long a face verification started on the phone can be settled (the provider page lives 30
#: minutes).
KYC_FACE_TTL = timedelta(minutes=35)
_TOKEN_AAD = "kyc-scan"

KycState = Literal["none", "scan", "face", "failed", "expired", "verified"]


@dataclass(frozen=True)
class KycStatus:
    state: KycState
    expires_at: datetime | None = None
    full_name: str | None = None
    identity_masked: str | None = None
    verified_at: datetime | None = None


def clear_kyc_pending(user: User) -> None:
    user.kyc_pending_state = None
    user.kyc_pending_nonce = None
    user.kyc_pending_ref = None
    user.kyc_pending_name = None
    user.kyc_pending_identity_masked = None
    user.kyc_pending_identity_hmac = None
    user.kyc_pending_at = None


def _fail_pending(user: User) -> None:
    """Keep only the failed mark; the QR code stops working."""
    clear_kyc_pending(user)
    user.kyc_pending_state = "failed"


async def ensure_identity_capacity(
    session: AsyncSession, user: User, digest_candidates: list[str]
) -> None:
    """409 when the identity is already bound to the per-identity maximum of other live
    accounts."""
    bound = (
        await session.execute(
            select(func.count()).where(
                User.kyc_identity_hmac.in_(digest_candidates),
                User.id != user.id,
                User.status != "deleted",
            )
        )
    ).scalar_one()
    max_accounts = get_settings().real_name_max_accounts_per_identity
    if bound >= max_accounts:
        logger.warning("kyc_identity_limit", user_id=user.id, bound=bound)
        raise conflict(key="account.realNameIdentityLimit", params={"max": max_accounts})


async def _ensure_kyc_open(session: AsyncSession, user: User) -> None:
    """409 when the account is verified, verification is off or the site has no identity form."""
    if user.kyc_status == "verified":
        raise conflict(key="account.realNameDone")
    cfg = await get_runtime_config(session)
    if not cfg.real_name_enabled:
        raise AppError(
            ErrorCode.REAL_NAME_DISABLED,
            key="account.realNameDisabled",
            http_status=status.HTTP_409_CONFLICT,
        )
    if current_profile().kyc_form is None:
        raise conflict(key="account.kycNotAvailable")


def _channel_error(user: User, exc: KycError) -> AppError:
    logger.error("kyc_channel_error", user_id=user.id, error=str(exc))
    return AppError(
        ErrorCode.REAL_NAME_CHANNEL_ERROR,
        key="account.realNameChannelError",
        http_status=status.HTTP_502_BAD_GATEWAY,
    )


def _expires_at(user: User) -> datetime | None:
    if user.kyc_pending_at is None or user.kyc_pending_state not in ("scan", "face"):
        return None
    ttl = KYC_SCAN_TTL if user.kyc_pending_state == "scan" else KYC_FACE_TTL
    return ensure_utc(user.kyc_pending_at) + ttl


def _live(user: User) -> bool:
    expires = _expires_at(user)
    return expires is not None and now_utc() < expires


def _web_url(path: str) -> str:
    return f"{get_settings().web_base_url.rstrip('/')}{path}"


def checked_identity(identity_number: str) -> str:
    """The normalised PRC ID number; malformed or held by someone under KYC_MIN_AGE → 400."""
    if not cn.validate_id_number(identity_number):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.kycIdentityInvalid")
    born = cn.id_birth_date(identity_number)
    assert born is not None
    today = billing_local_date(now_utc())
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    if age < KYC_MIN_AGE:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, key="account.kycUnderAge", params={"age": KYC_MIN_AGE}
        )
    return identity_number.strip().upper()


async def start_kyc(
    session: AsyncSession, user: User, *, full_name: str, identity_number: str
) -> tuple[str, datetime]:
    """Validate the bound phone, name, PRC ID number and age, the per-identity cap and the switches,
    then open a scan attempt. Returns the URL the QR code carries (`/kyc/scan#<token>`, the token in
    the fragment never reaches server logs) and its expiry; a new attempt voids the previous QR
    code."""
    await _ensure_kyc_open(session, user)
    if current_profile().phone_required and user.phone is None:
        raise conflict(key="account.kycPhoneRequired")
    identity_number = checked_identity(identity_number)
    await check_rate_limit(f"real-name-qr:{user.id}", max_attempts=10, window_seconds=3600.0)
    digest_candidates = hash_kyc_identity_candidates(identity_number)
    await ensure_identity_capacity(session, user, digest_candidates)
    nonce = secrets.token_hex(16)
    clear_kyc_pending(user)
    user.kyc_pending_state = "scan"
    user.kyc_pending_nonce = nonce
    user.kyc_pending_name = full_name.strip()
    user.kyc_pending_identity_masked = mask_identity(identity_number)
    user.kyc_pending_identity_hmac = digest_candidates[0]
    started_at = now_utc()
    user.kyc_pending_at = started_at
    await session.commit()
    token = encrypt_str(f"{user.id}|{nonce}|{identity_number}", aad=_TOKEN_AAD)
    logger.info("kyc_qr_issued", user_id=user.id)
    return _web_url(f"/kyc/scan#{token}"), started_at + KYC_SCAN_TTL


def kyc_status(user: User) -> KycStatus:
    """What the console shows while it waits, and the verified identity afterwards; reads only."""
    if user.kyc_status == "verified":
        return KycStatus(
            "verified",
            full_name=user.kyc_name,
            identity_masked=user.kyc_identity_masked,
            verified_at=user.kyc_verified_at,
        )
    state = user.kyc_pending_state
    if state == "failed":
        return KycStatus("failed")
    if state in ("scan", "face"):
        return KycStatus(state, _expires_at(user)) if _live(user) else KycStatus("expired")
    return KycStatus("none")


def _decode_token(token: str) -> tuple[int, str, str]:
    try:
        user_id, nonce, identity_number = decrypt_str(token, aad=_TOKEN_AAD).split("|")
        return int(user_id), nonce, identity_number
    except (ValueError, TypeError, InvalidTag) as exc:
        raise conflict(key="account.kycScanExpired") from exc


async def _user_of_token(session: AsyncSession, token: str) -> tuple[User, str]:
    """The account and ID number a QR token names; a verified account is returned as is. 409
    kycScanExpired for a forged, voided (a newer QR code or a failure) or expired token."""
    user_id, nonce, identity_number = _decode_token(token)
    user = await session.get(User, user_id)
    if user is None or user.status == "deleted":
        raise conflict(key="account.kycScanExpired")
    if user.kyc_status == "verified":
        return user, identity_number
    pending = user.kyc_pending_nonce
    if pending is None or not secrets.compare_digest(pending, nonce) or not _live(user):
        raise conflict(key="account.kycScanExpired")
    return user, identity_number


async def scan_start(
    session: AsyncSession, *, token: str, meta_info: str, ip: str | None
) -> tuple[User, str]:
    """The phone starts face verification with its own MetaInfo. Returns the account and the
    provider page; reloading the phone page starts again within the attempt."""
    await check_rate_limit(f"kyc-scan-ip:{ip}", max_attempts=30, window_seconds=3600.0)
    user, identity_number = await _user_of_token(session, token)
    await _ensure_kyc_open(session, user)
    await check_rate_limit(f"real-name:{user.id}", max_attempts=5, window_seconds=3600.0)
    try:
        provider = await get_kyc_provider(session)
        started = await provider.start(
            KycSubject(
                user_id=user.id,
                full_name=user.kyc_pending_name or "",
                identity_number=identity_number,
                ip=ip,
            ),
            meta_info=meta_info,
            device="mobile",
            return_url=_web_url("/kyc/done"),
        )
    except KycSubjectInvalid as exc:
        _fail_pending(user)
        await session.commit()
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.kycIdentityInvalid") from exc
    except KycError as exc:
        raise _channel_error(user, exc) from exc
    user.kyc_pending_state = "face"
    user.kyc_pending_ref = started.ref
    user.kyc_pending_at = now_utc()
    await session.commit()
    logger.info("kyc_started", user_id=user.id, provider=provider.name)
    return user, started.url


async def _settle(session: AsyncSession, user: User, ref: str) -> KycOutcome:
    """Ask the provider about the face verification in progress and apply the answer."""
    try:
        provider = await get_kyc_provider(session)
        outcome = await provider.check(ref)
    except KycError as exc:
        raise _channel_error(user, exc) from exc
    if outcome.state == "pending":
        return outcome
    if outcome.state == "failed":
        _fail_pending(user)
        await session.commit()
        logger.info("kyc_failed", user_id=user.id, provider=provider.name, detail=outcome.detail)
        return outcome
    digest = user.kyc_pending_identity_hmac
    if digest is not None:
        try:
            await ensure_identity_capacity(session, user, [digest])
        except AppError:
            _fail_pending(user)
            await session.commit()
            raise
    user.kyc_name = user.kyc_pending_name
    user.kyc_identity_masked = user.kyc_pending_identity_masked
    user.kyc_identity_hmac = digest
    user.kyc_provider = provider.name
    user.kyc_ref = ref
    user.kyc_verified_at = now_utc()
    user.kyc_status = "verified"
    clear_kyc_pending(user)
    await session.commit()
    logger.info("kyc_verified", user_id=user.id, provider=provider.name)
    return outcome


async def scan_finish(
    session: AsyncSession, *, token: str, ip: str | None
) -> tuple[User, KycOutcome]:
    """The phone is back from the provider page: settle the attempt (passed / failed / pending)."""
    await check_rate_limit(f"kyc-scan-ip:{ip}", max_attempts=30, window_seconds=3600.0)
    user, _ = await _user_of_token(session, token)
    if user.kyc_status == "verified":
        return user, KycOutcome("passed")
    ref = user.kyc_pending_ref
    if user.kyc_pending_state != "face" or ref is None:
        return user, KycOutcome("pending")
    return user, await _settle(session, user, ref)


async def finish_kyc(session: AsyncSession, user: User) -> User:
    """The console confirms with the provider ("done on the phone"). Passed → verified; failed →
    400; not finished or the QR not scanned yet → 409 realNameIncomplete; nothing live → 409
    realNameNotStarted. An already verified account is returned unchanged."""
    if user.kyc_status == "verified":
        return user
    await _ensure_kyc_open(session, user)
    if not _live(user):
        raise conflict(key="account.realNameNotStarted")
    ref = user.kyc_pending_ref
    if user.kyc_pending_state != "face" or ref is None:
        raise conflict(key="account.realNameIncomplete")
    outcome = await _settle(session, user, ref)
    if outcome.state == "pending":
        raise conflict(key="account.realNameIncomplete")
    if outcome.state == "failed":
        raise AppError(ErrorCode.REAL_NAME_MISMATCH, key="account.realNameFailed")
    return user
