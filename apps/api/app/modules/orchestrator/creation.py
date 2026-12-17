"""Instance creation: request validation, quota and capacity admission, the funds reservation and
the row with its outbox task, all in the caller's transaction.
"""

import secrets
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode, conflict
from app.core.gpu_adapter import TIER_CPU, cpu_placement_pools
from app.core.gpu_models import canonical_gpu_model
from app.core.idempotency import (
    IDEMPOTENCY_WINDOW,
    find_replay,
    insert_idempotent,
    request_fingerprint,
)
from app.core.logging import get_logger
from app.core.money import hourly_cost, money_str
from app.core.placement import Hold
from app.core.platform_config import get_runtime_config
from app.core.pricing import MARKET_ON_DEMAND, MARKET_SPOT, MARKET_SUBSCRIPTION, price_for
from app.core.registry import is_pinned_image_ref, is_valid_image_ref
from app.core.timeutil import now_utc
from app.modules.account import service as account_service
from app.modules.billing import service as billing_service
from app.modules.catalog import service as catalog_service
from app.modules.customimages import service as customimages_service
from app.modules.nodes import service as nodes_service
from app.modules.orchestrator import (
    disks as disks_service,
    placement,
    statemachine as sm_def,
)
from app.modules.orchestrator.access import encode_env, encode_token
from app.modules.orchestrator.models import Instance, InstanceEvent
from app.modules.orchestrator.schemas import WORKLOAD_DEV, WORKLOAD_SERVICE
from app.modules.orchestrator.transitions import enqueue_converge

if TYPE_CHECKING:
    from app.modules.catalog.models import Sku

logger = get_logger(__name__)


@dataclass(frozen=True)
class ServiceBinding:
    """Online-service revision identity bound at instance creation (only once the service row is
    stored); port and health path live in InstanceRequest."""

    service_id: int
    revision: int
    slug: str


@dataclass(frozen=True)
class InstanceRequest:
    """All order parameters of one instance creation (shared by dev boxes and service revisions);
    the
    parameter-mismatch fingerprint derives from this object.
    A non-null service_port = service form (the image must pin a version, SSH follows with_ssh);
    dev boxes always have SSH."""

    sku_id: int
    gpu_count: int
    image_ref: str
    ssh_key_ids: tuple[int, ...]
    name: str | None = None
    container_command: tuple[str, ...] | None = None
    container_args: tuple[str, ...] | None = None
    env: dict[str, str] | None = None
    env_secret_keys: tuple[str, ...] | None = None
    with_ssh: bool = True
    market: str = MARKET_ON_DEMAND
    period: str | None = None
    period_count: int = 1
    service_port: int | None = None
    health_path: str | None = None

    @property
    def is_service(self) -> bool:
        return self.service_port is not None

    @property
    def workload_type(self) -> str:
        return WORKLOAD_SERVICE if self.is_service else WORKLOAD_DEV

    @property
    def wants_ssh(self) -> bool:
        """dev form always has SSH; service form follows the user's choice."""
        return self.with_ssh if self.is_service else True

    def fingerprint(self, user_id: int, *, extra: tuple[object, ...] = ()) -> str:
        """Parameter-mismatch fingerprint: sha256 over the full order parameters; service
        deployments
        merge service-level attributes via extra (without slug / id)."""
        return request_fingerprint(
            user_id,
            self.sku_id,
            self.gpu_count,
            self.image_ref,
            sorted(self.ssh_key_ids),
            self.name,
            self.workload_type,
            self.container_command,
            self.container_args,
            sorted(self.env.items()) if self.env else None,
            sorted(self.env_secret_keys) if self.env_secret_keys else None,
            self.service_port,
            self.health_path,
            self.with_ssh,
            self.market,
            self.period,
            self.period_count,
            *extra,
        )


def _snapshot_spec(sku: "Sku") -> dict[str, Any]:
    """SKU snapshot stored on the instance; pool_label pins the mechanism the instance was created
    with (a CPU instance stores cpu and is placed by cpu_placement_pools)."""
    return {
        "base_price_hourly": money_str(sku.price_hourly),
        "gpu_model": sku.gpu_model,
        "display_model": sku.display_model or sku.gpu_model,
        "tier": sku.tier,
        "mig_profile": sku.mig_profile,
        "gpu_cores_pct": sku.gpu_cores_pct,
        "vram_gb": sku.vram_gb,
        "vcpu": sku.vcpu,
        "mem_gb": sku.mem_gb,
        "disk_gb": sku.disk_gb,
        "pool_label": sku.pool_label,
        "cuda_max": sku.cuda_max,
        "gpu_model_selector": canonical_gpu_model(sku.gpu_model),
    }


