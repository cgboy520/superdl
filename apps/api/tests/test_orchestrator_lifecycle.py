# pyright: reportPrivateUsage=false
import asyncio
import contextlib
from datetime import timedelta
from typing import Any, cast

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.k8s.base import PodStatus
from app.core.k8s.fake import FakeOrchestrator
from app.core.outbox import OutboxTask
from app.core.platform_config import env_layer
from app.core.timeutil import ensure_utc, now_utc
from app.modules.nodes.models import NodeSpec
from app.modules.notify.models import AdminAlert
from app.modules.orchestrator.models import Instance, InstanceEvent
from app.modules.orchestrator.reconciler import observe_pod, reconcile_once, tick
from app.workers.watch import watch_instance_pods
from tests.helpers import (
    IMAGE_PYTORCH,
    admin_headers,
    create_instance_api,
    create_test_sku,
    create_user_with_key,
    drain,
    drain_strict,
    fund_wallet,
    funded_user,
    get_instance,
    make_instance,
    new_user,
    provision_running,
    register,
    seed_node_spec,
)

pytestmark = pytest.mark.usefixtures("fake")


class TestCreateLifecycle:
    async def test_idem_key_param_mismatch_409(self, client, sm, fake):
        """Same key, different params (GPU count changed): 409, the previous instance is not
        returned."""
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000031@test.local")
        sku_id = await create_test_sku(sm)
        h = {**headers, "Idempotency-Key": "inst-idem-mix"}
        body = {
            "sku_id": sku_id,
            "gpu_count": 1,
            "image_ref": IMAGE_PYTORCH,
            "ssh_key_ids": [key_id],
        }
        a = await client.post("/api/v1/instances", json=body, headers=h)
        assert a.status_code == 202, a.text
        b = await client.post("/api/v1/instances", json={**body, "gpu_count": 2}, headers=h)
        assert b.status_code == 409
        assert b.json()["message_key"] == "common.idempotencyKeyMismatch"

    async def test_full_create_to_running(
        self, client: AsyncClient, sm: async_sessionmaker[AsyncSession], fake: FakeOrchestrator
    ):
        headers, user_id, key_id = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        sku_id = await create_test_sku(sm)

        data = await create_instance_api(client, headers, sku_id, key_id)
        assert data["status"] == "creating"
        uuid = data["uuid"]

        assert await drain_strict(sm) == (1, 0)
        assert (f"tenant-{user_id}", uuid) in fake.pods
        data = await get_instance(client, headers, uuid)
        assert data["ssh_port"] is not None

        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "creating"

        fake.mark_ready(f"tenant-{user_id}", uuid)
        counts = await reconcile_once(sm)
        assert counts["to_running"] == 1
        assert (await get_instance(client, headers, uuid))["status"] == "running"

        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert [(e["from_status"], e["to_status"]) for e in events] == [
            ("creating", "running"),
            (None, "creating"),
        ]

        access = (await client.get(f"/api/v1/instances/{uuid}/access", headers=headers)).json()
        assert access["ssh_command"].startswith("ssh root@")
        assert access["internal_ip"] == fake.pods[(f"tenant-{user_id}", uuid)].pod_ip
        assert uuid in access["jupyter_url"]
        assert "/superdl-bootstrap?" in access["jupyter_url"]
        assert "token=" not in access["jupyter_url"]
        import hashlib
        import hmac
        from urllib.parse import parse_qs, urlparse

        from app.modules.orchestrator.access import token_plain

        qs = parse_qs(urlparse(access["jupyter_url"]).query)
        async with sm() as session:
            inst = (
                await session.execute(select(Instance).where(Instance.uuid == uuid))
            ).scalar_one()
        assert inst.jupyter_token.startswith("enc:v2:")
        expected_sig = hmac.new(
            token_plain(inst).encode(),
            f"{qs['code'][0]}.{qs['exp'][0]}".encode(),
            hashlib.sha256,
        ).hexdigest()
        assert qs["sig"][0] == expected_sig

    async def test_snapshot_records_the_display_model(self, client, sm):
        """The instance spec snapshots what tenants saw (display_model) next to the real
        gpu_model, which keeps driving the scheduling selector."""
        headers, user_id, key_id = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        sku_id = await create_test_sku(sm, display_model="GA100-PCIE-24GB")
        data = await create_instance_api(client, headers, sku_id, key_id)
        spec = (await get_instance(client, headers, data["uuid"]))["spec"]
        assert spec["display_model"] == "GA100-PCIE-24GB"
        assert spec["gpu_model"] == "RTX4090"
        assert not {"pool_label", "mig_profile", "gpu_model_selector"} & set(spec)
        async with sm() as session:
            inst = (
                await session.execute(select(Instance).where(Instance.uuid == data["uuid"]))
            ).scalar_one()
        assert (inst.spec["gpu_model_selector"], inst.spec["pool_label"]) == ("RTX4090", "hami")

    async def test_insufficient_balance(self, client, sm):
        headers, _user_id, key_id = await create_user_with_key(client)
        sku_id = await create_test_sku(sm)
        resp = await client.post(
            "/api/v1/instances",
            json={"sku_id": sku_id, "image_ref": "img", "ssh_key_ids": [key_id]},
            headers=headers,
        )
        assert resp.json()["code"] == "INSUFFICIENT_BALANCE"

    async def test_requires_ssh_key(self, client, sm):
        data = await register(client, "u13900000002@test.local")
        headers = {"Authorization": f"Bearer {data['access_token']}"}
        await fund_wallet(sm, data["user"]["id"])
        sku_id = await create_test_sku(sm)
        resp = await client.post(
            "/api/v1/instances",
            json={"sku_id": sku_id, "image_ref": "img", "ssh_key_ids": [999]},
            headers=headers,
        )
        assert resp.json()["code"] == "SSH_KEY_INVALID"

    async def test_gpu_count_exceeds_sku_limit(self, client, sm):
        headers, user_id, key_id = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        sku_id = await create_test_sku(sm, max_gpus_per_instance=2)
        resp = await client.post(
            "/api/v1/instances",
            json={"sku_id": sku_id, "gpu_count": 4, "image_ref": "img", "ssh_key_ids": [key_id]},
            headers=headers,
        )
        assert resp.json()["code"] == "VALIDATION_ERROR"


