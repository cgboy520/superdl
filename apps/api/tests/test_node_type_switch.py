# pyright: reportPrivateUsage=false
"""Online node type switch: gates (instances / model / runtime), the pool resolved from type and
model, the pool stored, labels converged step by step (MIG included), and pool labels written by
the platform (not the node) at join. The decommission instance gate and force bypass live here
too."""

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.core.gpu_adapter import MIG_CONFIG_LABEL
from app.core.k8s.base import (
    GPU_DEPLOY_DEVICE_PLUGIN_LABEL,
    GPU_WORKLOAD_CONFIG_LABEL,
    POOL_NODE_LABEL,
    NodeInfo,
)
from app.core.metrics import NODE_MIG_CONFIG_FAILED
from app.core.outbox import OutboxTask
from app.modules.nodes import (
    handlers as _node_handlers,
    service,
)
from app.modules.nodes.models import MigLayout, NodeEnrollment, NodeSpec
from app.modules.nodes.patrol import node_pass, node_spec_patrol
from tests.helpers import drain, seed_instance, seed_node_spec, set_platform_setting

pytestmark = pytest.mark.usefixtures("fake_auto_ready")


async def _cluster_configured(sm) -> None:
    await set_platform_setting(sm, "cluster_server_url", "https://10.0.0.10:9345")
    await set_platform_setting(sm, "cluster_join_token", "agent-fixture-0123456789-secrettoken")


async def _probe(sm) -> dict[str, int]:
    """One patrol round: stores the cluster capability snapshot (require_pool_runtime reads it)
    and the inventory rows of the fake's nodes."""
    return await node_spec_patrol(sm)


def _node(fake, name: str, pool: str, *, model: str = "RTX4090", gpus: int = 8) -> None:
    fake.inject_node(
        NodeInfo(
            name=name,
            pool_label=pool,
            gpu_model_label=model,
            gpu_total=gpus,
            status="Ready",
        )
    )


def _slices(spec: NodeSpec) -> int:
    """MIG slices the node sells."""
    return sum(room.gpus for room in service.rooms([spec], side_vcpu_cap=0))


async def _switch(sm, node_name: str, tier: str):
    async with sm() as session:
        return await service.switch_node_tier(session, node_name, tier=tier)


async def _spec(sm, node_name: str) -> NodeSpec:
    async with sm() as session:
        return (
            await session.execute(select(NodeSpec).where(NodeSpec.node_name == node_name))
        ).scalar_one()


async def _switch_tasks(sm) -> list[OutboxTask]:
    async with sm() as session:
        return list(
            (
                await session.execute(
                    select(OutboxTask).where(OutboxTask.type == "node.switch_pool")
                )
            ).scalars()
        )


async def test_running_instance_blocks_switch(sm):
    """A running instance blocks the type switch."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-1", pool="hami", gpu_count=8)
    await seed_instance(sm, status="running", node_name="sw-1")

    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-1", "dedicated")
    assert e.value.message_key == "nodes.nodeHasInstances"
    assert e.value.params == {"count": 1}
    assert (await _spec(sm, "sw-1")).pool == "hami"
    assert await _switch_tasks(sm) == []
    async with sm() as session:
        assert (await session.execute(select(NodeEnrollment))).scalars().all() == []


async def test_stopped_and_released_instances_do_not_block(sm):
    """Stopped and released instances hold nothing on the node (disks live on the storage
    cluster), so they do not block the type switch."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-2", pool="hami", gpu_count=8)
    await seed_instance(sm, status="released", node_name="sw-2")
    await seed_instance(sm, status="stopped", node_name="sw-2")

    await _switch(sm, "sw-2", "dedicated")
    assert (await _spec(sm, "sw-2")).pool == "kata"


async def test_type_target_gates(sm):
    """Reject a non-GPU target type, the node's own type and switching a GPU-less node."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-3", pool="hami", gpu_count=8)
    await seed_node_spec(sm, node_name="sw-cpu", pool="cpu", gpu_count=0, gpu_model=None)

    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-3", "cpu")
    assert e.value.message_key == "nodes.typeNotSwitchable"

    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-3", "shared")
    assert e.value.message_key == "nodes.typeUnchanged"

    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-cpu", "shared")
    assert e.value.message_key == "nodes.typeNotSwitchable"


async def test_shared_resolves_pool_from_model(sm):
    """Shared lands in the mig pool on a model with a MIG table and in hami otherwise; the
    operator never names the pool."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-v100", pool="kata", gpu_model="V100-32G")
    await seed_node_spec(sm, node_name="sw-h100", pool="kata", gpu_model="H100-80G")

    await _switch(sm, "sw-v100", "shared")
    await _switch(sm, "sw-h100", "shared")

    assert (await _spec(sm, "sw-v100")).pool == "hami"
    assert (await _spec(sm, "sw-h100")).pool == "mig"


