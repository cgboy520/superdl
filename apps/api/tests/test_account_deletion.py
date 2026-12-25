"""Account deletion: request → 7-day cooling-off → cancel, or the patrol decides (completed, or
rejected with the blocker); afterwards access/refresh are 401, the handle is free to re-register,
the ledger is kept."""

from datetime import timedelta
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.money import money_label
from app.core.timeutil import now_utc
from app.modules.account.models import AccountDeletionRequest, User
from app.modules.adminapi.patrol import deletion_patrol
from app.modules.billing.models import BalanceLedger, InvoiceTitle, Wallet
from app.modules.notify.models import AdminAlert, Notification
from app.modules.tickets.models import Ticket
from app.modules.tickets.patrol import stale_ticket_patrol
from tests.helpers import (
    admin_headers,
    age_sms_codes,
    create_user_with_key,
    current_refresh_token,
    funded_user,
    issue_code,
    refresh_via_cookie,
    seed_disk,
    seed_instance,
)

PHONE = "u13800000060@test.local"
HANDLE = PHONE


async def _create_request(
    client: AsyncClient,
    sm: async_sessionmaker[AsyncSession],
    headers: dict,
    handle: str = HANDLE,
    reason: str = "no longer needed",
):
    """Request deletion with a code that was issued to the handle."""
    await issue_code(sm, handle, "delete_account")
    return await client.post(
        "/api/v1/me/deletion-request",
        json={"handle": handle, "code": "123456", "reason": reason},
        headers=headers,
    )


async def _backdate_request(sm: async_sessionmaker[AsyncSession], user_id: int, days: int) -> None:
    """Move the user's deletion request requested_at back by the given days."""
    async with sm() as session:
        await session.execute(
            update(AccountDeletionRequest)
            .where(AccountDeletionRequest.user_id == user_id)
            .values(requested_at=now_utc() - timedelta(days=days))
        )
        await session.commit()


