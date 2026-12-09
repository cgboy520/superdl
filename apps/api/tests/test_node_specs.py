# pyright: reportPrivateUsage=false
"""Node inventory patrol: row seeding / unenrolled isolation / enrollment fallback / Missing
retention deletion / label convergence and self-healing."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.k8s.base import POOL_NODE_LABEL, NodeInfo
from app.core.metrics import NODE_UNENROLLED
from app.core.outbox import OutboxTask
from app.modules.nodes.models import NodeSpec
from app.modules.nodes.patrol import node_spec_patrol
from tests.helpers import set_platform_setting

pytestmark = pytest.mark.usefixtures("fake_auto_ready")

AGENT_TOKEN = "agent-fixture-0123456789-secrettoken"


async def test_patrol_converges_and_labels(sm, fake_auto_ready):
    counts = await node_spec_patrol(sm)
    assert counts["upserted"] == 4
    async with sm() as session:
        rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
    assert rows["fake-hami-node-1"].gpu_model == "RTX4090"
    assert rows["fake-hami-node-1"].vram_gb == 24
    mig = rows["fake-mig-node-1"]
    assert mig.gpu_model == "H100-80G"
    assert (mig.mig_profile, mig.mig_slices, mig.gpu_count) == ("1g.10gb", 112, 16)
    assert rows["fake-cpu-node-1"].gpu_count == 0
    assert not rows["fake-cpu-node-1"].gpu_model
    assert fake_auto_ready.node_labels["fake-hami-node-1"]["superdl.io/gpu-model"] == "RTX4090"
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "fake-hami-node-1"))
        ).scalar_one()
        assert row.label_synced is True
    counts2 = await node_spec_patrol(sm)
    assert counts2["upserted"] == 4 and counts2["removed"] == 0


async def test_unenrolled_unlabeled_node_is_quarantined(sm, fake_auto_ready):
    """An unenrolled, unlabeled non-infra node requests cordon (once) with a standing metric; a
    failure means unknown nodes stay schedulable."""
    fake_auto_ready.unlabeled_nodes.append(
        NodeInfo(
            name="rogue-node",
            pool_label="unknown",
            gpu_total=4,
            gpu_used=0,
            status="Ready",
            gpu_model_label="NVIDIA-GeForce-RTX-4090",
        )
    )
    counts = await node_spec_patrol(sm)
    assert counts["unenrolled_cordoned"] == 1
    assert NODE_UNENROLLED._value.get() == 1
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "rogue-node"))
        ).scalar_one()
        assert row.unlabeled is True and row.pool_label is None
        assert row.gpu_model == "RTX4090"
        assert row.desired_unschedulable is True
        tasks = (
            await session.execute(select(OutboxTask).where(OutboxTask.type == "node.cordon"))
        ).scalars()
        assert [t.payload["node_name"] for t in tasks] == ["rogue-node"]
    assert "rogue-node" in fake_auto_ready.cordoned_nodes

    counts2 = await node_spec_patrol(sm)
    assert counts2["unenrolled_cordoned"] == 0
    assert NODE_UNENROLLED._value.get() == 1
    fake_auto_ready.unlabeled_nodes.clear()
    await node_spec_patrol(sm)
    assert NODE_UNENROLLED._value.get() == 0


async def test_infra_node_without_enrollment_is_left_alone(sm, fake_auto_ready):
    """Control-plane / infra nodes are not isolated without an enrollment; a labeled node without an
    enrollment only warns, no cordon."""
    fake_auto_ready.unlabeled_nodes.append(
        NodeInfo(
            name="cp-1", pool_label="unknown", gpu_total=0, gpu_used=0, status="Ready", infra=True
        )
    )
    counts = await node_spec_patrol(sm)
    assert counts["unenrolled_cordoned"] == 0
    assert NODE_UNENROLLED._value.get() == 0
    assert fake_auto_ready.cordoned_nodes == set()
    async with sm() as session:
        rows = (await session.execute(select(NodeSpec))).scalars()
        assert all(r.desired_unschedulable is None for r in rows)


async def test_node_mid_join_is_left_alone(sm, fake_auto_ready):
    """An installing enrollment whose bootstrap stored node_name: the unlabeled node is not
    isolated."""
    from app.modules.nodes import service
    from app.modules.nodes.schemas import EnrollmentCreate

    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", AGENT_TOKEN)
    async with sm() as session:
        _e, token = await service.create_enrollment(
            session,
            EnrollmentCreate(tier="shared", hostname="joining-1"),
            created_by=1,
            idempotency_key=None,
        )
    async with sm() as session:
        row, _cfg, _progress, _guard = await service.bootstrap(
            session,
            token,
            hostname="joining-1",
            os_info={},
            gpu_details=[{"name": "NVIDIA GeForce RTX 4090"}],
            client_ip=None,
        )
        assert row.status == "installing"
    fake_auto_ready.inject_node(
        NodeInfo(name="joining-1", pool_label="", gpu_total=8, gpu_used=0, status="Ready")
    )
    counts = await node_spec_patrol(sm)
    assert counts["unenrolled_cordoned"] == 0
    assert NODE_UNENROLLED._value.get() == 0
    assert "joining-1" not in fake_auto_ready.cordoned_nodes


async def test_missing_then_removed(sm, fake_auto_ready):
    fake_auto_ready.unlabeled_nodes.append(
        NodeInfo(
            name="gone-node",
            pool_label="hami",
            gpu_total=1,
            gpu_used=0,
            status="Ready",
        )
    )
    await node_spec_patrol(sm)
    fake_auto_ready.unlabeled_nodes.clear()
    counts = await node_spec_patrol(sm)
    assert counts["missing"] == 1
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "gone-node"))
        ).scalar_one()
        assert row.status == "Missing"
        row.last_seen = datetime.now(UTC) - timedelta(days=8)
        await session.commit()
    counts = await node_spec_patrol(sm)
    assert counts["removed"] == 1
    async with sm() as session:
        assert (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "gone-node"))
        ).scalar_one_or_none() is None


async def test_gfd_version_labels_fill_and_follow_upgrade(sm, fake_auto_ready):
    """The driver / CUDA columns follow the GFD labels; the inventory follows a driver upgrade."""
    fake_auto_ready.unlabeled_nodes.append(
        NodeInfo(
            name="gfd-node",
            pool_label="hami",
            gpu_total=8,
            gpu_used=0,
            status="Ready",
            gpu_model_label="NVIDIA-Graphics-Device",
            driver_version_label="580.65",
            cuda_version_label="12.8",
        )
    )
    await node_spec_patrol(sm)
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "gfd-node"))
        ).scalar_one()
    assert row.driver_version == "580.65" and row.cuda_version == "12.8"
    fake_auto_ready.unlabeled_nodes[-1] = replace(
        fake_auto_ready.unlabeled_nodes[-1],
        driver_version_label="610.57.04",
        cuda_version_label="13.3",
    )
    await node_spec_patrol(sm)
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "gfd-node"))
        ).scalar_one()
    assert row.driver_version == "610.57.04" and row.cuda_version == "13.3"


async def test_enrollment_report_wins_over_gfd(sm, fake_auto_ready):
    """The enrollment (nvidia-smi card list + reported driver / CUDA versions) wins over the GFD
    model label;
    VRAM is the card list maximum; without GFD version labels the enrollment snapshot is the
    fallback."""
    from app.modules.nodes import service
    from app.modules.nodes.reconciler import reconcile_enrollments_once
    from app.modules.nodes.schemas import EnrollmentCreate

    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", AGENT_TOKEN)
    async with sm() as session:
        _e, token = await service.create_enrollment(
            session,
            EnrollmentCreate(tier="shared", hostname="fake-hami-node-1"),
            created_by=1,
            idempotency_key=None,
        )
    async with sm() as session:
        _row, _cfg, progress, _guard = await service.bootstrap(
            session,
            token,
            hostname="fake-hami-node-1",
            os_info={"os_release": "Ubuntu 24.04"},
            gpu_details=[{"name": "NVIDIA A100-SXM4-80GB", "memory_mib": 81920}],
            client_ip=None,
        )
        assert progress is not None
    async with sm() as session:
        await service.report_progress(
            session,
            progress,
            phase="waiting_node",
            state="ok",
            message=None,
            driver_version="580.65",
            cuda_version="12.8",
        )
    await reconcile_enrollments_once(sm)
    await node_spec_patrol(sm)
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "fake-hami-node-1"))
        ).scalar_one()
    assert row.gpu_model == "A100-80G"
    assert row.vram_gb == 80
    assert row.driver_version == "580.65" and row.cuda_version == "12.8"


async def _removed_node(sm, fake, name: str) -> None:
    """A node seen by the patrol, then removed by the operator; it is still in the cluster."""
    from app.modules.nodes import service

    fake.unlabeled_nodes.append(
        NodeInfo(name=name, pool_label="hami", gpu_total=1, gpu_used=0, status="Ready")
    )
    await node_spec_patrol(sm)
    async with sm() as session:
        await service.decommission_node(session, name)


async def _spec(sm, name: str) -> NodeSpec | None:
    async with sm() as session:
        return (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == name))
        ).scalar_one_or_none()


async def test_removed_node_leaves_the_inventory(sm, fake_auto_ready):
    """A node the operator removed is out of the readers at once and its row goes when the cluster
    no longer has it; a failure lists removed nodes as lost for the Missing retention."""
    from app.modules.nodes import service

    await _removed_node(sm, fake_auto_ready, "sold-node")
    async with sm() as session:
        assert "sold-node" not in {r.node_name for r in await service.list_node_specs(session)}
        assert "sold-node" not in {r.node_name for r in await service.ready_specs(session)}

    await node_spec_patrol(sm)
    row = await _spec(sm, "sold-node")
    assert row is not None and row.removed_at is not None

    fake_auto_ready.unlabeled_nodes.clear()
    counts = await node_spec_patrol(sm)
    assert (counts["removed"], counts["missing"]) == (1, 0)
    assert await _spec(sm, "sold-node") is None


async def test_removed_node_still_in_the_cluster_is_listed_again_cordoned(sm, fake_auto_ready):
    """Past the grace a removed node the cluster still has is back in the list with its cordon; a
    failure hides a machine that keeps running workloads."""
    from app.modules.nodes import service
    from app.modules.nodes.patrol import REMOVAL_GRACE

    await _removed_node(sm, fake_auto_ready, "stuck-node")
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "stuck-node"))
        ).scalar_one()
        row.removed_at = datetime.now(UTC) - REMOVAL_GRACE - timedelta(seconds=1)
        await session.commit()
    await node_spec_patrol(sm)
    row = await _spec(sm, "stuck-node")
    assert row is not None and row.removed_at is None and row.desired_unschedulable is True
    async with sm() as session:
        assert "stuck-node" in {r.node_name for r in await service.list_node_specs(session)}


async def test_removed_node_enrolled_again_is_listed_at_once(sm, fake_auto_ready):
    """Adding the same host again right after its removal shows it without waiting for the grace."""
    await _removed_node(sm, fake_auto_ready, "back-node")
    await _enroll_and_join_attempt(sm, hostname="back-node", tier="shared")
    await node_spec_patrol(sm)
    row = await _spec(sm, "back-node")
    assert row is not None and row.removed_at is None


async def _enroll_and_join_attempt(sm, *, hostname: str, tier: str) -> None:
    """Run the "issue token → bootstrap → reconcile" enrollment chain."""
    from app.modules.nodes import service
    from app.modules.nodes.reconciler import reconcile_enrollments_once
    from app.modules.nodes.schemas import EnrollmentCreate

    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", AGENT_TOKEN)
    async with sm() as session:
        _e, token = await service.create_enrollment(
            session,
            EnrollmentCreate(tier=tier, hostname=hostname),  # type: ignore[arg-type]
            created_by=1,
            idempotency_key=None,
        )
    async with sm() as session:
        await service.bootstrap(
            session,
            token,
            hostname=hostname,
            os_info={"os_release": "Ubuntu 24.04"},
            gpu_details=[] if tier == "cpu" else [{"name": "NVIDIA GeForce RTX 4090"}],
            client_ip=None,
        )
    await reconcile_enrollments_once(sm)


async def test_tampered_pool_label_is_corrected_and_cordoned(sm, fake_auto_ready):
    """A pool label changed behind the platform's back is restored to the enrolled pool, cordoned
    and counted; the enrollment stays joined."""
    from app.modules.nodes.models import NodeEnrollment

    fake_auto_ready.inject_node(
        NodeInfo(name="tampered-1", pool_label="", gpu_total=0, gpu_used=0, status="Ready")
    )
    await _enroll_and_join_attempt(sm, hostname="tampered-1", tier="cpu")
    async with sm() as session:
        enrollment = (
            await session.execute(
                select(NodeEnrollment).where(NodeEnrollment.node_name == "tampered-1")
            )
        ).scalar_one()
        assert enrollment.status == "joined" and enrollment.pool == "cpu"
    fake_auto_ready.node_labels["tampered-1"][POOL_NODE_LABEL] = "kata"

    counts = await node_spec_patrol(sm)

    assert counts["pool_label_corrected"] == 1
    assert fake_auto_ready.node_labels["tampered-1"][POOL_NODE_LABEL] == "cpu"
    assert counts["pool_mismatch_cordoned"] == 1
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "tampered-1"))
        ).scalar_one()
        assert row.desired_unschedulable is True
        tasks = (
            await session.execute(select(OutboxTask).where(OutboxTask.type == "node.cordon"))
        ).scalars()
        assert [t.payload["node_name"] for t in tasks] == ["tampered-1"]
    assert "tampered-1" in fake_auto_ready.cordoned_nodes

    counts2 = await node_spec_patrol(sm)
    assert counts2["pool_mismatch_cordoned"] == 0


async def test_switch_pool_converges_without_spoof_alarm(sm, fake_auto_ready):
    """After an admin type switch the patrol converges the labels without counting tampering or
    cordoning again."""
    from app.core.k8s.base import GPU_WORKLOAD_CONFIG_LABEL
    from app.core.metrics import NODE_POOL_LABEL_MISMATCH_TOTAL
    from app.modules.nodes import service

    fake_auto_ready.inject_node(
        NodeInfo(
            name="switcher-1",
            pool_label="hami",
            gpu_model_label="RTX4090",
            gpu_total=8,
            gpu_used=0,
            status="Ready",
        )
    )
    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", AGENT_TOKEN)
    await node_spec_patrol(sm)
    async with sm() as session:
        await service.switch_node_tier(session, "switcher-1", tier="dedicated")

    before = NODE_POOL_LABEL_MISMATCH_TOTAL._value.get()
    counts = await node_spec_patrol(sm)

    assert counts["pool_label_corrected"] == 1
    assert counts["pool_mismatch_cordoned"] == 0
    assert NODE_POOL_LABEL_MISMATCH_TOTAL._value.get() == before
    labels = fake_auto_ready.node_labels["switcher-1"]
    assert labels[POOL_NODE_LABEL] == "kata"
    assert labels[GPU_WORKLOAD_CONFIG_LABEL] == "vm-passthrough"


async def test_matching_pool_label_is_left_alone(sm, fake_auto_ready):
    """A normal node whose enrollment matches its self-declaration is not cordoned."""
    fake_auto_ready.inject_node(
        NodeInfo(
            name="honest-1",
            pool_label="hami",
            gpu_model_label="RTX4090",
            gpu_total=8,
            gpu_used=0,
            status="Ready",
        )
    )
    await _enroll_and_join_attempt(sm, hostname="honest-1", tier="shared")
    counts = await node_spec_patrol(sm)
    assert counts["pool_label_corrected"] == 0 and counts["pool_mismatch_cordoned"] == 0
    async with sm() as session:
        row = (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == "honest-1"))
        ).scalar_one()
        assert row.desired_unschedulable is None