async def test_reapplying_the_type_applies_a_drifted_pool(sm):
    """A shared node pinned to hami whose model now has a MIG table reports the drift and moves to
    mig when the same type is applied again."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-drift", pool="hami", gpu_model="A100-80G")

    spec = await _spec(sm, "sw-drift")
    assert service.node_tier(spec) == "shared"
    assert service.expected_pool(spec) == "mig"

    _row, from_pool, to_pool = await _switch(sm, "sw-drift", "shared")
    assert (from_pool, to_pool) == ("hami", "mig")


async def test_dedicated_needs_a_recognised_passthrough_model(sm):
    """Dedicated requires whole-card passthrough: an integrated GPU cannot bind vfio-pci, and an
    unrecognised model is refused rather than guessed."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-gb10", pool="hami", gpu_model="GB10", gpu_count=1)
    await seed_node_spec(sm, node_name="sw-new", pool="hami", gpu_model=None)
    await seed_node_spec(sm, node_name="sw-a100", pool="mig", gpu_model="A100-80G")

    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-gb10", "dedicated")
    assert e.value.message_key == "nodes.typePassthroughUnsupported"
    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-new", "dedicated")
    assert e.value.message_key == "nodes.typeModelUnknown"
    assert (await _spec(sm, "sw-gb10")).pool == "hami"
    assert await _switch_tasks(sm) == []

    await _switch(sm, "sw-a100", "dedicated")
    assert (await _spec(sm, "sw-a100")).pool == "kata"


async def test_type_options_name_each_blocker(sm):
    """The node view lists both types with the pool each resolves to and why one is unavailable."""
    await seed_node_spec(sm, node_name="opt-gb10", pool="hami", gpu_model="GB10", gpu_count=1)
    await seed_node_spec(sm, node_name="opt-cpu", pool="cpu", gpu_model=None, gpu_count=0)

    options = service.node_type_options(await _spec(sm, "opt-gb10"))
    assert [(o.tier, o.pool, o.blocked) for o in options] == [
        ("dedicated", "kata", "passthrough_unsupported"),
        ("shared", "hami", "current"),
    ]
    assert service.node_type_options(await _spec(sm, "opt-cpu")) == []


async def test_zero_gpu_in_gpu_pool_can_switch_back(sm):
    """When the target pool's components fail and the observed card count drops to 0 the node can
    still switch back: otherwise it is locked in a bad pool."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-stuck", pool="kata", gpu_model="GB10", gpu_count=0)

    await _switch(sm, "sw-stuck", "shared")
    assert (await _spec(sm, "sw-stuck")).pool == "hami"


async def test_target_runtime_must_be_ready(sm, fake_auto_ready):
    """A type switch is refused while the target pool's runtime is not ready."""
    await _cluster_configured(sm)
    fake_auto_ready.probe_hami_ready = False
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-4", pool="kata", gpu_count=8)

    with pytest.raises(AppError) as e:
        await _switch(sm, "sw-4", "shared")
    assert e.value.code == "CLUSTER_NOT_READY"
    assert (await _spec(sm, "sw-4")).pool == "kata"


async def test_switch_writes_the_pool_and_a_task_only(sm):
    """The switch writes cordon, the pool and the outbox task in one transaction, marks the
    labels as not applied and issues no enrollment token."""
    await _cluster_configured(sm)
    await _probe(sm)
    await seed_node_spec(sm, node_name="sw-5", pool="hami", gpu_count=8)

    row, from_pool, to_pool = await _switch(sm, "sw-5", "dedicated")
    assert (row.pool, row.labels_applied, row.desired_unschedulable) == ("kata", False, True)
    assert (from_pool, to_pool) == ("hami", "kata")
    tasks = await _switch_tasks(sm)
    assert [t.payload["to_pool"] for t in tasks] == ["kata"]
    assert tasks[0].payload["from_pool"] == "hami"
    async with sm() as session:
        assert (await session.execute(select(NodeEnrollment))).scalars().all() == []


async def test_handler_converges_full_label_set(sm, fake_auto_ready):
    """The handler applies the target pool and operand labels and deletes the old pool labels;
    replaying it changes nothing."""
    await _cluster_configured(sm)
    _node(fake_auto_ready, "sw-6", "hami")
    await fake_auto_ready.set_node_labels("sw-6", {GPU_DEPLOY_DEVICE_PLUGIN_LABEL: "false"})
    await _probe(sm)

    await _switch(sm, "sw-6", "dedicated")
    await drain(sm)

    labels = dict(fake_auto_ready.node_labels["sw-6"])
    assert labels[POOL_NODE_LABEL] == "kata"
    assert labels[GPU_WORKLOAD_CONFIG_LABEL] == "vm-passthrough"
    assert GPU_DEPLOY_DEVICE_PLUGIN_LABEL not in labels
    assert "sw-6" in fake_auto_ready.cordoned_nodes

    async with sm() as session:
        task = (
            await session.execute(select(OutboxTask).where(OutboxTask.type == "node.switch_pool"))
        ).scalar_one()
        await _node_handlers.handle_node_switch_pool(session, task)
    assert fake_auto_ready.node_labels["sw-6"] == labels


