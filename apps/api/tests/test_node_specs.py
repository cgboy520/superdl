# pyright: reportPrivateUsage=false
"""Node pass: inventory rows / pool of a node / unenrolled isolation / enrollment fallback /
Missing retention deletion / labels following the pool."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.k8s.base import POOL_NODE_LABEL, NodeInfo
from app.core.metrics import NODE_UNENROLLED
from app.core.outbox import OutboxTask
from app.modules.nodes.models import NodeSpec
from app.modules.nodes.patrol import node_pass, node_spec_patrol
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
        assert (row.pool, row.labels_applied) == ("hami", False)
    counts2 = await node_spec_patrol(sm)
    assert counts2["upserted"] == 4 and counts2["removed"] == 0
    assert counts2["labels_written"] == 0
    row = await _spec(sm, "fake-hami-node-1")
    assert row is not None and row.labels_applied is True


async def test_unenrolled_node_without_a_pool_is_quarantined(sm, fake_auto_ready):
    """A non-infra node with no install and no pool requests cordon (once) with a standing
    metric; a failure means unknown nodes stay schedulable."""
    fake_auto_ready.inject_node(
        NodeInfo(
            name="rogue-node",
            pool_label="",
            gpu_total=4,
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
        assert row.pool is None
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
    fake_auto_ready.extra_nodes.clear()
    await node_spec_patrol(sm)
    assert NODE_UNENROLLED._value.get() == 0


async def test_infra_node_without_enrollment_is_left_alone(sm, fake_auto_ready):
    """Control-plane / infra nodes are not isolated without an enrollment."""
    fake_auto_ready.inject_node(
        NodeInfo(name="cp-1", pool_label="", gpu_total=0, status="Ready", infra=True)
    )
    counts = await node_spec_patrol(sm)
    assert counts["unenrolled_cordoned"] == 0
    assert NODE_UNENROLLED._value.get() == 0
    assert fake_auto_ready.cordoned_nodes == set()
    async with sm() as session:
        rows = (await session.execute(select(NodeSpec))).scalars()
        assert all(r.desired_unschedulable is None for r in rows)


async def test_a_labelled_node_without_an_install_keeps_its_pool(sm, fake_auto_ready):
    """A node that arrives carrying a pool label (the prefix only the platform and cluster admins
    write) takes that pool and sells; it is not isolated. A failure cordons nodes an admin
    labelled by hand."""
    fake_auto_ready.inject_node(
        NodeInfo(name="by-hand-1", pool_label="kata", gpu_total=2, status="Ready")
    )
    counts = await node_spec_patrol(sm)
    assert (counts["adopted"], counts["unenrolled_cordoned"]) == (1, 0)
    row = await _spec(sm, "by-hand-1")
    assert row is not None and row.pool == "kata" and row.desired_unschedulable is None
    assert (await node_spec_patrol(sm))["adopted"] == 0


async def test_node_mid_join_is_left_alone(sm, fake_auto_ready):
    """An installing enrollment whose bootstrap stored node_name: the node is not isolated."""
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
        NodeInfo(name="joining-1", pool_label="", gpu_total=8, status="Ready")
    )
    counts = await node_spec_patrol(sm)
    assert counts["unenrolled_cordoned"] == 0
    assert NODE_UNENROLLED._value.get() == 0
    assert "joining-1" not in fake_auto_ready.cordoned_nodes


async def test_missing_then_removed(sm, fake_auto_ready):
    fake_auto_ready.inject_node(
        NodeInfo(
            name="gone-node",
            pool_label="hami",
            gpu_total=1,
            status="Ready",
        )
    )
    await node_spec_patrol(sm)
    fake_auto_ready.extra_nodes.clear()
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
    fake_auto_ready.inject_node(
        NodeInfo(
            name="gfd-node",
            pool_label="hami",
            gpu_total=8,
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
    fake_auto_ready.extra_nodes[-1] = replace(
        fake_auto_ready.extra_nodes[-1],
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
    assert (await node_spec_patrol(sm))["joined"] == 1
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

    fake.inject_node(NodeInfo(name=name, pool_label="hami", gpu_total=1, status="Ready"))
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

    fake_auto_ready.extra_nodes.clear()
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
    """Run the "issue token → bootstrap → node pass" enrollment chain."""
    from app.modules.nodes import service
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
    await node_pass(sm)


async def test_a_changed_pool_label_is_written_back(sm, fake_auto_ready):
    """A pool label changed behind the platform's back is rewritten from the node's pool and the
    node keeps selling: no cordon, the install stays joined."""
    from app.modules.nodes.models import NodeEnrollment

    fake_auto_ready.inject_node(
        NodeInfo(name="relabelled-1", pool_label="", gpu_total=0, status="Ready")
    )
    await _enroll_and_join_attempt(sm, hostname="relabelled-1", tier="cpu")
    async with sm() as session:
        enrollment = (
            await session.execute(
                select(NodeEnrollment).where(NodeEnrollment.node_name == "relabelled-1")
            )
        ).scalar_one()
        assert enrollment.status == "joined" and enrollment.pool == "cpu"
    await node_pass(sm)
    row = await _spec(sm, "relabelled-1")
    assert row is not None and (row.pool, row.labels_applied) == ("cpu", True)
    fake_auto_ready.node_labels["relabelled-1"][POOL_NODE_LABEL] = "kata"

    counts = await node_spec_patrol(sm)

    assert counts["labels_written"] == 1
    assert fake_auto_ready.node_labels["relabelled-1"][POOL_NODE_LABEL] == "cpu"
    row = await _spec(sm, "relabelled-1")
    assert row is not None
    assert (row.pool, row.labels_applied, row.desired_unschedulable) == ("cpu", False, None)
    async with sm() as session:
        tasks = (
            await session.execute(select(OutboxTask).where(OutboxTask.type == "node.cordon"))
        ).scalars()
        assert list(tasks) == []
    assert "relabelled-1" not in fake_auto_ready.cordoned_nodes

    counts2 = await node_spec_patrol(sm)
    assert counts2["labels_written"] == 0
    row = await _spec(sm, "relabelled-1")
    assert row is not None and row.labels_applied is True


async def test_a_removed_pool_label_is_written_back(sm, fake_auto_ready):
    """A node whose pool label was deleted gets it again; a failure leaves the node out of its
    pool's components until someone notices."""
    fake_auto_ready.inject_node(
        NodeInfo(name="unlabelled-1", pool_label="", gpu_total=0, status="Ready")
    )
    await _enroll_and_join_attempt(sm, hostname="unlabelled-1", tier="cpu")
    del fake_auto_ready.node_labels["unlabelled-1"][POOL_NODE_LABEL]

    await node_spec_patrol(sm)

    assert fake_auto_ready.node_labels["unlabelled-1"][POOL_NODE_LABEL] == "cpu"
    assert NODE_UNENROLLED._value.get() == 0


