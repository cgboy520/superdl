import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import status
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compliance import current_profile
from app.core.config import get_settings
from app.core.crypto import hash_kyc_identity_candidates
from app.core.errors import AppError, ErrorCode, conflict, not_found, unauthorized
from app.core.handles import USERNAME_RE, Handle, mask_handle, ratelimit_key
from app.core.locale import DEFAULT_LOCALE, Locale
from app.core.logging import get_logger
from app.core.loginguard import LoginBucket, login_attempt, login_failed, login_succeeded
from app.core.metrics import LOGIN_FAILED_TOTAL, USER_SIGNUP_TOTAL
from app.core.pagination import RawPage, clamp_limit, decode_cursor_int, slice_page
from app.core.platform_config import get_runtime_config
from app.core.ratelimit import check_rate_limit, clear_rate_limit, read_hits
from app.core.regions import cn
from app.core.security import (
    create_token,
    decode_token,
    dummy_password_hash,
    hash_password,
    verify_password,
)
from app.core.servercopy import copy as server_copy
from app.core.sqlutil import like_escape
from app.core.timeutil import ensure_utc, local_day_range, now_utc
from app.modules.account import verification
from app.modules.account.kyc import (
    KycDevice,
    KycError,
    KycSubject,
    KycSubjectInvalid,
    get_kyc_provider,
    mask_id_name,
    mask_identity,
)
from app.modules.account.models import (
    SshKey,
    UsedRefreshToken,
    User,
    UserQuotaOverride,
)
from app.modules.account.schemas import TokenPair, UserOut
from app.modules.legal import service as legal_service

logger = get_logger(__name__)
_USERNAME = re.compile(USERNAME_RE)

REFRESH_REPLAY_GRACE_SECONDS = 10.0


def _issue_tokens(
    user: User,
    *,
    refresh_jti: str | None = None,
    access_jti: str | None = None,
    iat: datetime | None = None,
) -> TokenPair:
    """Issue a token pair; an explicit jti/iat rebuilds the rotation result within the refresh grace
    window."""
    extra = {"ver": user.token_version}
    return TokenPair(
        access_token=create_token(
            str(user.id), "user", token_type="access", extra=extra, jti=access_jti, iat=iat
        ),
        refresh_token=create_token(
            str(user.id), "user", token_type="refresh", extra=extra, jti=refresh_jti, iat=iat
        ),
        user=UserOut.model_validate(user),
    )


def _require_contact(handle: Handle) -> None:
    """Codes travel by email or SMS: a tenant username has neither channel (its tenant's admins
    reset the password)."""
    if handle.kind == "username":
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.usernameNoCode")


async def send_verification_code(
    session: AsyncSession,
    handle: Handle,
    purpose: verification.CodePurpose,
    *,
    client_ip: str | None = None,
    captcha_token: str | None = None,
    locale: Locale = DEFAULT_LOCALE,
) -> None:
    _require_contact(handle)
    await verification.send_code(
        session, handle, purpose, client_ip=client_ip, captcha_token=captcha_token, locale=locale
    )


async def _user_by_handle(
    session: AsyncSession, handle: Handle, *, for_update: bool = False
) -> User | None:
    columns = {"email": User.email, "phone": User.phone, "username": User.username}
    stmt = select(User).where(columns[handle.kind] == handle.value)
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


def _check_phone_policy(phone: str | None) -> None:
    """Compliance profile: phone required / restricted to the profile's dial codes."""
    profile = current_profile()
    if phone is None:
        if profile.phone_required:
            raise AppError(ErrorCode.VALIDATION_ERROR, key="account.phoneRequired")
        return
    codes = profile.phone_dial_codes
    if codes and not any(phone.startswith(f"+{c}") for c in codes):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="account.phoneRegionNotAllowed",
            params={"codes": ", ".join(f"+{c}" for c in codes)},
        )


def _register_handles(
    email: str | None, email_code: str | None, phone: str | None, phone_code: str | None
) -> list[tuple[Handle, str, str]]:
    """(handle, code, taken-error key) of each handle given at sign-up, primary first. The
    profile's primary handle must be among them, the phone must satisfy the profile, and every
    handle carries a code."""
    profile = current_profile()
    if profile.primary_handle == "email" and email is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.emailRequired")
    _check_phone_policy(phone)
    handles: list[tuple[Handle, str, str]] = []
    if phone:
        handles.append((Handle("phone", phone), phone_code or "", "account.phoneTaken"))
    if email:
        handles.append((Handle("email", email), email_code or "", "account.emailTaken"))
    if profile.primary_handle == "email":
        handles.reverse()
    if any(not code for _, code, _ in handles):
        raise AppError(ErrorCode.CODE_INVALID, key="account.codeInvalid")
    return handles