async def test_switch_back_restores_hami_operand_label(sm, fake_auto_ready):
    """Switching back to shared restores deploy.device-plugin=false and removes vm-passthrough."""
    await _cluster_configured(sm)
    _node(fake_auto_ready, "sw-7", "kata")
    await fake_auto_ready.set_node_labels("sw-7", {GPU_WORKLOAD_CONFIG_LABEL: "vm-passthrough"})
    await _probe(sm)

    await _switch(sm, "sw-7", "shared")
    await drain(sm)

    labels = fake_auto_ready.node_labels["sw-7"]
    assert labels[POOL_NODE_LABEL] == "hami"
    assert labels[GPU_DEPLOY_DEVICE_PLUGIN_LABEL] == "false"
    assert GPU_WORKLOAD_CONFIG_LABEL not in labels


async def test_leaving_mig_disables_the_layout_before_the_pool_changes(sm, fake_auto_ready):
    """MIG → dedicated is two steps: MIG is switched off first, and the pool labels follow only
    once mig-manager reports success; passthrough never binds cards still in MIG mode."""
    await _cluster_configured(sm)
    fake_auto_ready.auto_mig = False
    _node(fake_auto_ready, "mig-1", "mig", model="A100-80G", gpus=4)
    fake_auto_ready.mig_applied["mig-1"] = "all-1g.10gb"
    fake_auto_ready.mig_states["mig-1"] = "success"
    await _probe(sm)
    assert (await _spec(sm, "mig-1")).mig_slices == 28

    await _switch(sm, "mig-1", "dedicated")
    await drain(sm)
    labels = fake_auto_ready.node_labels["mig-1"]
    assert labels[MIG_CONFIG_LABEL] == "all-disabled"
    assert POOL_NODE_LABEL not in labels

    await _probe(sm)
    assert POOL_NODE_LABEL not in fake_auto_ready.node_labels["mig-1"]

    fake_auto_ready.finish_mig("mig-1")
    await _probe(sm)
    labels = fake_auto_ready.node_labels["mig-1"]
    assert labels[POOL_NODE_LABEL] == "kata"
    assert labels[GPU_WORKLOAD_CONFIG_LABEL] == "vm-passthrough"


async def test_entering_mig_writes_the_models_layout(sm, fake_auto_ready):
    """A node switched to shared on a MIG model gets the pool labels and its model's layout in
    one write; its slices sell once mig-manager reports success."""
    await _cluster_configured(sm)
    _node(fake_auto_ready, "mig-2", "kata", model="A100-80G", gpus=2)
    async with sm() as session:
        session.add(MigLayout(gpu_model="A100-80G", profile="3g.40gb"))
        await session.commit()
    await _probe(sm)

    await _switch(sm, "mig-2", "shared")
    await drain(sm)
    labels = fake_auto_ready.node_labels["mig-2"]
    assert labels[POOL_NODE_LABEL] == "mig"
    assert labels[MIG_CONFIG_LABEL] == "all-3g.40gb"

    await _probe(sm)
    spec = await _spec(sm, "mig-2")
    assert (spec.mig_profile, spec.mig_slices, spec.mig_state) == ("3g.40gb", 4, "success")
    assert _slices(spec) == 0
    async with sm() as session:
        await service.request_cordon(session, "mig-2", unschedulable=False)
    await drain(sm)
    await _probe(sm)
    assert _slices(await _spec(sm, "mig-2")) == 4


async def test_failed_layout_sells_nothing_and_is_reported(sm, fake_auto_ready):
    """A layout mig-manager cannot apply leaves the node without sellable slices and raises the
    per-node failure metric."""
    await _cluster_configured(sm)
    fake_auto_ready.fail_mig = True
    _node(fake_auto_ready, "mig-3", "mig", model="A100-80G", gpus=2)
    await seed_node_spec(sm, node_name="mig-3", pool="mig")
    async with sm() as session:
        session.add(MigLayout(gpu_model="A100-80G", profile="1g.10gb"))
        await session.commit()

    await _probe(sm)
    counts = await _probe(sm)

    spec = await _spec(sm, "mig-3")
    assert spec.mig_state == "failed"
    assert _slices(spec) == 0
    assert counts["mig_failed"] == 1
    assert NODE_MIG_CONFIG_FAILED.labels(node="mig-3")._value.get() == 1


