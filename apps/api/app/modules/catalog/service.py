from collections.abc import Iterable
from datetime import timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import TYPE_CHECKING, Any

from fastapi import status
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditLog
from app.core.errors import AppError, ErrorCode, conflict, not_found
from app.core.gpu_adapter import (
    BLOCK_MODEL_UNKNOWN,
    POOL_CPU,
    POOL_HAMI,
    POOL_MIG,
    TIER_CPU,
    TIER_SHARED,
    cpu_placement_pools,
    resolve_pool,
    tier_block,
)
from app.core.gpu_models import canonical_gpu_model, mig_family, mig_profile, mig_profiles
from app.core.logging import get_logger
from app.core.money import as_amount, as_price, price_label
from app.core.outbox import enqueue
from app.core.platform_config import get_runtime_config
from app.core.servercopy import copy as server_copy, sku_label as copy_sku_label
from app.core.timeutil import now_utc
from app.modules.catalog import inventory
from app.modules.catalog.models import ImageNodeCache, PlatformImage, Sku
from app.modules.catalog.schemas import (
    AdminImageOut,
    CapacityPreviewOut,
    CapacityWarningOut,
    ImageCoverageOut,
    ImageCreate,
    ImageNodeCacheOut,
    ImageOut,
    ImageUpdate,
    MigOptionOut,
    MigPlacementOut,
    PoolCoverageOut,
    SkuAdminOut,
    SkuCreate,
    SkuMarketOut,
    SkuPlacementOut,
    SkuUpdate,
    mig_share,
    prewarm_error_code,
    sku_spec_error,
)
from app.modules.nodes import service as nodes_service
from app.modules.notify import service as notify_service
from app.modules.orchestrator import ports as orchestrator_ports, queries as orchestrator_queries

if TYPE_CHECKING:
    from app.modules.nodes.models import NodeSpec

logger = get_logger(__name__)


