"""Admin operations API: tenants / adjustments / nodes and oversell report / audit search /
dead-letter replay / revenue report / announcements."""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.audit import AuditLog
from app.core.errors import AppError
from app.core.outbox import OutboxTask
from app.core.timeutil import now_utc
from app.modules.account.models import User
from app.modules.adminapi import finance_service
from app.modules.adminapi.auth_service import create_admin
from app.modules.adminapi.models import AdminAdjustment, AdminUser
from app.modules.adminapi.router_ops import large_policy_moves
from app.modules.billing.models import BalanceLedger
from app.modules.notify.models import AdminAlert, Notification
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import (
    admin_headers,
    create_disk,
    create_user_with_key,
    drain,
    fund_wallet,
    funded_user,
    provision_running,
    register,
    seed_instance,
    seed_node_spec,
    set_platform_setting,
    user_headers_with_id,
)

pytestmark = pytest.mark.usefixtures("fake")


async def _make_dead_task(sm) -> int:
    async with sm() as session:
        task = OutboxTask(
            type="instance.converge",
            payload={"instance_id": 999},
            status="dead",
            retries=5,
            last_error="pod schedule timeout",
        )
        session.add(task)
        await session.commit()
        return task.id


async def _adjust_entries(sm, user_id: int) -> list[BalanceLedger]:
    async with sm() as session:
        rows = await session.execute(
            select(BalanceLedger)
            .where(BalanceLedger.user_id == user_id, BalanceLedger.type == "adjust")
            .order_by(BalanceLedger.id)
        )
        return list(rows.scalars())


