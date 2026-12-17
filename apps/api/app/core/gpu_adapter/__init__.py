"""Type → mechanism resolution and the GPU resource request per mechanism.

Operators pick a type (tier): dedicated / shared / cpu. The platform derives the node pool:

- dedicated → kata: RuntimeClass=kata-qemu-nvidia-gpu + VFIO whole-card passthrough
  (nvidia.com/pgpu from the gpu-operator sandbox device plugin), no user namespace
- shared, model in MIG_PROFILES → mig: runc + MIG device plugin + hostUsers=false (hardware
  isolation)
- shared, any other model → hami: runc + HAMi soft partitioning + hostUsers=false (software
  limit, not a security boundary, see docs/reference/security.md)
- cpu → runc + hostUsers=false, no nvidia.com/* request; placed on GPU-less nodes or on the idle
  CPU of hami nodes
A node's pool is pinned when it enrolls or its type is switched; a SKU's pool is computed.
"""

from dataclasses import dataclass, field
from typing import Any

from app.core.gpu_models import supports_mig, supports_passthrough
from app.core.k8s.base import (
    GPU_DEPLOY_DEVICE_PLUGIN_LABEL,
    GPU_MODEL_NODE_LABEL,
    GPU_WORKLOAD_CONFIG_LABEL,
    HAMI_USE_UUID_ANNOTATION,
    KATA_GPU_RESOURCE,
    MIG_CONFIG_LABEL,
    MIG_RESOURCE_PREFIX,
    POOL_NODE_LABEL,
    kata_runtime_class_for,
)

HAMI_USE_GPUTYPE_ANNOTATION = "nvidia.com/use-gputype"

POOL_KATA = "kata"
POOL_MIG = "mig"
POOL_HAMI = "hami"
POOL_CPU = "cpu"

TIER_DEDICATED = "dedicated"
TIER_SHARED = "shared"
TIER_CPU = "cpu"
TIERS = (TIER_DEDICATED, TIER_SHARED, TIER_CPU)

GPU_POOLS: tuple[str, ...] = (POOL_KATA, POOL_HAMI, POOL_MIG)
#: Types a GPU node can be switched between.
GPU_TIERS: tuple[str, ...] = (TIER_DEDICATED, TIER_SHARED)

BLOCK_MODEL_UNKNOWN = "model_unknown"
BLOCK_PASSTHROUGH_UNSUPPORTED = "passthrough_unsupported"

MIG_CONFIG_DISABLED = "all-disabled"
MIG_STATE_SUCCESS = "success"
MIG_STATE_FAILED = "failed"

_POOL_TIER = {
    POOL_KATA: TIER_DEDICATED,
    POOL_MIG: TIER_SHARED,
    POOL_HAMI: TIER_SHARED,
    POOL_CPU: TIER_CPU,
}


def resolve_pool(tier: str, model: str | None) -> str:
    """The node pool a type lands in for the canonical model (None = unrecognised, which shares
    through hami); unknown tiers raise ValueError."""
    if tier == TIER_CPU:
        return POOL_CPU
    if tier == TIER_DEDICATED:
        return POOL_KATA
    if tier == TIER_SHARED:
        return POOL_MIG if supports_mig(model) else POOL_HAMI
    raise ValueError(f"unknown tier: {tier}")


def tier_of_pool(pool: str | None) -> str | None:
    """The type a pool serves; None for unlabeled or unknown pools."""
    return _POOL_TIER.get(pool or "")


def tier_block(tier: str, model: str | None) -> str | None:
    """Why the model cannot serve the type, None when it can: dedicated needs a recognised model
    that passes through whole."""
    if tier != TIER_DEDICATED:
        return None
    if not model:
        return BLOCK_MODEL_UNKNOWN
    return None if supports_passthrough(model) else BLOCK_PASSTHROUGH_UNSUPPORTED


CPU_HOST_POOLS = (POOL_CPU, POOL_HAMI)


def cpu_placement_pools(vcpu: int, gpu_node_vcpu_cap: int) -> tuple[str, ...]:
    """Pools a CPU instance of this size may land in: GPU-less nodes always, hami nodes while the
    spec fits the per-node cap (cap 0 = never)."""
    if 0 < vcpu <= gpu_node_vcpu_cap:
        return CPU_HOST_POOLS
    return (POOL_CPU,)


def mig_config_value(profile: str) -> str:
    """Value of nvidia.com/mig.config that cuts every card of the node into the profile."""
    return f"all-{profile}"


def mig_profile_of_config(config: str | None) -> str | None:
    """The profile a nvidia.com/mig.config value cuts into; None for unset / all-disabled / custom
    layouts."""
    if not config or config == MIG_CONFIG_DISABLED or not config.startswith("all-"):
        return None
    return config.removeprefix("all-")


@dataclass(frozen=True)
class GpuRequest:
    """What a Pod asks of its node: resources, runtime, the labels the node must carry and, in
    the shared pool, the scheduler and the cards it may use."""

    resources: dict[str, str]
    runtime_class: str | None
    host_users: bool
    node_selector: dict[str, str]
    scheduler_name: str | None = None
    annotations: dict[str, str] = field(default_factory=dict)