def sellable_per_gpu(pool_label: str, gpu_cores_pct: int, oversell_cores: Decimal) -> int:
    """Sellable instances per stock unit: in the hami pool max(1, ⌊100×oversell_cores/max(1,
    gpu_cores_pct)⌋) per card, 1 per card or MIG slice in the other pools."""
    if pool_label != POOL_HAMI:
        return 1
    return max(1, int(Decimal(100) * oversell_cores // max(1, gpu_cores_pct)))


def sellable_cpu_slots(
    vcpu: int, mem_gb: int, specs: Iterable["NodeSpec"], *, gpu_node_vcpu_cap: int
) -> int:
    """Approximate sellable CPU-SKU instances: per Ready node min(⌊budget vCPU ÷ vcpu⌋, ⌊budget
    memory
    ÷ mem_gb⌋), summed.
    Budget: the whole machine in the cpu pool; other pools capped per node at
    `gpu_node_cpu_instance_vcpu_cap` cores with memory scaled alike, cap=0 sells none.
    Upper-bound estimate, usage is not subtracted.
    """
    if vcpu <= 0 or mem_gb <= 0:
        return 0
    total = 0
    for node in specs:
        if node.status != "Ready" or node.vcpu <= 0 or node.mem_gb <= 0:
            continue
        if node.pool_label == POOL_CPU:
            vcpu_budget, mem_budget = node.vcpu, node.mem_gb
        else:
            vcpu_budget = min(gpu_node_vcpu_cap, node.vcpu)
            mem_budget = node.mem_gb * vcpu_budget // node.vcpu
        total += min(vcpu_budget // vcpu, mem_budget // mem_gb)
    return total


async def list_market_skus(
    session: AsyncSession, tier: str | None = None, gpu_model: str | None = None
) -> list[SkuMarketOut]:
    stmt = select(Sku).where(Sku.status == "on").order_by(Sku.price_hourly)
    if tier:
        stmt = stmt.where(Sku.tier == tier)
    if gpu_model:
        stmt = stmt.where(Sku.gpu_model == gpu_model)
    skus = list((await session.execute(stmt)).scalars().all())
    counts = await inventory.get_available_counts(session, skus)
    archs = await nodes_service.archs_by_pool(session)
    cap = (await get_runtime_config(session)).gpu_node_cpu_instance_vcpu_cap
    out: list[SkuMarketOut] = []
    for sku in skus:
        item = SkuMarketOut.model_validate(sku)
        item.available_count = counts.get(sku.id, 0)
        item.archs = sorted(set().union(*(archs.get(p, set()) for p in placement_pools(sku, cap))))
        out.append(item)
    return out


def placement_pools(sku: Sku, gpu_node_vcpu_cap: int) -> tuple[str, ...]:
    """Pools the SKU's instances may land in: its computed pool, or the CPU placement pools."""
    if sku.tier == TIER_CPU:
        return cpu_placement_pools(sku.vcpu, gpu_node_vcpu_cap)
    return (sku.pool_label,)


async def get_sku(session: AsyncSession, sku_id: int) -> Sku:
    sku = await session.get(Sku, sku_id)
    if sku is None:
        raise not_found(key="catalog.skuNotFound")
    return sku


async def get_on_sale_sku(session: AsyncSession, sku_id: int) -> Sku:
    """Order entry: must be listed."""
    sku = await get_sku(session, sku_id)
    if sku.status != "on":
        raise AppError(ErrorCode.SKU_NOT_ON_SALE, key="catalog.skuOffSale")
    return sku


async def list_images(session: AsyncSession) -> list[PlatformImage]:
    return list(
        (
            await session.execute(
                select(PlatformImage).order_by(
                    PlatformImage.framework,
                    PlatformImage.sort,
                    PlatformImage.framework_version.desc(),
                )
            )
        ).scalars()
    )


async def is_catalog_image(session: AsyncSession, image_ref: str) -> bool:
    """Whether the image reference belongs to the platform image catalog."""
    return (
        await session.execute(select(PlatformImage.id).where(PlatformImage.image_ref == image_ref))
    ).scalar_one_or_none() is not None


# image_id → pool label ("" for nodes the inventory does not know) → [cached, total, failed]
Coverage = dict[int, dict[str, tuple[int, int, int]]]


async def image_coverage(session: AsyncSession) -> Coverage:
    """Prewarm coverage per image and pool (cache rows joined to the node inventory's pools)."""
    pools = await nodes_service.pools_by_node(session)
    rows = await session.execute(
        select(ImageNodeCache.image_id, ImageNodeCache.node_name, ImageNodeCache.status)
    )
    acc: dict[int, dict[str, list[int]]] = {}
    for image_id, node_name, status_ in rows.all():
        counts = acc.setdefault(image_id, {}).setdefault(pools.get(node_name, ""), [0, 0, 0])
        counts[1] += 1
        if status_ == "cached":
            counts[0] += 1
        elif status_ == "failed":
            counts[2] += 1
    return {i: {p: (c[0], c[1], c[2]) for p, c in by.items()} for i, by in acc.items()}


def _sum_coverage(by_pool: dict[str, tuple[int, int, int]]) -> tuple[int, int, int]:
    cached = sum(c[0] for c in by_pool.values())
    total = sum(c[1] for c in by_pool.values())
    failed = sum(c[2] for c in by_pool.values())
    return cached, total, failed


def _is_prewarmed(img: PlatformImage, cached: int, total: int, threshold: int) -> bool:
    """Prewarm enabled and the cached share of the target nodes reaches the threshold; no target
    node means not prewarmed."""
    return img.prewarm_enabled and total > 0 and cached * 100 >= threshold * total


def _pct(cached: int, total: int) -> int:
    return (cached * 100 // total) if total else 0


def _download_sizes(img: PlatformImage) -> dict[str, int]:
    """Measured sizes, or none while they belong to an earlier image_ref."""
    return dict(img.download_bytes or {}) if img.download_ref == img.image_ref else {}


def _download_bytes(img: PlatformImage, archs: set[str] | None) -> int | None:
    """Largest measured size among the given architectures (all measured ones without archs)."""
    sizes = _download_sizes(img)
    values = [v for a, v in sizes.items() if not archs or a in archs]
    return max(values) if values else None


async def list_images_out(session: AsyncSession, sku_id: int | None = None) -> list[ImageOut]:
    """Public image catalog. With a SKU, is_prewarmed refers to the SKU's pool and download_bytes
    to the architectures of the nodes it may land on."""
    pool: str | None = None
    archs: set[str] | None = None
    cfg = await get_runtime_config(session)
    if sku_id is not None:
        sku = await get_sku(session, sku_id)
        pool = sku.pool_label
        archs = (
            await nodes_service.pool_archs(
                session, placement_pools(sku, cfg.gpu_node_cpu_instance_vcpu_cap)
            )
            or None
        )
    images = await list_images(session)
    coverage = await image_coverage(session)
    threshold = cfg.prewarm_min_coverage_pct
    out: list[ImageOut] = []
    for img in images:
        by_pool = coverage.get(img.id, {})
        if pool is None:
            cached, total, _failed = _sum_coverage(by_pool)
        else:
            cached, total, _failed = by_pool.get(pool, (0, 0, 0))
        out.append(
            ImageOut(
                id=img.id,
                framework=img.framework,
                framework_version=img.framework_version,
                python_version=img.python_version,
                cuda_version=img.cuda_version,
                image_ref=img.image_ref,
                is_prewarmed=pool != POOL_CPU and _is_prewarmed(img, cached, total, threshold),
                download_bytes=_download_bytes(img, archs),
            )
        )
    return out


async def admin_image_out(session: AsyncSession, img: PlatformImage) -> AdminImageOut:
    """Admin view of one image (create / update response)."""
    coverage = await image_coverage(session)
    threshold = (await get_runtime_config(session)).prewarm_min_coverage_pct
    return _admin_image_out(img, coverage, threshold)


async def admin_list_images_out(session: AsyncSession) -> list[AdminImageOut]:
    """Image catalog + prewarm coverage per image and pool (pure DB aggregate, no K8s call)."""
    images = await list_images(session)
    coverage = await image_coverage(session)
    threshold = (await get_runtime_config(session)).prewarm_min_coverage_pct
    return [_admin_image_out(img, coverage, threshold) for img in images]


def _admin_image_out(img: PlatformImage, coverage: Coverage, threshold: int) -> AdminImageOut:
    by_pool = coverage.get(img.id, {})
    cached, total, failed = _sum_coverage(by_pool)
    return AdminImageOut(
        id=img.id,
        framework=img.framework,
        framework_version=img.framework_version,
        python_version=img.python_version,
        cuda_version=img.cuda_version,
        image_ref=img.image_ref,
        is_prewarmed=_is_prewarmed(img, cached, total, threshold),
        download_bytes=_download_bytes(img, None),
        prewarm_enabled=img.prewarm_enabled,
        sort=img.sort,
        coverage=ImageCoverageOut(cached=cached, total=total, pct=_pct(cached, total)),
        coverage_by_pool=[
            PoolCoverageOut(pool_label=p, cached=c[0], total=c[1], pct=_pct(c[0], c[1]))
            for p, c in sorted(by_pool.items())
        ],
        download_bytes_by_arch=_download_sizes(img),
        failed_nodes=failed,
    )


async def admin_list_skus(session: AsyncSession) -> list[Sku]:
    return list((await session.execute(select(Sku).order_by(Sku.id))).scalars())


def _checked_price(value: Decimal) -> Decimal:
    """Unit prices go through money.as_price (4 dp), zero after quantisation is rejected;
    hourly-billed SKUs are forced to 2 dp (price == as_amount(price))."""
    price = as_price(value)
    if price <= 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="catalog.priceTooSmall")
    if price != as_amount(price):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="catalog.priceHourlyTwoDecimals")
    return price


async def _commit_or_conflict(session: AsyncSession, *, key: str) -> None:
    """Commit the transaction; IntegrityError rolls back and becomes a 409 with the given copy."""
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise conflict(key=key) from exc


async def admin_create_sku(session: AsyncSession, data: SkuCreate) -> Sku:
    """Create an unlisted SKU; the shape rule ran in SkuCreate."""
    values = data.model_dump()
    values["price_hourly"] = _checked_price(values["price_hourly"])
    sku = Sku(**values)
    session.add(sku)
    await _commit_or_conflict(session, key="catalog.skuBusinessKeyExists")
    await session.refresh(sku)
    return sku


PRICE_CHANGE_ALERT_RATIO = Decimal("0.5")
PRICE_CHANGE_WINDOW = timedelta(hours=24)


def _apply_sku_updates(sku: Sku, updates: dict[str, Any]) -> dict[str, Any]:
    """Set the fields, fill a MIG SKU's VRAM and compute from the profile table, run the shape
    rule; returns the old values of the fields that changed."""
    before: dict[str, Any] = {}
    share = mig_share(sku.gpu_model, sku.tier, updates.get("mig_profile", sku.mig_profile))
    if share is not None:
        updates = {
            **updates,
            "vram_gb": share[0],
            "gpu_cores_pct": share[1],
            "oversell_cores": Decimal("1.00"),
        }
    for field, value in updates.items():
        old = getattr(sku, field)
        if old != value:
            before[field] = str(old) if isinstance(old, Decimal) else old
        setattr(sku, field, value)
    error = sku_spec_error(
        tier=sku.tier,
        gpu_model=sku.gpu_model,
        gpu_cores_pct=sku.gpu_cores_pct,
        vram_gb=sku.vram_gb,
        max_gpus_per_instance=sku.max_gpus_per_instance,
        mig_profile=sku.mig_profile,
        display_model=sku.display_model,
    )
    if error is not None:
        raise AppError(ErrorCode.VALIDATION_ERROR, key=error[0], params=error[1])
    return before


async def admin_update_sku(
    session: AsyncSession, sku_id: int, data: SkuUpdate, *, force: bool = False
) -> tuple[Sku, dict[str, Any]]:
    """Update the SKU. Returns (sku, snapshot of the old values of the fields actually changed); the
    caller writes the old values to the audit.

    Listing (status → on) checks a Ready node can serve it (skipped by force) and claims the
    model's MIG layout (never skipped).
    """
    sku = await get_sku(session, sku_id)
    updates = data.model_dump(exclude_unset=True)
    if (
        sku.status == "on"
        and "mig_profile" in updates
        and updates["mig_profile"] != sku.mig_profile
    ):
        raise conflict(key="catalog.isolationChangeNeedsOffSale")
    if updates.get("price_hourly") is not None:
        updates["price_hourly"] = _checked_price(updates["price_hourly"])
    turning_on = updates.get("status") == "on" and sku.status != "on"
    before = _apply_sku_updates(sku, updates)
    if turning_on:
        await _ensure_sellable(session, sku, force=force)
        await _claim_mig_layout(session, sku)
    if "price_hourly" in before:
        await _alert_large_price_change(
            session, sku, Decimal(before["price_hourly"]), updates["price_hourly"]
        )
    await _commit_or_conflict(session, key="catalog.skuBusinessKeyExists")
    await session.refresh(sku)
    return sku, before


async def _mig_layout_holder(session: AsyncSession, model: str, sku: Sku) -> Sku | None:
    """Another listed SKU of the model selling a different slice."""
    rows = (
        await session.execute(
            select(Sku).where(
                Sku.status == "on",
                Sku.tier == TIER_SHARED,
                Sku.id != sku.id,
                Sku.mig_profile.is_not(None),
                Sku.mig_profile != sku.mig_profile,
            )
        )
    ).scalars()
    return next((o for o in rows if canonical_gpu_model(o.gpu_model) == model), None)


async def _claim_mig_layout(session: AsyncSession, sku: Sku) -> None:
    """Listing a MIG SKU claims its slice as the model's layout, serialised per model.

    409 while another listed SKU of the model sells a different slice, or an unreleased instance
    was created on one; otherwise the layout row is written and its convergence enqueued in this
    transaction.
    """
    if sku.pool_label != POOL_MIG or not sku.mig_profile:
        return
    model = canonical_gpu_model(sku.gpu_model) or ""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"mig-layout:{model}"}
    )
    if await nodes_service.get_mig_layout(session, model) == sku.mig_profile:
        return
    holder = await _mig_layout_holder(session, model, sku)
    if holder is not None:
        raise conflict(
            key="catalog.migLayoutConflict",
            params={"model": model, "profile": holder.mig_profile},
        )
    in_use = await orchestrator_queries.count_mig_instances_on_other_profile(
        session, model, sku.mig_profile
    )
    if in_use:
        raise conflict(key="catalog.migLayoutInUse", params={"model": model, "count": in_use})
    await nodes_service.set_mig_layout(session, model, sku.mig_profile)