class TestAdjustments:
    async def test_credit_applies_at_once_with_ledger_audit_and_notice(self, client, sm, fake):
        """One request moves the balance: no second approval, one ledger row carrying
        balance_after, one audit row naming the adjustment, one notice for super admins only."""
        headers, _uuid, user_id = await provision_running(client, sm, fake)
        finance = await admin_headers(sm, client, role="finance", username="fin-a")
        resp = await client.post(
            "/api/admin/v1/adjustments",
            json={"user_id": user_id, "amount": "25.50", "reason": "GPU fault compensation"},
            headers=finance,
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert set(body) == {
            "id",
            "user_id",
            "amount",
            "reason",
            "created_by",
            "created_by_name",
            "created_at",
        }
        assert body["created_by_name"] == "fin-a"
        listed = (await client.get("/api/admin/v1/adjustments", headers=finance)).json()["items"]
        assert [(a["id"], a["created_by_name"]) for a in listed] == [(body["id"], "fin-a")]
        assert (await client.get("/api/v1/wallet", headers=headers)).json()["balance"] == "125.50"

        (entry,) = await _adjust_entries(sm, user_id)
        assert (entry.amount, entry.balance_after) == (Decimal("25.50"), Decimal("125.50"))
        assert (entry.ref_type, entry.ref_id) == ("adjustment", str(body["id"]))
        async with sm() as session:
            audit = (
                await session.execute(
                    select(AuditLog).where(AuditLog.action_key == "admin_create_adjustment")
                )
            ).scalar_one()
            notice = (
                await session.execute(
                    select(AdminAlert).where(AdminAlert.rule == "billing.adjustment")
                )
            ).scalar_one()
        assert audit.target == f"user:{user_id}" and audit.result == 200
        assert audit.detail == {
            "amount": "25.50",
            "reason": "GPU fault compensation",
            "adjustment_id": body["id"],
        }
        assert (notice.severity, notice.audience, notice.target_id) == (
            "info",
            "admin",
            str(user_id),
        )
        assert "fin-a" in notice.summary and "GPU fault compensation" in notice.summary

        listed = (await client.get("/api/admin/v1/alerts", headers=finance)).json()["items"]
        assert notice.id not in [a["id"] for a in listed]
        review = await client.post(
            f"/api/admin/v1/adjustments/{body['id']}/review",
            json={"approve": True},
            headers=finance,
        )
        assert review.status_code in (404, 405)

    async def test_negative_adjustment_debits_and_cannot_overdraw(self, client, sm, fake):
        """A clawback debits at once; one larger than the available balance is refused and
        leaves no adjustment, ledger row or notice behind."""
        headers, _uuid, user_id = await provision_running(client, sm, fake)
        finance = await admin_headers(sm, client, role="finance", username="fin-c")
        resp = await client.post(
            "/api/admin/v1/adjustments",
            json={"user_id": user_id, "amount": "-10.00", "reason": "mistaken refund clawback"},
            headers=finance,
        )
        assert resp.status_code == 201, resp.text
        assert (await client.get("/api/v1/wallet", headers=headers)).json()["balance"] == "90.00"
        (entry,) = await _adjust_entries(sm, user_id)
        assert (entry.amount, entry.balance_after) == (Decimal("-10.00"), Decimal("90.00"))

        resp = await client.post(
            "/api/admin/v1/adjustments",
            json={"user_id": user_id, "amount": "-130.00", "reason": "too large"},
            headers=finance,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "INSUFFICIENT_BALANCE"
        assert (await client.get("/api/v1/wallet", headers=headers)).json()["balance"] == "90.00"
        assert len(await _adjust_entries(sm, user_id)) == 1
        async with sm() as session:
            assert len((await session.execute(select(AdminAdjustment))).scalars().all()) == 1
            notices = await session.execute(
                select(AdminAlert).where(AdminAlert.rule == "billing.adjustment")
            )
            assert len(notices.scalars().all()) == 1

    async def test_replay_does_not_move_the_balance_again(self, client, sm, fake):
        headers, _uuid, user_id = await provision_running(client, sm, fake)
        finance = {
            **await admin_headers(sm, client, role="finance", username="fin-replay"),
            "Idempotency-Key": "adj-replay",
        }
        body = {"user_id": user_id, "amount": "10.00", "reason": "compensation"}
        first = await client.post("/api/admin/v1/adjustments", json=body, headers=finance)
        again = await client.post("/api/admin/v1/adjustments", json=body, headers=finance)
        assert (first.status_code, again.status_code) == (201, 200)
        assert again.json() == first.json()
        assert (await client.get("/api/v1/wallet", headers=headers)).json()["balance"] == "110.00"
        assert len(await _adjust_entries(sm, user_id)) == 1

    async def test_concurrent_same_key_credits_once(self, client, sm, fake):
        """Two requests racing on one idempotency key: the unique scope lets one through, the
        other returns the winner's adjustment."""
        headers, _uuid, user_id = await provision_running(client, sm, fake)
        async with sm() as session:
            creator_id = (await create_admin(session, "fin-race", "pass1234", "finance")).id

        async def adjust() -> tuple[int, bool]:
            async with sm() as session:
                adj, created = await finance_service.create_adjustment(
                    session,
                    user_id=user_id,
                    amount="10.00",
                    reason="concurrent race",
                    created_by=creator_id,
                    idempotency_key="adj-race",
                )
                return adj.id, created

        (id_a, created_a), (id_b, created_b) = await asyncio.gather(adjust(), adjust())
        assert id_a == id_b and sorted([created_a, created_b]) == [False, True]
        assert (await client.get("/api/v1/wallet", headers=headers)).json()["balance"] == "110.00"
        assert len(await _adjust_entries(sm, user_id)) == 1

    async def test_ops_and_readonly_cannot_adjust(self, client, sm, fake):
        _headers, _uuid, user_id = await provision_running(client, sm, fake)
        body = {"user_id": user_id, "amount": "10.00", "reason": "compensation"}
        for role in ("ops", "readonly"):
            headers = await admin_headers(sm, client, role=role, username=f"adj-{role}")
            resp = await client.post("/api/admin/v1/adjustments", json=body, headers=headers)
            assert resp.status_code == 403, role
        assert await _adjust_entries(sm, user_id) == []

    async def test_idempotency_scope_and_fingerprint(self, client, sm, fake):
        """Same key and body → replay; same key, different body → 409; same key and body across
        tenants → separate requests."""
        _h1, _u1, user1 = await provision_running(client, sm, fake)
        _h2, u2id, _k2 = await create_user_with_key(client, "u13900000141@test.local")
        finance = await admin_headers(sm, client, role="finance", username="fin-idem")
        body = {"user_id": user1, "amount": "10.00", "reason": "compensation one"}

        r1 = await client.post(
            "/api/admin/v1/adjustments", json=body, headers={**finance, "Idempotency-Key": "k-1"}
        )
        assert r1.status_code == 201, r1.text
        r2 = await client.post(
            "/api/admin/v1/adjustments", json=body, headers={**finance, "Idempotency-Key": "k-1"}
        )
        assert r2.status_code == 200
        assert r2.headers["x-idempotent-replay"] == "true"
        assert r2.json()["id"] == r1.json()["id"]
        async with sm() as session:
            assert len((await session.execute(select(AdminAdjustment))).scalars().all()) == 1
        r3 = await client.post(
            "/api/admin/v1/adjustments",
            json={**body, "amount": "20.00"},
            headers={**finance, "Idempotency-Key": "k-1"},
        )
        assert r3.status_code == 409
        assert r3.json()["message_key"] == "common.idempotencyKeyMismatch"
        r4 = await client.post(
            "/api/admin/v1/adjustments",
            json={**body, "user_id": u2id},
            headers={**finance, "Idempotency-Key": "k-1"},
        )
        assert r4.status_code == 201, r4.text
        assert r4.json()["id"] != r1.json()["id"]

    async def test_adjustment_amount_strict_decimal(self, client, sm, fake):
        """Adjustment amounts are strict decimals: scientific notation / more than 2 decimals /
        non-numbers are 422."""
        _headers, _uuid, user_id = await provision_running(client, sm, fake)
        fin = await admin_headers(sm, client, role="finance", username="fin-strict")
        for bad in ("1e2", "1E-3", "10.005", "abc", "1,000.00", "10.", ".5", "--10.00", ""):
            resp = await client.post(
                "/api/admin/v1/adjustments",
                json={"user_id": user_id, "amount": bad, "reason": "strict validation"},
                headers=fin,
            )
            assert resp.status_code == 422, (bad, resp.text)
        for good in ("-10.00", "25.50", "0.01", "-0.01", "100", "99999.99"):
            resp = await client.post(
                "/api/admin/v1/adjustments",
                json={"user_id": user_id, "amount": good, "reason": "strict validation"},
                headers=fin,
            )
            assert resp.status_code == 201, (good, resp.text)


class TestPolicyChangeAlert:
    def test_large_policy_moves_only_on_sensitive_keys(self):
        before = {"spot_discount_pct": "40", "disk_grace_days": "7", "disk_min_gb": "10"}
        after = {"spot_discount_pct": "60", "disk_grace_days": "3", "disk_min_gb": "100"}
        assert large_policy_moves(before, after, after) == [
            "disk_grace_days: 7 → 3",
            "spot_discount_pct: 40 → 60",
        ]
        assert large_policy_moves(before, {**after, "spot_discount_pct": "50"}, ["x"]) == []
        assert large_policy_moves({}, after, after) == []

    async def test_policy_write_alerts_on_large_move_and_rate_limits(self, client, sm, fake):
        """Sensitive policy keys changing ≥50 % write a critical alert (keys listed); <50 % no
        alert;
        the write entry point allows 20 per admin per hour."""
        ah = await admin_headers(sm, client, role="admin")
        resp = await client.put(
            "/api/admin/v1/policies", json={"updates": {"spot_discount_pct": "50"}}, headers=ah
        )
        assert resp.status_code == 200, resp.text
        policy_alerts = select(AdminAlert).where(AdminAlert.rule == "policy.large_move")
        async with sm() as session:
            assert (await session.execute(policy_alerts)).scalar_one_or_none() is None

        resp = await client.put(
            "/api/admin/v1/policies",
            json={
                "updates": {
                    "spot_discount_pct": "80",
                    "disk_frozen_days": "10",
                    "disk_min_gb": "20",
                },
            },
            headers=ah,
        )
        assert resp.status_code == 200, resp.text
        async with sm() as session:
            alert = (await session.execute(policy_alerts)).scalar_one()
        assert alert.severity == "critical"
        assert "spot_discount_pct: 50 → 80" in alert.summary
        assert "disk_frozen_days: 30 → 10" in alert.summary
        assert "disk_min_gb" not in alert.summary
        assert alert.params == {
            "moves": ["disk_frozen_days: 30 → 10", "spot_discount_pct: 50 → 80"]
        }

        for _ in range(18):
            resp = await client.put(
                "/api/admin/v1/policies", json={"updates": {"disk_min_gb": "20"}}, headers=ah
            )
            assert resp.status_code == 200, resp.text
        resp = await client.put(
            "/api/admin/v1/policies", json={"updates": {"disk_min_gb": "20"}}, headers=ah
        )
        assert resp.status_code == 429 and resp.json()["code"] == "RATE_LIMITED"


class TestTenantAggregations:
    async def test_tenant_rows_carry_own_aggregates(self, client, sm, fake):
        """Tenant list rows aggregate balance / lifetime spend / instance count per tenant, the
        phone
        is returned masked,
        missing amounts are 2-dp strings."""
        from app.modules.billing import service as billing_service

        _headers, _uuid, id1 = await provision_running(client, sm, fake, "u13600000061@test.local")
        id2 = (await register(client, "u13600000062@test.local"))["user"]["id"]
        id3 = (await register(client, "u13600000063@test.local"))["user"]["id"]
        await fund_wallet(sm, id2, "20.00")
        async with sm() as session:
            await billing_service.debit(
                session, id2, Decimal("3.00"), type_="consume", allow_negative=True
            )
            await session.commit()

        ah = await admin_headers(sm, client, role="ops")
        rows = (await client.get("/api/admin/v1/tenants", headers=ah)).json()["items"]
        by_id = {t["id"]: t for t in rows}
        assert (
            by_id[id1]["email_masked"] == "u***@test.local" and by_id[id1]["phone_masked"] is None
        )
        assert by_id[id1]["instances"] == 1 and by_id[id1]["balance"] == "100.00"
        assert by_id[id1]["total_consumed"] == "0.00"
        assert by_id[id2]["instances"] == 0 and by_id[id2]["balance"] == "17.00"
        assert by_id[id2]["total_consumed"] == "3.00"
        assert by_id[id3]["balance"] == "0.00" and by_id[id3]["total_consumed"] == "0.00"


class TestNodesAndReports:
    async def test_port_pool_stats(self, client, sm, fake):
        """Port pool level: assigned = instances with a port; blocked = collision marks (the
        periodic
        re-check returns them)."""
        from app.modules.orchestrator.ports import block_port

        _headers, _uuid, _user_id = await provision_running(client, sm, fake)
        await block_port(sm, 31999, reason="test_orphan_endpoint", expected_instance_id=None)
        ah = await admin_headers(sm, client, role="readonly")
        pool = (await client.get("/api/admin/v1/nodes/port-pool", headers=ah)).json()
        assert pool["assigned"] == 1
        assert pool["blocked"] == 1
        assert pool["total"] >= 2

    async def test_oversell_report(self, client, sm, fake):
        _headers, _uuid, _user_id = await provision_running(client, sm, fake)
        from app.modules.nodes.patrol import node_spec_patrol

        await node_spec_patrol(sm)
        ah = await admin_headers(sm, client, role="finance")
        report = (await client.get("/api/admin/v1/reports/oversell", headers=ah)).json()
        hami = next(r for r in report if r["pool"] == "hami")
        assert hami["sold_share"] == 0.5
        assert hami["oversell_ratio"] == round(0.5 / 32, 3)

    async def test_oversell_report_pool_scoped_utilization(self, client, sm, fake):
        """Utilisation aggregates weighted by pool; pools without data are null."""
        from app.modules.metering.models import UsageHourly
        from app.modules.nodes.patrol import node_spec_patrol
        from app.modules.orchestrator.models import Instance

        _headers, _uuid, _user_id = await provision_running(client, sm, fake)
        await node_spec_patrol(sm)
        hour = now_utc().replace(minute=0, second=0, microsecond=0)
        async with sm() as session:
            inst_id = (await session.execute(select(Instance.id))).scalar_one()
            session.add_all(
                [
                    UsageHourly(
                        instance_id=inst_id,
                        hour_start=hour - timedelta(hours=2),
                        gpu_util_avg=30.0,
                    ),
                    UsageHourly(
                        instance_id=inst_id,
                        hour_start=hour - timedelta(hours=1),
                        gpu_util_avg=60.0,
                    ),
                ]
            )
            await session.commit()

        ah = await admin_headers(sm, client, role="finance")
        report = (await client.get("/api/admin/v1/reports/oversell", headers=ah)).json()
        by_pool = {r["pool"]: r for r in report}
        assert by_pool["hami"]["util_avg_24h"] == 45.0
        assert by_pool["kata"]["util_avg_24h"] is None
        assert by_pool["mig"]["util_avg_24h"] is None

    async def test_audit_search(self, client, sm, fake):
        _headers, _uuid, _user_id = await provision_running(client, sm, fake)
        ah = await admin_headers(sm, client, role="admin")
        rows = (await client.get("/api/admin/v1/audit", headers=ah)).json()
        assert any(r["action"] == "POST /api/v1/instances" for r in rows)
        user_rows = (
            await client.get("/api/admin/v1/audit", params={"actor_type": "user"}, headers=ah)
        ).json()
        assert all(r["actor_type"] == "user" for r in user_rows)


class TestOutboxDead:
    async def test_list_retry_and_discard(self, client: AsyncClient, sm):
        task_id = await _make_dead_task(sm)
        ah = await admin_headers(sm, client, role="ops")

        rows = (await client.get("/api/admin/v1/outbox/dead", headers=ah)).json()
        assert any(r["id"] == task_id for r in rows)

        resp = await client.post(
            f"/api/admin/v1/outbox/{task_id}/retry",
            json={"reason": "scheduling flap recovered"},
            headers=ah,
        )
        assert resp.status_code == 200
        async with sm() as session:
            task = await session.get(OutboxTask, task_id)
            assert task is not None and task.status == "pending" and task.retries == 0

        resp = await client.post(
            f"/api/admin/v1/outbox/{task_id}/retry",
            json={"reason": "one more try"},
            headers=ah,
        )
        assert resp.status_code == 409

        task2 = await _make_dead_task(sm)
        resp = await client.post(
            f"/api/admin/v1/outbox/{task2}/discard",
            json={"reason": "instance cleaned up manually"},
            headers=ah,
        )
        assert resp.status_code == 200
        async with sm() as session:
            task = await session.get(OutboxTask, task2)
            assert task is not None and task.status == "discarded"


class TestRevenueReport:
    async def test_today_revenue_and_signups(self, client: AsyncClient, sm):
        """Revenue is attributed by bill period (bills_hourly.hour_start); tz_offset defaults to
        480."""
        from app.modules.billing.models import BillHourly

        data = await register(client, "u13600000043@test.local")
        hour = now_utc().replace(minute=0, second=0, microsecond=0)
        async with sm() as session:
            session.add(
                BillHourly(
                    instance_id=1,
                    user_id=data["user"]["id"],
                    hour_start=hour,
                    seconds_used=3600,
                    unit_price=Decimal("12.5000"),
                    amount=Decimal("12.50"),
                )
            )
            await session.commit()

        ah = await admin_headers(sm, client, role="finance")
        resp = await client.get("/api/admin/v1/reports/revenue", headers=ah)
        assert resp.status_code == 200
        body = resp.json()
        beijing_day_start = (now_utc() + timedelta(hours=8)).replace(
            hour=0, minute=0, second=0, microsecond=0
        ) - timedelta(hours=8)
        expected_today = "12.50" if hour >= beijing_day_start else "0"
        assert body["today_revenue"] == expected_today
        assert body["month_revenue"] == "12.50"
        assert body["today_signups"] >= 1


class TestAnnouncement:
    async def test_publish_reaches_all_active_users(self, client: AsyncClient, sm):
        u1 = await register(client, "u13600000041@test.local")
        u2 = await register(client, "u13600000042@test.local")
        ah = await admin_headers(sm, client, role="ops")

        resp = await client.post(
            "/api/admin/v1/announcements",
            json={
                "title": "Storage maintenance on 24 August",
                "content": "Data disks may flap during the maintenance, instances are unaffected.",
            },
            headers=ah,
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["reached"] == 2

        async with sm() as session:
            rows = (
                (
                    await session.execute(
                        select(Notification).where(Notification.type == "announcement")
                    )
                )
                .scalars()
                .all()
            )
            assert {r.user_id for r in rows} == {u1["user"]["id"], u2["user"]["id"]}

        headers = {"Authorization": f"Bearer {u1['access_token']}"}
        notifications = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any(n["type"] == "announcement" for n in notifications)

    async def test_publish_bulk_insert_skips_frozen(
        self, client: AsyncClient, sm, monkeypatch: pytest.MonkeyPatch
    ):
        """Broadcast is a bulk INSERT (⌈N/1000⌉ statements in one transaction) reaching active users
        only."""
        from app.modules.account import service as account_service
        from app.modules.notify import service as notify_service

        async def _no_per_user_notify(session, user_id, *args, **kwargs):
            if user_id is not None:
                raise AssertionError("announcement broadcast must not call notify() per user")

        monkeypatch.setattr(notify_service, "notify", _no_per_user_notify)

        u1 = await register(client, "u13600000043@test.local")
        u2 = await register(client, "u13600000044@test.local")
        async with sm() as session:
            await account_service.admin_set_user_status(session, u2["user"]["id"], "frozen")
            await session.commit()
        ah = await admin_headers(sm, client, role="ops")
        resp = await client.post(
            "/api/admin/v1/announcements",
            json={"title": "bulk insert check", "content": "maintenance notice"},
            headers=ah,
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["reached"] == 1
        async with sm() as session:
            rows = (
                (
                    await session.execute(
                        select(Notification).where(Notification.type == "announcement")
                    )
                )
                .scalars()
                .all()
            )
        assert {r.user_id for r in rows} == {u1["user"]["id"]}


class TestTenantBillingDrilldown:
    """Admins can view any tenant's bill details and ledger."""

    async def test_ledger_pagination(self, client, sm):
        from decimal import Decimal

        from app.modules.billing import wallet

        headers = await admin_headers(sm, client)
        async with sm() as session:
            await wallet.credit(session, 4242, Decimal("100.00"), type_="recharge", remark="top-up")
            for i in range(3):
                await wallet.debit(
                    session,
                    4242,
                    Decimal("1.00"),
                    type_="consume",
                    ref_type="bill_hourly",
                    ref_id=str(i),
                    allow_negative=True,
                )
            await session.commit()

        resp = await client.get("/api/admin/v1/tenants/4242/ledger?limit=2", headers=headers)
        assert resp.status_code == 200, resp.text
        page = resp.json()
        assert len(page["items"]) == 2
        assert page["next_cursor"]


class TestFreezeStopsInstances:
    async def test_freeze_stops_running_instances(self, client, sm, fake):
        """Freezing stops instances and billing at once."""
        h = await admin_headers(sm, client)
        user_headers, uuid, user_id = await provision_running(
            client, sm, fake, "u13600000090@test.local"
        )

        resp = await client.post(
            f"/api/admin/v1/tenants/{user_id}/freeze",
            json={"reason": "suspected mining"},
            headers=h,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "frozen"
        assert resp.json()["instances_stopped"] == 1
        assert (await client.get("/api/v1/me", headers=user_headers)).status_code == 403

        async with sm() as session:
            tasks = (
                (
                    await session.execute(
                        select(OutboxTask).where(
                            OutboxTask.type == "instance.converge", OutboxTask.status == "pending"
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert len(tasks) == 1

        listed = (await client.get("/api/admin/v1/instances", headers=h)).json()["items"]
        assert [i["status"] for i in listed if i["uuid"] == uuid] == ["stopping"]
        await drain(sm)
        await reconcile_once(sm)
        listed = (await client.get("/api/admin/v1/instances", headers=h)).json()["items"]
        assert [i["status"] for i in listed if i["uuid"] == uuid] == ["stopped"]

    async def test_unfreeze_does_not_auto_start(self, client, sm, fake):
        """Unfreezing does not start instances."""
        h = await admin_headers(sm, client)
        _uh, uuid, user_id = await provision_running(client, sm, fake, "u13600000091@test.local")
        await client.post(
            f"/api/admin/v1/tenants/{user_id}/freeze", json={"reason": "investigation"}, headers=h
        )
        await drain(sm)
        await reconcile_once(sm)
        resp = await client.post(
            f"/api/admin/v1/tenants/{user_id}/unfreeze",
            json={"reason": "investigation finished"},
            headers=h,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "active"
        listed = (await client.get("/api/admin/v1/instances", headers=h)).json()["items"]
        assert [i["status"] for i in listed if i["uuid"] == uuid] == ["stopped"]

    @pytest.mark.parametrize("action", ["freeze", "unfreeze"])
    async def test_deleted_account_keeps_its_status(self, client, sm, action):
        """A scrubbed account set back to active (or frozen) reads as a live user again."""
        from app.modules.account.models import User
        from app.modules.account.service import scrub_deleted_account

        h = await admin_headers(sm, client)
        _uh, user_id = await user_headers_with_id(client, f"u1360000009{len(action)}@test.local")
        async with sm() as session:
            scrub_deleted_account(await session.get_one(User, user_id))
            await session.commit()
        resp = await client.post(
            f"/api/admin/v1/tenants/{user_id}/{action}", json={"reason": "x"}, headers=h
        )
        assert resp.status_code == 409 and resp.json()["message_key"] == "account.accountDeleted"
        async with sm() as session:
            assert (await session.get_one(User, user_id)).status == "deleted"


class TestAdminSearch:
    """Find people by phone, orders by order number, instances by node."""

    async def test_tenant_lookup_by_email_and_phone(self, client, sm, fake):
        h = await admin_headers(sm, client)
        a = (await register(client, "u13611110001@test.local"))["user"]["id"]
        b = (await register(client, "u13622220002@test.local"))["user"]["id"]
        async with sm() as session:
            await session.execute(update(User).where(User.id == b).values(phone="+8613622220002"))
            await session.commit()

        exact = (
            await client.get(
                "/api/admin/v1/tenants", params={"q": "u13611110001@test.local"}, headers=h
            )
        ).json()["items"]
        assert [t["id"] for t in exact] == [a]
        assert exact[0]["email_masked"] == "u***@test.local"
        prefix = (
            await client.get("/api/admin/v1/tenants", params={"q": "u1362222"}, headers=h)
        ).json()["items"]
        assert [t["id"] for t in prefix] == [b]
        by_phone = (
            await client.get("/api/admin/v1/tenants", params={"q": "+8613622220002"}, headers=h)
        ).json()["items"]
        assert [t["id"] for t in by_phone] == [b] and by_phone[0]["phone_masked"] == "+86****0002"
        suffix = (
            await client.get("/api/admin/v1/tenants", params={"q": "0002"}, headers=h)
        ).json()["items"]
        assert [t["id"] for t in suffix] == [b]

    async def test_tenant_search_escapes_like_metachars(self, client, sm, fake):
        """The LIKE metacharacters in q match literally; email-prefix search works."""
        h = await admin_headers(sm, client)
        a = (await register(client, "u13611110001@test.local"))["user"]["id"]

        pct = (await client.get("/api/admin/v1/tenants", params={"q": "%"}, headers=h)).json()
        assert pct["items"] == []
        underscore = (
            await client.get("/api/admin/v1/tenants", params={"q": "_"}, headers=h)
        ).json()
        assert underscore["items"] == []
        resp = await client.get("/api/admin/v1/tenants", params={"q": "u1361111"}, headers=h)
        assert [t["id"] for t in resp.json()["items"]] == [a]

    async def test_tenant_order_asc_desc_with_cursor(self, client, sm, fake):
        """Registration order (id) ascending / descending: cursor semantics flip with the direction,
        paging has no duplicates or gaps."""
        h = await admin_headers(sm, client)
        await register(client, "u13655510001@test.local")
        await register(client, "u13655510002@test.local")
        await register(client, "u13655510003@test.local")

        desc = (await client.get("/api/admin/v1/tenants", headers=h)).json()["items"]
        assert [t["id"] for t in desc] == sorted((t["id"] for t in desc), reverse=True)
        page1 = (
            await client.get(
                "/api/admin/v1/tenants", params={"order": "asc", "limit": 2}, headers=h
            )
        ).json()
        assert [t["id"] for t in page1["items"]] == sorted(t["id"] for t in page1["items"])
        page2 = (
            await client.get(
                "/api/admin/v1/tenants",
                params={"order": "asc", "limit": 2, "cursor": page1["next_cursor"]},
                headers=h,
            )
        ).json()
        asc_ids = [t["id"] for t in page1["items"] + page2["items"]]
        assert asc_ids == sorted(asc_ids)
        assert len(asc_ids) == len(set(asc_ids))

    async def test_tenant_list_and_search_are_not_audited(self, client, sm, fake):
        """Listing and searching tenants return masked handles and write no audit row."""
        from app.core.audit import AuditLog

        h = await admin_headers(sm, client)
        await register(client, "u13611110003@test.local")
        await client.get("/api/admin/v1/tenants", headers=h)
        await client.get(
            "/api/admin/v1/tenants", params={"q": "u13611110003@test.local"}, headers=h
        )
        async with sm() as session:
            rows = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action.like("%GET /api/admin/v1/tenants%"))
                    )
                )
                .scalars()
                .all()
            )
        assert rows == []

    async def test_instance_lookup_by_node_and_name(self, client, sm, fake):
        h = await admin_headers(sm, client)
        _uh, uuid, user_id = await provision_running(client, sm, fake, "u13611110004@test.local")
        by_node = (
            await client.get(
                "/api/admin/v1/instances", params={"node_name": "fake-node-1"}, headers=h
            )
        ).json()["items"]
        assert [i["uuid"] for i in by_node] == [uuid]
        assert by_node[0]["user_id"] == user_id
        assert by_node[0]["node_name"] == "fake-node-1"
        by_uuid = (
            await client.get("/api/admin/v1/instances", params={"q": uuid[:8]}, headers=h)
        ).json()["items"]
        assert [i["uuid"] for i in by_uuid] == [uuid]
        assert (
            await client.get("/api/admin/v1/instances", params={"node_name": "nope"}, headers=h)
        ).json()["items"] == []

    async def test_node_shown_only_while_the_pod_is_there(self, client, sm, fake):
        """A stopped instance is not listed under the node it ran on; the node is kept as its
        last node. Broken = the list shows a node the instance no longer occupies."""
        h = await admin_headers(sm, client)
        _uh, running, user_id = await provision_running(client, sm, fake, "u13611110014@test.local")
        _id, stopped = await seed_instance(
            sm, user_id=user_id, status="stopped", node_name="fake-node-1", wallet_credit=False
        )
        rows = {
            i["uuid"]: i
            for i in (
                await client.get("/api/admin/v1/instances", params={"user_id": user_id}, headers=h)
            ).json()["items"]
        }
        assert (rows[running]["node_name"], rows[running]["last_node_name"]) == (
            "fake-node-1",
            "fake-node-1",
        )
        assert (rows[stopped]["node_name"], rows[stopped]["last_node_name"]) == (
            None,
            "fake-node-1",
        )
        by_node = (
            await client.get(
                "/api/admin/v1/instances", params={"node_name": "fake-node-1"}, headers=h
            )
        ).json()["items"]
        assert [i["uuid"] for i in by_node] == [running]

    async def test_order_lookup_by_order_no(self, client, sm, fake):
        from app.modules.billing.models import Order

        h = await admin_headers(sm, client)
        async with sm() as session:
            for no in ("SDL-A", "SDL-B"):
                session.add(
                    Order(
                        order_no=no,
                        user_id=1,
                        amount=Decimal("10.00"),
                        channel="mock",
                        expires_at=now_utc() + timedelta(minutes=30),
                    )
                )
            await session.commit()
        found = (
            await client.get("/api/admin/v1/orders", params={"order_no": "SDL-B"}, headers=h)
        ).json()["items"]
        assert [o["order_no"] for o in found] == ["SDL-B"]


class TestTenantLookupById:
    async def test_numeric_q_hits_user_id(self, client, sm, fake):
        """A digits-only q hits user_id exactly (listed first)."""
        h = await admin_headers(sm, client)
        data = await register(client, "u13633330003@test.local")
        uid = data["user"]["id"]
        async with sm() as session:
            await session.execute(update(User).where(User.id == uid).values(phone="+8613633330003"))
            await session.commit()

        resp = await client.get("/api/admin/v1/tenants", params={"q": str(uid)}, headers=h)
        rows = resp.json()["items"]
        assert rows[0]["id"] == uid
        assert (
            await client.get("/api/admin/v1/tenants", params={"q": "99999999"}, headers=h)
        ).json()["items"] == []
        resp = await client.get("/api/admin/v1/tenants", params={"q": "0003"}, headers=h)
        rows = resp.json()["items"]
        assert any(t["id"] == uid for t in rows)


class TestAdjustContext:
    async def test_context_and_unknown_user(self, client, sm, fake):
        """Adjustment context: masked phone + current balance + last 3 ledger rows + running count;
        unknown id → 404."""
        _headers, _uuid, user_id = await provision_running(client, sm, fake)
        fin = await admin_headers(sm, client, role="finance", username="fin-ctx")

        resp = await client.get(f"/api/admin/v1/tenants/{user_id}/adjust-context", headers=fin)
        assert resp.status_code == 200, resp.text
        ctx = resp.json()
        assert ctx["user_id"] == user_id
        assert ctx["email_masked"] == "u***@test.local"
        assert ctx["balance"] == "100.00"
        assert ctx["running_instances"] == 1
        assert len(ctx["recent_ledger"]) >= 1

        resp = await client.get("/api/admin/v1/tenants/999999/adjust-context", headers=fin)
        assert resp.status_code == 404

    async def test_create_unknown_user_rejected(self, client, sm, fake):
        """An adjustment for an unknown tenant → 404."""
        fin = await admin_headers(sm, client, role="finance", username="fin-ghost")
        resp = await client.post(
            "/api/admin/v1/adjustments",
            json={"user_id": 999999, "amount": "10.00", "reason": "test"},
            headers=fin,
        )
        assert resp.status_code == 404

    async def test_create_over_cap_rejected(self, client, sm, fake):
        """Absolute cap per adjustment ADJUST_MAX_ABS."""
        _headers, user_id = await user_headers_with_id(client, "u13900000772@test.local")
        fin = await admin_headers(sm, client, role="finance", username="fin-cap")

        for amount in ("100000.01", "-200000.00"):
            resp = await client.post(
                "/api/admin/v1/adjustments",
                json={"user_id": user_id, "amount": amount, "reason": "over the cap"},
                headers=fin,
            )
            assert resp.status_code == 400
            assert resp.json()["code"] == "VALIDATION_ERROR"
        resp = await client.post(
            "/api/admin/v1/adjustments",
            json={"user_id": user_id, "amount": "100000.00", "reason": "boundary value"},
            headers=fin,
        )
        assert resp.status_code == 201, resp.text


class TestOverview:
    async def test_exact_counts(self, client, sm, fake):
        """The overview aggregates by exact COUNT."""
        _headers, _uuid, user_id = await provision_running(client, sm, fake)
        await seed_node_spec(sm, node_name="gpu-a1", pool_label="hami", gpu_count=8, gpu_used=3)
        await seed_node_spec(
            sm, node_name="gpu-b1", pool_label="hami", gpu_count=8, gpu_used=0, status="NotReady"
        )
        await seed_node_spec(
            sm, node_name="gpu-c1", pool_label="kata", gpu_count=4, gpu_used=0, status="Missing"
        )

        ah = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/overview", headers=ah)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["instances_by_status"]["running"] == 1
        assert body["tenants_total"] >= 1
        assert body["paying_tenants"] == 0
        assert body["nodes_total"] == 3
        assert body["nodes_ready"] == 1
        assert body["nodes_missing"] == 1
        hami = next(p for p in body["pools"] if p["pool"] == "hami")
        assert hami["gpu_total"] == 16
        assert hami["ready_gpu_total"] == 8

        async with sm() as session:
            session.add(
                BalanceLedger(
                    user_id=user_id,
                    type="consume",
                    amount=Decimal("-1.00"),
                    balance_after=Decimal("99.00"),
                )
            )
            await session.commit()
        body = (await client.get("/api/admin/v1/overview", headers=ah)).json()
        assert body["paying_tenants"] == 1

    async def test_sku_impact(self, client, sm, fake):
        """Price-change impact: the SKU's active instances / affected users / occupied cards."""
        from app.modules.orchestrator.models import Instance

        await provision_running(client, sm, fake)
        async with sm() as session:
            sku_id = (await session.execute(select(Instance.sku_id))).scalar_one()
        ah = await admin_headers(sm, client, role="ops")
        resp = await client.get(f"/api/admin/v1/skus/{sku_id}/impact", headers=ah)
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "sku_id": sku_id,
            "active_instances": 1,
            "active_users": 1,
            "active_gpus": 1,
        }


class TestAuditPagination:
    async def test_bad_cursor_400(self, client, sm):
        """An invalid cursor is 400."""
        ah = await admin_headers(sm, client, role="admin")

        resp = await client.get("/api/admin/v1/audit", params={"cursor": "!!!"}, headers=ah)
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "common.badCursor"


class TestTenantRealnameExposure:
    """KYC exposure: masked by default; reveal shows plaintext (not for readonly) and every
    plaintext read lands in the audit."""

    async def _realname_user(self, client, sm) -> int:
        """Enable real_name_enabled, inject an always-passing fake provider and populate the KYC
        fields
        through the real submit path."""
        from app.core.config import get_settings
        from app.modules.account import service as account_service
        from app.modules.account.kyc import KycResult, KycSubject, set_kyc_provider

        class _Pass:
            name = "fake"

            async def verify(self, subject: KycSubject) -> KycResult:
                return KycResult(True, "fake", identity_key=subject.identity_number)

        data = await register(client, "u13655550001@test.local")
        uid = data["user"]["id"]
        async with sm() as session:
            await session.execute(update(User).where(User.id == uid).values(phone="+8613655550001"))
            await session.commit()
        set_kyc_provider(_Pass())
        settings = get_settings()
        previous_profile = settings.compliance_profile
        settings.compliance_profile = "cn"
        try:
            await set_platform_setting(sm, "real_name_enabled", "true")
            async with sm() as session:
                user = await account_service.get_user(session, uid)
                await account_service.submit_kyc(
                    session,
                    user,
                    "张三",  # cjk-ok
                    "110101199001011237",  # cjk-ok
                )  # cjk-ok
        finally:
            set_kyc_provider(None)
            settings.compliance_profile = previous_profile
        return uid

    async def test_default_masked_for_all_roles_and_no_audit(self, client, sm, fake):
        """Default (any role): the name keeps its first character; a masked response writes no KYC
        read audit."""
        from app.core.audit import AuditLog

        uid = await self._realname_user(client, sm)
        for role in ("readonly", "ops", "finance"):
            headers = await admin_headers(sm, client, role=role, username=f"rn-{role}")
            rows = (await client.get("/api/admin/v1/tenants", headers=headers)).json()["items"]
            me = next(t for t in rows if t["id"] == uid)
            assert me["kyc_status"] == "verified"
            assert me["kyc_name"] == "张*", role  # cjk-ok
        async with sm() as session:
            hits = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.target.like("tenant-realname:%"))
                    )
                )
                .scalars()
                .all()
            )
        assert hits == []

    async def test_readonly_cannot_reveal(self, client, sm, fake):
        """readonly cannot reveal (403) and the refusal exposes nothing."""
        await self._realname_user(client, sm)
        ro = await admin_headers(sm, client, role="readonly")
        resp = await client.get("/api/admin/v1/tenants?reveal=true", headers=ro)
        assert resp.status_code == 403
        assert "张三" not in resp.text  # cjk-ok

    async def test_reveal_sees_plaintext_and_is_audited_without_a_reason(self, client, sm, fake):
        """reveal needs no reason: plaintext, and exactly one audit row with the row count."""
        from app.core.audit import AuditLog

        uid = await self._realname_user(client, sm)
        ah = await admin_headers(sm, client, role="ops")
        resp = await client.get("/api/admin/v1/tenants?reveal=true", headers=ah)
        assert resp.status_code == 200, resp.text
        me = next(t for t in resp.json()["items"] if t["id"] == uid)
        assert me["kyc_status"] == "verified"
        assert me["kyc_name"] == "张三"  # cjk-ok
        assert me["kyc_identity_masked"] and "110101199001011237" not in resp.text
        async with sm() as session:
            hits = (
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.target == "tenant-realname:reveal")
                    )
                )
                .scalars()
                .all()
            )
        assert len(hits) == 1
        assert hits[0].action == "admin.GET /api/admin/v1/tenants"
        assert (hits[0].action_key, hits[0].category) == ("admin_list_tenants", "operator")
        assert hits[0].detail == {"rows": 1}