class TestCreate:
    async def test_handle_mismatch_400(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        resp = await _create_request(client, sm, headers, handle="somebody-else@test.local")
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "account.deletionHandleMismatch"

    async def test_needs_the_code_sent_to_an_own_handle(self, client: AsyncClient, sm):
        """Fails when a signed-in session alone can request deletion, when a sign-in code passes,
        or when a code goes to somebody else's handle."""
        headers, _, _ = await create_user_with_key(client, PHONE)
        await age_sms_codes(sm)
        foreign = await client.post(
            "/api/v1/me/deletion-request/code",
            json={"handle": "somebody-else@test.local"},
            headers=headers,
        )
        assert foreign.status_code == 400
        assert foreign.json()["message_key"] == "account.deletionHandleMismatch"
        body = {"handle": HANDLE, "code": "123456", "reason": "no longer needed"}
        await issue_code(sm, HANDLE, "login")
        refused = await client.post("/api/v1/me/deletion-request", json=body, headers=headers)
        assert refused.status_code == 400
        assert refused.json()["message_key"] == "account.codeInvalid"
        await age_sms_codes(sm)
        sent = await client.post(
            "/api/v1/me/deletion-request/code", json={"handle": HANDLE}, headers=headers
        )
        assert sent.status_code == 204, sent.text
        wrong = await client.post(
            "/api/v1/me/deletion-request", json={**body, "code": "999999"}, headers=headers
        )
        assert wrong.json()["message_key"] == "account.codeInvalid"
        async with sm() as session:
            assert (await session.execute(select(AccountDeletionRequest.id))).first() is None
        created = await client.post("/api/v1/me/deletion-request", json=body, headers=headers)
        assert created.status_code == 201, created.text

    async def test_idempotent_returns_existing(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        first = await _create_request(client, sm, headers, reason="first")
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "pending"
        second = await _create_request(client, sm, headers, reason="second")
        assert second.status_code == 201
        assert second.json()["id"] == first.json()["id"]
        assert second.json()["reason"] == "first"

    async def test_get_none_returns_null(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        resp = await client.get("/api/v1/me/deletion-request", headers=headers)
        assert resp.status_code == 200
        assert resp.json() is None

    async def test_get_returns_pending_with_cooldown(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        created = await _create_request(client, sm, headers)
        assert created.status_code == 201
        resp = await client.get("/api/v1/me/deletion-request", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "pending"
        assert body["cooldown_ends_at"] > body["requested_at"]


class TestCancel:
    async def test_cancel_twice_409(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        assert (await _create_request(client, sm, headers)).status_code == 201
        first = await client.post("/api/v1/me/deletion-request/cancel", headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "cancelled"
        resp = await client.post("/api/v1/me/deletion-request/cancel", headers=headers)
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "account.deletionNotCancellable"

    async def test_cancel_without_request_404(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        resp = await client.post("/api/v1/me/deletion-request/cancel", headers=headers)
        assert resp.status_code == 404

    async def test_reapply_after_cancel(self, client: AsyncClient, sm):
        """cancelled does not hold the partial unique index: a new request after cancelling."""
        headers, _, _ = await create_user_with_key(client, PHONE)
        assert (await _create_request(client, sm, headers)).status_code == 201
        cancelled = await client.post("/api/v1/me/deletion-request/cancel", headers=headers)
        assert cancelled.status_code == 200
        resp = await _create_request(client, sm, headers)
        assert resp.status_code == 201
        assert resp.json()["status"] == "pending"


async def _request_row(sm: async_sessionmaker[AsyncSession], req_id: int) -> AccountDeletionRequest:
    async with sm() as session:
        req = await session.get(AccountDeletionRequest, req_id)
        assert req is not None
        return req


async def _rejection_notes(sm: async_sessionmaker[AsyncSession], user_id: int) -> list[str]:
    async with sm() as session:
        rows = await session.execute(
            select(Notification.content).where(
                Notification.user_id == user_id, Notification.type == "account"
            )
        )
        return list(rows.scalars())


class TestCooldown:
    async def test_patrol_leaves_a_cooling_off_request_alone(self, client: AsyncClient, sm):
        """A request inside the cooling-off stays pending: the user can still cancel."""
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        await _backdate_request(sm, user_id, days=6)
        assert await deletion_patrol(sm) == {"completed": 0, "rejected": 0, "failed": 0}
        assert (await _request_row(sm, req_id)).status == "pending"
        async with sm() as session:
            user = await session.get(User, user_id)
            assert user is not None and user.status == "active"

    async def test_reject_not_limited_by_cooldown(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        admin = await admin_headers(sm, client)
        resp = await client.post(
            f"/api/admin/v1/deletion-requests/{req_id}/reject",
            json={"note": "documents pending manual review"},
            headers=admin,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "rejected"
        assert resp.json()["note"] == "documents pending manual review"

    async def test_admin_rejection_tells_the_user_why(self, client: AsyncClient, sm):
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        admin = await admin_headers(sm, client)
        await client.post(
            f"/api/admin/v1/deletion-requests/{req_id}/reject",
            json={"note": "an invoice is still being issued"},
            headers=admin,
        )
        assert await _rejection_notes(sm, user_id) == ["an invoice is still being issued"]

    async def test_admin_cannot_approve(self, client: AsyncClient, sm):
        """Completing a deletion is the patrol's job; the approve route is gone."""
        headers, _, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        admin = await admin_headers(sm, client)
        resp = await client.post(
            f"/api/admin/v1/deletion-requests/{req_id}/approve", json={}, headers=admin
        )
        assert resp.status_code in (404, 405)


class TestPatrolBlockers:
    """A due request with something in the way is rejected and the user is told what."""

    async def test_running_instance_blocks(self, client: AsyncClient, sm):
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        _, uuid = await seed_instance(sm, user_id, status="running", wallet_credit=False)
        await _backdate_request(sm, user_id, days=8)
        assert await deletion_patrol(sm) == {"completed": 0, "rejected": 1, "failed": 0}
        req = await _request_row(sm, req_id)
        assert req.status == "rejected" and req.processed_by is None
        assert req.note is not None and uuid in req.note
        assert await _rejection_notes(sm, user_id) == [req.note]
        async with sm() as session:
            user = await session.get(User, user_id)
            assert user is not None and user.status == "active"

    async def test_terminal_instances_and_deleted_disk_pass(self, client: AsyncClient, sm):
        """released/failed instances and deleted data disks are terminal and not leftovers; the
        deleted account keeps no saved invoice title."""
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        await seed_instance(sm, user_id, status="released", wallet_credit=False)
        await seed_instance(sm, user_id, status="failed", wallet_credit=False)
        await seed_disk(sm, user_id, status="deleted")
        title = {"title_type": "company", "name": "Example Co.", "tax_id": "DE123456789"}
        resp = await client.post("/api/v1/billing/invoice-titles", json=title, headers=headers)
        assert resp.status_code == 201
        await _backdate_request(sm, user_id, days=8)
        assert (await deletion_patrol(sm))["completed"] == 1
        assert (await _request_row(sm, req_id)).status == "completed"
        async with sm() as session:
            left = await session.scalar(
                select(func.count())
                .select_from(InvoiceTitle)
                .where(InvoiceTitle.user_id == user_id)
            )
        assert left == 0

    async def test_active_disk_blocks(self, client: AsyncClient, sm):
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        _, uuid = await seed_disk(sm, user_id, status="active")
        await _backdate_request(sm, user_id, days=8)
        assert (await deletion_patrol(sm))["rejected"] == 1
        req = await _request_row(sm, req_id)
        assert req.status == "rejected" and req.note is not None and uuid in req.note

    async def test_nonzero_balance_blocks(self, client: AsyncClient, sm):
        headers, user_id, _ = await funded_user(client, sm, PHONE, "88.00")
        req_id = (await _create_request(client, sm, headers)).json()["id"]
        await _backdate_request(sm, user_id, days=8)
        assert (await deletion_patrol(sm))["rejected"] == 1
        req = await _request_row(sm, req_id)
        assert req.status == "rejected"
        assert req.note is not None and money_label("88.00") in req.note and "refund" in req.note

    async def test_rejected_request_is_not_decided_again(self, client: AsyncClient, sm):
        """A second patrol run finds nothing due: one rejection, one notification."""
        headers, user_id, _ = await funded_user(client, sm, PHONE, "5.00")
        await _create_request(client, sm, headers)
        await _backdate_request(sm, user_id, days=8)
        assert (await deletion_patrol(sm))["rejected"] == 1
        assert await deletion_patrol(sm) == {"completed": 0, "rejected": 0, "failed": 0}
        assert len(await _rejection_notes(sm, user_id)) == 1


class TestPatrolCompletes:
    async def test_anonymization_and_token_revocation(self, client: AsyncClient, sm):
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        async with sm() as session:
            await session.execute(
                update(User)
                .where(User.id == user_id)
                .values(
                    phone="+8613800000060",
                    kyc_name="Alice Example",
                    kyc_identity_masked="1101************12",
                    kyc_status="verified",
                    kyc_pending_ref="ref-1",
                    kyc_pending_name="Alice Example",
                    kyc_pending_identity_masked="1101************12",
                )
            )
            await session.commit()
        await age_sms_codes(sm)
        await client.post(
            "/api/v1/auth/verification-code",
            json={"handle": PHONE, "purpose": "login"},
        )
        login = await client.post("/api/v1/auth/login", json={"handle": PHONE, "code": "123456"})
        assert login.status_code == 200, login.text
        old_refresh = current_refresh_token(client)
        old_access = login.json()["access_token"]

        req_id = (await _create_request(client, sm, headers)).json()["id"]
        await _backdate_request(sm, user_id, days=8)
        assert await deletion_patrol(sm) == {"completed": 1, "rejected": 0, "failed": 0}
        req = await _request_row(sm, req_id)
        assert (req.status, req.processed_by, req.note) == ("completed", None, None)
        assert req.processed_at is not None

        async with sm() as session:
            user = await session.get(User, user_id)
            assert user is not None
            assert user.email is None and user.email_verified_at is None
            assert user.phone is None
            assert user.kyc_name is None and user.kyc_identity_masked is None
            assert user.kyc_provider is None and user.kyc_verified_at is None
            assert user.kyc_pending_name is None and user.kyc_pending_identity_masked is None
            assert user.kyc_status == "unverified"
            assert user.status == "deleted"

        me = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {old_access}"})
        assert me.status_code == 401
        assert me.json()["message_key"] == "account.accountDeleted"
        assert me.json()["message"] == "Account deleted"
        refresh = await refresh_via_cookie(client, old_refresh)
        assert refresh.status_code == 401
        assert refresh.json()["message_key"] == "account.accountDeleted"
        by_password = await client.post(
            "/api/v1/auth/login", json={"handle": PHONE, "password": "secret123456"}
        )
        assert by_password.status_code == 400
        assert by_password.json()["message_key"] == "account.userNotFound"
        await age_sms_codes(sm)
        send = await client.post(
            "/api/v1/auth/verification-code",
            json={"handle": PHONE, "purpose": "login"},
        )
        assert send.status_code == 204, send.text
        by_code = await client.post(
            "/api/v1/auth/login", json={"handle": PHONE, "code": "123456", "accept_terms": True}
        )
        assert by_code.status_code == 200, by_code.text
        assert by_code.json()["user"]["id"] != user_id

    async def test_deleted_handles_are_null_and_reusable(self, client: AsyncClient, sm):
        """Two deletions of the same handle both leave NULL handles (no derivable placeholder),
        and the handle can be registered again each time."""
        ids: list[int] = []
        for _ in range(2):
            headers, user_id, _ = await create_user_with_key(client, PHONE)
            ids.append(user_id)
            await _create_request(client, sm, headers)
            await _backdate_request(sm, user_id, days=8)
            assert (await deletion_patrol(sm))["completed"] == 1
            async with sm() as session:
                user = await session.get(User, user_id)
                assert user is not None
                assert user.email is None and user.phone is None
            await age_sms_codes(sm)
        assert ids[0] != ids[1]

    async def test_open_tickets_close_with_the_account(self, client: AsyncClient, sm):
        """Deleting the account closes its open tickets and their stale notices; a ticket already
        closed keeps its closing time. Broken = a deleted account's ticket waits for staff
        forever and keeps being reported."""
        headers, user_id, _ = await create_user_with_key(client, PHONE)
        open_id = (
            await client.post(
                "/api/v1/tickets",
                json={"category": "other", "subject": "hello", "body": "please help me with this"},
                headers=headers,
            )
        ).json()["id"]
        stamp = now_utc() - timedelta(days=3)
        async with sm() as session:
            await session.execute(
                update(Ticket)
                .where(Ticket.id == open_id)
                .values(status="pending_staff", updated_at=now_utc() - timedelta(hours=30))
            )
            done = Ticket(
                ticket_no="T-DONE-1",
                user_id=user_id,
                category="other",
                subject="old",
                status="closed",
                closed_at=stamp,
            )
            session.add(done)
            await session.commit()
            done_id = done.id
        assert await stale_ticket_patrol(sm) == 1
        await _create_request(client, sm, headers)
        await _backdate_request(sm, user_id, days=8)
        assert (await deletion_patrol(sm))["completed"] == 1
        async with sm() as session:
            opened = await session.get(Ticket, open_id)
            closed = await session.get(Ticket, done_id)
            notices = (
                (
                    await session.execute(
                        select(AdminAlert).where(
                            AdminAlert.rule == "ticket.stale",
                            AdminAlert.target_id == str(open_id),
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert opened is not None and closed is not None
        assert opened.status == "closed" and opened.closed_at is not None
        assert closed.closed_at == stamp
        assert [n.state for n in notices] == ["resolved"]
        assert await stale_ticket_patrol(sm) == 0

    async def test_ledger_preserved(self, client: AsyncClient, sm):
        """Deletion only anonymises the identity, balance_ledger rows are untouched."""
        headers, user_id, _ = await funded_user(client, sm, PHONE, "100.00")
        async with sm() as session:
            before = (
                await session.execute(
                    select(func.count())
                    .select_from(BalanceLedger)
                    .where(BalanceLedger.user_id == user_id)
                )
            ).scalar_one()
            assert before > 0
            await session.execute(
                update(Wallet).where(Wallet.user_id == user_id).values(balance=Decimal("0.00"))
            )
            await session.commit()
        await _create_request(client, sm, headers)
        await _backdate_request(sm, user_id, days=8)
        assert (await deletion_patrol(sm))["completed"] == 1
        async with sm() as session:
            after = (
                await session.execute(
                    select(func.count())
                    .select_from(BalanceLedger)
                    .where(BalanceLedger.user_id == user_id)
                )
            ).scalar_one()
        assert after == before


class TestAdminRoles:
    async def test_admin_list_status_filter(self, client: AsyncClient, sm):
        headers, _, _ = await create_user_with_key(client, PHONE)
        assert (await _create_request(client, sm, headers)).status_code == 201
        admin = await admin_headers(sm, client)
        pending = await client.get("/api/admin/v1/deletion-requests?status=pending", headers=admin)
        assert pending.status_code == 200
        assert len(pending.json()) == 1
        row = pending.json()[0]
        assert row["instances_active"] == 0
        assert row["disks_active"] == 0
        assert row["balance"] == "0.00"
        completed = await client.get(
            "/api/admin/v1/deletion-requests?status=completed", headers=admin
        )
        assert completed.status_code == 200
        assert completed.json() == []