def sku_label(sku: Sku) -> str:
    """The SKU's name in server-rendered copy (SKUs carry no stored name)."""
    return copy_sku_label(
        tier=sku.tier,
        gpu_model=sku.display_model or sku.gpu_model,
        vram_gb=sku.vram_gb,
        vcpu=sku.vcpu,
        mem_gb=sku.mem_gb,
    )


async def _price_baseline_24h(session: AsyncSession, sku_id: int, fallback: Decimal) -> Decimal:
    """Old price of the earliest successful price-change audit row within 24 hours; the pre-change
    price when there is none."""
    before_price = AuditLog.detail["before"]["price_hourly"].astext
    stmt = (
        select(before_price)
        .where(
            AuditLog.actor_type == "admin",
            AuditLog.target == f"sku:{sku_id}",
            AuditLog.action.like("admin.PATCH %"),
            AuditLog.result < 400,
            AuditLog.created_at >= now_utc() - PRICE_CHANGE_WINDOW,
            before_price.isnot(None),
        )
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        .limit(1)
    )
    raw = (await session.execute(stmt)).scalar_one_or_none()
    return Decimal(raw) if raw else fallback


async def _alert_large_price_change(
    session: AsyncSession, sku: Sku, old: Decimal, new: Decimal
) -> None:
    """Cumulative ≥50 % against the 24-hour baseline writes a critical alert; otherwise a single
    step ≥50 % writes a warning. Every such change raises its own notice. Never blocks."""
    baseline = await _price_baseline_24h(session, sku.id, old)
    cumulative = abs(new - baseline) / baseline
    step = abs(new - old) / old
    if cumulative >= PRICE_CHANGE_ALERT_RATIO:
        logger.warning(
            "sku_price_cumulative_change",
            sku_id=sku.id,
            baseline=str(baseline),
            old=str(old),
            new=str(new),
        )
        await notify_service.admin_notice(
            session,
            "sku.price_move_24h",
            severity="critical",
            title=server_copy("catalog.price_change_24h.title", sku=sku_label(sku)),
            summary=server_copy(
                "catalog.price_change_24h.content",
                baseline=price_label(baseline),
                new=price_label(new),
                pct=f"{cumulative:.0%}",
                old=price_label(old),
                new_raw=price_label(new),
            ),
            params={"sku_id": sku.id, "old": price_label(baseline), "new": price_label(new)},
        )
        return
    if step < PRICE_CHANGE_ALERT_RATIO:
        return
    logger.warning("sku_price_large_change", sku_id=sku.id, old=str(old), new=str(new))
    await notify_service.admin_notice(
        session,
        "sku.price_move",
        severity="warning",
        title=server_copy("catalog.price_change.title", sku=sku_label(sku)),
        summary=server_copy(
            "catalog.price_change.content",
            old=price_label(old),
            new=price_label(new),
            pct=f"{step:.0%}",
        ),
        params={"sku_id": sku.id, "old": price_label(old), "new": price_label(new)},
    )


