"""gpu_adapter: model constraint (nodeSelector) and HAMi use-gputype annotation rules."""

import pytest

from app.core.config import get_settings
from app.core.gpu_adapter import (
    HAMI_USE_GPUTYPE_ANNOTATION,
    POOL_NODE_LABEL,
    build_gpu_request,
    plan_node_labels,
    pool_node_labels,
    resolve_pool,
    spec_to_gpu_request,
    tier_block,
    tier_of_pool,
)
from app.core.gpu_models import canonical_gpu_model
from app.core.k8s.base import (
    GPU_DEPLOY_DEVICE_PLUGIN_LABEL,
    GPU_MODEL_NODE_LABEL,
    GPU_WORKLOAD_CONFIG_LABEL,
    KATA_GPU_RESOURCE,
    KATA_RUNTIME_CLASS,
    LEGACY_POOL_NODE_LABEL,
    MIG_CONFIG_LABEL,
)
from app.core.k8s.health import RuntimeClassRow, kata_runtime_bound
from app.modules.orchestrator.service import build_pod_spec
from tests.helpers import gpu_spec, make_instance


def test_pool_label_lives_under_node_restriction_prefix():
    """The pool label key sits under the NodeRestriction protected prefix, kubelet --node-label
    cannot set it; the legacy key is deleted on convergence."""
    assert POOL_NODE_LABEL.startswith("node-restriction.kubernetes.io/")
    assert LEGACY_POOL_NODE_LABEL == "superdl.io/pool"
    labels = pool_node_labels("hami")
    assert labels[POOL_NODE_LABEL] == "hami" and labels[LEGACY_POOL_NODE_LABEL] is None
    assert labels[GPU_DEPLOY_DEVICE_PLUGIN_LABEL] == "false"
    assert labels[GPU_WORKLOAD_CONFIG_LABEL] is None
    with pytest.raises(ValueError):
        pool_node_labels("gpu")


def test_gpu_model_pins_node_selector():
    """A canonical model pins superdl.io/gpu-model regardless of pool."""
    req = build_gpu_request(
        gpu_count=1,
        gpu_cores_pct=100,
        vram_gb=24,
        mig_profile=None,
        pool_label="kata",
        gpu_model="RTX4090",
    )
    assert req.node_selector == {POOL_NODE_LABEL: "kata", GPU_MODEL_NODE_LABEL: "RTX4090"}


def test_no_gpu_model_keeps_pool_only_selector():
    req = build_gpu_request(
        gpu_count=1,
        gpu_cores_pct=50,
        vram_gb=24,
        mig_profile=None,
        pool_label="hami",
    )
    assert req.node_selector == {POOL_NODE_LABEL: "hami"}
    assert req.annotations == {}


def test_snapshot_selector_pins_model():
    req = spec_to_gpu_request(gpu_spec("dedicated", "kata", gpu_model_selector="H100-80G"), 2)
    assert req.node_selector[GPU_MODEL_NODE_LABEL] == "H100-80G"
    assert req.resources == {"nvidia.com/pgpu": "2"}


def test_kata_requests_sandbox_cards_on_nvidia_gpu_runtime():
    """Kata whole cards: the sandbox device plugin's nvidia.com/pgpu on the qemu-nvidia-gpu
    RuntimeClass; nvidia.com/gpu would never schedule (no device plugin advertises it on vfio
    nodes) and kata-qemu boots a guest without the NVIDIA stack."""
    req = spec_to_gpu_request(gpu_spec("dedicated", "kata"), 2)
    assert KATA_GPU_RESOURCE == "nvidia.com/pgpu"
    assert KATA_RUNTIME_CLASS == "kata-qemu-nvidia-gpu"
    assert req.resources == {KATA_GPU_RESOURCE: "2"}
    assert req.runtime_class == KATA_RUNTIME_CLASS


def test_kata_runtime_class_per_model(monkeypatch):
    """A model listed in kata_runtime_classes runs on its own guest's RuntimeClass; every other
    model keeps KATA_RUNTIME_CLASS."""
    monkeypatch.setattr(
        get_settings(), "kata_runtime_classes", "RTX6000D=kata-qemu-nvidia-gpu-open"
    )
    listed = spec_to_gpu_request(gpu_spec("dedicated", "kata", gpu_model_selector="RTX6000D"), 1)
    other = spec_to_gpu_request(gpu_spec("dedicated", "kata", gpu_model_selector="V100-32G"), 1)
    assert listed.runtime_class == "kata-qemu-nvidia-gpu-open"
    assert other.runtime_class == KATA_RUNTIME_CLASS