def _instance_spec(sku: "Sku", image_arch: str | None) -> dict[str, Any]:
    """Instance.spec: the SKU snapshot plus the architecture an uploaded image pins."""
    return {**_snapshot_spec(sku), **({"image_arch": image_arch} if image_arch else {})}


async def require_cluster_for_pool(
    session: AsyncSession, pool_label: str | None, gpu_count: int
) -> None:
    """Missing cluster capability → 409; gpu_count == 0 skips the pool check.

    The pool's runtime gate is nodes_service.require_pool_runtime; the CephFS storage (CSI node
    plugin + Ceph cluster) is always checked, every instance mounts its system disk from it.
    """
    if gpu_count > 0 and pool_label:
        await nodes_service.require_pool_runtime(session, pool_label)
    await nodes_service.require_storage_ready(session)


async def _validate_image_ref(
    session: AsyncSession, user_id: int, image_ref: str, *, require_pinned: bool = False
) -> str | None:
    """Image reference validation: shape (core.registry.is_valid_image_ref) → uploaded images
    (the registry's user project: only the caller's own or a tenant-shared ready image) → source
    allow-list (an empty image_allowed_registries = unrestricted, the Harbor address and the
    platform image catalog always pass). Returns the CPU architecture of an uploaded image.
    """
    if not is_valid_image_ref(image_ref):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.imageRefInvalid")
    if require_pinned and not is_pinned_image_ref(image_ref):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.imageRefNotPinned")
    cfg = await get_runtime_config(session)
    prefix = customimages_service.user_project_prefix(cfg)
    if prefix and image_ref.startswith(prefix):
        image = await customimages_service.require_usable(session, user_id, image_ref)
        return image.architecture
    allowed = cfg.image_allowlist()
    if not allowed:
        return None
    if any(image_ref.startswith(p) for p in allowed):
        return None
    if await catalog_service.is_catalog_image(session, image_ref):
        return None
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        key="orchestrator.imageRefNotAllowed",
        params={"registries": ", ".join(allowed)},
    )


async def _check_user_quota(
    session: AsyncSession,
    user_id: int,
    new_gpus: int,
    new_vcpus: int,
    *,
    exclude_instance_id: int | None = None,
) -> None:
    """Per-user quotas (instance count / total GPUs / CPU-instance vCPUs), effective values via
    account.get_user_limits.
    GPU instances count the GPU dimension only, CPU instances the vCPU dimension only;
    exclude_instance_id (the old instance about to be replaced) takes no slot.
    """
    limits = await account_service.get_user_limits(session, user_id)
    policies = await get_runtime_config(session)
    stmt = select(
        func.count(),
        func.coalesce(func.sum(Instance.gpu_count), 0),
        func.coalesce(
            func.sum(cast(Instance.spec["vcpu"].astext, Integer)).filter(Instance.gpu_count == 0),
            0,
        ),
    ).where(
        Instance.user_id == user_id,
        Instance.status.notin_(("released", "failed")),
    )
    if exclude_instance_id is not None:
        stmt = stmt.where(Instance.id != exclude_instance_id)
    live = (await session.execute(stmt)).one()
    count, gpus, vcpus = live
    if count >= limits.max_instances:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="orchestrator.instanceQuota",
            params={"max": limits.max_instances},
        )
    if gpus + new_gpus > limits.max_gpus:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="orchestrator.gpuQuota",
            params={"max": limits.max_gpus},
        )
    if vcpus + new_vcpus > policies.max_vcpus_per_user:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="orchestrator.vcpuQuota",
            params={"max": policies.max_vcpus_per_user},
        )