async def _ensure_sellable(session: AsyncSession, sku: Sku, *, force: bool) -> None:
    """Listing check: a Ready node must be able to serve the SKU: its "model × pool" for GPU
    tiers, room for one instance on the placement nodes for the CPU tier. force skips the node
    check; an unrecognised GPU model is never listable (it would land on any card of the pool)."""
    if sku.tier == TIER_CPU:
        cap = (await get_runtime_config(session)).gpu_node_cpu_instance_vcpu_cap
        placement = nodes_service.pool_specs(
            await nodes_service.ready_specs(session), cpu_placement_pools(sku.vcpu, cap)
        )
        if force or sellable_cpu_slots(sku.vcpu, sku.mem_gb, placement, gpu_node_vcpu_cap=cap) > 0:
            return
        raise AppError(
            ErrorCode.SKU_NOT_SELLABLE,
            key="catalog.skuNotSellableCpu",
            http_status=status.HTTP_409_CONFLICT,
        )
    wanted = canonical_gpu_model(sku.gpu_model)
    if wanted is not None and (
        force
        or nodes_service.matching_specs(
            await nodes_service.ready_specs(session), sku.pool_label, wanted
        )
    ):
        return
    raise AppError(
        ErrorCode.SKU_NOT_SELLABLE,
        key="catalog.skuNotSellable" if wanted else "catalog.modelUnrecognized",
        params={"model": wanted or sku.gpu_model, "tier": sku.tier},
        http_status=status.HTTP_409_CONFLICT,
    )