async def register(
    session: AsyncSession,
    *,
    email: str | None = None,
    email_code: str | None = None,
    phone: str | None = None,
    phone_code: str | None = None,
    password: str | None = None,
    accept_terms: bool = False,
    client_ip: str | None = None,
) -> TokenPair:
    """Sign up with the compliance profile's primary handle (email, or phone under `cn`); the
    other handle is bound at sign-up only when given, and each handle is verified with its own
    code."""
    if not accept_terms:
        raise AppError(ErrorCode.TERMS_NOT_ACCEPTED, key="account.termsNotAccepted")
    handles = _register_handles(email, email_code, phone, phone_code)
    await check_rate_limit(
        f"user-register:{client_ip or '-'}:{ratelimit_key(handles[0][0].value)}",
        max_attempts=5,
        window_seconds=300.0,
    )
    for handle, code, _ in handles:
        await verification.consume_code(session, handle, code, "register")
    for handle, _, key in handles:
        if await _user_by_handle(session, handle) is not None:
            logger.warning(
                "user_register_failed",
                account=mask_handle(handle.value),
                ip=client_ip,
                reason="handle_taken",
            )
            raise AppError(ErrorCode.HANDLE_TAKEN, key=key)
    user = User(
        email=email,
        email_verified_at=now_utc() if email else None,
        phone=phone,
        password_hash=await hash_password(password) if password else None,
    )
    session.add(user)
    await session.flush()
    await legal_service.record_registration_consents(session, user.id, client_ip)
    await session.commit()
    await session.refresh(user)
    USER_SIGNUP_TOTAL.inc()
    logger.info("user_registered", user_id=user.id)
    return _issue_tokens(user)


LOGIN_IP_MAX, LOGIN_IP_WINDOW = 60, 3600.0
LOGIN_PAIR_MAX, LOGIN_PAIR_WINDOW = 5, 300.0
LOGIN_ACCT_MAX, LOGIN_ACCT_WINDOW = 10, 900.0
LOGIN_ACCT_DAILY_MAX, LOGIN_ACCT_DAILY_WINDOW = 30, 86400.0


def _acct_bucket_key(handle_key: str) -> str:
    return f"user-login-acct:{handle_key}"


def _login_buckets(handle_key: str, client_ip: str | None) -> list[LoginBucket]:
    ip = client_ip or "-"
    return [
        LoginBucket(f"user-login-ip:{ip}", LOGIN_IP_MAX, LOGIN_IP_WINDOW),
        LoginBucket(
            f"user-login:{ip}:{handle_key}",
            LOGIN_PAIR_MAX,
            LOGIN_PAIR_WINDOW,
            clear_on_success=True,
        ),
        LoginBucket(_acct_bucket_key(handle_key), LOGIN_ACCT_MAX, LOGIN_ACCT_WINDOW),
        LoginBucket(
            f"user-login-acct-daily:{handle_key}", LOGIN_ACCT_DAILY_MAX, LOGIN_ACCT_DAILY_WINDOW
        ),
    ]


class _LoginFailed(AppError):
    """Wrong credentials ("not registered" and "wrong credential" are indistinguishable outside);
    registered goes to the log only."""

    def __init__(self, *, registered: bool) -> None:
        super().__init__(ErrorCode.LOGIN_FAILED, key="account.loginFailed")
        self.registered = registered


async def _verify_credentials(
    session: AsyncSession, handle: Handle, *, code: str | None, password: str | None
) -> User:
    """A code wins over a password; invalid credentials and unknown accounts both raise
    _LoginFailed (indistinguishable to the caller)."""
    user = await _user_by_handle(session, handle)
    if code is not None:
        _require_contact(handle)
        try:
            await verification.consume_code(session, handle, code, "login")
        except AppError as exc:
            raise _LoginFailed(registered=user is not None) from exc
        if user is None:
            raise _LoginFailed(registered=False)
        await session.commit()
        return user
    if password is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.credentialRequired")
    await session.commit()
    stored = (
        user.password_hash if (user is not None and user.password_hash) else dummy_password_hash()
    )
    password_ok = await verify_password(password, stored)
    if user is None or user.password_hash is None or not password_ok:
        raise _LoginFailed(registered=user is not None)
    return user


async def _notify_login_anomaly(session: AsyncSession, user: User) -> None:
    """After a successful login, notify about the account's failures within the 15-minute window,
    then reset that bucket."""
    key = _acct_bucket_key(ratelimit_key(user.primary_handle))
    acct_hits = await read_hits(key, window_seconds=LOGIN_ACCT_WINDOW)
    if acct_hits > 0:
        from app.modules.notify import service as notify_service  # noqa: PLC0415

        await notify_service.notify(
            session,
            user.id,
            type_="account",
            title=server_copy("account.login_anomaly.title"),
            content=server_copy("account.login_anomaly.content", hits=acct_hits),
            severity="warning",
            dedup_key=f"login-anomaly:{user.id}:{now_utc():%Y%m%d}",
        )
        await session.commit()
    await clear_rate_limit(key)


