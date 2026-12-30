"""Admin account CRUD + revocation gate."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.helpers import admin_headers, admin_login, complete_mfa_setup_with_secret

pytestmark = pytest.mark.usefixtures("fake")

STRONG = "s3cret-passw0rd"


async def _create_admin(sm: async_sessionmaker[AsyncSession], username: str) -> None:
    from app.modules.adminapi.auth_service import create_admin

    async with sm() as session:
        await create_admin(session, username, "pass1234", "admin")


_TOTP_SECRETS: dict[str, str] = {}


async def login_headers(client: AsyncClient, username: str, password: str) -> dict[str, str]:
    """Admin auth headers: first enrolment goes through the setup flow and records the secret,
    enrolled accounts go through second-factor verification."""
    import pyotp

    resp = await admin_login(client, username, password)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    if body["status"] == "mfa_setup":
        token, secret = await complete_mfa_setup_with_secret(client, body["ticket"])
        _TOTP_SECRETS[username] = secret
    else:
        import time

        verify = await client.post(
            "/api/admin/v1/auth/login/mfa",
            json={
                "ticket": body["ticket"],
                "code": pyotp.TOTP(_TOTP_SECRETS[username]).at(int(time.time()) + 30),
            },
        )
        assert verify.status_code == 200, verify.text
        token = verify.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _change_required(sm: async_sessionmaker[AsyncSession], admin_id: int) -> bool:
    from app.modules.adminapi.models import AdminUser

    async with sm() as session:
        admin = await session.get(AdminUser, admin_id)
        assert admin is not None
        return admin.password_change_required


class TestAdminAccounts:
    async def test_create_list_and_login(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        """The create endpoint returns neither password nor token_version; the created account can
        sign in."""
        h = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/admins",
            json={
                "username": "finance01",
                "password": STRONG,
                "role": "finance",
                "reason": "building the finance team",
            },
            headers=h,
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["role"] == "finance"
        assert "password" not in resp.json() and "token_version" not in resp.json()

        listing = (await client.get("/api/admin/v1/admins", headers=h)).json()
        assert {a["username"] for a in listing} == {"admin-user", "finance01"}

        assert (await admin_login(client, "finance01", STRONG)).status_code == 200

    async def test_a_given_password_opens_nothing_but_its_change(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        """Fails = an admin keeps working with a password somebody else knows, at the first sign-in
        or after a reset, or cannot get out of that state."""
        h = await admin_headers(sm, client)
        created = await client.post(
            "/api/admin/v1/admins",
            json={"username": "given01", "password": STRONG, "role": "admin"},
            headers=h,
        )
        target_id = created.json()["id"]
        first = await login_headers(client, "given01", STRONG)
        me = await client.get("/api/admin/v1/me", headers=first)
        assert me.status_code == 200 and me.json()["password_change_required"] is True
        for path in ("/api/admin/v1/admins", "/api/admin/v1/overview"):
            held = await client.get(path, headers=first)
            assert held.status_code == 403, path
            assert held.json()["message_key"] == "adminapi.passwordChangeRequired"

        chosen = "my-0wn-passw0rd"
        changed = await client.post(
            "/api/admin/v1/me/password",
            json={"current_password": STRONG, "new_password": chosen},
            headers=first,
        )
        assert changed.status_code == 204, changed.text
        assert await _change_required(sm, target_id) is False

        reset = await client.post(
            f"/api/admin/v1/admins/{target_id}/reset-password",
            json={"password": STRONG},
            headers=h,
        )
        assert reset.status_code == 200, reset.text
        assert await _change_required(sm, target_id) is True

        my_id = (await client.get("/api/admin/v1/me", headers=h)).json()["id"]
        own = await client.post(
            f"/api/admin/v1/admins/{my_id}/reset-password", json={"password": STRONG}, headers=h
        )
        assert own.status_code == 200, own.text
        assert await _change_required(sm, my_id) is False

    async def test_username_conflict_is_409_not_500(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        h = await admin_headers(sm, client)
        body = {"username": "dup01", "password": STRONG, "role": "ops", "reason": "x1"}
        assert (await client.post("/api/admin/v1/admins", json=body, headers=h)).status_code == 201
        again = await client.post("/api/admin/v1/admins", json=body, headers=h)
        assert again.status_code == 409
        assert again.json()["code"] == "CONFLICT"

    async def test_disable_revokes_token_immediately(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        h = await admin_headers(sm, client)
        created = await client.post(
            "/api/admin/v1/admins",
            json={"username": "ops01", "password": STRONG, "role": "ops", "reason": "onboarding"},
            headers=h,
        )
        target_id = created.json()["id"]
        h2 = await login_headers(client, "ops01", STRONG)
        assert (await client.get("/api/admin/v1/me", headers=h2)).status_code == 200

        resp = await client.patch(
            f"/api/admin/v1/admins/{target_id}",
            json={"status": "disabled", "reason": "left the company"},
            headers=h,
        )
        assert resp.status_code == 200, resp.text
        assert (await client.get("/api/admin/v1/me", headers=h2)).status_code == 401
        assert (await admin_login(client, "ops01", STRONG)).status_code == 403

    async def test_role_change_and_reset_password_bump_token_version(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        h = await admin_headers(sm, client)
        created = await client.post(
            "/api/admin/v1/admins",
            json={"username": "ops02", "password": STRONG, "role": "ops", "reason": "onboarding"},
            headers=h,
        )
        tid = created.json()["id"]
        h2 = await login_headers(client, "ops02", STRONG)

        await client.patch(
            f"/api/admin/v1/admins/{tid}",
            json={"role": "readonly", "reason": "role change"},
            headers=h,
        )
        assert (await client.get("/api/admin/v1/me", headers=h2)).status_code == 401

        h3 = await login_headers(client, "ops02", STRONG)
        assert (await client.get("/api/admin/v1/me", headers=h3)).status_code == 200
        resp = await client.post(
            f"/api/admin/v1/admins/{tid}/reset-password",
            json={"password": "n3w-passw0rd!", "reason": "suspected leak"},
            headers=h,
        )
        assert resp.status_code == 200, resp.text
        assert (await client.get("/api/admin/v1/me", headers=h3)).status_code == 401
        assert (await admin_login(client, "ops02", STRONG)).json()["code"] == "LOGIN_FAILED"
        assert (await admin_login(client, "ops02", "n3w-passw0rd!")).status_code == 200

    async def test_self_password_change_revokes_other_sessions(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        h = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/me/password",
            json={"current_password": "pass1234", "new_password": "an0ther-passw0rd"},
            headers=h,
        )
        assert resp.status_code == 204, resp.text
        assert (await client.get("/api/admin/v1/me", headers=h)).status_code == 401
        assert (await admin_login(client, "admin-user", "an0ther-passw0rd")).status_code == 200

    async def test_self_password_change_requires_current(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        h = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/me/password",
            json={"current_password": "wrong", "new_password": "an0ther-passw0rd"},
            headers=h,
        )
        assert resp.json()["code"] == "LOGIN_FAILED"

    async def test_cannot_disable_or_demote_yourself(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        """Self-deactivation / self-demotion are always 409; no "last admin" protection."""
        h = await admin_headers(sm, client)
        me = (await client.get("/api/admin/v1/me", headers=h)).json()
        for body in (
            {"status": "disabled", "reason": "slip"},
            {"role": "readonly", "reason": "demotion"},
        ):
            resp = await client.patch(f"/api/admin/v1/admins/{me['id']}", json=body, headers=h)
            assert resp.status_code == 409, body
            assert resp.json()["message_key"] == "adminapi.cannotChangeSelf"

    async def test_require_roles_no_arg_has_own_message(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession]
    ):
        """The rejection copy of require_roles() without arguments (admin only) has its own key."""
        h_ops = await admin_headers(sm, client, role="ops")
        resp = await client.get("/api/admin/v1/admins", headers=h_ops)
        assert resp.status_code == 403
        assert resp.json()["message_key"] == "adminapi.roleRequiredAdmin"
        resp = await client.post(
            "/api/admin/v1/adjustments",
            json={"user_id": 1, "amount": "1.00", "reason": "role gate check"},
            headers=h_ops,
        )
        assert resp.status_code == 403
        assert resp.json()["message_key"] == "adminapi.roleRequired"
        assert resp.json()["params"] == {"roles": "finance"}


class TestAdminLoginLockout:
    async def test_daily_account_bucket_never_locks_out_the_real_password(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession], monkeypatch
    ):
        """The daily account bucket counts only, never locks: after filling it the right password
        still signs in."""
        from app.modules.adminapi import auth_service

        monkeypatch.setattr(auth_service, "LOGIN_ACCT_DAILY_MAX_ATTEMPTS", 3)
        monkeypatch.setattr(auth_service, "LOGIN_IP_MAX_ATTEMPTS", 10_000)
        monkeypatch.setattr(auth_service, "LOGIN_MAX_ATTEMPTS", 10_000)
        monkeypatch.setattr(auth_service, "LOGIN_ACCT_MAX_ATTEMPTS", 10_000)
        await _create_admin(sm, "lockout-admin")

        for _ in range(4):
            resp = await client.post(
                "/api/admin/v1/auth/login",
                json={"username": "lockout-admin", "password": "wrong-password"},
            )
            assert resp.status_code in (400, 429), resp.text
        blocked = await client.post(
            "/api/admin/v1/auth/login",
            json={"username": "lockout-admin", "password": "wrong-password"},
        )
        assert blocked.status_code == 429
        ok = await admin_login(client, "lockout-admin")
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "mfa_setup"


class TestAdminPasswordByteLimit:
    """Multi-byte passwords are capped at 72 bytes in the request body (422, the same check as the
    user-side PasswordStr)."""

    async def test_create_admin_multibyte_password(self, client, sm):
        h = await admin_headers(sm, client)
        too_long = await client.post(
            "/api/admin/v1/admins",
            json={
                "username": "ops-cn",
                "password": "汉" * 25,  # cjk-ok
                "role": "ops",
                "reason": "onboarding",
            },  # cjk-ok
            headers=h,
        )
        assert too_long.status_code == 422
        assert too_long.json()["code"] == "VALIDATION_ERROR"
        ok = await client.post(
            "/api/admin/v1/admins",
            json={
                "username": "ops-cn2",
                "password": "汉" * 24,  # cjk-ok
                "role": "ops",
                "reason": "onboarding",
            },  # cjk-ok
            headers=h,
        )
        assert ok.status_code == 201, ok.text
        assert (await admin_login(client, "ops-cn2", "汉" * 24)).status_code == 200  # cjk-ok

    async def test_reset_password_multibyte_limit(self, client, sm):
        h = await admin_headers(sm, client)
        me = (await client.get("/api/admin/v1/me", headers=h)).json()
        resp = await client.post(
            f"/api/admin/v1/admins/{me['id']}/reset-password",
            json={"password": "汉" * 25, "reason": "rotation"},  # cjk-ok
            headers=h,
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "VALIDATION_ERROR"

    async def test_self_password_change_multibyte_limit(self, client, sm):
        h = await admin_headers(sm, client)
        resp = await client.post(
            "/api/admin/v1/me/password",
            json={"current_password": "pass1234", "new_password": "汉" * 25},  # cjk-ok
            headers=h,
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "VALIDATION_ERROR"