async def get_image(session: AsyncSession, image_id: int) -> PlatformImage:
    img = await session.get(PlatformImage, image_id)
    if img is None:
        raise not_found(key="catalog.imageNotFound")
    return img


async def admin_create_image(session: AsyncSession, data: ImageCreate) -> PlatformImage:
    img = PlatformImage(**data.model_dump())
    session.add(img)
    await _commit_or_conflict(session, key="catalog.imageRefExists")
    await session.refresh(img)
    return img


async def admin_update_image(
    session: AsyncSession, image_id: int, data: ImageUpdate
) -> PlatformImage:
    img = await get_image(session, image_id)
    updates = data.model_dump(exclude_unset=True)
    if updates.get("image_ref") and updates["image_ref"] != img.image_ref:
        await session.execute(delete(ImageNodeCache).where(ImageNodeCache.image_id == image_id))
    for field, value in updates.items():
        setattr(img, field, value)
    await _commit_or_conflict(session, key="catalog.imageRefExists")
    await session.refresh(img)
    return img


async def admin_delete_image(session: AsyncSession, image_id: int) -> None:
    """Delete the catalog entry (cache rows FK CASCADE); running instances are unaffected."""
    img = await get_image(session, image_id)
    await session.delete(img)
    await session.commit()


async def admin_prewarm_image(session: AsyncSession, image_id: int) -> int:
    """Prewarm now: set non-cached rows to pending and enqueue in the same transaction, return the
    enqueued count."""
    img = await get_image(session, image_id)
    if not img.prewarm_enabled:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="catalog.prewarmDisabled")
    rows = (
        await session.execute(
            select(ImageNodeCache).where(
                ImageNodeCache.image_id == image_id, ImageNodeCache.status != "cached"
            )
        )
    ).scalars()
    n = 0
    for row in rows:
        row.status = "pending"
        enqueue(session, "image.prewarm", {"image_id": image_id, "node_name": row.node_name})
        n += 1
    await session.commit()
    return n