async def login(
    session: AsyncSession,
    handle: Handle,
    code: str | None,
    password: str | None,
    *,
    client_ip: str | None = None,
) -> TokenPair:
    """Password or code login. The password path counts the four buckets before bcrypt and then
    decides; failures leave a trace;
    success refunds the pre-count, resets the pair bucket and checks for anomalies. The code path
    counts only after a failure."""
    buckets = _login_buckets(ratelimit_key(handle.value), client_ip)
    precounted = password is not None
    if precounted:
        await login_attempt(buckets)
    try:
        user = await _verify_credentials(session, handle, code=code, password=password)
    except _LoginFailed as exc:
        await login_failed(buckets, precounted=precounted)
        LOGIN_FAILED_TOTAL.labels(actor_type="user").inc()
        logger.warning(
            "user_login_failed",
            account=mask_handle(handle.value),
            ip=client_ip,
            via="code" if code is not None else "password",
            registered=exc.registered,
        )
        raise
    await login_succeeded(buckets, precounted=precounted)
    if password is not None:
        await _notify_login_anomaly(session, user)
    if user.status == "frozen":
        raise AppError(
            ErrorCode.USER_FROZEN, key="account.userFrozen", http_status=status.HTTP_403_FORBIDDEN
        )
    if user.login_disabled:
        raise AppError(
            ErrorCode.USER_FROZEN,
            key="account.loginDisabled",
            http_status=status.HTTP_403_FORBIDDEN,
        )
    return _issue_tokens(user)


async def reset_password(
    session: AsyncSession,
    handle: Handle,
    code: str,
    new_password: str,
    *,
    client_ip: str | None = None,
) -> TokenPair:
    """Set a new password with a verification code (first set, change and recovery share this
    path). The code is checked before the account row is locked; success bumps token_version,
    revoking every other session, and issues a fresh token pair."""
    _require_contact(handle)
    await check_rate_limit(
        f"password-reset:{client_ip or '-'}:{ratelimit_key(handle.value)}",
        max_attempts=5,
        window_seconds=300.0,
    )
    await verification.consume_code(session, handle, code, "reset_password")
    user = await _user_by_handle(session, handle, for_update=True)
    if user is None:
        logger.warning(
            "password_reset_failed",
            account=mask_handle(handle.value),
            ip=client_ip,
            reason="no_such_user",
        )
        raise AppError(ErrorCode.LOGIN_FAILED, key="account.loginFailed")
    if user.status == "frozen":
        raise AppError(
            ErrorCode.USER_FROZEN, key="account.userFrozen", http_status=status.HTTP_403_FORBIDDEN
        )
    user.password_hash = await hash_password(new_password)
    user.password_change_required = False
    user.token_version += 1
    await session.commit()
    await session.refresh(user)
    logger.info("password_reset", user_id=user.id)
    return _issue_tokens(user)


async def change_password(
    session: AsyncSession, user: User, current_password: str, new_password: str
) -> TokenPair:
    """Signed-in change with the current password (the only way for a tenant username, which
    has no code channel). Bumps token_version (other sessions end) and issues a fresh pair."""
    await check_rate_limit(f"password-change:{user.id}", max_attempts=10, window_seconds=3600.0)
    locked = await session.get(User, user.id, with_for_update=True)
    assert locked is not None
    stored = locked.password_hash or dummy_password_hash()
    if locked.password_hash is None or not await verify_password(current_password, stored):
        await session.rollback()
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.currentPasswordWrong")
    locked.password_hash = await hash_password(new_password)
    locked.password_change_required = False
    locked.token_version += 1
    await session.commit()
    await session.refresh(locked)
    logger.info("password_changed", user_id=locked.id)
    return _issue_tokens(locked)


async def create_managed_user(
    session: AsyncSession, *, username: str, password_hash: str, org_id: int
) -> User:
    """An account created by a tenant admin: signs in with its username, must set its own password
    at first sign-in, skips identity verification; no commit (the caller owns the transaction and
    turns a username collision into a conflict)."""
    user = User(
        username=username,
        managed_org_id=org_id,
        password_hash=password_hash,
        password_change_required=True,
    )
    session.add(user)
    await session.flush()
    return user


async def set_managed_password(user: User, password: str) -> None:
    """Tenant admin reset: new password, every session ends, the user picks a new one at next
    sign-in. No commit."""
    user.password_hash = await hash_password(password)
    user.password_change_required = True
    user.token_version += 1


