"""Identity verification by QR handoff (financial-grade face verification): console start → QR
token → phone start → phone finish / console confirm, the polled state, voided / forged / expired
QR codes, real_name_enabled switch, compliance-profile gating (form + gate), PRC ID checksum,
masked storage, per-identity cap at start and at confirm, and the recharge / instance / disk
gates."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.platform_config import env_layer
from app.core.timeutil import now_utc
from app.modules.account import kycflow
from app.modules.account.kyc import set_kyc_provider
from app.modules.account.models import User
from tests.helpers import (
    FakeKyc,
    create_test_sku,
    fund_wallet,
    gen_ed25519_key,
    issue_code,
    scan_token,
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


def _body(identity: str = VALID_ID, name: str = "张三") -> dict:  # cjk-ok
    return {"full_name": name, "identity_number": identity}


async def _qr(client: AsyncClient, headers: dict[str, str], identity: str, name: str) -> str:
    start = await client.post("/api/v1/me/kyc", json=_body(identity, name), headers=headers)
    assert start.status_code == 200, start.text
    return scan_token(start.json()["scan_url"])


async def _phone_start(client: AsyncClient, token: str):
    return await client.post("/api/v1/kyc/scan/start", json={"token": token, "meta_info": "{}"})


async def _phone_finish(client: AsyncClient, token: str):
    return await client.post("/api/v1/kyc/scan/finish", json={"token": token})


async def _verify(client: AsyncClient, headers: dict[str, str], identity: str, name: str) -> None:
    token = await _qr(client, headers, identity, name)
    assert (await _phone_start(client, token)).status_code == 200
    done = await _phone_finish(client, token)
    assert done.status_code == 200 and done.json()["state"] == "passed", done.text


async def _user(sm, user_id: int) -> User:
    async with sm() as session:
        return (await session.execute(select(User).where(User.id == user_id))).scalar_one()


async def _state(client: AsyncClient, headers: dict[str, str]) -> str:
    resp = await client.get("/api/v1/me/kyc", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["state"]


class TestQrFlow:
    async def test_console_qr_phone_face_verifies_and_masks(self, client, sm):
        """The console gets a QR URL whose token hides the ID number; the phone starts the
        provider with its own MetaInfo on the mobile page and settles; the console sees each
        state; nothing but the masked number and its digest reaches the database."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, user_id = await _phone_user(client, sm, "13800000160")
        start = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert start.status_code == 200, start.text
        url = start.json()["scan_url"]
        assert url.startswith(get_settings().web_base_url.rstrip("/") + "/kyc/scan#")
        assert VALID_ID not in url and start.json()["expires_at"]
        pending = await _user(sm, user_id)
        assert (pending.kyc_pending_state, pending.kyc_status) == ("scan", "unverified")
        assert pending.kyc_pending_identity_masked == "110***********1237"
        assert VALID_ID not in " ".join(str(v) for v in vars(pending).values())
        assert await _state(client, headers) == "scan"

        phone = await _phone_start(client, scan_token(url))
        assert phone.status_code == 200, phone.text
        assert phone.json() == {"verify_url": "https://kyc.test/verify"}
        assert provider.started[0].identity_number == VALID_ID
        assert provider.started[0].full_name == "张三"  # cjk-ok
        assert provider.start_args[0]["device"] == "mobile"
        assert provider.start_args[0]["return_url"].endswith("/kyc/done")
        assert await _state(client, headers) == "face"

        done = await _phone_finish(client, scan_token(url))
        assert done.status_code == 200 and done.json() == {"state": "passed"}
        assert await _state(client, headers) == "verified"
        user = await _user(sm, user_id)
        assert user.kyc_name == "张三"  # cjk-ok
        assert user.kyc_identity_masked == "110***********1237"
        assert user.kyc_provider == "fake" and user.kyc_ref == "ref-1"
        assert user.kyc_verified_at is not None and user.kyc_identity_hmac
        assert user.kyc_pending_state is None and user.kyc_pending_name is None
        again = await _phone_finish(client, scan_token(url))
        assert again.json() == {"state": "passed"} and provider.checked == ["ref-1"]
        restart = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert (
            restart.status_code == 409 and restart.json()["message_key"] == "account.realNameDone"
        )

    async def test_account_without_a_phone_binds_one_first(self, client, sm):
        """Fails = an account with no phone number passes identity verification under a profile
        that requires one, or stays locked out after binding it."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc())
        headers, user_id = await _phone_user(client, sm, "13800000161")
        async with sm() as session:
            await session.execute(update(User).where(User.id == user_id).values(phone=None))
            await session.commit()
        refused = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert refused.status_code == 409, refused.text
        assert refused.json()["message_key"] == "account.kycPhoneRequired"
        assert await _state(client, headers) == "none"

        await issue_code(sm, "+8613800000162", "bind_handle")
        bound = await client.post(
            "/api/v1/me/handles/confirm",
            json={"handle": "+8613800000162", "code": "123456"},
            headers=headers,
        )
        assert bound.status_code == 200, bound.text
        await _verify(client, headers, VALID_ID, "张三")  # cjk-ok

    async def test_status_shows_the_verified_identity_to_its_owner(self, client, sm):
        """The account page: name, first 3 + last 4 of the ID number and the time, only once
        verified and only the caller's own; a mask stored in an older shape is returned as is."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc())
        headers, user_id = await _phone_user(client, sm, "13800000174")
        other, _ = await _phone_user(client, sm, "13800000175")
        start = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        waiting = (await client.get("/api/v1/me/kyc", headers=headers)).json()
        assert waiting == {
            "state": "scan",
            "expires_at": start.json()["expires_at"],
            "full_name": None,
            "identity_masked": None,
            "verified_at": None,
        }
        token = scan_token(start.json()["scan_url"])
        await _phone_start(client, token)
        await _phone_finish(client, token)
        shown = (await client.get("/api/v1/me/kyc", headers=headers)).json()
        assert (shown["state"], shown["full_name"], shown["identity_masked"]) == (
            "verified",
            "张三",  # cjk-ok
            "110***********1237",
        )
        assert shown["verified_at"] is not None and shown["expires_at"] is None
        stranger = (await client.get("/api/v1/me/kyc", headers=other)).json()
        assert (stranger["state"], stranger["full_name"]) == ("none", None)
        async with sm() as session:
            await session.execute(
                update(User)
                .where(User.id == user_id)
                .values(kyc_identity_masked="1101************37")
            )
            await session.commit()
        kept = (await client.get("/api/v1/me/kyc", headers=headers)).json()
        assert kept["identity_masked"] == "1101************37"

    async def test_new_qr_voids_the_old_and_forged_is_refused(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, _ = await _phone_user(client, sm, "13800000161")
        old = await _qr(client, headers, VALID_ID, "张三")  # cjk-ok
        new = await _qr(client, headers, VALID_ID, "张三")  # cjk-ok
        for token in (old, "enc:v2:000000000000:AAAAAAAAAAAAAAAAAAAAAAAAAAAA", "x" * 40):
            resp = await _phone_start(client, token)
            assert resp.status_code == 409, token
            assert resp.json()["message_key"] == "account.kycScanExpired"
        assert provider.started == []
        assert (await _phone_start(client, new)).status_code == 200

    async def test_failed_marks_failed_and_voids_the_code(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc("failed"))
        headers, user_id = await _phone_user(client, sm, "13800000162")
        name = "李四"  # cjk-ok
        token = await _qr(client, headers, OTHER_ID, name)
        await _phone_start(client, token)
        done = await _phone_finish(client, token)
        assert done.status_code == 200 and done.json() == {"state": "failed"}
        assert await _state(client, headers) == "failed"
        user = await _user(sm, user_id)
        assert (user.kyc_status, user.kyc_pending_name, user.kyc_pending_ref) == (
            "unverified",
            None,
            None,
        )
        again = await _phone_start(client, token)
        assert again.status_code == 409
        assert again.json()["message_key"] == "account.kycScanExpired"
        confirm = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert confirm.json()["message_key"] == "account.realNameNotStarted"

    async def test_unfinished_then_console_confirms(self, client, sm):
        """Phone back before the provider settled → pending, the attempt stays; the console's
        "done on the phone" confirms it later."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc("pending")
        set_kyc_provider(provider)
        headers, _ = await _phone_user(client, sm, "13800000170")
        token = await _qr(client, headers, VALID_ID, "张三")  # cjk-ok
        early = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert early.status_code == 409
        assert early.json()["message_key"] == "account.realNameIncomplete"
        await _phone_start(client, token)
        assert (await _phone_finish(client, token)).json() == {"state": "pending"}
        assert await _state(client, headers) == "face"
        resp = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.realNameIncomplete"
        provider.state = "passed"
        resp = await client.post("/api/v1/me/kyc/complete", headers=headers)
        assert resp.status_code == 200 and resp.json()["kyc_status"] == "verified"

    async def test_qr_expires_after_ten_minutes(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        provider = FakeKyc()
        set_kyc_provider(provider)
        headers, user_id = await _phone_user(client, sm, "13800000171")
        token = await _qr(client, headers, VALID_ID, "张三")  # cjk-ok
        async with sm() as session:
            await session.execute(
                update(User)
                .where(User.id == user_id)
                .values(kyc_pending_at=now_utc() - timedelta(minutes=11))
            )
            await session.commit()
        assert await _state(client, headers) == "expired"
        resp = await _phone_start(client, token)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.kycScanExpired"
        assert provider.started == []

    async def test_identity_cap_rechecked_at_confirm(self, client, sm, monkeypatch):
        """Two accounts start with the same ID while it is free: only the first to settle may
        bind it when the cap is one."""
        monkeypatch.setattr(get_settings(), "real_name_max_accounts_per_identity", 1)
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc())
        first, _ = await _phone_user(client, sm, "13800000172")
        second, second_id = await _phone_user(client, sm, "13800000173")
        tokens = [await _qr(client, h, VALID_ID, "张三") for h in (first, second)]  # cjk-ok
        for token in tokens:
            assert (await _phone_start(client, token)).status_code == 200
        assert (await _phone_finish(client, tokens[0])).json() == {"state": "passed"}
        resp = await _phone_finish(client, tokens[1])
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.realNameIdentityLimit"
        assert (await _user(sm, second_id)).kyc_status == "unverified"
        assert await _state(client, second) == "failed"

    async def test_invalid_checksum_rejected_before_any_qr(self, client, sm):
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc())
        headers, user_id = await _phone_user(client, sm, "13800000168")
        resp = await client.post(
            "/api/v1/me/kyc", json=_body("110101199001011234"), headers=headers
        )
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "account.kycIdentityInvalid"
        assert (await _user(sm, user_id)).kyc_pending_state is None

    async def test_under_14_is_refused_until_the_birthday_in_the_billing_zone(
        self, client, sm, monkeypatch
    ):
        """Fails when someone under 14 gets a QR code, when a 14th birthday is still refused, or
        when the day is counted in UTC instead of the deployment's zone."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        set_kyc_provider(FakeKyc())
        headers, user_id = await _phone_user(client, sm, "13800000170")
        monkeypatch.setattr(get_settings(), "billing_timezone", "Asia/Shanghai")
        number = "110101201212250019"
        monkeypatch.setattr(kycflow, "now_utc", lambda: datetime(2026, 12, 24, 15, 59, tzinfo=UTC))
        refused = await client.post("/api/v1/me/kyc", json=_body(number), headers=headers)
        assert refused.status_code == 400
        assert refused.json()["message_key"] == "account.kycUnderAge"
        assert refused.json()["params"] == {"age": 14}
        assert (await _user(sm, user_id)).kyc_pending_state is None
        monkeypatch.setattr(kycflow, "now_utc", lambda: datetime(2026, 12, 24, 16, 0, tzinfo=UTC))
        assert kycflow.checked_identity(number) == number

    async def test_disabled_is_409(self, client, sm):
        set_kyc_provider(FakeKyc())
        headers, _ = await _phone_user(client, sm, "13800000166")
        resp = await client.post("/api/v1/me/kyc", json=_body(), headers=headers)
        assert resp.status_code == 409
        assert resp.json()["code"] == "REAL_NAME_DISABLED"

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

    async def test_phone_start_without_settings_is_502_not_500(self, client, sm):
        """The QR code issues without provider settings; the phone start answers 502."""
        await set_platform_setting(sm, "real_name_enabled", "true")
        headers, _ = await _phone_user(client, sm, "13800000164")
        token = await _qr(client, headers, VALID_ID, "张三")  # cjk-ok
        resp = await _phone_start(client, token)
        assert resp.status_code == 502
        assert resp.json()["code"] == "REAL_NAME_CHANNEL_ERROR"
        assert await _state(client, headers) == "scan"


class TestGates:
    async def test_recharge_gate_when_required(self, client, sm, monkeypatch):
        monkeypatch.setitem(env_layer(), "real_name_enabled", "true")
        monkeypatch.setitem(env_layer(), "real_name_required_for_recharge", "true")
        set_kyc_provider(FakeKyc())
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

    async def test_create_instance_gate_when_required(self, client, sm, monkeypatch):
        monkeypatch.setitem(env_layer(), "real_name_enabled", "true")
        monkeypatch.setitem(env_layer(), "real_name_required_for_recharge", "true")
        set_kyc_provider(FakeKyc())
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

    async def test_start_and_disk_gates_when_required(self, client, sm, monkeypatch):
        monkeypatch.setitem(env_layer(), "real_name_enabled", "true")
        monkeypatch.setitem(env_layer(), "real_name_required_for_recharge", "true")
        set_kyc_provider(FakeKyc())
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
