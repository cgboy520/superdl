"""An operator records or withdraws a user's identity verification by hand."""

import json

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.audit import AuditLog
from app.core.config import get_settings
from app.modules.account.models import User
from app.modules.notify.models import Notification
from tests.helpers import admin_headers, register

pytestmark = pytest.mark.usefixtures("fake")

NAME = "张三丰"  # cjk-ok
ID_A = "110101199001011237"
ID_B = "310105198506150046"


@pytest.fixture
def cn_profile(monkeypatch) -> None:
    """A deployment whose compliance profile has an identity form."""
    monkeypatch.setattr(get_settings(), "compliance_profile", "cn")


async def _user(client: AsyncClient, n: int) -> int:
    """Register by email under the default profile (the cn profile wants a phone at sign-up)."""
    settings = get_settings()
    profile = settings.compliance_profile
    settings.compliance_profile = None
    try:
        return (await register(client, f"u1390000060{n}@test.local"))["user"]["id"]
    finally:
        settings.compliance_profile = profile


async def _set(client: AsyncClient, headers: dict, user_id: int, number: str = ID_A, name=NAME):
    return await client.put(
        f"/api/admin/v1/tenants/{user_id}/real-name",
        json={"full_name": name, "identity_number": number},
        headers=headers,
    )


async def _row(sm, user_id: int) -> User:
    async with sm() as session:
        user = await session.get(User, user_id)
        assert user is not None
        return user


