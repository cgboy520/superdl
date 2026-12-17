"""In-app notifications, warning dedup and the Alertmanager ingestion contract."""

import copy
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.core.timeutil import now_utc
from app.modules.billing import wallet
from app.modules.billing.patrol import balance_patrol
from app.modules.notify import service as notify_service
from app.modules.notify.models import AdminAlert, Notification
from tests.helpers import (
    admin_headers,
    get_instance,
    provision_running,
    set_platform_setting,
    user_headers_with_id,
)

pytestmark = pytest.mark.usefixtures("fake")


AM_HEADERS = {"Authorization": "Bearer test-alertmanager-token"}

AM_PAYLOAD = {
    "alerts": [
        {
            "fingerprint": "abc123",
            "startsAt": "2026-08-19T10:00:00Z",
            "labels": {
                "alertname": "GPUXidCriticalError",
                "severity": "critical",
                "namespace": "tenant-1",
                "hostname": "gpu-01",
            },
            "annotations": {"summary": "GPU Xid 79 fatal error on node gpu-01"},
        }
    ]
}


def am_payload_for(user_id: int) -> dict:
    """Tenant variant of AM_PAYLOAD: the namespace points at a real registered user."""
    payload = copy.deepcopy(AM_PAYLOAD)
    payload["alerts"][0]["labels"]["namespace"] = f"tenant-{user_id}"
    return payload


def am_alert(fingerprint: str, rule: str, *, severity: str = "warning", **fields) -> dict:
    """One Alertmanager alert; fields override status / startsAt / endsAt / labels."""
    labels = {"alertname": rule, "severity": severity, **fields.pop("labels", {})}
    return {
        "fingerprint": fingerprint,
        "status": "firing",
        "startsAt": "2026-08-19T10:00:00Z",
        "labels": labels,
        "annotations": {"summary": f"{rule} summary"},
        **fields,
    }