def set_login_disabled(user: User, disabled: bool) -> None:
    """Tenant admin switch; disabling ends every session at once. No commit."""
    if disabled and not user.login_disabled:
        user.token_version += 1
    user.login_disabled = disabled


def scrub_deleted_account(user: User) -> None:
    """Mark the account deleted: clear every handle and the KYC name / masked identity, end every
    session; the identity digest and bills are kept. No commit."""
    user.email = None
    user.email_verified_at = None
    user.phone = None
    user.username = None
    user.kyc_name = None
    user.kyc_identity_masked = None
    user.kyc_provider = None
    user.kyc_ref = None
    user.kyc_verified_at = None
    user.kyc_status = "unverified"
    clear_kyc_pending(user)
    user.token_version += 1
    user.status = "deleted"


async def request_handle_code(
    session: AsyncSession,
    user: User,
    handle: Handle,
    *,
    client_ip: str | None = None,
    locale: Locale = DEFAULT_LOCALE,
) -> None:
    """Code for binding / replacing a handle on a signed-in account (no CAPTCHA); a phone must
    satisfy the compliance profile's dial-code rule."""
    _require_contact(handle)
    if handle.kind == "phone":
        _check_phone_policy(handle.value)
    logger.info("handle_code_requested", user_id=user.id, kind=handle.kind)
    await verification.send_code(
        session,
        handle,
        "bind_handle",
        client_ip=client_ip,
        locale=locale,
        require_captcha=False,
    )


async def confirm_handle(session: AsyncSession, user: User, handle: Handle, code: str) -> User:
    """Consume the bind code, then set the handle if no other account owns it (409 otherwise)."""
    _require_contact(handle)
    await verification.consume_code(session, handle, code, "bind_handle")
    owner = await _user_by_handle(session, handle)
    if owner is not None and owner.id != user.id:
        await session.commit()
        raise conflict(key="account.handleTaken")
    locked = await session.get(User, user.id, with_for_update=True)
    assert locked is not None
    if handle.kind == "email":
        locked.email = handle.value
        locked.email_verified_at = now_utc()
    else:
        locked.phone = handle.value
    await session.commit()
    await session.refresh(locked)
    logger.info("handle_bound", user_id=user.id, kind=handle.kind)
    return locked


async def remove_phone(session: AsyncSession, user: User) -> User:
    """Unbind the phone; refused when the profile requires one or when no email is bound."""
    if current_profile().phone_required:
        raise conflict(key="account.phoneRequiredByProfile")
    locked = await session.get(User, user.id, with_for_update=True)
    assert locked is not None
    if not locked.email:
        raise conflict(key="account.emailRequiredFirst")
    locked.phone = None
    await session.commit()
    await session.refresh(locked)
    logger.info("phone_removed", user_id=user.id)
    return locked


async def refresh_tokens(session: AsyncSession, refresh_token: str) -> TokenPair:
    """Rotate the refresh token under the user row lock; a missing or mismatching version is
    rejected.

    A replay within the grace window returns the recorded token pair, re-issued when the record is
    missing; a replay after logout is rejected.
    Any other replay bumps token_version, commits and revokes every session.
    """
    payload = decode_token(refresh_token, "user", expected_type="refresh")
    user = await session.get(User, int(payload["sub"]), with_for_update=True)
    if user is None or user.status == "frozen":
        raise unauthorized()
    if user.status == "deleted":
        raise unauthorized(key="account.accountDeleted")
    if payload.get("ver") != user.token_version:
        raise unauthorized()
    jti = str(payload.get("jti", ""))
    inserted = (
        await session.execute(
            pg_insert(UsedRefreshToken)
            .values(
                jti=jti,
                expires_at=datetime.fromtimestamp(payload["exp"], tz=UTC),
                consumed_via="refresh",
            )
            .on_conflict_do_nothing(index_elements=["jti"])
            .returning(UsedRefreshToken.jti)
        )
    ).scalar_one_or_none()
    if inserted is None:
        used = await session.get(UsedRefreshToken, jti)
        if used is not None and used.used_at > now_utc() - timedelta(
            seconds=REFRESH_REPLAY_GRACE_SECONDS
        ):
            if used.consumed_via == "logout":
                logger.warning("logout_consumed_token_replayed", user_id=user.id)
                raise unauthorized()
            if used.consumed_via == "refresh":
                if used.replaced_refresh_jti is not None and used.replaced_iat is not None:
                    return _issue_tokens(
                        user,
                        refresh_jti=used.replaced_refresh_jti,
                        access_jti=used.replaced_access_jti,
                        iat=ensure_utc(used.replaced_iat),
                    )
                return _issue_tokens(user)
        user.token_version += 1
        await session.commit()
        logger.warning("refresh_token_replayed", user_id=user.id)
        raise unauthorized()
    new_refresh_jti = secrets.token_hex(16)
    new_access_jti = secrets.token_hex(16)
    issued_at = now_utc()
    consumed = await session.get(UsedRefreshToken, jti)
    assert consumed is not None
    consumed.replaced_refresh_jti = new_refresh_jti
    consumed.replaced_access_jti = new_access_jti
    consumed.replaced_iat = issued_at
    await session.commit()
    return _issue_tokens(
        user, refresh_jti=new_refresh_jti, access_jti=new_access_jti, iat=issued_at
    )