class TestStopStartRestart:
    async def test_stop_then_start(self, client, sm, fake, ceph):
        headers, uuid, user_id = await provision_running(client, sm, fake)

        resp = await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        assert resp.json()["status"] == "stopping"
        await drain(sm)
        assert (f"tenant-{user_id}", uuid) not in fake.pods
        counts = await reconcile_once(sm)
        assert counts["to_stopped"] == 1
        assert (await get_instance(client, headers, uuid))["status"] == "stopped"

        port_before = (await get_instance(client, headers, uuid))["ssh_port"]

        disk_before = fake.ceph_volumes[(f"tenant-{user_id}", f"{uuid}-root")]

        resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        assert resp.json()["status"] == "starting"
        await drain(sm)
        fake.mark_ready(f"tenant-{user_id}", uuid)
        await reconcile_once(sm)
        data = await get_instance(client, headers, uuid)
        assert data["status"] == "running"
        assert data["ssh_port"] == port_before
        assert fake.ceph_volumes[(f"tenant-{user_id}", f"{uuid}-root")] == disk_before
        assert not ceph.removed

    async def test_internal_address_follows_the_pod(self, client, sm, fake):
        """Fails when the address shown to the owner is the one of a Pod that is gone: the
        account's other instances would dial an address that is not this instance."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        key = (f"tenant-{user_id}", uuid)

        async def shown() -> str | None:
            resp = await client.get(f"/api/v1/instances/{uuid}/access", headers=headers)
            return resp.json()["internal_ip"]

        assert await shown() == fake.pods[key].pod_ip
        fake.pods[key].pod_ip = "10.42.3.7"
        await reconcile_once(sm)
        assert await shown() == "10.42.3.7"

        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        await drain(sm)
        fake.pods[key].pod_ip = "10.42.5.9"
        fake.mark_ready(*key)
        await reconcile_once(sm)
        assert await shown() == "10.42.5.9"

    async def test_restart_waits_for_pod_to_actually_disappear(self, client, sm, fake):
        """Restart waits for the old Pod to vanish before recreating it under the same name."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        fake.graceful_delete = True

        await client.post(f"/api/v1/instances/{uuid}/restart", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "stopping"

        fake.finish_delete(ns, uuid)
        fake.graceful_delete = False
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "starting"
        await drain(sm)
        assert (ns, uuid) in fake.pods
        fake.mark_ready(ns, uuid)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "running"
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        chain = [(e["from_status"], e["to_status"], e["reason"]) for e in events]
        assert ("running", "stopping", "restart") in chain
        assert ("stopping", "stopped", "restart") in chain
        assert ("stopped", "starting", "restart") in chain

    async def test_a_later_stop_is_not_restarted(self, client, sm, fake):
        """A stop the user asks for after a restart must end in stopped: only the stop that a
        restart asked for continues into starting, whatever task replays."""
        from app.core.outbox import enqueue

        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        await client.post(f"/api/v1/instances/{uuid}/restart", headers=headers)
        await drain_strict(sm)
        await reconcile_once(sm)
        await drain_strict(sm)
        fake.mark_ready(ns, uuid)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "running"

        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain_strict(sm)
        await reconcile_once(sm)
        events_before = (
            await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)
        ).json()
        async with sm() as session:
            instance_id = (
                await session.execute(select(Instance.id).where(Instance.uuid == uuid))
            ).scalar_one()
            enqueue(session, "instance.converge", {"instance_id": instance_id})
            await session.commit()
        assert await drain_strict(sm) == (1, 0)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "stopped"
        assert (ns, uuid) not in fake.pods
        assert (
            await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)
        ).json() == events_before

    async def test_restart_continues_when_the_pod_vanished_by_itself(self, client, sm, fake):
        """The stopped edge the reconciler writes belongs to the restart: the instance starts
        again in the same transaction, whoever deleted the Pod."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        await client.post(f"/api/v1/instances/{uuid}/restart", headers=headers)
        await fake.delete_instance(ns, uuid)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "starting"
        assert await drain_strict(sm) == (2, 0)
        assert (ns, uuid) in fake.pods

    async def test_stop_requires_running(self, client, sm, fake):
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        resp = await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        assert resp.json()["code"] == "INSTANCE_INVALID_TRANSITION"


class TestFailureModes:
    async def test_pod_lost_marks_failed_and_stops_billing(self, client, sm, fake):
        """After kill pod, one reconcile round turns the DB failed and stops billing."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        fake.kill_pod(f"tenant-{user_id}", uuid)
        counts = await reconcile_once(sm)
        assert counts["to_failed"] == 1
        data = await get_instance(client, headers, uuid)
        assert data["status"] == "failed"
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert events[0]["from_status"] == "running"
        assert events[0]["to_status"] == "failed"
        assert (f"tenant-{user_id}", f"{uuid}-root") in fake.ceph_volumes

    async def test_creating_timeout_fails_and_cleans(self, client, sm, fake):
        headers, user_id, key_id = await funded_user(client, sm, "u13900000021@test.local")
        sku_id = await create_test_sku(sm)
        data = await create_instance_api(client, headers, sku_id, key_id)
        uuid = data["uuid"]
        await drain(sm)

        async with sm() as session:
            inst_id = (
                await session.execute(select(Instance.id).where(Instance.uuid == uuid))
            ).scalar_one()
            await session.execute(
                update(InstanceEvent)
                .where(InstanceEvent.instance_id == inst_id)
                .values(created_at=now_utc() - timedelta(minutes=6))
            )
            await session.execute(
                update(Instance).where(Instance.uuid == uuid).values(updated_at=now_utc())
            )
            await session.commit()

        counts = await reconcile_once(sm)
        assert counts["to_failed"] == 1
        assert (await get_instance(client, headers, uuid))["status"] == "failed"
        assert (f"tenant-{user_id}", uuid) not in fake.pods
        await drain(sm)
        await reconcile_once(sm)
        assert (f"tenant-{user_id}", f"{uuid}-root") not in fake.ceph_volumes
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any(n["title"] == "Instance creation failed" for n in notes)

    async def test_pod_that_ended_fails_the_boot_at_once(self, client, sm, fake):
        """Fails when a Pod that can no longer become ready is waited on until the timeout, when
        the node that could not start it goes unreported, or when its name reaches the tenant."""
        headers, user_id, key_id = await funded_user(client, sm, "u13900000023@test.local")
        sku_id = await create_test_sku(sm)
        uuid = (await create_instance_api(client, headers, sku_id, key_id))["uuid"]
        await drain(sm)
        ns = f"tenant-{user_id}"
        node = fake.pods[(ns, uuid)].spec.node_name
        fake.end_pod(ns, uuid, reason="StartError", message="nvml error: unknown error")

        counts = await reconcile_once(sm)
        assert counts["to_failed"] == 1
        assert (ns, uuid) not in fake.pods
        admin = await admin_headers(sm, client)
        seen = (await client.get(f"/api/admin/v1/instances/{uuid}/events", headers=admin)).json()[
            "items"
        ][0]
        assert (seen["from_status"], seen["reason"]) == ("creating", "pod_lost")
        assert seen["event_metadata"] == {"node": node}
        mine = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ][0]
        assert (mine["reason"], mine["event_metadata"]) == ("pod_lost", None)
        async with sm() as session:
            notice = (
                await session.execute(
                    select(AdminAlert).where(AdminAlert.rule == "node.boot_failed")
                )
            ).scalar_one()
        assert (notice.target_kind, notice.target_id) == ("node", node)
        assert "StartError" in notice.summary and "nvml error" in notice.summary
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any(n["title"] == "Instance creation failed" for n in notes)

    @pytest.mark.parametrize("how", ["ended", "timeout"])
    async def test_failed_start_is_not_called_a_failed_creation(self, client, sm, fake, how: str):
        """Fails when the owner of an instance that ran before is told its creation failed, or
        when a container that ran and exited marks the node it ran on."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        await drain(sm)
        if how == "ended":
            fake.end_pod(ns, uuid, reason="Error", ran=True)
        else:
            async with sm() as session:
                await session.execute(
                    update(InstanceEvent)
                    .where(InstanceEvent.to_status == "starting")
                    .values(created_at=now_utc() - timedelta(minutes=6))
                )
                await session.commit()

        counts = await reconcile_once(sm)
        assert counts["to_failed"] == 1
        last = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ][0]
        assert (last["from_status"], last["to_status"]) == ("starting", "failed")
        assert last["reason"] == ("pod_lost" if how == "ended" else "schedule_timeout")
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        titles = [n["title"] for n in notes]
        assert "Instance start failed" in titles
        assert not any("creation" in title for title in titles)
        async with sm() as session:
            marked = (
                await session.execute(
                    select(InstanceEvent).where(
                        InstanceEvent.event_metadata["node"].astext.is_not(None)
                    )
                )
            ).first()
            notices = (await session.execute(select(AdminAlert))).scalars().all()
        assert marked is None and notices == []
        await drain(sm)
        assert (ns, f"{uuid}-root") in fake.ceph_volumes

    async def test_ended_pod_that_is_going_away_is_not_judged(self, client, sm, fake):
        """Fails when a Pod that is already being deleted fails the boot waiting behind it."""
        headers, user_id, key_id = await funded_user(client, sm, "u13900000024@test.local")
        sku_id = await create_test_sku(sm)
        uuid = (await create_instance_api(client, headers, sku_id, key_id))["uuid"]
        await drain(sm)
        ns = f"tenant-{user_id}"
        fake.graceful_delete = True
        fake.end_pod(ns, uuid, reason="StartError")
        await fake.delete_instance(ns, uuid)

        counts = await reconcile_once(sm)
        assert counts["to_failed"] == 0
        assert (await get_instance(client, headers, uuid))["status"] == "creating"

    async def test_leaked_pod_reclaimed(self, client, sm, fake):
        """A leaked Pod without a DB owner is reclaimed."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        leaked_spec = fake.pods[(ns, uuid)].spec
        fake.inject_leaked_pod(ns, "deadbeef" * 4, leaked_spec)
        counts = await reconcile_once(sm)
        assert counts["leaked"] == 1
        assert (ns, "deadbeef" * 4) not in fake.pods
        assert (await get_instance(client, headers, uuid))["status"] == "running"