def build_gpu_request(
    *,
    pool_label: str,
    gpu_count: int,
    gpu_cores_pct: int,
    vram_gb: int,
    mig_profile: str | None,
    gpu_model: str | None = None,
    hami_gputype: str | None = None,
    distro: str | None = None,
    cpu_pool: str = POOL_CPU,
    gpu_uuids: tuple[str, ...] = (),
) -> GpuRequest:
    """gpu_count=0 means a CPU instance (no nvidia.com/* request, no model pin) in cpu_pool, the
    pool of the node it was placed on, whatever pool_label says; a gpu_model pins the model;
    hami_gputype and gpu_uuids (the cards it was placed on) are annotated only in the hami pool;
    with distro=k3s the hami and mig pools set runtimeClassName=nvidia explicitly."""
    if gpu_count == 0:
        return GpuRequest(
            resources={},
            runtime_class=None,
            host_users=False,
            node_selector={POOL_NODE_LABEL: cpu_pool},
        )
    node_selector = {POOL_NODE_LABEL: pool_label}
    if gpu_model:
        node_selector[GPU_MODEL_NODE_LABEL] = gpu_model
    if pool_label == POOL_KATA:
        return GpuRequest(
            resources={KATA_GPU_RESOURCE: str(gpu_count)},
            runtime_class=kata_runtime_class_for(gpu_model),
            host_users=True,
            node_selector=node_selector,
        )
    if pool_label == POOL_MIG:
        if not mig_profile:
            raise ValueError("mig pool requires mig_profile")
        return GpuRequest(
            resources={f"{MIG_RESOURCE_PREFIX}{mig_profile}": str(gpu_count)},
            runtime_class="nvidia" if distro == "k3s" else None,
            host_users=False,
            node_selector=node_selector,
        )
    if pool_label == POOL_HAMI:
        return GpuRequest(
            resources={
                "nvidia.com/gpu": str(gpu_count),
                "nvidia.com/gpucores": str(gpu_cores_pct),
                "nvidia.com/gpumem": str(vram_gb * 1024),
            },
            runtime_class="nvidia" if distro == "k3s" else None,
            host_users=False,
            node_selector=node_selector,
            scheduler_name="hami-scheduler",
            annotations={
                **({HAMI_USE_GPUTYPE_ANNOTATION: hami_gputype} if hami_gputype else {}),
                **({HAMI_USE_UUID_ANNOTATION: ",".join(gpu_uuids)} if gpu_uuids else {}),
            },
        )
    raise ValueError(f"unknown pool: {pool_label}")


def pool_node_labels(pool_label: str) -> dict[str, str | None]:
    """The complete desired set of pool labels (None = delete); unknown pools raise ValueError.
    Pool labels are written by the platform only."""
    if pool_label not in (POOL_KATA, POOL_HAMI, POOL_MIG, POOL_CPU):
        raise ValueError(f"unknown pool: {pool_label}")
    return {
        POOL_NODE_LABEL: pool_label,
        GPU_WORKLOAD_CONFIG_LABEL: "vm-passthrough" if pool_label == POOL_KATA else None,
        GPU_DEPLOY_DEVICE_PLUGIN_LABEL: "false" if pool_label == POOL_HAMI else None,
    }


@dataclass(frozen=True)
class LabelPlan:
    """One convergence step of a node's pool and MIG labels. labels: write now (empty = nothing);
    pending: a later round continues (mig-manager is still applying); blocked: the MIG layout must
    change but the node still runs instances."""

    labels: dict[str, str | None] = field(default_factory=dict)
    pending: bool = False
    blocked: bool = False


def plan_node_labels(
    *,
    observed_pool: str | None,
    wanted_pool: str,
    mig_config: str | None,
    mig_state: str | None,
    wanted_profile: str | None,
    node_empty: bool,
) -> LabelPlan:
    """The next label write that moves a node towards its pinned pool and its model's MIG layout.

    Leaving mig is two-step: disable MIG (nvidia.com/mig.config=all-disabled), wait for
    mig-manager to report success, only then write the target pool's labels. nvidia.com/mig.config
    is written on nodes in or entering the mig pool, never while instances run there.
    """
    if wanted_pool != POOL_MIG:
        if observed_pool == POOL_MIG and mig_config and mig_config != MIG_CONFIG_DISABLED:
            if not node_empty:
                return LabelPlan(blocked=True)
            return LabelPlan(labels={MIG_CONFIG_LABEL: MIG_CONFIG_DISABLED}, pending=True)
        if (
            observed_pool == POOL_MIG
            and mig_config == MIG_CONFIG_DISABLED
            and mig_state != MIG_STATE_SUCCESS
        ):
            return LabelPlan(pending=True)
        if observed_pool == wanted_pool:
            return LabelPlan()
        return LabelPlan(labels=pool_node_labels(wanted_pool))
    labels: dict[str, str | None] = {}
    if observed_pool != POOL_MIG:
        labels.update(pool_node_labels(POOL_MIG))
    if not wanted_profile:
        return LabelPlan(labels=labels)
    wanted_config = mig_config_value(wanted_profile)
    if mig_config != wanted_config:
        if not node_empty:
            return LabelPlan(labels=labels, blocked=True)
        labels[MIG_CONFIG_LABEL] = wanted_config
        return LabelPlan(labels=labels, pending=True)
    return LabelPlan(labels=labels, pending=mig_state != MIG_STATE_SUCCESS)


def spec_to_gpu_request(
    spec: dict[str, Any],
    gpu_count: int,
    *,
    hami_use_gputype: bool = False,
    distro: str | None = None,
    cpu_pool: str = POOL_CPU,
    gpu_uuids: tuple[str, ...] = (),
) -> GpuRequest:
    """Build from the instance's SKU snapshot (gpu_model_selector None = no model pin)."""
    return build_gpu_request(
        pool_label=spec.get("pool_label") or POOL_CPU,
        gpu_count=gpu_count,
        gpu_cores_pct=spec.get("gpu_cores_pct", 100),
        vram_gb=spec["vram_gb"],
        mig_profile=spec.get("mig_profile"),
        gpu_model=spec.get("gpu_model_selector"),
        hami_gputype=spec.get("gpu_model") if hami_use_gputype else None,
        distro=distro,
        cpu_pool=cpu_pool,
        gpu_uuids=gpu_uuids,
    )