@pytest.mark.usefixtures("cn_profile")
class TestSet:
    async def test_set_marks_verified_as_manual_and_stores_no_plaintext(
        self, client: AsyncClient, sm
    ):
        """The number is kept masked plus a digest, the record names the operator, the user is
        told, and neither the response nor the audit row carries the plaintext."""
        uid = await _user(client, 1)
        ops = await admin_headers(sm, client, role="ops")
        resp = await _set(client, ops, uid, number=" 11010119900101123x ".replace("3x", "37"))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body == {
            "user_id": uid,
            "kyc_status": "verified",
            "kyc_name": "张**",  # cjk-ok
            "kyc_identity_masked": "1101************37",
            "kyc_provider": "manual",
            "kyc_verified_at": body["kyc_verified_at"],
        }
        user = await _row(sm, uid)
        assert (user.kyc_status, user.kyc_provider, user.kyc_name) == ("verified", "manual", NAME)
        assert user.kyc_ref is not None and user.kyc_ref.startswith("admin:")
        assert user.kyc_identity_hmac and ID_A not in user.kyc_identity_hmac
        assert user.kyc_verified_at is not None

        async with sm() as session:
            audit = (
                await session.execute(
                    select(AuditLog).where(AuditLog.action_key == "admin_set_tenant_real_name")
                )
            ).scalar_one()
            notes = (
                (
                    await session.execute(
                        select(Notification).where(
                            Notification.user_id == uid, Notification.type == "account"
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert audit.target == f"user:{uid}" and audit.actor_type == "admin"
        assert audit.detail == {
            "before": {"status": "unverified", "name": None, "identity": None, "provider": None},
            "after": {
                "status": "verified",
                "name": "张**",  # cjk-ok
                "identity": "1101************37",
                "provider": "manual",
            },
        }
        dumped = json.dumps(audit.detail, ensure_ascii=False) + resp.text
        assert ID_A not in dumped and NAME not in dumped
        assert [n.title for n in notes] == ["实名认证已通过"]  # cjk-ok

        listed = (await client.get("/api/admin/v1/tenants", headers=ops)).json()["items"]
        me = next(t for t in listed if t["id"] == uid)
        assert (me["kyc_status"], me["kyc_provider"], me["kyc_identity_masked"]) == (
            "verified",
            "manual",
            "1101************37",
        )

    async def test_works_with_the_provider_switched_off(self, client: AsyncClient, sm):
        """Manual verification does not depend on real_name_enabled or provider credentials."""
        from app.core.platform_config import get_runtime_config

        async with sm() as session:
            assert (await get_runtime_config(session)).real_name_enabled is False
        uid = await _user(client, 2)
        ops = await admin_headers(sm, client, role="ops")
        assert (await _set(client, ops, uid)).status_code == 200

    @pytest.mark.parametrize(
        ("number", "name", "status", "key"),
        [
            ("110101199001011238", NAME, 400, "account.kycIdentityInvalid"),
            ("12345", NAME, 400, "account.kycIdentityInvalid"),
            (ID_A, "张", 422, "common.validation"),  # cjk-ok
            ("", NAME, 422, "common.validation"),
        ],
    )
    async def test_invalid_input_is_refused_and_changes_nothing(
        self, client: AsyncClient, sm, number, name, status, key
    ):
        uid = await _user(client, 3)
        ops = await admin_headers(sm, client, role="ops")
        resp = await _set(client, ops, uid, number=number, name=name)
        assert (resp.status_code, resp.json()["message_key"]) == (status, key)
        assert (await _row(sm, uid)).kyc_status == "unverified"

    async def test_per_identity_account_limit_applies(self, client: AsyncClient, sm, monkeypatch):
        """An operator cannot bind one identity to more accounts than a user could."""
        monkeypatch.setattr(get_settings(), "real_name_max_accounts_per_identity", 1)
        first, second = await _user(client, 4), await _user(client, 5)
        ops = await admin_headers(sm, client, role="ops")
        assert (await _set(client, ops, first)).status_code == 200
        refused = await _set(client, ops, second)
        assert refused.status_code == 409
        assert refused.json()["message_key"] == "account.realNameIdentityLimit"
        assert (await _row(sm, second)).kyc_status == "unverified"
        assert (await _set(client, ops, first, name="张三")).status_code == 200  # cjk-ok
        assert (await _set(client, ops, second, number=ID_B)).status_code == 200

    async def test_deleted_account_and_unknown_user_are_refused(self, client: AsyncClient, sm):
        uid = await _user(client, 6)
        async with sm() as session:
            await session.execute(update(User).where(User.id == uid).values(status="deleted"))
            await session.commit()
        ops = await admin_headers(sm, client, role="ops")
        gone = await _set(client, ops, uid)
        assert (gone.status_code, gone.json()["message_key"]) == (409, "account.accountDeleted")
        assert (await _set(client, ops, 999999)).status_code == 404

    async def test_only_ops_and_super_admin_may_edit(self, client: AsyncClient, sm):
        uid = await _user(client, 7)
        for role in ("finance", "readonly"):
            headers = await admin_headers(sm, client, role=role, username=f"rn-{role}")
            assert (await _set(client, headers, uid)).status_code == 403, role
            cleared = await client.delete(f"/api/admin/v1/tenants/{uid}/real-name", headers=headers)
            assert cleared.status_code == 403, role
        assert (await _row(sm, uid)).kyc_status == "unverified"
        admin = await admin_headers(sm, client, role="admin")
        assert (await _set(client, admin, uid)).status_code == 200


@pytest.mark.usefixtures("cn_profile")
class TestClear:
    async def test_clear_reverts_to_unverified_and_frees_the_identity(
        self, client: AsyncClient, sm, monkeypatch
    ):
        monkeypatch.setattr(get_settings(), "real_name_max_accounts_per_identity", 1)
        first, second = await _user(client, 1), await _user(client, 2)
        ops = await admin_headers(sm, client, role="ops")
        await _set(client, ops, first)
        resp = await client.delete(f"/api/admin/v1/tenants/{first}/real-name", headers=ops)
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "user_id": first,
            "kyc_status": "unverified",
            "kyc_name": None,
            "kyc_identity_masked": None,
            "kyc_provider": None,
            "kyc_verified_at": None,
        }
        user = await _row(sm, first)
        assert (user.kyc_name, user.kyc_identity_hmac, user.kyc_ref) == (None, None, None)
        assert (await _set(client, ops, second)).status_code == 200, "the identity slot is free"

        async with sm() as session:
            audit = (
                await session.execute(
                    select(AuditLog).where(AuditLog.action_key == "admin_clear_tenant_real_name")
                )
            ).scalar_one()
            titles = (
                (
                    await session.execute(
                        select(Notification.title)
                        .where(Notification.user_id == first, Notification.type == "account")
                        .order_by(Notification.id)
                    )
                )
                .scalars()
                .all()
            )
        assert audit.detail is not None
        assert audit.detail["before"]["status"] == "verified"
        assert audit.detail["after"] == {
            "status": "unverified",
            "name": None,
            "identity": None,
            "provider": None,
        }
        assert titles == ["实名认证已通过", "实名认证已撤销"]  # cjk-ok

    async def test_clearing_an_unverified_account_is_refused(self, client: AsyncClient, sm):
        uid = await _user(client, 3)
        ops = await admin_headers(sm, client, role="ops")
        resp = await client.delete(f"/api/admin/v1/tenants/{uid}/real-name", headers=ops)
        assert (resp.status_code, resp.json()["message_key"]) == (409, "account.kycNotVerified")


class TestWithoutIdentityForm:
    async def test_not_offered_where_the_deployment_has_no_identity_form(
        self, client: AsyncClient, sm
    ):
        """compliance_profile=none defines no identity form: there is nothing to validate the
        number against, so both operations are refused."""
        assert get_settings().compliance_profile is None
        uid = await _user(client, 1)
        ops = await admin_headers(sm, client, role="ops")
        resp = await _set(client, ops, uid)
        assert (resp.status_code, resp.json()["message_key"]) == (409, "account.kycNotAvailable")
        cleared = await client.delete(f"/api/admin/v1/tenants/{uid}/real-name", headers=ops)
        assert cleared.json()["message_key"] == "account.kycNotAvailable"
        assert (await _row(sm, uid)).kyc_status == "unverified"