def test_kata_runtime_bound_needs_every_kata_runtime_class(monkeypatch):
    """The kata gate stays down until the per-model RuntimeClasses exist too."""
    monkeypatch.setattr(
        get_settings(), "kata_runtime_classes", "RTX6000D=kata-qemu-nvidia-gpu-open"
    )
    default = RuntimeClassRow(KATA_RUNTIME_CLASS, KATA_RUNTIME_CLASS)
    extra = RuntimeClassRow("kata-qemu-nvidia-gpu-open", "kata-qemu-nvidia-gpu-open")
    assert not kata_runtime_bound([default])
    assert kata_runtime_bound([default, extra])


def test_hami_gputype_annotation_hami_pool_only_and_raw_value():
    """With the switch on only the hami pool gets the annotation, valued with the raw SKU string
    (not canonical)."""
    spec = gpu_spec("shared", "hami", gpu_model_selector="RTX4090")
    on = spec_to_gpu_request(spec, 1, hami_use_gputype=True)
    assert on.annotations == {HAMI_USE_GPUTYPE_ANNOTATION: "NVIDIA GeForce RTX 4090"}
    off = spec_to_gpu_request(spec, 1)
    assert off.annotations == {}
    dedicated = spec_to_gpu_request(
        gpu_spec("dedicated", "kata", gpu_model_selector="RTX4090"), 1, hami_use_gputype=True
    )
    assert dedicated.annotations == {}


def test_build_pod_spec_carries_selector_and_annotations(monkeypatch):
    monkeypatch.setattr(get_settings(), "hami_use_gputype", True)
    pod = build_pod_spec(
        make_instance(spec=gpu_spec("shared", "hami", gpu_model_selector="RTX4090"))
    )
    assert pod.node_selector[GPU_MODEL_NODE_LABEL] == "RTX4090"
    assert pod.annotations[HAMI_USE_GPUTYPE_ANNOTATION] == "NVIDIA GeForce RTX 4090"
    assert pod.annotations["kubernetes.io/egress-bandwidth"] == "200M"
    assert "kubernetes.io/ingress-bandwidth" not in pod.annotations


def test_build_pod_spec_multi_gpu_scales_cpu_mem():
    """An N-card instance Pod has limits = N × SKU; the system disk is one claim whatever the card
    count (its size is the subvolume quota, spec.disk_gb)."""
    inst = make_instance(spec=gpu_spec("dedicated", "kata"))
    inst.gpu_count = 8
    pod = build_pod_spec(inst)
    assert pod.vcpu == 8 * 8
    assert pod.mem_gb == 32 * 8
    assert pod.system_disk_pvc == f"{inst.uuid}-root"
    single = build_pod_spec(make_instance(spec=gpu_spec("dedicated", "kata")))
    assert single.vcpu == 8 and single.mem_gb == 32


@pytest.mark.parametrize(("pool", "host_users"), [("kata", True), ("mig", False), ("hami", False)])
def test_userns_hardening_by_pool(pool: str, host_users: bool):
    """runc pools (mig / hami) always hostUsers=false; the kata pool relies on Kata's VM-level
    isolation."""
    req = build_gpu_request(
        gpu_count=1,
        gpu_cores_pct=50,
        vram_gb=24,
        mig_profile="1g.10gb" if pool == "mig" else None,
        pool_label=pool,
    )
    assert req.host_users is host_users


def test_unknown_pool_is_fail_closed():
    """Unknown pool / tier raises, nothing is dispatched."""
    with pytest.raises(ValueError, match="unknown pool"):
        build_gpu_request(
            gpu_count=1,
            gpu_cores_pct=50,
            vram_gb=24,
            mig_profile=None,
            pool_label="shared_std",
        )


@pytest.mark.parametrize(
    ("raw", "dedicated", "shared"),
    [
        ("NVIDIA GeForce RTX 4090", "kata", "hami"),
        ("Tesla V100-SXM2-32GB", "kata", "hami"),
        ("NVIDIA A100-SXM4-80GB", "kata", "mig"),
        ("NVIDIA H100 80GB HBM3", "kata", "mig"),
        ("A30", "kata", "mig"),
        ("GA100-PCIE-64GB", "passthrough_unsupported", "hami"),
        ("GB10", "passthrough_unsupported", "hami"),
        ("Mystery-9000", "model_unknown", "hami"),
    ],
)
def test_type_resolves_the_mechanism_from_the_model(raw: str, dedicated: str, shared: str):
    """Dedicated is whole-card passthrough or refused; shared is MIG when the model has a slice
    table and software sharing otherwise (an unrecognised model included)."""
    model = canonical_gpu_model(raw)
    assert (tier_block("dedicated", model) or resolve_pool("dedicated", model)) == dedicated
    assert tier_block("shared", model) is None
    assert resolve_pool("shared", model) == shared