async def logout(session: AsyncSession, refresh_token: str) -> None:
    """Record the refresh token as logged out and commit; invalid, expired or already logged out
    returns silently.

    Immediate revocation of issued access tokens is done by logout_all.
    """
    try:
        payload = decode_token(refresh_token, "user", expected_type="refresh")
    except AppError:
        return
    user_id = int(payload["sub"])
    if await session.get(User, user_id) is None:
        return
    await session.execute(
        pg_insert(UsedRefreshToken)
        .values(
            jti=str(payload.get("jti", "")),
            expires_at=datetime.fromtimestamp(payload["exp"], tz=UTC),
            consumed_via="logout",
        )
        .on_conflict_do_nothing(index_elements=["jti"])
    )
    await session.commit()


async def logout_all(session: AsyncSession, user_id: int) -> None:
    """Bump token_version under the user row lock and commit, revoking every access/refresh
    token."""
    user = await session.get(User, user_id, with_for_update=True)
    if user is None:
        raise not_found()
    user.token_version += 1
    await session.commit()


async def get_user(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise not_found()
    return user


#: How long a started face verification can be confirmed (the provider page lives 30 minutes).
KYC_PENDING_TTL = timedelta(minutes=35)


def clear_kyc_pending(user: User) -> None:
    user.kyc_pending_ref = None
    user.kyc_pending_name = None
    user.kyc_pending_identity_masked = None
    user.kyc_pending_identity_hmac = None
    user.kyc_pending_at = None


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


def _kyc_channel_error(user: User, exc: KycError) -> AppError:
    logger.error("kyc_channel_error", user_id=user.id, error=str(exc))
    return AppError(
        ErrorCode.REAL_NAME_CHANNEL_ERROR,
        key="account.realNameChannelError",
        http_status=status.HTTP_502_BAD_GATEWAY,
    )


async def start_kyc(
    session: AsyncSession,
    user: User,
    *,
    full_name: str,
    identity_number: str,
    meta_info: str,
    device: KycDevice,
    ip: str | None,
) -> str:
    """Start face verification: validates the PRC ID number and the per-identity cap, asks the
    provider for its page and keeps the attempt on the account (masked identity and digest only).
    Returns the page URL the browser opens; the browser comes back to `/settings/kyc`."""
    await _ensure_kyc_open(session, user)
    if not cn.validate_id_number(identity_number):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.kycIdentityInvalid")
    identity_number = identity_number.strip().upper()
    full_name = full_name.strip()
    await check_rate_limit(f"real-name:{user.id}", max_attempts=5, window_seconds=3600.0)
    digest_candidates = hash_kyc_identity_candidates(identity_number)
    await _ensure_identity_capacity(session, user, digest_candidates)
    return_url = f"{get_settings().web_base_url.rstrip('/')}/settings/kyc"
    try:
        provider = await get_kyc_provider(session)
        started = await provider.start(
            KycSubject(
                user_id=user.id, full_name=full_name, identity_number=identity_number, ip=ip
            ),
            meta_info=meta_info,
            device=device,
            return_url=return_url,
        )
    except KycSubjectInvalid as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.kycIdentityInvalid") from exc
    except KycError as exc:
        raise _kyc_channel_error(user, exc) from exc
    user.kyc_pending_ref = started.ref
    user.kyc_pending_name = full_name
    user.kyc_pending_identity_masked = mask_identity(identity_number)
    user.kyc_pending_identity_hmac = digest_candidates[0]
    user.kyc_pending_at = now_utc()
    await session.commit()
    logger.info("kyc_started", user_id=user.id, provider=provider.name)
    return started.url


async def finish_kyc(session: AsyncSession, user: User) -> User:
    """Confirm the started face verification with the provider. Passed → the account is verified;
    failed → the attempt is dropped (400); not finished → 409 and the attempt is kept. An already
    verified account is returned unchanged."""
    if user.kyc_status == "verified":
        return user
    await _ensure_kyc_open(session, user)
    ref, started_at = user.kyc_pending_ref, user.kyc_pending_at
    if ref is None or started_at is None or ensure_utc(started_at) < now_utc() - KYC_PENDING_TTL:
        if ref is not None:
            clear_kyc_pending(user)
            await session.commit()
        raise conflict(key="account.realNameNotStarted")
    try:
        provider = await get_kyc_provider(session)
        outcome = await provider.check(ref)
    except KycError as exc:
        raise _kyc_channel_error(user, exc) from exc
    if outcome.state == "pending":
        raise conflict(key="account.realNameIncomplete")
    if outcome.state == "failed":
        clear_kyc_pending(user)
        await session.commit()
        logger.info("kyc_failed", user_id=user.id, provider=provider.name, detail=outcome.detail)
        raise AppError(ErrorCode.REAL_NAME_MISMATCH, key="account.realNameFailed")
    digest = user.kyc_pending_identity_hmac
    if digest is not None:
        await _ensure_identity_capacity(session, user, [digest])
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
    return user


async def _ensure_identity_capacity(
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


#: kyc_provider of an identity an operator recorded by hand.
KYC_PROVIDER_MANUAL = "manual"


def kyc_admin_view(user: User) -> dict[str, Any]:
    """Identity state for the admin console: name and number masked."""
    return {
        "kyc_status": user.kyc_status,
        "kyc_name": mask_id_name(user.kyc_name) if user.kyc_name else None,
        "kyc_identity_masked": user.kyc_identity_masked,
        "kyc_provider": user.kyc_provider,
        "kyc_verified_at": user.kyc_verified_at.isoformat() if user.kyc_verified_at else None,
    }


def kyc_audit_view(user: User) -> dict[str, Any]:
    """Identity state for an audit row: status, masked name, masked identity, provider — never
    plaintext."""
    return {
        "status": user.kyc_status,
        "name": mask_id_name(user.kyc_name) if user.kyc_name else None,
        "identity": user.kyc_identity_masked,
        "provider": user.kyc_provider,
    }


async def _kyc_editable_user(session: AsyncSession, user_id: int) -> User:
    """The account an operator may edit the identity of: the deployment has an identity form and
    the account is not deleted."""
    if current_profile().kyc_form is None:
        raise conflict(key="account.kycNotAvailable")
    user = await get_user(session, user_id)
    if user.status == "deleted":
        raise conflict(key="account.accountDeleted")
    return user


async def admin_set_kyc(
    session: AsyncSession, user_id: int, *, full_name: str, identity_number: str, admin_id: int
) -> User:
    """An operator records the identity as verified, without the provider and whether or not
    verification is switched on. The form validation and the per-identity account limit of
    start_kyc apply; only the masked identity and its digest are stored. No commit."""
    user = await _kyc_editable_user(session, user_id)
    if not cn.validate_id_number(identity_number):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="account.kycIdentityInvalid")
    identity_number = identity_number.strip().upper()
    digest_candidates = hash_kyc_identity_candidates(identity_number)
    await _ensure_identity_capacity(session, user, digest_candidates)
    user.kyc_name = full_name.strip()
    user.kyc_identity_masked = mask_identity(identity_number)
    user.kyc_identity_hmac = digest_candidates[0]
    user.kyc_provider = KYC_PROVIDER_MANUAL
    user.kyc_ref = f"admin:{admin_id}"
    user.kyc_verified_at = now_utc()
    user.kyc_status = "verified"
    clear_kyc_pending(user)
    await session.flush()
    logger.info("kyc_set_by_admin", user_id=user.id, admin_id=admin_id)
    return user


async def admin_clear_kyc(session: AsyncSession, user_id: int, *, admin_id: int) -> User:
    """An operator withdraws the verification: the identity fields and the digest are cleared,
    which frees the identity's account slot. No commit."""
    user = await _kyc_editable_user(session, user_id)
    if user.kyc_status != "verified":
        raise conflict(key="account.kycNotVerified")
    user.kyc_name = None
    user.kyc_identity_masked = None
    user.kyc_identity_hmac = None
    user.kyc_provider = None
    user.kyc_ref = None
    user.kyc_verified_at = None
    user.kyc_status = "unverified"
    await session.flush()
    logger.info("kyc_cleared_by_admin", user_id=user.id, admin_id=admin_id)
    return user


async def set_warn_threshold(session: AsyncSession, user: User, hours: int) -> User:
    user.low_balance_warn_hours = hours
    await session.commit()
    return user


async def ssh_keys_by_ids(session: AsyncSession, user_id: int, ids: list[int]) -> list[SshKey]:
    """The user's public keys within the given id set, by id ascending."""
    if not ids:
        return []
    return list(
        (
            await session.execute(
                select(SshKey)
                .where(SshKey.user_id == user_id, SshKey.id.in_(ids))
                .order_by(SshKey.id)
            )
        ).scalars()
    )


async def is_active_user(session: AsyncSession, user_id: int) -> bool:
    """Ownership check: user_id exists and is active."""
    status = await session.scalar(select(User.status).where(User.id == user_id))
    return status == "active"


async def user_statuses(session: AsyncSession, user_ids: Iterable[int]) -> dict[int, str]:
    """user_id → status; unknown ids are absent."""
    ids = list(user_ids)
    if not ids:
        return {}
    rows = await session.execute(select(User.id, User.status).where(User.id.in_(ids)))
    return dict(rows.all())


@dataclass(frozen=True)
class AccountProfile:
    """What a tenant's member list shows about an account."""

    contact: str | None
    username: str | None
    managed_org_id: int | None
    login_disabled: bool
    status: str


async def profiles_by_user(
    session: AsyncSession, user_ids: Iterable[int]
) -> dict[int, AccountProfile]:
    """user_id → profile; unknown ids are absent."""
    ids = list(user_ids)
    if not ids:
        return {}
    rows = await session.execute(
        select(
            User.id,
            _contact_column(),
            User.username,
            User.managed_org_id,
            User.login_disabled,
            User.status,
        ).where(User.id.in_(ids))
    )
    return {r[0]: AccountProfile(*r[1:]) for r in rows.all()}


async def managed_account_count(session: AsyncSession, org_id: int) -> int:
    """Accounts a tenant created that are not deleted."""
    return int(
        await session.scalar(
            select(func.count())
            .select_from(User)
            .where(User.managed_org_id == org_id, User.status != "deleted")
        )
        or 0
    )


async def lock_user(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None:
        raise not_found(key="account.userNotFound")
    return user


async def username_taken(session: AsyncSession, usernames: Iterable[str]) -> list[str]:
    names = list(usernames)
    if not names:
        return []
    rows = await session.scalars(select(User.username).where(User.username.in_(names)))
    return sorted(n for n in rows.all() if n)


def _contact_column() -> ColumnElement[str | None]:
    """The handle shown for an account: its email, else its phone (accounts without an email)."""
    return func.coalesce(User.email, User.phone)


async def contacts_by_user(session: AsyncSession, user_ids: Iterable[int]) -> dict[int, str | None]:
    """user_id → email or phone (None for tenant-created or anonymised accounts); unknown ids are
    absent."""
    ids = list(user_ids)
    if not ids:
        return {}
    rows = await session.execute(select(User.id, _contact_column()).where(User.id.in_(ids)))
    return {r[0]: r[1] for r in rows.all()}


async def active_user_id_by_contact(session: AsyncSession, contact: str) -> int | None:
    """The active account that owns `contact` (a normalised email or E.164 phone), else None; an
    email counts only once verified."""
    owns = (
        and_(User.email == contact, User.email_verified_at.is_not(None))
        if "@" in contact
        else User.phone == contact
    )
    return await session.scalar(select(User.id).where(owns, User.status == "active"))


async def require_real_name_if_required(session: AsyncSession, user: User, *, key: str) -> None:
    """With real_name_required_for_recharge=true, unverified users get 403 — only when the
    compliance profile offers a KYC form (no form, no gate). Accounts created by a tenant admin
    are vouched for by their tenant and never gated."""
    if user.managed_org_id is not None:
        return
    cfg = await get_runtime_config(session)
    if (
        cfg.real_name_required_for_recharge
        and current_profile().kyc_form is not None
        and user.kyc_status != "verified"
    ):
        raise AppError(ErrorCode.REAL_NAME_REQUIRED, key=key, http_status=403)


async def get_warn_thresholds(session: AsyncSession, user_ids: list[int]) -> dict[int, int]:
    """user_id → low-balance warning threshold in hours."""
    if not user_ids:
        return {}
    rows = (
        await session.execute(
            select(User.id, User.low_balance_warn_hours).where(User.id.in_(user_ids))
        )
    ).all()
    return dict(rows)


async def list_active_user_ids(session: AsyncSession) -> list[int]:
    """Every active user id."""
    return list((await session.execute(select(User.id).where(User.status == "active"))).scalars())


async def signup_counts(session: AsyncSession, *, tz_offset_minutes: int = 0) -> dict[str, int]:
    """New sign-ups today / yesterday (local day boundary)."""
    day_start, _ = local_day_range(tz_offset_minutes)
    prev_day_start = day_start - timedelta(days=1)

    async def _count(start: datetime, end: datetime | None = None) -> int:
        stmt = select(func.count()).select_from(User).where(User.created_at >= start)
        if end is not None:
            stmt = stmt.where(User.created_at < end)
        return (await session.execute(stmt)).scalar_one()

    return {
        "today_signups": await _count(day_start),
        "yesterday_signups": await _count(prev_day_start, day_start),
    }


async def admin_list_users(
    session: AsyncSession,
    *,
    q: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
    order: str = "desc",
) -> RawPage[User]:
    """Users by id cursor; order='asc' ascending, otherwise descending.

    q (trimmed): containing `@` → exact email; starting with `+` → exact E.164 phone; digits →
    phone suffix; a tenant username (<code>.<name>) → that account or the email prefix; anything
    else → email prefix.
    """
    lim = clamp_limit(limit)
    ascending = order == "asc"
    stmt = select(User).order_by(User.id.asc() if ascending else User.id.desc()).limit(lim + 1)
    if status:
        stmt = stmt.where(User.status == status)
    q = (q or "").strip()
    if q:
        if "@" in q:
            stmt = stmt.where(User.email == q.lower())
        elif q.startswith("+"):
            stmt = stmt.where(User.phone == q)
        elif q.isdigit():
            stmt = stmt.where(User.phone.like(f"%{like_escape(q)}", escape="\\"))
        elif _USERNAME.fullmatch(q.lower()):
            stmt = stmt.where(
                or_(
                    User.username == q.lower(),
                    User.email.like(f"{like_escape(q.lower())}%", escape="\\"),
                )
            )
        else:
            stmt = stmt.where(User.email.like(f"{like_escape(q.lower())}%", escape="\\"))
    last_id = decode_cursor_int(cursor)
    if last_id is not None:
        stmt = stmt.where(User.id > last_id if ascending else User.id < last_id)
    rows = list((await session.execute(stmt)).scalars())
    page_items, next_cursor = slice_page(rows, lim, key=lambda r: r.id)
    return RawPage(items=page_items, next_cursor=next_cursor)


async def frozen_user_ids(session: AsyncSession) -> list[int]:
    """Every frozen tenant id."""
    return list((await session.execute(select(User.id).where(User.status == "frozen"))).scalars())


async def admin_set_user_status(session: AsyncSession, user_id: int, status_: str) -> User:
    """Touches the users table only; a deleted account is refused. No commit; the caller puts the
    "stop" into the same transaction."""
    user = await get_user(session, user_id)
    if user.status == "deleted":
        raise conflict(key="account.accountDeleted")
    user.status = status_
    if status_ == "frozen":
        user.token_version += 1
    await session.flush()
    return user


@dataclass(frozen=True)
class UserLimits:
    """Effective per-user quotas (instance count / total GPUs / data-disk count)."""

    max_instances: int
    max_gpus: int
    max_disks: int


async def get_user_limits(session: AsyncSession, user_id: int) -> UserLimits:
    """The user's override values item by item; non-overridden items use the platform runtime
    configuration."""
    policies = await get_runtime_config(session)
    override = await session.get(UserQuotaOverride, user_id)
    return UserLimits(
        max_instances=(
            override.max_instances
            if override is not None and override.max_instances is not None
            else policies.max_instances_per_user
        ),
        max_gpus=(
            override.max_gpus
            if override is not None and override.max_gpus is not None
            else policies.max_gpus_per_user
        ),
        max_disks=(
            override.max_disks
            if override is not None and override.max_disks is not None
            else policies.max_disks_per_user
        ),
    )


async def get_quota_override(session: AsyncSession, user_id: int) -> UserQuotaOverride | None:
    """Read the override row (None without an override). Unknown id → 404."""
    await get_user(session, user_id)
    return await session.get(UserQuotaOverride, user_id)


async def set_quota_override(
    session: AsyncSession,
    user_id: int,
    *,
    max_gpus: int | None,
    max_instances: int | None,
    max_disks: int | None,
    note: str,
    updated_by: int,
) -> UserQuotaOverride | None:
    """Write the override (upsert); all three None = clear the override. No commit, the caller
    commits together with the audit."""
    await get_user(session, user_id)
    row = await session.get(UserQuotaOverride, user_id)
    if max_gpus is None and max_instances is None and max_disks is None:
        if row is not None:
            await session.delete(row)
            await session.flush()
        return None
    if row is None:
        row = UserQuotaOverride(user_id=user_id, note=note, updated_by=updated_by)
        session.add(row)
    row.max_gpus = max_gpus
    row.max_instances = max_instances
    row.max_disks = max_disks
    row.note = note
    row.updated_by = updated_by
    await session.flush()
    return row


def realname_view(user: User, *, masked: bool) -> tuple[str, str | None]:
    """KYC status and name; masked=True masks the name, False returns it and the caller audits."""
    if not masked:
        return user.kyc_status, user.kyc_name
    return user.kyc_status, mask_id_name(user.kyc_name) if user.kyc_name else None