class _Clock:
    """Advanceable fake clock (injected as the reconciler's now_utc)."""

    def __init__(self) -> None:
        self.offset = timedelta()

    def __call__(self):
        return now_utc() + self.offset


class TestUnreadyTimer:
    """The not-ready timer accumulates across patrol rounds and resets once ready again."""

    @staticmethod
    async def _unready_since(sm, uuid: str):
        async with sm() as session:
            return (
                await session.execute(select(Instance.unready_since).where(Instance.uuid == uuid))
            ).scalar_one()

    @staticmethod
    async def _node_seen(sm, status: str) -> None:
        """What the inventory says of the node: NotReady once its kubelet stops reporting."""
        async with sm() as session:
            await session.execute(update(NodeSpec).values(status=status))
            await session.commit()

    @staticmethod
    def _pin(monkeypatch, clock: _Clock) -> None:
        """Set a 600-second grace window and inject the given clock."""
        from app.core.config import get_settings
        from app.modules.orchestrator import reconciler as reconciler_mod

        monkeypatch.setattr(get_settings(), "running_unready_timeout_seconds", 600)
        monkeypatch.setattr(reconciler_mod, "now_utc", clock)

    async def test_timer_accumulates_across_rounds_then_fails(self, client, sm, fake, monkeypatch):
        """Two rounds crossing the grace window judge the node lost: round one starts the timer,
        round two hits it."""
        headers, uuid, user_id = await provision_running(
            client, sm, fake, email="u13900000045@test.local"
        )
        ns = f"tenant-{user_id}"
        clock = _Clock()
        self._pin(monkeypatch, clock)

        fake.mark_unready(ns, uuid)
        await self._node_seen(sm, "NotReady")
        assert (await reconcile_once(sm))["to_failed"] == 0
        first_seen = await self._unready_since(sm, uuid)
        assert first_seen is not None

        clock.offset = timedelta(seconds=601)
        assert (await reconcile_once(sm))["to_failed"] == 1
        assert (await get_instance(client, headers, uuid))["status"] == "failed"

        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert (events[0]["from_status"], events[0]["to_status"]) == ("running", "failed")
        assert events[0]["reason"] == "node_lost"
        assert events[0]["event_metadata"]["unready_since"] == ensure_utc(first_seen).isoformat()
        assert (ns, uuid) not in fake.pods
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert any("lost contact" in n["title"] for n in notes)

    async def test_every_loss_of_the_same_instance_is_notified(self, client, sm, fake, monkeypatch):
        """The notice is keyed per run; a failure tells the user about the first loss only."""
        headers, uuid, user_id = await provision_running(
            client, sm, fake, email="u13900000047@test.local"
        )
        ns = f"tenant-{user_id}"
        clock = _Clock()
        self._pin(monkeypatch, clock)
        for run in (1, 2):
            fake.mark_unready(ns, uuid)
            await self._node_seen(sm, "NotReady")
            await reconcile_once(sm)
            clock.offset += timedelta(seconds=601)
            assert (await reconcile_once(sm))["to_failed"] == 1
            if run == 1:
                await self._node_seen(sm, "Ready")
                resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
                assert resp.status_code == 200, resp.text
                await drain(sm)
                fake.mark_ready(ns, uuid)
                await reconcile_once(sm)
                assert (await get_instance(client, headers, uuid))["status"] == "running"
        notes = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
        assert sum(1 for n in notes if "lost contact" in n["title"]) == 2

    async def test_recovery_restarts_the_timer(self, client, sm, fake, monkeypatch):
        """Flapping restarts the timer: the ready round clears it, the next not-ready starts from
        zero."""
        headers, uuid, user_id = await provision_running(
            client, sm, fake, email="u13900000046@test.local"
        )
        ns = f"tenant-{user_id}"
        clock = _Clock()
        self._pin(monkeypatch, clock)

        fake.mark_unready(ns, uuid)
        await reconcile_once(sm)
        first_seen = await self._unready_since(sm, uuid)
        assert first_seen is not None

        fake.mark_ready(ns, uuid)
        clock.offset = timedelta(seconds=300)
        assert (await reconcile_once(sm))["to_failed"] == 0
        assert await self._unready_since(sm, uuid) is None

        fake.mark_unready(ns, uuid)
        await self._node_seen(sm, "NotReady")
        clock.offset = timedelta(seconds=660)
        assert (await reconcile_once(sm))["to_failed"] == 0
        restarted = await self._unready_since(sm, uuid)
        assert restarted is not None
        assert ensure_utc(restarted) - ensure_utc(first_seen) > timedelta(seconds=600)
        assert (await get_instance(client, headers, uuid))["status"] == "running"

        clock.offset = timedelta(seconds=1262)
        assert (await reconcile_once(sm))["to_failed"] == 1
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert events[0]["event_metadata"]["unready_since"] == ensure_utc(restarted).isoformat()