def test_mig_family_without_a_size_shares_through_hami_until_qualified():
    """A bare family name has no slice table; the size picks one."""
    assert resolve_pool("shared", canonical_gpu_model("A100")) == "hami"
    assert resolve_pool("shared", canonical_gpu_model("A100-40G")) == "mig"


def test_cpu_type_and_pool_round_trip():
    assert resolve_pool("cpu", None) == "cpu"
    assert [tier_of_pool(p) for p in ("kata", "mig", "hami", "cpu", "", None, "gpu")] == [
        "dedicated",
        "shared",
        "shared",
        "cpu",
        None,
        None,
        None,
    ]
    with pytest.raises(ValueError, match="unknown tier"):
        resolve_pool("economy", "RTX4090")


def test_mig_request_asks_for_slices_of_the_profile():
    req = build_gpu_request(
        gpu_count=2, gpu_cores_pct=14, vram_gb=10, mig_profile="1g.10gb", pool_label="mig"
    )
    assert req.resources == {"nvidia.com/mig-1g.10gb": "2"}
    assert req.node_selector[POOL_NODE_LABEL] == "mig"


class TestPlanNodeLabels:
    """One planner drives the type switch, the layout change and the patrol."""

    @staticmethod
    def _plan(**overrides):
        base = {
            "observed_pool": "mig",
            "wanted_pool": "mig",
            "mig_config": "all-1g.10gb",
            "mig_state": "success",
            "wanted_profile": "1g.10gb",
            "node_empty": True,
        }
        return plan_node_labels(**{**base, **overrides})

    def test_converged_node_writes_nothing(self):
        plan = self._plan()
        assert (plan.labels, plan.pending, plan.blocked) == ({}, False, False)

    def test_leaving_mig_disables_first_then_waits_then_moves(self):
        """MIG → dedicated never writes the passthrough labels while cards are still cut."""
        first = self._plan(wanted_pool="kata")
        assert first.labels == {MIG_CONFIG_LABEL: "all-disabled"} and first.pending

        waiting = self._plan(wanted_pool="kata", mig_config="all-disabled", mig_state="pending")
        assert waiting.labels == {} and waiting.pending

        done = self._plan(wanted_pool="kata", mig_config="all-disabled", mig_state="success")
        assert done.labels == pool_node_labels("kata") and not done.pending

    def test_a_mig_node_never_cut_moves_at_once(self):
        plan = self._plan(wanted_pool="hami", mig_config="", mig_state="")
        assert plan.labels == pool_node_labels("hami")

    def test_entering_mig_writes_pool_and_layout_together(self):
        plan = self._plan(observed_pool="kata", mig_config="", mig_state="")
        assert plan.labels == {**pool_node_labels("mig"), MIG_CONFIG_LABEL: "all-1g.10gb"}
        assert plan.pending

    def test_entering_mig_without_a_layout_only_writes_the_pool(self):
        plan = self._plan(observed_pool="hami", mig_config="", mig_state="", wanted_profile=None)
        assert plan.labels == pool_node_labels("mig") and not plan.pending

    def test_layout_change_waits_for_the_node_to_empty(self):
        busy = self._plan(wanted_profile="3g.40gb", node_empty=False)
        assert busy.blocked and busy.labels == {}

        empty = self._plan(wanted_profile="3g.40gb")
        assert empty.labels == {MIG_CONFIG_LABEL: "all-3g.40gb"} and empty.pending

    def test_applied_layout_stays_pending_until_reported(self):
        assert self._plan(mig_state="pending").pending
        assert self._plan(mig_state="failed").pending

    def test_other_pools_converge_by_plain_labels(self):
        assert self._plan(observed_pool="hami", wanted_pool="hami", mig_config="").labels == {}
        moved = self._plan(observed_pool=None, wanted_pool="cpu", mig_config="")
        assert moved.labels == pool_node_labels("cpu")