async def test_a_type_switch_converges_through_the_pass(sm, fake_auto_ready):
    """After an admin type switch the node pass alone moves the labels to the new pool."""
    from app.core.k8s.base import GPU_WORKLOAD_CONFIG_LABEL
    from app.modules.nodes import service

    fake_auto_ready.inject_node(
        NodeInfo(
            name="switcher-1",
            pool_label="hami",
            gpu_model_label="RTX4090",
            gpu_total=8,
            status="Ready",
        )
    )
    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", AGENT_TOKEN)
    await node_spec_patrol(sm)
    async with sm() as session:
        await service.switch_node_tier(session, "switcher-1", tier="dedicated")

    await node_spec_patrol(sm)

    labels = fake_auto_ready.node_labels["switcher-1"]
    assert labels[POOL_NODE_LABEL] == "kata"
    assert labels[GPU_WORKLOAD_CONFIG_LABEL] == "vm-passthrough"


async def test_a_node_carrying_its_labels_is_left_alone(sm, fake_auto_ready):
    """A joined node whose labels match its pool gets no write and no cordon."""
    fake_auto_ready.inject_node(
        NodeInfo(
            name="honest-1",
            pool_label="hami",
            gpu_model_label="RTX4090",
            gpu_total=8,
            status="Ready",
        )
    )
    await _enroll_and_join_attempt(sm, hostname="honest-1", tier="shared")
    await node_spec_patrol(sm)
    written = dict(fake_auto_ready.node_labels["honest-1"])

    counts = await node_spec_patrol(sm)

    assert counts["labels_written"] == 0
    assert fake_auto_ready.node_labels["honest-1"] == written
    row = await _spec(sm, "honest-1")
    assert row is not None and row.labels_applied is True and row.desired_unschedulable is None


async def test_node_readiness_is_read_from_a_fresh_inventory_only(sm, fake_auto_ready):
    """The instance reconciler tells a lost node from a sick Pod by the inventory. A failure
    answers "Ready" from an inventory no node pass has refreshed: an instance on a dead node
    would be judged a Pod fault instead of a lost node."""
    from sqlalchemy import update

    from app.modules.nodes import service

    fake_auto_ready.inject_node(
        NodeInfo(name="down-1", pool_label="kata", gpu_total=1, status="NotReady")
    )
    await node_pass(sm)
    async with sm() as session:
        view = await service.nodes_not_ready(session)
    assert (view["fake-kata-node-1"], view["down-1"]) == (False, True)
    assert "never-seen" not in view

    async with sm() as session:
        await session.execute(
            update(NodeSpec).values(
                last_seen=datetime.now(UTC) - service.NODE_VIEW_MAX_AGE - timedelta(seconds=1)
            )
        )
        await session.commit()
        assert await service.nodes_not_ready(session) == {}