async def test_layout_is_not_rewritten_under_running_instances(sm, fake_auto_ready):
    """A mig node on another layout keeps it while an instance runs there."""
    await _cluster_configured(sm)
    _node(fake_auto_ready, "mig-4", "mig", model="A100-80G", gpus=2)
    fake_auto_ready.mig_applied["mig-4"] = "all-1g.10gb"
    fake_auto_ready.mig_states["mig-4"] = "success"
    await seed_node_spec(sm, node_name="mig-4", pool="mig")
    async with sm() as session:
        session.add(MigLayout(gpu_model="A100-80G", profile="3g.40gb"))
        await session.commit()
    await seed_instance(sm, status="running", node_name="mig-4")

    await _probe(sm)

    assert MIG_CONFIG_LABEL not in fake_auto_ready.node_labels.get("mig-4", {})


async def _enroll(sm, hostname: str, tier: str) -> int:
    """Issue a token and bootstrap to installing, returning the enrollment id (the node writes no
    pool label)."""
    from app.modules.nodes.schemas import EnrollmentCreate

    async with sm() as session:
        enrollment, token = await service.create_enrollment(
            session,
            EnrollmentCreate(tier=tier, hostname=hostname),  # type: ignore[arg-type]
            created_by=1,
            idempotency_key=None,
        )
        enrollment_id = enrollment.id
    async with sm() as session:
        await service.bootstrap(
            session,
            token,
            hostname=hostname,
            os_info={"os_release": "Ubuntu 24.04"},
            gpu_details=[{"name": "NVIDIA GeForce RTX 4090"}],
            client_ip=None,
        )
    return enrollment_id


async def test_a_failed_label_write_keeps_the_install_open(sm, fake_auto_ready):
    """A join whose labels could not be written is not reported as joined; the next pass writes
    them and joins."""
    await _cluster_configured(sm)
    fake_auto_ready.inject_node(NodeInfo(name="join-2", pool_label="", gpu_total=8, status="Ready"))
    enrollment_id = await _enroll(sm, "join-2", "shared")

    async def boom(*_a, **_kw):
        raise RuntimeError("apiserver hiccup")

    orig = fake_auto_ready.set_node_labels
    fake_auto_ready.set_node_labels = boom
    try:
        counts = await node_pass(sm)
    finally:
        fake_auto_ready.set_node_labels = orig

    assert counts["joined"] == 0 and counts["label_failed"] > 0
    async with sm() as session:
        row = await session.get(NodeEnrollment, enrollment_id)
        assert row is not None and row.status == "installing"

    assert (await node_pass(sm))["joined"] == 1
    assert fake_auto_ready.node_labels["join-2"][POOL_NODE_LABEL] == "hami"


async def test_a_type_switch_during_an_install_is_kept_by_the_join(sm, fake_auto_ready):
    """The join labels the node with its pool, not with the pool its install resolved: a switch
    made while the machine installs is not undone."""
    await _cluster_configured(sm)
    _node(fake_auto_ready, "join-3", "hami")
    await _probe(sm)
    enrollment_id = await _enroll(sm, "join-3", "shared")
    await _switch(sm, "join-3", "dedicated")

    counts = await node_pass(sm)

    assert fake_auto_ready.node_labels["join-3"][POOL_NODE_LABEL] == "kata"
    assert counts["joined"] == 1
    async with sm() as session:
        row = await session.get(NodeEnrollment, enrollment_id)
        assert row is not None and row.status == "joined"


async def test_an_install_on_a_known_node_decides_its_pool(sm, fake_auto_ready):
    """Installing a machine again under another type moves its node to that type's pool."""
    await _cluster_configured(sm)
    _node(fake_auto_ready, "join-4", "kata")
    await _probe(sm)
    assert (await _spec(sm, "join-4")).pool == "kata"

    await _enroll(sm, "join-4", "shared")
    spec = await _spec(sm, "join-4")
    assert (spec.pool, spec.labels_applied) == ("hami", False)

    await node_pass(sm)
    assert fake_auto_ready.node_labels["join-4"][POOL_NODE_LABEL] == "hami"


async def test_decommission_instance_gate_and_force(sm):
    """Decommissioning with running instances needs force."""
    await seed_node_spec(sm, node_name="dec-1", pool="hami", gpu_count=8)
    await seed_instance(sm, status="running", node_name="dec-1")

    async with sm() as session:
        with pytest.raises(AppError) as e:
            await service.decommission_node(session, "dec-1")
    assert e.value.message_key == "nodes.nodeHasInstances"

    async with sm() as session:
        await service.decommission_node(session, "dec-1", force=True)
    assert (await _spec(sm, "dec-1")).desired_unschedulable is True
