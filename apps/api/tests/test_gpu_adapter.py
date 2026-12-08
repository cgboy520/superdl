"""gpu_adapter: model constraint (nodeSelector) and HAMi use-gputype annotation rules."""

import pytest

from app.core.config import get_settings
from app.core.gpu_adapter import (
    HAMI_USE_GPUTYPE_ANNOTATION,
    POOL_NODE_LABEL,
    build_gpu_request,
    pool_node_labels,
    spec_to_gpu_request,
)
from app.core.k8s.base import (
    GPU_DEPLOY_DEVICE_PLUGIN_LABEL,
    GPU_MODEL_NODE_LABEL,
    GPU_WORKLOAD_CONFIG_LABEL,
    KATA_GPU_RESOURCE,
    KATA_RUNTIME_CLASS,
    LEGACY_POOL_NODE_LABEL,
)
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