class TestTenantQuotaOverride:
    """Quota overrides: override wins over policy/env; clearing restores the default chain;
    updated_by is stored; the note is optional and the change is recorded either way."""

    async def test_override_caps_disks_then_clear_restores(self, client, sm, fake):
        headers, user_id, _key = await funded_user(client, sm, "u13655550002@test.local")
        ah = await admin_headers(sm, client, role="ops")

        resp = await client.put(
            f"/api/admin/v1/tenants/{user_id}/quota",
            json={"max_disks": 1, "note": "abuse prevention, one disk only"},
            headers=ah,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["max_disks"] == 1 and body["effective_max_disks"] == 1
        assert body["note"] == "abuse prevention, one disk only"

        async with sm() as session:
            admin_id = (
                await session.execute(select(AdminUser.id).where(AdminUser.username == "ops-user"))
            ).scalar_one()
        assert body["updated_by"] == admin_id and body["updated_at"]
        assert body["updated_by_name"] == "ops-user"

        await create_disk(client, headers, name="d1", size_gb=50)
        blocked = await client.post(
            "/api/v1/disks", json={"name": "d2", "size_gb": 50}, headers=headers
        )
        assert blocked.status_code == 400
        assert blocked.json()["message_key"] == "disks.countQuota"
        assert blocked.json()["params"]["max"] == 1

        resp = await client.put(f"/api/admin/v1/tenants/{user_id}/quota", json={}, headers=ah)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["max_disks"] is None and body["effective_max_disks"] == 20
        assert body["updated_by"] is None
        got = (await client.get(f"/api/admin/v1/tenants/{user_id}/quota", headers=ah)).json()
        assert got["max_disks"] is None and got["effective_max_disks"] == 20
        await create_disk(client, headers, name="d2", size_gb=50, mount_path="/data2")

        from app.core.audit import AuditLog

        async with sm() as session:
            rows = (
                (
                    await session.execute(
                        select(AuditLog)
                        .where(
                            AuditLog.action == f"admin.PUT /api/admin/v1/tenants/{user_id}/quota"
                        )
                        .order_by(AuditLog.id)
                    )
                )
                .scalars()
                .all()
            )
        assert len(rows) == 2
        assert rows[0].detail["note"] == "abuse prevention, one disk only"
        assert "note" not in rows[-1].detail
        assert rows[-1].detail["after"] == {
            "max_gpus": None,
            "max_instances": None,
            "max_disks": None,
        }


class TestAdminInstanceEvents:
    """Admin instance event timeline: readable by every role, newest first, cursor pagination;
    non-admin credentials refused."""

    async def test_events_desc_and_cursor(self, client, sm, fake):
        _uh, uuid, _uid = await provision_running(client, sm, fake)
        ah = await admin_headers(sm, client, role="readonly")

        resp = await client.get(f"/api/admin/v1/instances/{uuid}/events", headers=ah)
        assert resp.status_code == 200, resp.text
        page = resp.json()
        ids = [e["id"] for e in page["items"]]
        assert len(ids) >= 2
        assert ids == sorted(ids, reverse=True)

        p1 = (await client.get(f"/api/admin/v1/instances/{uuid}/events?limit=1", headers=ah)).json()
        assert len(p1["items"]) == 1 and p1["next_cursor"]

    async def test_unknown_uuid_404(self, client, sm, fake):
        await provision_running(client, sm, fake)
        ah = await admin_headers(sm, client, role="ops")
        resp = await client.get("/api/admin/v1/instances/nope-uuid/events", headers=ah)
        assert resp.status_code == 404


class TestAdminListPagination:
    """Filter parameters and limit of the admin list endpoints."""

    async def test_orders_cursor_and_day_filter(self, client, sm, fake):
        """Orders: cursor walk; day=YYYY-MM-DD keeps that day's orders only."""
        from app.modules.billing.models import Order

        h = await admin_headers(sm, client, role="finance")
        async with sm() as session:
            for i in range(3):
                session.add(
                    Order(
                        order_no=f"SDL-PAGE-{i}",
                        user_id=1,
                        amount=Decimal("10.00"),
                        channel="mock",
                        expires_at=now_utc() + timedelta(minutes=30),
                    )
                )
            await session.commit()
        async with sm() as session:
            oldest = (
                await session.execute(select(Order).where(Order.order_no == "SDL-PAGE-0"))
            ).scalar_one()
            oldest.created_at = now_utc() - timedelta(days=1)
            await session.commit()

        today = now_utc().date().isoformat()
        today_rows = (
            await client.get("/api/admin/v1/orders", params={"day": today}, headers=h)
        ).json()["items"]
        assert {o["order_no"] for o in today_rows} == {"SDL-PAGE-1", "SDL-PAGE-2"}
        yesterday = (now_utc() - timedelta(days=1)).date().isoformat()
        y_rows = (
            await client.get("/api/admin/v1/orders", params={"day": yesterday}, headers=h)
        ).json()["items"]
        assert [o["order_no"] for o in y_rows] == ["SDL-PAGE-0"]
        bad = await client.get("/api/admin/v1/orders", params={"day": "2026-13-99"}, headers=h)
        assert bad.status_code == 400

        p1 = (await client.get("/api/admin/v1/orders", params={"limit": 2}, headers=h)).json()
        assert len(p1["items"]) == 2 and p1["next_cursor"]

    async def test_adjustments_cursor_and_filters(self, client, sm, fake):
        """Adjustments: user_id filter + cursor walk, newest first."""

        _headers, _uuid, user_id = await provision_running(
            client, sm, fake, "u13677780003@test.local"
        )
        fin = await admin_headers(sm, client, role="finance", username="fin-page")
        async with sm() as session:
            creator = (
                await session.execute(select(AdminUser.id).where(AdminUser.username == "fin-page"))
            ).scalar_one()
            for i in range(3):
                await finance_service.create_adjustment(
                    session,
                    user_id=user_id,
                    amount="1.00",
                    reason=f"paging walk {i}",
                    created_by=creator,
                )
        p1 = (
            await client.get("/api/admin/v1/adjustments", params={"limit": 2}, headers=fin)
        ).json()
        assert len(p1["items"]) == 2 and p1["next_cursor"]
        p2 = (
            await client.get(
                "/api/admin/v1/adjustments",
                params={"limit": 2, "cursor": p1["next_cursor"]},
                headers=fin,
            )
        ).json()
        assert [a["reason"] for a in p1["items"] + p2["items"]] == [
            "paging walk 2",
            "paging walk 1",
            "paging walk 0",
        ]
        by_user = (
            await client.get("/api/admin/v1/adjustments", params={"user_id": user_id}, headers=fin)
        ).json()["items"]
        assert len(by_user) == 3
        ghost = (
            await client.get("/api/admin/v1/adjustments", params={"user_id": 999999}, headers=fin)
        ).json()["items"]
        assert ghost == []


class TestRealNameIdentityCap:
    async def test_same_id_number_bound_accounts_capped(self, client, sm, monkeypatch):
        from app.core.config import get_settings
        from app.modules.account import service as account_service
        from app.modules.account.kyc import KycResult, KycSubject, set_kyc_provider

        class _Pass:
            name = "fake"

            async def verify(self, subject: KycSubject) -> KycResult:
                return KycResult(True, "fake", identity_key=subject.identity_number)

        monkeypatch.setattr(get_settings(), "real_name_max_accounts_per_identity", 1)
        a = (await register(client, "u13655550101@test.local"))["user"]["id"]
        b = (await register(client, "u13655550102@test.local"))["user"]["id"]
        monkeypatch.setattr(get_settings(), "compliance_profile", "cn")
        async with sm() as session:
            await session.execute(update(User).where(User.id == a).values(phone="+8613655550101"))
            await session.execute(update(User).where(User.id == b).values(phone="+8613655550102"))
            await session.commit()
        set_kyc_provider(_Pass())
        try:
            await set_platform_setting(sm, "real_name_enabled", "true")
            async with sm() as session:
                ua = await account_service.get_user(session, a)
                await account_service.submit_kyc(
                    session,
                    ua,
                    "张三",  # cjk-ok
                    "110101199001011237",  # cjk-ok
                )  # cjk-ok
                assert ua.kyc_identity_hmac and ua.kyc_identity_masked == "1101************37"
            async with sm() as session:
                ub = await account_service.get_user(session, b)
                with pytest.raises(AppError) as exc:
                    await account_service.submit_kyc(
                        session,
                        ub,
                        "李四",  # cjk-ok
                        "110101199001011237",  # cjk-ok
                    )  # cjk-ok
                assert exc.value.message_key == "account.realNameIdentityLimit"
            async with sm() as session:
                assert (await account_service.get_user(session, b)).kyc_status != "verified"
        finally:
            set_kyc_provider(None)