async def image_node_rows(session: AsyncSession, image_id: int) -> list[ImageNodeCacheOut]:
    """Per-node cache rows with the node's pool from the inventory."""
    await get_image(session, image_id)
    pools = await nodes_service.pools_by_node(session)
    rows = (
        await session.execute(
            select(ImageNodeCache)
            .where(ImageNodeCache.image_id == image_id)
            .order_by(ImageNodeCache.node_name)
        )
    ).scalars()
    return [
        ImageNodeCacheOut.model_validate(
            {
                "node_name": r.node_name,
                "pool_label": pools.get(r.node_name),
                "status": r.status,
                "last_error": r.last_error,
                "error_code": prewarm_error_code(r.last_error),
                "checked_at": r.checked_at,
                "updated_at": r.updated_at,
            }
        )
        for r in rows
    ]


def _sku_units(sku: Sku, specs: list["NodeSpec"], cap: int) -> int:
    """Units the Ready nodes offer the SKU: CPU instances, MIG slices of its profile, or
    sellable shares of the matching cards."""
    if sku.tier == TIER_CPU:
        return sellable_cpu_slots(
            sku.vcpu,
            sku.mem_gb,
            nodes_service.pool_specs(specs, cpu_placement_pools(sku.vcpu, cap)),
            gpu_node_vcpu_cap=cap,
        )
    matching = nodes_service.matching_specs(
        specs, sku.pool_label, canonical_gpu_model(sku.gpu_model)
    )
    if sku.pool_label == POOL_MIG:
        return sum(sp.mig_slices for sp in matching if sp.mig_profile == sku.mig_profile)
    return sum(sp.gpu_count for sp in matching) * sellable_per_gpu(
        sku.pool_label, sku.gpu_cores_pct, sku.oversell_cores
    )