class TestEventDriven:
    """State moves on a Pod event or the timer pass, without waiting for the full pass."""

    async def _creating(self, client, sm) -> tuple[dict, str, str]:
        """An instance whose Pod exists and is not ready yet: (headers, uuid, namespace)."""
        headers, user_id, key_id, sku_id = await new_user(client, sm, "u13900000160@test.local")
        data = await create_instance_api(client, headers, sku_id, key_id)
        await drain(sm)
        return headers, data["uuid"], f"tenant-{user_id}"

    async def test_a_pod_event_moves_the_instance(self, client, sm, fake):
        """A ready Pod must make the instance running when its event is observed; waiting for
        the next full pass would delay the start by minutes."""
        headers, uuid, ns = await self._creating(client, sm)
        fake.mark_ready(ns, uuid)
        await observe_pod(sm, ns, uuid)
        assert (await get_instance(client, headers, uuid))["status"] == "running"
        await observe_pod(sm, ns, "no-such-instance")

    async def test_the_timer_pass_reads_only_instances_in_transition(
        self, client, sm, fake, monkeypatch
    ):
        """The 30 s pass must not list every Pod: it reads the Pod of each waiting instance."""
        headers, uuid, ns = await self._creating(client, sm)
        fake.mark_ready(ns, uuid)

        async def no_listing() -> list:
            raise AssertionError("the timer pass listed all Pods")

        monkeypatch.setattr(fake, "list_instance_pods", no_listing)
        assert (await tick(sm))["to_running"] == 1
        assert (await get_instance(client, headers, uuid))["status"] == "running"
        assert (await tick(sm))["to_running"] == 0

    async def test_the_watch_follows_pod_changes(self, client, sm, fake):
        """With the watch running, a Pod turning ready moves its instance without any pass."""

        async def leading() -> bool:
            return True

        task = asyncio.create_task(watch_instance_pods(sm, leading))
        try:
            await asyncio.sleep(0.2)
            headers, uuid, ns = await self._creating(client, sm)
            fake.mark_ready(ns, uuid)
            for _ in range(50):
                if (await get_instance(client, headers, uuid))["status"] == "running":
                    break
                await asyncio.sleep(0.1)
            assert (await get_instance(client, headers, uuid))["status"] == "running"
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def test_the_watch_stops_converging_once_the_lead_is_lost(self, client, sm, fake):
        """Fails when a worker that lost the lead keeps moving instances from its open stream,
        next to the process that leads now."""
        leading = True

        async def leads() -> bool:
            return leading

        task = asyncio.create_task(watch_instance_pods(sm, leads))
        try:
            await asyncio.sleep(0.2)
            headers, uuid, ns = await self._creating(client, sm)
            leading = False
            fake.mark_ready(ns, uuid)
            await asyncio.sleep(0.5)
            assert (await get_instance(client, headers, uuid))["status"] == "creating"
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


