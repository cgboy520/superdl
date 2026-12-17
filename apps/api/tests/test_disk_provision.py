"""Data-disk subvolume creation, growth and failure re-dispatch."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.outbox import OutboxTask
from app.core.timeutil import now_utc
from tests.helpers import create_disk, create_user_with_key, data_disk_gb, drain, fund_wallet

pytestmark = pytest.mark.usefixtures("fake")


class TestProvisionDispatch:
    async def test_expand_redispatches_new_capacity(self, client: AsyncClient, sm, fake, ceph):
        headers, user_id, _key = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        disk = await create_disk(client, headers, size_gb=100)
        await drain(sm)
        resp = await client.patch(
            f"/api/v1/disks/{disk['uuid']}", json={"size_gb": 200}, headers=headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["provisioned"] is False
        await drain(sm)
        from app.modules.orchestrator.models import DataDisk

        async with sm() as session:
            row = (
                await session.execute(select(DataDisk).where(DataDisk.uuid == disk["uuid"]))
            ).scalar_one()
            assert row.provisioned is True
            assert row.ceph_path is not None
        assert data_disk_gb(ceph, user_id, disk["uuid"]) == 200
        assert (f"tenant-{user_id}", f"disk-{disk['uuid']}") in fake.ceph_volumes


class TestProvisionFailureAndReconcile:
    async def test_failure_keeps_unprovisioned_then_retry_recovers(
        self, client: AsyncClient, sm, fake, ceph
    ):
        headers, user_id, _key = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        fake.fail_next_volume = True
        disk = await create_disk(client, headers, size_gb=100)
        await drain(sm)
        from app.modules.orchestrator.models import DataDisk

        async with sm() as session:
            row = (
                await session.execute(select(DataDisk).where(DataDisk.uuid == disk["uuid"]))
            ).scalar_one()
            assert row.provisioned is False
            assert row.ceph_path is None
            assert fake.ceph_volumes == {}
            await session.execute(
                update(OutboxTask)
                .where(OutboxTask.type == "disk.provision")
                .values(next_retry_at=now_utc() - timedelta(seconds=1))
            )
            await session.commit()
        await drain(sm)
        async with sm() as session:
            row = (
                await session.execute(select(DataDisk).where(DataDisk.uuid == disk["uuid"]))
            ).scalar_one()
            assert row.provisioned is True
        assert data_disk_gb(ceph, user_id, disk["uuid"]) == 100
        assert (f"tenant-{user_id}", f"disk-{disk['uuid']}") in fake.ceph_volumes

    async def test_provisioning_keeps_retrying_past_any_budget(
        self, client: AsyncClient, sm, fake, ceph
    ):
        """An unprovisioned disk cannot be mounted: storage that stays down for hours must not
        leave the task dead with nobody to send it again."""
        headers, user_id, _key = await create_user_with_key(client)
        await fund_wallet(sm, user_id)
        disk = await create_disk(client, headers, size_gb=100)
        async with sm() as session:
            await session.execute(
                update(OutboxTask).where(OutboxTask.type == "disk.provision").values(retries=40)
            )
            await session.commit()
        fake.fail_next_volume = True
        await drain(sm)
        async with sm() as session:
            task = (
                await session.execute(select(OutboxTask).where(OutboxTask.type == "disk.provision"))
            ).scalar_one()
            assert (task.status, task.retries) == ("pending", 41)
            task.next_retry_at = now_utc() - timedelta(seconds=1)
            await session.commit()
        await drain(sm)
        assert data_disk_gb(ceph, user_id, disk["uuid"]) == 100