async def admin_skus_out(session: AsyncSession) -> list[SkuAdminOut]:
    """SKU list with inventory capacity and occupancy columns: sold_units / capacity_units in the
    SKU's own unit; actual_oversell / sold_share are the sold nominal compute (cards × pct/100)
    over physical and over sellable (× oversell), 2 dp."""
    skus = await admin_list_skus(session)
    specs = await nodes_service.ready_specs(session)
    sold = await orchestrator_ports.active_gpu_counts_by_sku(session)
    sold_instances = await orchestrator_ports.active_instance_counts_by_sku(session)
    cap = (await get_runtime_config(session)).gpu_node_cpu_instance_vcpu_cap
    out: list[SkuAdminOut] = []
    for sku in skus:
        item = SkuAdminOut.model_validate(sku)
        wanted = canonical_gpu_model(sku.gpu_model)
        item.capacity_units = _sku_units(sku, specs, cap)
        item.sold_units = (
            sold_instances.get(sku.id, 0) if sku.tier == TIER_CPU else sold.get(sku.id, 0)
        )
        item.capacity_gpus = sum(
            sp.gpu_count for sp in nodes_service.matching_specs(specs, sku.pool_label, wanted)
        )
        if item.capacity_gpus:
            nominal = Decimal(sold.get(sku.id, 0)) * Decimal(sku.gpu_cores_pct) / Decimal(100)
            cap_gpus = Decimal(item.capacity_gpus)
            item.actual_oversell = str(_ratio(nominal / cap_gpus))
            item.sold_share = str(_ratio(nominal / (cap_gpus * sku.oversell_cores)))
        out.append(item)
    return out


RATIO_QUANT = Decimal("0.01")


def _ratio(value: Decimal) -> Decimal:
    """Two-decimal ratio for admin capacity output; currency-independent."""
    return value.quantize(RATIO_QUANT, rounding=ROUND_HALF_EVEN)


async def sku_placement(session: AsyncSession, *, tier: str, gpu_model: str) -> SkuPlacementOut:
    """How a type lands on a model, for the SKU form: mechanism, block reason, and for MIG models
    the slices and the layout the model currently holds."""
    model = canonical_gpu_model(gpu_model) if tier != TIER_CPU else None
    pool = resolve_pool(tier, model)
    out = SkuPlacementOut(tier=tier, gpu_model=model, pool=pool)
    if tier == TIER_CPU:
        return out
    block = tier_block(tier, model)
    if block is not None:
        out.blocked = "model_unknown" if block == BLOCK_MODEL_UNKNOWN else "passthrough_unsupported"
        return out
    if tier == TIER_SHARED and model is None:
        out.blocked = "model_unknown"
    elif tier == TIER_SHARED and mig_family(model):
        out.blocked = "needs_vram"
    elif pool == POOL_MIG and model:
        layout = await nodes_service.get_mig_layout(session, model)
        out.mig = MigPlacementOut(
            layout_profile=layout,
            layout_locked=layout is not None and await _mig_layout_locked(session, model, layout),
            options=[
                MigOptionOut(
                    profile=p.name,
                    slices_per_gpu=p.slices_per_gpu,
                    vram_gb=p.vram_gb,
                    gpu_cores_pct=p.compute_pct,
                )
                for p in mig_profiles(model)
            ],
        )
    return out


async def _mig_layout_locked(session: AsyncSession, model: str, layout: str) -> bool:
    """A listed SKU of the model sells the layout's slice, or an unreleased instance sits on it:
    only that slice can be listed until they are gone."""
    rows = (
        await session.execute(
            select(Sku).where(
                Sku.status == "on", Sku.tier == TIER_SHARED, Sku.mig_profile == layout
            )
        )
    ).scalars()
    if any(canonical_gpu_model(o.gpu_model) == model for o in rows):
        return True
    return await orchestrator_queries.count_mig_instances_on_profile(session, model, layout) > 0