class TestRelease:
    async def test_release_flow(self, client, sm, fake):
        headers, uuid, user_id = await provision_running(client, sm, fake)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        assert (f"tenant-{user_id}", f"{uuid}-root") in fake.ceph_volumes

        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.json()["status"] == "releasing"
        await drain(sm)
        counts = await reconcile_once(sm)
        assert counts["to_released"] == 1

        instances = (await client.get("/api/v1/instances", headers=headers)).json()["items"]
        assert uuid not in [i["uuid"] for i in instances]

        await drain(sm)
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert events[0]["to_status"] == "released"
        assert (f"tenant-{user_id}", f"{uuid}-root") not in fake.ceph_volumes

        async with sm() as session:
            row = (
                await session.execute(select(Instance).where(Instance.uuid == uuid))
            ).scalar_one()
            assert row.node_ports == {}

    async def test_stop_keeps_the_mapped_ports_and_release_removes_them(self, client, sm, fake):
        """A stop must take the Jupyter Service, the route and the Secret with the Pod and keep
        the Service and policy of the mapped ports (node ports survive the stop); a release must
        leave nothing behind."""
        from app.core.k8s.kube import CILIUM_NETWORK_POLICY, HTTP_ROUTE, SECRET, SERVICE

        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"

        def names(kind) -> set[str]:
            return {
                o["metadata"]["name"] if isinstance(o, dict) else o.metadata.name
                for o in fake.cluster.objects(kind, ns)
            }

        assert names(SERVICE) == {uuid, f"{uuid}-jupyter"}
        assert names(CILIUM_NETWORK_POLICY) == {"tenant-default", uuid}
        assert names(HTTP_ROUTE) == {uuid}
        assert f"jupyter-{uuid}" in names(SECRET)

        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        assert names(SERVICE) == {uuid}
        assert names(CILIUM_NETWORK_POLICY) == {"tenant-default", uuid}
        assert names(HTTP_ROUTE) == set()
        assert f"jupyter-{uuid}" not in names(SECRET)

        await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        await drain(sm)
        assert names(SERVICE) == set()
        assert names(CILIUM_NETWORK_POLICY) == {"tenant-default"}

    async def test_disk_cleanup_keeps_retrying_past_any_budget(self, client, sm, fake, ceph):
        """A released instance whose disk cleanup gave up would keep tenant data and its key in
        Ceph for good."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        await drain(sm, task_types=frozenset({"instance.converge"}))
        assert (await reconcile_once(sm))["to_released"] == 1
        subvolume = f"u{user_id}-sys-{uuid}"
        assert subvolume in ceph.subvolumes
        async with sm() as session:
            await session.execute(
                update(OutboxTask)
                .where(OutboxTask.type == "instance.disk_cleanup")
                .values(retries=40)
            )
            await session.commit()
        await drain(sm)
        assert subvolume in ceph.removed
        assert (f"tenant-{user_id}", f"{uuid}-root") not in fake.ceph_volumes

    async def test_release_requires_stopped(self, client, sm, fake):
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.json()["code"] == "INSTANCE_NOT_STOPPED"

    async def test_release_is_idempotent(self, client, sm, fake):
        """Repeated DELETE: releasing/released return the current state, no 400."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)

        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.json()["status"] == "releasing"
        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "releasing"
        await drain(sm)
        await reconcile_once(sm)
        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "released"

    async def test_events_pagination_desc(self, client, sm, fake):
        """Event timeline: descending (newest first) + cursor paging covers everything, no
        duplicates, no gaps."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)

        page1 = (
            await client.get(
                f"/api/v1/instances/{uuid}/events", params={"limit": 2}, headers=headers
            )
        ).json()
        assert len(page1["items"]) == 2
        assert page1["next_cursor"] is not None
        page2 = (
            await client.get(
                f"/api/v1/instances/{uuid}/events",
                params={"limit": 2, "cursor": page1["next_cursor"]},
                headers=headers,
            )
        ).json()
        ids = [e["id"] for e in page1["items"] + page2["items"]]
        assert ids == sorted(ids, reverse=True)
        assert page2["next_cursor"] is None
        assert len(ids) == 4

    async def test_release_failed_instance_leaves_list(self, client, sm, fake):
        """A failed instance can be released and leaves the list."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        fake.kill_pod(f"tenant-{user_id}", uuid)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["status"] == "failed"

        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.json()["status"] == "releasing"
        await drain(sm)
        counts = await reconcile_once(sm)
        assert counts["to_released"] == 1

        instances = (await client.get("/api/v1/instances", headers=headers)).json()["items"]
        assert uuid not in [i["uuid"] for i in instances]
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert [e["to_status"] for e in events][:3] == ["released", "releasing", "failed"]

    async def test_cancel_creating_instance(self, client, sm, fake):
        """creating can be cancelled by the user with zero charge."""
        headers, _user_id, key_id = await funded_user(client, sm, "u13900000041@test.local")
        sku_id = await create_test_sku(sm)
        data = await create_instance_api(client, headers, sku_id, key_id)
        uuid = data["uuid"]
        assert data["status"] == "creating"

        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.json()["status"] == "releasing"
        await drain(sm)
        counts = await reconcile_once(sm)
        assert counts["to_released"] == 1

        instances = (await client.get("/api/v1/instances", headers=headers)).json()["items"]
        assert uuid not in [i["uuid"] for i in instances]
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert events[0]["to_status"] == "released"
        assert "running" not in [e["to_status"] for e in events]