async def create_instance_row(
    session: AsyncSession,
    user_id: int,
    req: InstanceRequest,
    *,
    idempotency_key: str | None,
    service: ServiceBinding | None = None,
    exclude_instance_id: int | None = None,
    fingerprint: str | None = None,
) -> tuple[Instance, bool]:
    """Row-level core of instance creation: validation → cluster gate and place on a node →
    quotas and balance under the wallet row lock → write instances / allocation / event / outbox,
    **no commit**. Returns (instance, created), created=False = idempotent replay.
    service set = one revision of an online service (req.service_port must be set too);
    market='subscription' writes subscriptions and charges once in the same transaction (no
    overdraft), then passes the in-flight burn-rate check;
    exclude_instance_id's quota share and place go to the new instance, the balance does not;
    a caller-supplied fingerprint must be req.fingerprint(...) of the same req.
    """
    if (service is not None) != req.is_service:
        raise ValueError("service binding and req.service_port must be both set or both unset")
    if fingerprint is None:
        fingerprint = req.fingerprint(user_id)
    if idempotency_key:
        existing = await find_instance_replay(
            session, user_id, key=idempotency_key, fingerprint=fingerprint
        )
        if existing is not None:
            return existing, False

    sku = await catalog_service.get_on_sale_sku(session, req.sku_id)
    image_arch = await _validate_request(session, user_id, req, sku)
    hold = await _admit(session, user_id, req, sku, image_arch, replacing=exclude_instance_id)
    policies = await get_runtime_config(session)
    unit_price = price_for(
        sku.price_hourly, market=req.market, policies=policies, period=req.period
    )
    authorized_keys = await _reserve_funds_and_quota(
        session, user_id, req, sku, unit_price, exclude_instance_id=exclude_instance_id
    )
    instance = _build_row(
        user_id,
        req,
        sku,
        unit_price=unit_price,
        authorized_keys=authorized_keys,
        disk_ids=await disks_service.mountable_disk_ids(session, user_id),
        image_arch=image_arch,
        idempotency_key=idempotency_key,
        fingerprint=fingerprint,
        service=service,
    )
    result = await insert_idempotent(
        session,
        instance,
        model=Instance,
        owner_col=Instance.user_id,
        owner_id=user_id,
        key=idempotency_key,
        fingerprint=fingerprint,
    )
    if result is not instance:
        return result, False
    await placement.record(session, instance, hold, replacing=exclude_instance_id)
    await _post_insert(session, user_id, req, sku, instance, service=service)
    return instance, True


async def _validate_request(
    session: AsyncSession, user_id: int, req: InstanceRequest, sku: "Sku"
) -> str | None:
    """Spec pairings the contract layer cannot catch: card count vs SKU form, image shape and
    source (an uploaded image must match a CPU architecture of the pool), purchase mode vs SKU
    switches. Returns the uploaded image's architecture."""
    if sku.max_gpus_per_instance == 0:
        if req.gpu_count != 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.cpuSkuNoGpu")
    elif not 1 <= req.gpu_count <= sku.max_gpus_per_instance:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="orchestrator.gpuCountRange",
            params={"max": sku.max_gpus_per_instance},
        )
    arch = await _validate_image_ref(session, user_id, req.image_ref, require_pinned=req.is_service)
    if req.market == MARKET_SPOT and not sku.spot_enabled:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.spotNotEnabled")
    if req.market == MARKET_SUBSCRIPTION and not sku.period_enabled:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="orchestrator.periodNotEnabled")
    if arch:
        archs = await nodes_service.pool_archs(session, await _placement_pools(session, sku))
        if archs and arch not in archs:
            raise conflict(
                key="customImages.archUnavailable",
                params={"arch": arch, "archs": ", ".join(sorted(archs))},
            )
    return arch


async def _placement_pools(session: AsyncSession, sku: "Sku") -> tuple[str, ...]:
    """Pools the SKU's instances may land in: its computed pool, or the CPU placement pools."""
    if sku.tier != TIER_CPU:
        return (sku.pool_label,)
    cfg = await get_runtime_config(session)
    return cpu_placement_pools(sku.vcpu, cfg.gpu_node_cpu_instance_vcpu_cap)


async def _admit(
    session: AsyncSession,
    user_id: int,
    req: InstanceRequest,
    sku: "Sku",
    image_arch: str | None,
    *,
    replacing: int | None,
) -> Hold:
    """Dispatch gate (cluster capability), then the instance's place on a node: 409 when no node
    takes it, spot instances reclaimed first when short (same transaction as the creation). The
    place of the instance it replaces is free for it."""
    await require_cluster_for_pool(session, sku.pool_label, req.gpu_count)
    return await placement.reserve(
        session,
        spec=_instance_spec(sku, image_arch),
        gpu_count=req.gpu_count,
        user_id=user_id,
        market=req.market,
        freeing=() if replacing is None else (replacing,),
    )


async def _reserve_funds_and_quota(
    session: AsyncSession,
    user_id: int,
    req: InstanceRequest,
    sku: "Sku",
    unit_price: Decimal,
    *,
    exclude_instance_id: int | None,
) -> list[str]:
    """Critical section: FOR UPDATE on the wallet row held until commit; in-flight statistics,
    quotas
    and key validation all inside the lock.
    Balance definition: in flight + creating/starting pending burn (merged in by
    assert_can_afford) + this addition. Returns the keys to hand down."""
    await billing_service.lock_wallet(session, user_id)
    if req.market != MARKET_SUBSCRIPTION:
        await billing_service.assert_can_afford(
            session, user_id, additional_hourly=hourly_cost(unit_price, req.gpu_count)
        )
    await _check_user_quota(
        session,
        user_id,
        req.gpu_count,
        sku.vcpu if req.gpu_count == 0 else 0,
        exclude_instance_id=exclude_instance_id,
    )
    if not req.wants_ssh:
        return []
    keys = await account_service.ssh_keys_by_ids(session, user_id, list(req.ssh_key_ids))
    selected = [k.public_key for k in keys]
    if not selected:
        raise AppError(ErrorCode.SSH_KEY_INVALID, key="orchestrator.sshKeyRequired")
    return selected