async def _mig_preview_warnings(
    session: AsyncSession, model: str, profile: str | None, ready: list["NodeSpec"]
) -> list[CapacityWarningOut]:
    """Layout state of a MIG SKU being edited: held by another slice, or not applied on the
    Ready nodes yet."""
    if not profile:
        return []
    layout = await nodes_service.get_mig_layout(session, model)
    if layout and layout != profile and await _mig_layout_locked(session, model, layout):
        return [CapacityWarningOut(code="mig_layout_conflict", params={"profile": layout})]
    if ready and any(
        nodes_service.free_units(sp, profile) == 0 and sp.mig_profile != profile for sp in ready
    ):
        return [CapacityWarningOut(code="mig_layout_pending", params={"profile": profile})]
    return []


async def _cpu_capacity_preview(
    session: AsyncSession, all_specs: list["NodeSpec"], vcpu: int | None, mem_gb: int | None
) -> CapacityPreviewOut:
    cap = (await get_runtime_config(session)).gpu_node_cpu_instance_vcpu_cap
    specs = nodes_service.pool_specs(all_specs, cpu_placement_pools(vcpu or 1, cap))
    ready = [sp for sp in specs if sp.status == "Ready"]
    warnings = (
        []
        if ready
        else [CapacityWarningOut(code="no_ready_node", params={"model": "", "tier": TIER_CPU})]
    )
    est = sellable_cpu_slots(vcpu, mem_gb, ready, gpu_node_vcpu_cap=cap) if vcpu and mem_gb else 0
    return CapacityPreviewOut(
        matching_nodes=len(specs), ready_gpus=0, total_gpus=0, est_instances=est, warnings=warnings
    )


async def capacity_preview(
    session: AsyncSession,
    *,
    tier: str,
    gpu_model: str,
    mig_profile_name: str | None,
    gpu_cores_pct: int,
    oversell_cores: Decimal,
    vram_gb: int | None,
    vcpu: int | None,
    mem_gb: int | None,
) -> CapacityPreviewOut:
    """Live capacity preview of the SKU form, by type. The CPU type counts instances over its
    placement nodes; a MIG SKU counts slices from the profile table (cards × slices per card), so
    the estimate holds before the layout is applied."""
    all_specs = await nodes_service.list_node_specs(session)
    if tier == TIER_CPU:
        return await _cpu_capacity_preview(session, all_specs, vcpu, mem_gb)
    wanted = canonical_gpu_model(gpu_model)
    warnings: list[CapacityWarningOut] = []
    if wanted is None:
        warnings.append(CapacityWarningOut(code="unrecognized_model", params={"model": gpu_model}))
    block = tier_block(tier, wanted)
    if block is not None and wanted is not None:
        warnings.append(CapacityWarningOut(code="tier_blocked", params={"model": wanted}))
    pool = resolve_pool(tier, wanted)
    specs = nodes_service.matching_specs(all_specs, pool, wanted)
    ready = [sp for sp in specs if sp.status == "Ready"]
    ready_gpus = sum(sp.gpu_count for sp in ready)
    if not ready:
        warnings.append(
            CapacityWarningOut(
                code="no_ready_node", params={"model": wanted or gpu_model, "tier": tier}
            )
        )
    found = mig_profile(wanted, mig_profile_name) if pool == POOL_MIG else None
    if pool == POOL_MIG and wanted:
        warnings.extend(await _mig_preview_warnings(session, wanted, mig_profile_name, ready))
        per_gpu = found.slices_per_gpu if found else 0
    else:
        per_gpu = sellable_per_gpu(pool, gpu_cores_pct, oversell_cores)
        max_vram = max((sp.vram_gb for sp in ready), default=0)
        if vram_gb is not None and ready and vram_gb > max_vram:
            warnings.append(
                CapacityWarningOut(
                    code="vram_exceeds_node", params={"vram_gb": vram_gb, "node_vram_gb": max_vram}
                )
            )
    return CapacityPreviewOut(
        matching_nodes=len(specs),
        ready_gpus=ready_gpus,
        total_gpus=sum(sp.gpu_count for sp in specs),
        est_instances=ready_gpus * per_gpu,
        warnings=warnings,
    )