class TestMappedPorts:
    @staticmethod
    async def _map(client, headers, uuid: str, ports: list[int]):
        return await client.put(
            f"/api/v1/instances/{uuid}/ports", json={"ports": ports}, headers=headers
        )

    @staticmethod
    def _service_ports(fake, namespace: str, uuid: str) -> dict[int, int]:
        from app.core.k8s.kube import SERVICE

        service = fake.cluster.peek(SERVICE, uuid, namespace)
        return {p.port: p.node_port for p in service.spec.ports} if service is not None else {}

    async def test_a_mapped_port_gets_a_node_port_and_ssh_keeps_its_own(self, client, sm, fake):
        """A port the owner maps is not reachable, or mapping it moves the SSH port."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        ssh_port = (await get_instance(client, headers, uuid))["ssh_port"]
        assert ssh_port is not None

        resp = await self._map(client, headers, uuid, [8080, 6006, 8080])
        assert resp.status_code == 200, resp.text
        assert resp.json()["ports"] == [6006, 8080]
        assert resp.json()["node_ports"] == {"22": ssh_port}

        await drain(sm)
        data = await get_instance(client, headers, uuid)
        assert set(data["node_ports"]) == {"22", "6006", "8080"}
        assert data["ssh_port"] == data["node_ports"]["22"] == ssh_port
        assert len(set(data["node_ports"].values())) == 3
        assert self._service_ports(fake, f"tenant-{user_id}", uuid) == {
            int(port): node for port, node in data["node_ports"].items()
        }
        access = (await client.get(f"/api/v1/instances/{uuid}/access", headers=headers)).json()
        assert access["port_host"] == access["ssh_host"]

    async def test_the_policy_opens_exactly_the_mapped_ports(self, client, sm, fake):
        """A mapped port is closed by the tenant policy, or an unmapped port is open to anyone
        who reaches the nodes."""
        from app.core.k8s.kube import CILIUM_NETWORK_POLICY

        headers, uuid, user_id = await provision_running(client, sm, fake)
        await self._map(client, headers, uuid, [8080])
        await drain(sm)
        policy = fake.cluster.peek(CILIUM_NETWORK_POLICY, uuid, f"tenant-{user_id}")
        assert policy["spec"]["endpointSelector"] == {"matchLabels": {"superdl.io/instance": uuid}}
        (rule,) = policy["spec"]["ingress"]
        assert rule["fromEntities"] == ["world", "remote-node", "host"]
        assert rule["toPorts"] == [
            {"ports": [{"port": "22", "protocol": "TCP"}, {"port": "8080", "protocol": "TCP"}]}
        ]

    async def test_removing_a_port_keeps_the_node_ports_of_the_others(self, client, sm, fake):
        """Changing the list hands every port a new node port: the addresses users saved break."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        await self._map(client, headers, uuid, [6006, 8080])
        await drain(sm)
        before = (await get_instance(client, headers, uuid))["node_ports"]

        resp = await self._map(client, headers, uuid, [8080])
        assert resp.json()["node_ports"] == {"22": before["22"], "8080": before["8080"]}
        await drain(sm)
        after = (await get_instance(client, headers, uuid))["node_ports"]
        assert after == {"22": before["22"], "8080": before["8080"]}
        assert self._service_ports(fake, f"tenant-{user_id}", uuid) == {
            22: before["22"],
            8080: before["8080"],
        }

    async def test_ports_stay_across_a_stop_and_start(self, client, sm, fake):
        """A stopped instance loses its node ports, or cannot be edited while stopped."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        await self._map(client, headers, uuid, [8080])
        await drain(sm)
        before = (await get_instance(client, headers, uuid))["node_ports"]
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)

        assert (await self._map(client, headers, uuid, [8080, 9000])).status_code == 200
        await drain(sm)
        stopped = (await get_instance(client, headers, uuid))["node_ports"]
        assert {k: stopped[k] for k in before} == before and "9000" in stopped

        await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        await drain(sm)
        fake.mark_ready(f"tenant-{user_id}", uuid)
        await reconcile_once(sm)
        assert (await get_instance(client, headers, uuid))["node_ports"] == stopped

    async def test_limits_and_the_ssh_port(self, client, sm, fake):
        """More ports than the limit are mapped, or the owner takes over port 22."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        too_many = await self._map(client, headers, uuid, [8001, 8002, 8003, 8004, 8005, 8006])
        assert too_many.status_code == 400
        assert too_many.json()["message_key"] == "orchestrator.portsTooMany"
        reserved = await self._map(client, headers, uuid, [22])
        assert reserved.status_code == 400
        assert reserved.json()["message_key"] == "orchestrator.portReserved"
        assert (await self._map(client, headers, uuid, [0])).status_code == 422
        assert (await self._map(client, headers, uuid, [65536])).status_code == 422
        assert (await get_instance(client, headers, uuid))["ports"] == []

    async def test_only_the_owner_maps_ports_and_not_while_stopping(self, client, sm, fake):
        """Another account changes an instance's ports, or a change is accepted in a status that
        never applies it."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        other, _other_id, _key = await funded_user(client, sm, "u13900000044@test.local")
        assert (await self._map(client, other, uuid, [8080])).status_code == 404

        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        resp = await self._map(client, headers, uuid, [8080])
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "orchestrator.portsNotNow"

    async def test_a_node_port_taken_by_another_object_is_replaced(self, client, sm, fake):
        """An instance whose node port went to another object stays unreachable and its task
        fails for good."""
        from app.core.k8s.kube import SERVICE

        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns = f"tenant-{user_id}"
        taken = (await get_instance(client, headers, uuid))["ssh_port"]
        fake.cluster.drop(SERVICE, uuid, ns)
        fake.inject_external_port(taken)

        assert (await self._map(client, headers, uuid, [8080])).status_code == 200
        await drain_strict(sm)
        data = await get_instance(client, headers, uuid)
        assert data["ssh_port"] is not None and data["ssh_port"] != taken
        assert self._service_ports(fake, ns, uuid)[22] == data["ssh_port"]


class TestAdminOps:
    async def test_admin_list_and_force_stop(self, client, sm, fake):
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        ah = await admin_headers(sm, client, role="ops")

        listed = (await client.get("/api/admin/v1/instances", headers=ah)).json()["items"]
        assert uuid in [i["uuid"] for i in listed]

        resp = await client.post(
            f"/api/admin/v1/instances/{uuid}/force-stop",
            json={"reason": "investigating misuse"},
            headers=ah,
        )
        assert resp.json()["status"] == "stopping"
        events = (await client.get(f"/api/v1/instances/{uuid}/events", headers=headers)).json()[
            "items"
        ]
        assert events[0]["actor"] == "admin"
        assert events[0]["event_metadata"]["admin_reason"] == "investigating misuse"

    async def test_frozen_cannot_start(self, client, sm, fake):
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        async with sm() as session:
            await session.execute(
                update(Instance).where(Instance.uuid == uuid).values(status="frozen")
            )
            await session.commit()
        resp = await client.post(f"/api/v1/instances/{uuid}/start", headers=headers)
        assert resp.json()["code"] == "INSTANCE_FROZEN"


class TestInventoryProvider:
    async def test_market_inventory_reflects_fake_capacity(self, client, sm, fake):
        """Market stock is what the nodes take of the SKU now: 32 shared cards at half a card
        each, less what the ledger holds."""
        sku_id = await create_test_sku(sm)
        await seed_node_spec(sm)
        skus = (await client.get("/api/v1/skus")).json()
        assert skus[0]["available_count"] == 64
        headers, _uid, key_id = await funded_user(client, sm, "u13900000119@test.local")
        await create_instance_api(client, headers, sku_id, key_id)
        skus = (await client.get("/api/v1/skus")).json()
        assert skus[0]["available_count"] == 63

    async def test_market_inventory_excludes_not_ready_nodes(self, client, sm, fake):
        """Cards of NotReady / Cordoned nodes do not count as sellable stock."""
        await create_test_sku(sm)
        await seed_node_spec(sm, node_name="nr", status="NotReady")
        skus = (await client.get("/api/v1/skus")).json()
        assert skus[0]["available_count"] == 0


class TestImageRefValidation:
    def test_digest_pinned_ref_accepted(self):
        """Image shape validation accepts tag + digest together."""
        from app.core.registry import is_valid_image_ref

        d = "a" * 64
        assert is_valid_image_ref(
            f"harbor.example.com/superdl/pytorch:2.13.0-cu132-py313@sha256:{d}"
        )
        assert is_valid_image_ref(f"harbor.example.com:10031/superdl/pytorch:2.13.0@sha256:{d}")
        assert is_valid_image_ref(f"harbor.example.com/superdl/pytorch@sha256:{d}")
        assert is_valid_image_ref("harbor.example.com/superdl/pytorch:2.13.0-cu132-py313")
        assert not is_valid_image_ref(f"harbor.example.com/superdl/pytorch:t@sha256:{'a' * 63}")
        assert not is_valid_image_ref(f"harbor.example.com/superdl/pytorch:t@sha256:{'A' * 64}")
        assert not is_valid_image_ref(f"harbor.example.com/superdl/pytorch:t@sha512:{d}")

    def test_admin_image_schema_rejects_malformed_ref(self):
        """The admin write path validates the ref shape too."""
        import pytest as _pytest
        from pydantic import ValidationError

        from app.modules.catalog.schemas import ImageCreate, ImageUpdate

        d = "a" * 64
        ok = ImageCreate(
            framework="PyTorch",
            framework_version="2.13.0",
            python_version="3.13",
            cuda_version="13.2",
            image_ref=f" harbor.example.com/superdl/pytorch:2.13.0@sha256:{d} ",
        )
        assert ok.image_ref.endswith(d) and not ok.image_ref.startswith(" ")
        with _pytest.raises(ValidationError):
            ImageCreate(
                framework="PyTorch",
                framework_version="2.13.0",
                python_version="3.13",
                cuda_version="13.2",
                image_ref="not a valid ref!",
            )
        with _pytest.raises(ValidationError):
            ImageUpdate(image_ref=f"harbor.example.com/superdl/pytorch:t@sha256:{'a' * 63}")
        assert ImageUpdate(image_ref=None).image_ref is None

    async def test_malformed_image_ref_rejected(self, client, sm):
        headers, _user_id, key_id = await funded_user(client, sm, "u13500000090@test.local")
        sku_id = await create_test_sku(sm)
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "image_ref": "not a valid ref!",
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "orchestrator.imageRefInvalid"

    async def test_registry_allowlist_blocks_foreign_registry(self, client, sm, monkeypatch):
        headers, _user_id, key_id = await funded_user(client, sm, "u13500000091@test.local")
        sku_id = await create_test_sku(sm)
        monkeypatch.setitem(env_layer(), "image_allowed_registries", "registry.superdl.local/")
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "image_ref": "evil.example.com/miner:latest",
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 400
        assert resp.json()["message_key"] == "orchestrator.imageRefNotAllowed"
        resp = await client.post(
            "/api/v1/instances",
            json={
                "sku_id": sku_id,
                "image_ref": IMAGE_PYTORCH,
                "ssh_key_ids": [key_id],
            },
            headers=headers,
        )
        assert resp.status_code == 202, resp.text


class TestServiceWorkloadUnreadyExemption:
    """A service instance that stays not-ready is not judged faulty
    (reconciler._running_pod_lost_reason);
    a real node loss is not exempted."""

    @staticmethod
    async def _reason(
        workload_type: str, st: PodStatus, *, node_not_ready: bool | None
    ) -> str | None:
        from app.modules.orchestrator.reconciler import _running_pod_lost_reason

        class _Session:
            async def flush(self) -> None: ...

        return await _running_pod_lost_reason(
            cast(Any, _Session()),
            make_instance(
                uuid="u1",
                spec={},
                image_ref="img",
                status="running",
                jupyter_token="enc:v2:x",
                workload_type=workload_type,
                unready_since=now_utc() - timedelta(hours=1),
            ),
            st,
            timedelta(minutes=5),
            node_not_ready,
        )

    _UNREADY = PodStatus(exists=True, ready=False, phase="Running", node_name="n1")

    async def test_dev_unready_on_healthy_node_fails(self):
        reason = await self._reason("dev", self._UNREADY, node_not_ready=False)
        assert reason == "pod_unready"

    async def test_service_unready_on_healthy_node_survives(self):
        reason = await self._reason("service", self._UNREADY, node_not_ready=False)
        assert reason is None

    async def test_service_still_fails_when_node_lost(self):
        """A real node loss is not exempted."""
        reason = await self._reason("service", self._UNREADY, node_not_ready=True)
        assert reason == "node_lost"

    async def test_service_still_fails_when_pod_gone(self):
        reason = await self._reason("service", PodStatus(exists=False), node_not_ready=False)
        assert reason == "pod_lost"

    async def test_service_still_fails_when_pod_evicted(self):
        """A deleted service Pod still turns the instance failed."""
        reason = await self._reason(
            "service",
            PodStatus(exists=True, ready=False, phase="Running", deleting=True),
            node_not_ready=False,
        )
        assert reason == "pod_lost"

    @pytest.mark.parametrize(
        ("node_not_ready", "expected"),
        [(True, "node_lost"), (False, "pod_lost"), (None, "pod_lost")],
    )
    async def test_deleting_pod_follows_the_node(self, node_not_ready, expected):
        """A Pod evicted from a lost node is node_lost (force delete, user notice), not pod_lost."""
        reason = await self._reason(
            "dev",
            PodStatus(exists=True, ready=False, phase="Running", deleting=True),
            node_not_ready=node_not_ready,
        )
        assert reason == expected
