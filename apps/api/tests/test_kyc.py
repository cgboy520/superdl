"""Identity verification (financial-grade face verification): start → provider page → confirm,
real_name_enabled switch, compliance-profile gating (form + gate), PRC ID checksum, masked storage,
the pending attempt (kept / dropped / expired), per-identity cap at start and at confirm, and the
recharge / instance / disk gates."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.timeutil import now_utc
from app.modules.account.kyc import set_kyc_provider
from app.modules.account.models import User
from tests.helpers import (
    FakeKyc,
    create_test_sku,
    fund_wallet,
    gen_ed25519_key,
    issue_code,
    seed_instance,
    seed_node_spec,
    set_platform_setting,
    user_headers_with_id,
)

VALID_ID = "110101199001011237"
OTHER_ID = "110101199001010007"


@pytest.fixture(autouse=True)
def _cn_profile(monkeypatch):
    """The only KYC form today is the PRC ID card, so these tests run under the cn profile."""
    monkeypatch.setattr(get_settings(), "compliance_profile", "cn")
    yield
    set_kyc_provider(None)


async def _phone_user(client: AsyncClient, sm, digits: str) -> tuple[dict[str, str], int]:
    """Register an email account that also binds a +86 phone (the cn profile requires one)."""
    email, phone = f"kyc{digits}@test.local", f"+86{digits}"
    await issue_code(sm, email, "register")
    await issue_code(sm, phone, "register")
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "email_code": "123456",
            "phone": phone,
            "phone_code": "123456",
            "accept_terms": True,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


async def _funded_phone_user(
    client: AsyncClient, sm, digits: str, amount: str = "100.00"
) -> tuple[dict[str, str], int, int]:
    headers, user_id = await _phone_user(client, sm, digits)
    key = await client.post(
        "/api/v1/ssh-keys", json={"name": "t", "public_key": gen_ed25519_key()}, headers=headers
    )
    assert key.status_code == 201, key.text
    await fund_wallet(sm, user_id, amount)
    return headers, user_id, key.json()["id"]


def _body(identity: str = VALID_ID, name: str = "张三", device: str = "pc") -> dict:  # cjk-ok
    return {"full_name": name, "identity_number": identity, "meta_info": "{}", "device": device}


async def _verify(client: AsyncClient, headers: dict[str, str], identity: str, name: str) -> None:
    start = await client.post("/api/v1/me/kyc", json=_body(identity, name), headers=headers)
    assert start.status_code == 200, start.text
    done = await client.post("/api/v1/me/kyc/complete", headers=headers)
    assert done.status_code == 200, done.text


async def _user(sm, user_id: int) -> User:
    async with sm() as session:
        return (await session.execute(select(User).where(User.id == user_id))).scalar_one()


class TestFaceVerification:
    async def test_start_then_complete_verifies_and_masks(self, client, sm):
        """Start returns the provider page and keeps only the masked identity; the confirm call
        verifies the account with the provider ref; repeating confirm is harmless."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, user_id = await _phone_user(client, sm, "13800000160")
        start = await client.post("/api/v1/me/kyc", json=_body(device="mobile"), headers=headers)
        assert start.status_code == 200, start.text
        assert start.json() == {"verify_url": "https://kyc.test/verify"}
        assert provider.started[0].identity_number == VALID_ID
        assert provider.start_args[0]["device"] == "mobile"
        assert provider.start_args[0]["return_url"].endswith("/settings/kyc")
        pending = await _user(sm, user_id)
        assert pending.kyc_status == "unverified" and pending.kyc_pending_ref == "ref-1"
        assert pending.kyc_pending_identity_masked == "1101************37"
        done = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert done.status_code == 200, done.text
        assert done.json()["kyc_status"] == "verified"
        user = await _user(sm, user_id)
        assert user.kyc_name == "张三"  # cjk-ok
        assert user.kyc_identity_masked == "1101************37"
        assert user.kyc_provider == "fake" and user.kyc_ref == "ref-1"
        assert user.kyc_verified_at is not None and user.kyc_identity_hmac
        assert user.kyc_pending_ref is None and user.kyc_pending_name is None
        again = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert again.status_code == 200 and provider.checked == ["ref-1"]
        restart = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert (
            restart.status_code == 409 and restart.json()["message_key"] == "account.realNameDone"
        )

    async def test_failed_drops_the_attempt(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc("failed"))
        headers, user_id = await _phone_user(client, sm, "13800000161")
        name = "李四"  # cjk-ok
        await client.post("/api/v1/me/kyc", json=_body(OTHER_ID, name), headers=headers)
        resp = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == "REAL_NAME_MISMATCH"
        assert resp.json()["message_key"] == "account.realNameFailed"
        assert (await _user(sm, user_id)).kyc_pending_ref is None
        again = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert again.status_code == 409
        assert again.json()["message_key"] == "account.realNameNotStarted"

    async def test_unfinished_keeps_the_attempt(self, client, sm):
        """Not finished at the provider → 409, the attempt survives and a later confirm passes."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc("pending")
        set_kyc_provider(provider)
        headers, user_id = await _phone_user(client, sm, "13800000170")
        await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        resp = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.realNameIncomplete"
        assert (await _user(sm, user_id)).kyc_pending_ref == "ref-1"
        provider.state = "passed"
        resp = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert resp.status_code == 200 and resp.json()["kyc_status"] == "verified"

    async def test_expired_attempt_is_not_checked(self, client, sm):
        """An attempt older than the provider page lifetime is dropped without asking the
        provider."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, user_id = await _phone_user(client, sm, "13800000171")
        await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        async with sm() as session:
            await session.execute(
                update(User)
                .where(User.id == user_id)
                .values(kyc_pending_at=now_utc() - timedelta(minutes=40))
            )
            await session.commit()
        resp = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.realNameNotStarted"
        assert provider.checked == []
        assert (await _user(sm, user_id)).kyc_pending_ref is None

    async def test_identity_cap_rechecked_at_confirm(self, client, sm, monkeypatch):
        """Two accounts start with the same ID while it is free: only the first confirm may bind
        it when the cap is one."""
        monkeypatch.setattr(get_settings(), "real_name_max_accounts_per_identity", 1)
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc())
        first, _ = await _phone_user(client, sm, "13800000172")
        second, second_id = await _phone_user(client, sm, "13800000173")
        for headers in (first, second):
            start = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
            assert start.status_code == 200, start.text
        assert (await client.post("/api/v1/me/kyc/complete", headers=first)).status_code == 200
        resp = await client.post("/api/v1/me/kyc/complete", headers=second)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.realNameIdentityLimit"
        assert (await _user(sm, second_id)).kyc_status == "unverified"

    async def test_invalid_checksum_rejected_before_the_provider(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, _ = await _phone_user(client, sm, "13800000168")
        resp = await client.post(
            "/api/v1/me/kyc", json=_body("110101199001011234"), headers=headers
        )
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "account.kycIdentityInvalid"
        assert provider.started == []

    async def test_disabled_is_409_without_touching_provider(self, client, sm):
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, _ = await _phone_user(client, sm, "13800000166")
        resp = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert resp.status_code == 409
        assert resp.json()["code"] == "REAL_NAME_DISABLED"
        assert provider.started == []

    async def test_generic_profile_has_no_kyc_form(self, client, sm, monkeypatch):
        """compliance_profile=none: 409 kycNotAvailable, and the recharge gate is inert even when
        real_name_required_for_recharge is on."""
        monkeypatch.setattr(get_settings(), "compliance_profile", None)
        await set_platform_setting(sm, "real_name_enabled", "true")
        await set_platform_setting(sm, "real_name_required_for_recharge", "true")
        set_kyc_provider(FakeKyc())
        headers, _ = await user_headers_with_id(client, "u13800000169@test.local")
        resp = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.kycNotAvailable"
        recharge = await client.post(
            "/api/v1/wallet/recharges", json={"amount": "50.00", "channel": "mock"}, headers=headers
        )
        assert recharge.status_code == 201, recharge.text

    async def test_enabled_without_settings_is_502_not_500(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        headers, user_id = await _phone_user(client, sm, "13800000164")
        resp = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert resp.status_code == 502
        assert resp.json()["code"] == "REAL_NAME_CHANNEL_ERROR"
        assert (await _user(sm, user_id)).kyc_pending_ref is None


class TestGates:
    async def test_recharge_gate_when_required(self, client, sm):
        settings = get_settings()
        settings.real_name_enabled = True
        settings.real_name_required_for_recharge = True
        set_kyc_provider(FakeKyc())
        try:
            headers, _ = await _phone_user(client, sm, "13800000162")
            resp = await client.post(
                "/api/v1/wallet/recharges",
                json={"amount": "50.00", "channel": "mock"},
                headers=headers,
            )
            assert resp.status_code == 403
            assert resp.json()["code"] == "REAL_NAME_REQUIRED"
            await _verify(client, headers, OTHER_ID, "王五")  # cjk-ok
            resp = await client.post(
                "/api/v1/wallet/recharges",
                json={"amount": "50.00", "channel": "mock"},
                headers=headers,
            )
            assert resp.status_code == 201, resp.text
        finally:
            settings.real_name_required_for_recharge = False
            settings.real_name_enabled = False

    async def test_create_instance_gate_when_required(self, client, sm):
        settings = get_settings()
        settings.real_name_enabled = True
        settings.real_name_required_for_recharge = True
        set_kyc_provider(FakeKyc())
        try:
            headers, _user_id, key_id = await _funded_phone_user(client, sm, "13800000165")
            sku_id = await create_test_sku(sm)
            await seed_node_spec(sm)
            resp = await client.post(
                "/api/v1/instances",
                json={"sku_id": sku_id, "image_ref": "img", "ssh_key_ids": [key_id]},
                headers=headers,
            )
            assert resp.status_code == 403
            assert resp.json()["message_key"] == "orchestrator.realNameRequired"
            await _verify(client, headers, "110101199001012221", "赵六")  # cjk-ok
            resp = await client.post(
                "/api/v1/instances",
                json={"sku_id": sku_id, "image_ref": "img", "ssh_key_ids": [key_id]},
                headers=headers,
            )
            assert resp.status_code == 202, resp.text
        finally:
            settings.real_name_required_for_recharge = False
            settings.real_name_enabled = False

    async def test_start_and_disk_gates_when_required(self, client, sm):
        settings = get_settings()
        settings.real_name_enabled = True
        settings.real_name_required_for_recharge = True
        set_kyc_provider(FakeKyc())
        try:
            headers, user_id, _key_id = await _funded_phone_user(client, sm, "13800000166")
            await create_test_sku(sm)
            await seed_node_spec(sm)
            resp = await client.post(
                "/api/v1/disks", json={"name": "d1", "size_gb": 10}, headers=headers
            )
            assert resp.status_code == 403
            assert resp.json()["message_key"] == "disks.realNameRequired"
            _, uuid = await seed_instance(sm, user_id=user_id, status="stopped")
            resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
            assert resp.status_code == 403
            await _verify(client, headers, "110101199001013339", "钱七")  # cjk-ok
            resp = await client.post(
                "/api/v1/disks", json={"name": "d1", "size_gb": 10}, headers=headers
            )
            assert resp.status_code == 201, resp.text
            resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
            assert resp.status_code == 200, resp.text
        finally:
            settings.real_name_required_for_recharge = False
            settings.real_name_enabled = False

    async def test_register_requires_terms(self, client):
        await client.post(
            "/api/v1/auth/verification-code",
            json={"handle": "u13800000163@test.local", "purpose": "register"},
        )
        resp = await client.post(
            "/api/v1/auth/register",
            json={"email": "u13800000163@test.local", "email_code": "123456"},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "TERMS_NOT_ACCEPTED"