async def post_am(client, *alerts: dict) -> int:
    resp = await client.post(
        "/api/v1/webhooks/alertmanager", json={"alerts": list(alerts)}, headers=AM_HEADERS
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["ingested"]


async def alert_rows(sm, rule: str | None = None) -> list[AdminAlert]:
    async with sm() as session:
        stmt = select(AdminAlert).order_by(AdminAlert.id)
        if rule:
            stmt = stmt.where(AdminAlert.rule == rule)
        return list((await session.execute(stmt)).scalars())


class TestBalanceWarnNotification:
    async def test_unread_count_endpoint(self, client, sm, fake):
        """Unread count endpoint: decreases after marking read."""
        headers, user_id = await user_headers_with_id(client, "u13700000061@test.local")
        async with sm() as session:
            for i in range(3):
                session.add(
                    Notification(
                        user_id=user_id,
                        type="instance",
                        title=f"notice {i}",
                        content="x",
                        dedup_key=f"t-unread:{user_id}:{i}",
                    )
                )
            await session.commit()
        resp = await client.get("/api/v1/notifications/unread-count", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["unread_count"] == 3
        first = (await client.get("/api/v1/notifications", headers=headers)).json()["items"][0]
        await client.post(f"/api/v1/notifications/{first['id']}/read", headers=headers)
        resp = await client.get("/api/v1/notifications/unread-count", headers=headers)
        assert resp.json()["unread_count"] == 2

    async def test_patrol_writes_notification_with_dedup(self, client, sm, fake):
        """Low balance warning: counts records warned, the instance keeps running; repeated patrols
        the same day keep one notification by dedup key."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        from decimal import Decimal

        async with sm() as session:
            balance = await wallet.get_balance(session, user_id)
            await wallet.debit(
                session, user_id, balance - Decimal("5.00"), type_="adjust", allow_negative=True
            )
            await session.commit()

        counts = await balance_patrol(sm)
        assert counts["warned"] == 1
        await balance_patrol(sm)

        rows = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        warns = [r for r in rows if r["type"] == "balance_warn"]
        assert len(warns) == 1
        assert "hours" in warns[0]["content"]
        assert (await get_instance(client, headers, uuid))["status"] == "running"

    async def test_read_all_marks_everything_and_is_idempotent(self, client, sm, fake):
        """Mark all read: several unread cleared at once; repeating is an idempotent 204."""
        headers, user_id = await user_headers_with_id(client, "u13700000064@test.local")
        async with sm() as session:
            for i in range(3):
                session.add(
                    Notification(
                        user_id=user_id, type="account", title=f"t{i}", content="c", severity="info"
                    )
                )
            await session.commit()
        unread = (
            await client.get("/api/v1/notifications", params={"unread": True}, headers=headers)
        ).json()["items"]
        assert len(unread) == 3

        resp = await client.post("/api/v1/notifications/read-all", headers=headers)
        assert resp.status_code == 204
        unread = (
            await client.get("/api/v1/notifications", params={"unread": True}, headers=headers)
        ).json()["items"]
        assert unread == []
        resp = await client.post("/api/v1/notifications/read-all", headers=headers)
        assert resp.status_code == 204
        all_items = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert len(all_items) == 3

    async def test_read_all_scoped_to_self(self, client, sm, fake):
        """Mark all read touches only the caller: other users' unread stay."""
        headers, user_id = await user_headers_with_id(client, "u13700000065@test.local")
        async with sm() as session:
            session.add(
                Notification(
                    user_id=user_id, type="account", title="mine", content="c", severity="info"
                )
            )
            session.add(
                Notification(
                    user_id=user_id + 999,
                    type="account",
                    title="other",
                    content="c",
                    severity="info",
                )
            )
            await session.commit()
        resp = await client.post("/api/v1/notifications/read-all", headers=headers)
        assert resp.status_code == 204
        async with sm() as session:
            rows = (await session.execute(select(Notification))).scalars().all()
        by_title = {r.title: r for r in rows}
        assert by_title["mine"].read_at is not None
        assert by_title["other"].read_at is None

    async def test_list_pagination_beyond_50(self, client, sm, fake):
        """Notification limit/cursor paging, descending, no duplicates, no gaps."""
        headers, user_id = await user_headers_with_id(client, "u13700000066@test.local")
        async with sm() as session:
            for i in range(60):
                session.add(
                    Notification(
                        user_id=user_id,
                        type="announcement",
                        title=f"announcement {i}",
                        content="c",
                        severity="info",
                    )
                )
            await session.commit()

        page1 = (
            await client.get("/api/v1/notifications", params={"limit": 50}, headers=headers)
        ).json()
        assert len(page1["items"]) == 50
        assert page1["next_cursor"] is not None
        page2 = (
            await client.get(
                "/api/v1/notifications",
                params={"limit": 50, "cursor": page1["next_cursor"]},
                headers=headers,
            )
        ).json()
        ids = [n["id"] for n in page1["items"] + page2["items"]]
        assert ids == sorted(ids, reverse=True)
        assert len(ids) == 60
        assert page2["next_cursor"] is None


class TestAlertmanagerWebhook:
    async def test_critical_alert_sms_to_oncall(self, client, sm, fake):
        """critical platform alert: with an on-call phone configured it goes out as SMS via outbox,
        replay is idempotent."""
        from app.core.outbox import OutboxTask

        await set_platform_setting(sm, "oncall_phone", "+8613900001111")
        resp = await client.post(
            "/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS
        )
        assert resp.status_code == 200
        assert resp.json()["ingested"] == 1

        async with sm() as session:
            tasks = list(
                (
                    await session.execute(select(OutboxTask).where(OutboxTask.type == "notify.sms"))
                ).scalars()
            )
        assert any(t.payload.get("phone") == "+8613900001111" for t in tasks)

    async def test_ingest_and_dedup(self, client, sm, fake):
        from app.core.outbox import OutboxTask

        headers, _uuid, _user_id = await provision_running(client, sm, fake)
        resp = await client.post(
            "/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS
        )
        assert resp.status_code == 200
        assert resp.json()["ingested"] == 1
        async with sm() as session:
            sms_tasks = list(
                (
                    await session.execute(select(OutboxTask).where(OutboxTask.type == "notify.sms"))
                ).scalars()
            )
        resp = await client.post(
            "/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS
        )
        assert resp.json()["ingested"] == 0
        async with sm() as session:
            again = list(
                (
                    await session.execute(select(OutboxTask).where(OutboxTask.type == "notify.sms"))
                ).scalars()
            )
        assert len(again) == len(sms_tasks)

        rows = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any(r["type"] == "gpu_fault" for r in rows)

        ah = await admin_headers(sm, client, role="ops")
        alerts = (await client.get("/api/admin/v1/alerts", headers=ah)).json()["items"]
        assert any(a["rule"] == "GPUXidCriticalError" for a in alerts)

    async def test_token_enforced_when_configured(self, client, sm, fake, monkeypatch):
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "alertmanager_token", "s3cret")
        resp = await client.post(
            "/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS
        )
        assert resp.status_code == 401
        resp = await client.post(
            "/api/v1/webhooks/alertmanager",
            json=AM_PAYLOAD,
            headers={"Authorization": "Bearer s3cret"},
        )
        assert resp.status_code == 200

    async def test_arrears_notice_recorded(self, client, sm, fake):
        _headers, _uuid, user_id = await provision_running(client, sm, fake)
        async with sm() as session:
            balance = await wallet.get_balance(session, user_id)
            await wallet.debit(session, user_id, balance, type_="adjust", allow_negative=True)
            await session.commit()
        await balance_patrol(sm)
        async with sm() as session:
            rows = (await session.execute(select(Notification))).scalars().all()
        assert any(r.type == "arrears" for r in rows)


class TestAlertLifecycle:
    """One row per ongoing problem: repeats fold, a resolve closes, a re-fire reopens and counts."""

    async def test_repeat_keeps_one_row_and_one_sms(self, client, sm, fake):
        """A repeat of a firing alert neither adds a row nor texts the on-call again."""
        from app.core.outbox import OutboxTask

        await set_platform_setting(sm, "oncall_phone", "+8613900001111")
        fire = am_alert("fp-repeat", "NodeDown", severity="critical")
        assert await post_am(client, fire) == 1
        assert await post_am(client, fire) == 0
        rows = await alert_rows(sm, "NodeDown")
        assert len(rows) == 1 and rows[0].occurrences == 1
        async with sm() as session:
            sms = (
                (await session.execute(select(OutboxTask).where(OutboxTask.type == "notify.sms")))
                .scalars()
                .all()
            )
        assert len(sms) == 1

    async def test_resolve_closes_and_refire_reopens_with_a_count(self, client, sm, fake):
        fire = am_alert("fp-cycle", "ApiHighErrorRate")
        await post_am(client, fire)
        await post_am(client, {**fire, "status": "resolved", "endsAt": "2026-08-19T10:30:00Z"})
        row = (await alert_rows(sm, "ApiHighErrorRate"))[0]
        assert (row.state, row.resolved_reason) == ("resolved", "resolved")
        ops = await admin_headers(sm, client, role="ops")
        open_rules = [
            a["rule"]
            for a in (await client.get("/api/admin/v1/alerts", headers=ops)).json()["items"]
        ]
        assert "ApiHighErrorRate" not in open_rules
        resolved = (
            await client.get("/api/admin/v1/alerts", params={"state": "resolved"}, headers=ops)
        ).json()["items"]
        assert [a["rule"] for a in resolved] == ["ApiHighErrorRate"]

        assert await post_am(client, {**fire, "startsAt": "2026-08-19T11:00:00Z"}) == 1
        rows = await alert_rows(sm, "ApiHighErrorRate")
        assert len(rows) == 1 and rows[0].id == row.id
        assert (rows[0].state, rows[0].occurrences, rows[0].resolved_at) == ("firing", 2, None)

    async def test_out_of_order_resolve_is_ignored(self, client, sm, fake):
        """A resolve that ended before the row's latest fire belongs to an earlier episode."""
        fire = am_alert("fp-order", "DiskPressure", startsAt="2026-08-19T12:00:00Z")
        await post_am(client, fire)
        await post_am(client, {**fire, "status": "resolved", "endsAt": "2026-08-19T11:00:00Z"})
        await post_am(client, am_alert("fp-unknown", "Ghost", status="resolved"))
        assert (await alert_rows(sm, "DiskPressure"))[0].state == "firing"
        assert await alert_rows(sm, "Ghost") == []

    async def test_the_reporting_pod_is_not_kept_as_the_object(self, client, sm, fake):
        """A platform metric carries the pod that reported it, a kube-state-metrics series the pod
        it describes, an aggregated rule only what it grouped by. Broken = the alert list names
        the API or worker replica as the object of a billing or audit alert."""
        own = {"job": "superdl-worker", "namespace": "superdl", "pod": "superdl-worker-0"}
        await post_am(
            client,
            am_alert("fp-own", "SettlementFailed", labels={**own, "container": "worker"}),
            am_alert(
                "fp-ksm",
                "KubePodCrashLooping",
                labels={"job": "kube-state-metrics", "namespace": "tenant-7", "pod": "inst-1"},
            ),
            am_alert("fp-agg", "TenantEgressHigh", labels={"namespace": "tenant-7"}),
            am_alert("fp-task", "OutboxTaskDead", labels={**own, "task_type": "instance.converge"}),
        )
        rows = {r.rule: r for r in await alert_rows(sm)}
        assert (rows["SettlementFailed"].labels, rows["SettlementFailed"].target_kind) == ({}, None)
        assert rows["OutboxTaskDead"].labels == {"task_type": "instance.converge"}
        assert rows["KubePodCrashLooping"].labels == {"namespace": "tenant-7", "pod": "inst-1"}
        assert rows["KubePodCrashLooping"].target_id == "7"
        assert (rows["TenantEgressHigh"].target_kind, rows["TenantEgressHigh"].target_id) == (
            "tenant",
            "7",
        )

    async def test_a_repeat_rewrites_the_stored_labels(self, client, sm, fake):
        """A row stored with the reporter's labels drops them at the next repeat."""
        fire = am_alert(
            "fp-heal", "AuditWriteFailed", labels={"job": "superdl-api", "pod": "superdl-api-0"}
        )
        await post_am(client, fire)
        async with sm() as session:
            await session.execute(
                update(AdminAlert)
                .where(AdminAlert.rule == "AuditWriteFailed")
                .values(labels={"pod": "superdl-api-0"})
            )
            await session.commit()
        await post_am(client, fire)
        (row,) = await alert_rows(sm, "AuditWriteFailed")
        assert (row.labels, row.occurrences) == ({}, 1)

    async def test_watchdog_is_hidden_but_proves_delivery(self, client, sm, fake):
        await post_am(client, am_alert("fp-watchdog", "Watchdog", severity="none"))
        ops = await admin_headers(sm, client, role="ops")
        listed = (
            await client.get("/api/admin/v1/alerts", params={"state": "all"}, headers=ops)
        ).json()["items"]
        assert "Watchdog" not in [a["rule"] for a in listed]
        summary = (await client.get("/api/admin/v1/alerts/summary", headers=ops)).json()
        assert summary["open"] == {"critical": 0, "warning": 1}  # the MFA notice of the admin
        async with sm() as session:
            assert await notify_service.alert_delivery_last_seen(session) is not None
            assert await notify_service.firing_rules(session) == {}

    async def test_stale_firing_rows_expire(self, client, sm, fake):
        """A condition Alertmanager stopped repeating closes as expired; a fresh one stays."""
        await post_am(client, am_alert("fp-stale", "OldRule"), am_alert("fp-fresh", "NewRule"))
        now = now_utc()
        async with sm() as session:
            stale = (
                await session.execute(select(AdminAlert).where(AdminAlert.rule == "OldRule"))
            ).scalar_one()
            stale.last_seen_at = now - timedelta(hours=10)
            await session.commit()
        async with sm() as session:
            assert await notify_service.expire_stale_alerts(session, now) == 1
            await session.commit()
        old = (await alert_rows(sm, "OldRule"))[0]
        assert (old.state, old.resolved_reason) == ("resolved", "expired")
        assert (await alert_rows(sm, "NewRule"))[0].state == "firing"

    async def test_summary_and_groups_count_open_rows_only(self, client, sm, fake):
        fire = [am_alert(f"fp-g{i}", "NodeDown", severity="critical") for i in range(3)]
        await post_am(client, *fire, am_alert("fp-g9", "CertExpiring"))
        await post_am(client, {**fire[0], "status": "resolved"})
        ops = await admin_headers(sm, client, role="ops")
        summary = (await client.get("/api/admin/v1/alerts/summary", headers=ops)).json()
        assert summary["open"] == {"critical": 2, "warning": 2}
        assert summary["unacked"] == {"critical": 2, "warning": 2}
        groups = (await client.get("/api/admin/v1/alerts/groups", headers=ops)).json()
        assert (groups[0]["rule"], groups[0]["open"]) == ("NodeDown", 2)
        known = {g["rule"]: g["known"] for g in groups}
        assert (known["NodeDown"], known["admin.mfa_bound"]) == (False, True)


class TestAlertAck:
    """Acknowledging: who and when, repeats 409, bulk by rule, a notice closes, the audience."""

    async def test_ack_records_actor_and_time(self, client, sm, fake):
        await client.post("/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS)
        ops = await admin_headers(sm, client, role="ops")
        alerts = (await client.get("/api/admin/v1/alerts", headers=ops)).json()["items"]
        target = next(a for a in alerts if a["rule"] == "GPUXidCriticalError")
        assert target["acked_at"] is None and target["state"] == "firing"
        assert target["target_kind"] == "node" and target["target_id"] == "gpu-01"
        assert target["labels"] == {"namespace": "tenant-1", "hostname": "gpu-01"}

        resp = await client.post(f"/api/admin/v1/alerts/{target['id']}/ack", headers=ops)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["acked_at"] is not None
        assert body["acked_by_username"] == "ops-user"
        assert body["state"] == "firing", "an acknowledged condition stays open until it resolves"

        again = await client.post(f"/api/admin/v1/alerts/{target['id']}/ack", headers=ops)
        assert again.status_code == 409
        assert again.json()["message_key"] == "adminapi.alertAlreadyAcked"
        assert (
            await client.post("/api/admin/v1/alerts/999999/ack", headers=ops)
        ).status_code == 404

    async def test_acking_a_notice_closes_it(self, client, sm, fake):
        ops = await admin_headers(sm, client, role="ops")
        notice = next(
            a
            for a in (await client.get("/api/admin/v1/alerts", headers=ops)).json()["items"]
            if a["rule"] == "admin.mfa_bound"
        )
        assert (notice["kind"], notice["source"]) == ("notice", "platform")
        body = (await client.post(f"/api/admin/v1/alerts/{notice['id']}/ack", headers=ops)).json()
        assert (body["state"], body["resolved_reason"]) == ("resolved", "acked")

    async def test_bulk_ack_is_scoped_to_the_rule(self, client, sm, fake):
        await post_am(
            client,
            am_alert("fp-b1", "NodeDown"),
            am_alert("fp-b2", "NodeDown"),
            am_alert("fp-b3", "CertExpiring"),
        )
        ops = await admin_headers(sm, client, role="ops")
        resp = await client.post("/api/admin/v1/alerts/ack", json={"rule": "NodeDown"}, headers=ops)
        assert resp.status_code == 200 and resp.json() == {"acked": 2}
        assert all(r.acked_at is not None for r in await alert_rows(sm, "NodeDown"))
        assert (await alert_rows(sm, "CertExpiring"))[0].acked_at is None
        both = await client.post(
            "/api/admin/v1/alerts/ack", json={"rule": "NodeDown", "ids": [1]}, headers=ops
        )
        assert both.status_code == 422

    async def test_notice_for_one_role_is_hidden_from_the_others(self, client, sm, fake):
        """A notice addressed to super admins is neither listed for nor acknowledged by ops."""
        async with sm() as session:
            await notify_service.admin_notice(
                session, "billing.adjustment", severity="info", title="adj", audience="admin"
            )
            await session.commit()
        row = (await alert_rows(sm, "billing.adjustment"))[0]
        ops = await admin_headers(sm, client, role="ops")
        listed = (await client.get("/api/admin/v1/alerts", headers=ops)).json()["items"]
        assert row.id not in [a["id"] for a in listed]
        assert (
            await client.post(f"/api/admin/v1/alerts/{row.id}/ack", headers=ops)
        ).status_code == 404
        admin = await admin_headers(sm, client, role="admin")
        seen = (await client.get("/api/admin/v1/alerts", headers=admin)).json()["items"]
        assert row.id in [a["id"] for a in seen]

    async def test_forged_namespace_without_real_user_no_tenant_notify(self, client, sm, fake):
        """namespace=tenant-<unknown user>: the alert row is written, no tenant notification."""
        await client.post("/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS)
        async with sm() as session:
            assert (await session.execute(select(Notification))).scalars().all() == []
        assert len(await alert_rows(sm, "GPUXidCriticalError")) == 1

    async def test_severity_and_source_filters(self, client, sm, fake):
        await post_am(
            client,
            am_alert("fp-s1", "NodeDown", severity="critical"),
            am_alert("fp-s2", "CertExpiring"),
        )
        ops = await admin_headers(sm, client, role="ops")
        critical = (
            await client.get("/api/admin/v1/alerts", params={"severity": "critical"}, headers=ops)
        ).json()["items"]
        assert [a["rule"] for a in critical] == ["NodeDown"]
        platform = (
            await client.get("/api/admin/v1/alerts", params={"source": "platform"}, headers=ops)
        ).json()["items"]
        assert [a["rule"] for a in platform] == ["admin.mfa_bound"]
        bad = await client.get("/api/admin/v1/alerts", params={"source": "typo"}, headers=ops)
        assert bad.status_code == 422

    async def test_acked_filter_and_paging_reach_older_rows(self, client, sm, fake):
        """The ack filter runs in the database and the cursor reaches older alerts: otherwise
        anomalies beyond one page are never seen in the admin console."""
        await post_am(client, *(am_alert(f"fp-p{i:02d}", f"Rule{i:02d}") for i in range(25)))
        ops = await admin_headers(sm, client, role="ops")

        first = (await client.get("/api/admin/v1/alerts?limit=10", headers=ops)).json()
        assert len(first["items"]) == 10 and first["next_cursor"]
        oldest_seen = first["items"][-1]["id"]
        second = (
            await client.get(
                "/api/admin/v1/alerts",
                params={"limit": 10, "cursor": first["next_cursor"]},
                headers=ops,
            )
        ).json()
        assert len(second["items"]) == 10
        assert all(a["id"] < oldest_seen for a in second["items"])

        target = second["items"][0]["id"]
        assert (
            await client.post(f"/api/admin/v1/alerts/{target}/ack", headers=ops)
        ).status_code == 200
        acked = (
            await client.get("/api/admin/v1/alerts", params={"acked": True}, headers=ops)
        ).json()
        assert [a["id"] for a in acked["items"]] == [target]
        unacked = (
            await client.get(
                "/api/admin/v1/alerts", params={"acked": False, "limit": 100}, headers=ops
            )
        ).json()
        assert target not in [a["id"] for a in unacked["items"]]
        assert all(a["acked_at"] is None for a in unacked["items"])


class TestAlertmanagerAuthHardening:
    async def test_unconfigured_token_rejects_all(self, client, sm, fake, monkeypatch):
        """Without a configured token every environment returns 401."""
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "alertmanager_token", None)
        resp = await client.post(
            "/api/v1/webhooks/alertmanager", json=AM_PAYLOAD, headers=AM_HEADERS
        )
        assert resp.status_code == 401

    async def test_missing_bearer_rejected(self, client, sm, fake):
        resp = await client.post("/api/v1/webhooks/alertmanager", json=AM_PAYLOAD)
        assert resp.status_code == 401


class TestAlertmanagerWebhookHardening:
    async def test_bad_json_rejected_with_400(self, client, sm, fake):
        resp = await client.post(
            "/api/v1/webhooks/alertmanager",
            content=b"not-json",
            headers={"Content-Type": "application/json", **AM_HEADERS},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "VALIDATION_ERROR"

    async def test_long_strings_truncated(self, client, sm, fake):
        """summary and similar fields are truncated before storage."""
        payload = {
            "alerts": [
                {
                    **AM_PAYLOAD["alerts"][0],
                    "fingerprint": "trunc1",
                    "annotations": {"summary": "x" * 5000},
                }
            ]
        }
        resp = await client.post("/api/v1/webhooks/alertmanager", json=payload, headers=AM_HEADERS)
        assert resp.status_code == 200
        assert len((await alert_rows(sm, "GPUXidCriticalError"))[0].summary) == 1024

    async def test_alerts_list_capped(self, client, sm, fake, monkeypatch):
        """The number of alerts per payload is capped."""
        from app.modules.notify import router as notify_router

        monkeypatch.setattr(notify_router, "ALERT_MAX_ALERTS", 3)
        payload = {
            "alerts": [{**AM_PAYLOAD["alerts"][0], "fingerprint": f"cap{i}"} for i in range(5)]
        }
        resp = await client.post("/api/v1/webhooks/alertmanager", json=payload, headers=AM_HEADERS)
        assert resp.status_code == 200
        assert resp.json()["ingested"] == 3

    async def test_ip_rate_limited(self, client, sm, fake, monkeypatch):
        """Alertmanager ingestion is rate-limited per IP."""
        from app.modules.notify import router as notify_router

        monkeypatch.setattr(notify_router, "ALERT_RATE_LIMIT", 2)
        for _ in range(2):
            resp = await client.post(
                "/api/v1/webhooks/alertmanager", json={"alerts": []}, headers=AM_HEADERS
            )
            assert resp.status_code == 200
        resp = await client.post(
            "/api/v1/webhooks/alertmanager", json={"alerts": []}, headers=AM_HEADERS
        )
        assert resp.status_code == 429
        assert resp.headers["retry-after"].isdigit()