def _build_row(
    user_id: int,
    req: InstanceRequest,
    sku: "Sku",
    *,
    unit_price: Decimal,
    authorized_keys: list[str],
    disk_ids: list[int],
    image_arch: str | None,
    idempotency_key: str | None,
    fingerprint: str,
    service: ServiceBinding | None,
) -> Instance:
    """instances row (creating); the Jupyter token and user env ciphertext are stored,
    the service-form snapshot columns come from req and service."""
    instance_uuid = uuid4().hex
    return Instance(
        uuid=instance_uuid,
        user_id=user_id,
        name=req.name or f"instance-{uuid4().hex[:6]}",
        sku_id=sku.id,
        spec=_instance_spec(sku, image_arch),
        price_hourly=unit_price,
        gpu_count=req.gpu_count,
        market=req.market,
        image_ref=req.image_ref,
        status=sm_def.CREATING,
        k8s_namespace=f"{get_settings().k8s_namespace_prefix}{user_id}",
        jupyter_token=encode_token(secrets.token_urlsafe(24), instance_uuid=instance_uuid),
        authorized_keys=authorized_keys,
        data_disk_ids=disk_ids,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        workload_type=req.workload_type,
        container_command=list(req.container_command) if req.container_command else None,
        container_args=list(req.container_args) if req.container_args else None,
        with_ssh=req.wants_ssh,
        env_encrypted=(
            encode_env(req.env, set(req.env_secret_keys or ()), instance_uuid=instance_uuid)
            if req.env
            else None
        ),
        service_id=service.service_id if service else None,
        service_revision=service.revision if service else None,
        service_slug=service.slug if service else None,
        service_port=req.service_port,
        health_path=req.health_path,
    )


async def _post_insert(
    session: AsyncSession,
    user_id: int,
    req: InstanceRequest,
    sku: "Sku",
    instance: Instance,
    *,
    service: ServiceBinding | None,
) -> None:
    """Same-transaction wrap-up after the row insert: subscription prepayment, creation event,
    outbox."""
    if req.market == MARKET_SUBSCRIPTION:
        assert req.period is not None
        await billing_service.charge_new_subscription(
            session,
            user_id=user_id,
            instance_id=instance.id,
            instance_name=instance.name,
            sku_id=sku.id,
            base_hourly=sku.price_hourly,
            gpu_count=req.gpu_count,
            period=req.period,
            period_count=req.period_count,
            idempotency_key=None,
        )
        await billing_service.assert_can_afford(session, user_id)
    session.add(
        InstanceEvent(
            instance_id=instance.id,
            from_status=None,
            to_status=sm_def.CREATING,
            reason="create",
            actor="user",
            event_metadata={
                "sku_id": sku.id,
                "gpu_count": req.gpu_count,
                "workload_type": req.workload_type,
                "market": req.market,
                **(
                    {"service_id": service.service_id, "revision": service.revision}
                    if service
                    else {}
                ),
            },
            created_at=now_utc(),
        )
    )
    enqueue_converge(session, instance)


async def find_instance_replay(
    session: AsyncSession, user_id: int, *, key: str, fingerprint: str
) -> Instance | None:
    """Existing instance for the same (user, Idempotency-Key) within the 24 h window; same key with
    different params → 409."""
    return await find_replay(
        session,
        Instance,
        owner_col=Instance.user_id,
        owner_id=user_id,
        key=key,
        window=IDEMPOTENCY_WINDOW,
        fingerprint=fingerprint,
    )


async def create_instance(
    session: AsyncSession, user_id: int, req: InstanceRequest, *, idempotency_key: str | None
) -> tuple[Instance, bool]:
    """Create and commit a dev-box request, returning (instance, created); created=False on an
    idempotent replay."""
    instance, created = await create_instance_row(
        session, user_id, req, idempotency_key=idempotency_key
    )
    if created:
        await session.commit()
        logger.info("instance_create_accepted", instance_id=instance.id, user_id=user_id)
    return instance, created


async def estimate_available_many(session: AsyncSession, skus: list["Sku"]) -> dict[int, int]:
    """Market stock (batch): sku_id → instances of the SKU (one card, or one CPU instance) the
    nodes take now, from the node inventory minus the allocation ledger."""
    return await placement.available_units(
        session, await catalog_service.unit_demands(session, skus)
    )
