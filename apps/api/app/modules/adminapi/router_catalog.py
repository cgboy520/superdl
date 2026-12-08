"""Admin routes (SKUs and images / prewarming, uploaded custom images)."""

from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from app.core.audit import set_audit_target
from app.core.db import DbSession
from app.core.ratelimit import check_rate_limit
from app.modules.adminapi import overview
from app.modules.adminapi.deps import CurrentAdmin, require_roles
from app.modules.adminapi.schemas import ReasonBody
from app.modules.catalog import service as catalog_service
from app.modules.catalog.schemas import (
    AdminImageOut,
    CapacityPreviewOut,
    ImageCreate,
    ImageNodeCacheOut,
    ImageUpdate,
    PrewarmEnqueuedOut,
    SkuAdminOut,
    SkuCreate,
    SkuImpactOut,
    SkuPlacementOut,
    SkuUpdate,
)
from app.modules.customimages import service as customimages_service
from app.modules.customimages.schemas import (
    AdminCustomImageOut,
    CustomImageUsageListOut,
    ImageStatus,
)

router = APIRouter(tags=["admin"])

SkuTier = Literal["dedicated", "shared", "cpu"]


@router.get("/skus", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_list_skus(session: DbSession) -> list[SkuAdminOut]:
    """SKU list with inventory capacity and occupancy columns."""
    return await catalog_service.admin_skus_out(session)


@router.get("/skus/capacity-preview", dependencies=[require_roles("ops", "readonly")])
async def sku_capacity_preview(
    session: DbSession,
    tier: SkuTier,
    gpu_model: str = "",
    mig_profile: str | None = None,
    gpu_cores_pct: int = 100,
    oversell_cores: Decimal = Decimal("1.00"),
    vram_gb: int | None = None,
    vcpu: int | None = None,
    mem_gb: int | None = None,
) -> CapacityPreviewOut:
    """Live capacity preview of the SKU form by type (pure inventory)."""
    return await catalog_service.capacity_preview(
        session,
        tier=tier,
        gpu_model=gpu_model,
        mig_profile_name=mig_profile,
        gpu_cores_pct=gpu_cores_pct,
        oversell_cores=oversell_cores,
        vram_gb=vram_gb,
        vcpu=vcpu,
        mem_gb=mem_gb,
    )


@router.get("/skus/placement", dependencies=[require_roles("ops", "readonly")])
async def sku_placement(session: DbSession, tier: SkuTier, gpu_model: str = "") -> SkuPlacementOut:
    """How a type lands on a model: whether it can be sold, and for MIG models the slices and the
    layout the model holds. Drives the SKU form."""
    return await catalog_service.sku_placement(session, tier=tier, gpu_model=gpu_model)


@router.get("/skus/{sku_id}/impact", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_sku_impact(sku_id: int, session: DbSession) -> SkuImpactOut:
    """Price-change / unlisting impact (read-only): active instances / affected users / occupied
    cards."""
    return SkuImpactOut.model_validate(await overview.sku_impact(session, sku_id))


PRICING_WRITE_MAX_PER_HOUR = 20


async def _throttle_pricing_writes(admin_id: int) -> None:
    """SKU create / update and policy writes share the per-admin 20-per-hour bucket."""
    await check_rate_limit(
        f"admin-pricing:{admin_id}", max_attempts=PRICING_WRITE_MAX_PER_HOUR, window_seconds=3600.0
    )


@router.post("/skus", dependencies=[require_roles()], status_code=201)
async def admin_create_sku(
    body: SkuCreate, session: DbSession, request: Request, admin: CurrentAdmin
) -> SkuAdminOut:
    """Create an SKU: admin only, 20 per admin per hour."""
    await _throttle_pricing_writes(admin.id)
    sku = await catalog_service.admin_create_sku(session, body)
    set_audit_target(
        request,
        f"sku:{sku.id}",
        detail={"created": SkuAdminOut.model_validate(sku).model_dump(mode="json")},
    )
    return SkuAdminOut.model_validate(sku)


@router.patch("/skus/{sku_id}", dependencies=[require_roles()])
async def admin_update_sku(
    sku_id: int,
    body: SkuUpdate,
    session: DbSession,
    request: Request,
    admin: CurrentAdmin,
    force: bool = False,
) -> SkuAdminOut:
    """Update an SKU: admin only, 20 per admin per hour; price-change alert rules in
    catalog.service."""
    await _throttle_pricing_writes(admin.id)
    sku, before = await catalog_service.admin_update_sku(session, sku_id, body, force=force)
    set_audit_target(
        request,
        f"sku:{sku.id}",
        detail={"before": before, "after": body.model_dump(exclude_unset=True, mode="json")},
    )
    return SkuAdminOut.model_validate(sku)


class ImageDeleteRequest(ReasonBody):
    pass


@router.get("/images", dependencies=[require_roles("ops", "readonly")])
async def admin_list_images(session: DbSession) -> list[AdminImageOut]:
    """Image catalog + prewarm coverage per image (pure DB aggregate, no K8s call)."""
    return await catalog_service.admin_list_images_out(session)


@router.post("/images", dependencies=[require_roles("ops")], status_code=201)
async def admin_create_image(
    body: ImageCreate, session: DbSession, request: Request
) -> AdminImageOut:
    img = await catalog_service.admin_create_image(session, body)
    set_audit_target(request, f"image:{img.id}", detail={"image_ref": img.image_ref})
    return await catalog_service.admin_image_out(session, img)


@router.patch("/images/{image_id}", dependencies=[require_roles("ops")])
async def admin_update_image(
    image_id: int, body: ImageUpdate, session: DbSession, request: Request
) -> AdminImageOut:
    img = await catalog_service.admin_update_image(session, image_id, body)
    set_audit_target(
        request, f"image:{img.id}", detail=body.model_dump(exclude_unset=True, mode="json")
    )
    return await catalog_service.admin_image_out(session, img)


@router.delete("/images/{image_id}", dependencies=[require_roles("ops")], status_code=204)
async def admin_delete_image(
    image_id: int, body: ImageDeleteRequest, session: DbSession, request: Request
) -> None:
    """Delete the catalog entry (cache rows CASCADE; the image_ref snapshot of running instances is
    unaffected). reason required."""
    img = await catalog_service.get_image(session, image_id)
    set_audit_target(
        request, f"image:{image_id}", detail={"image_ref": img.image_ref, "reason": body.reason}
    )
    await catalog_service.admin_delete_image(session, image_id)


@router.post("/images/{image_id}/prewarm", dependencies=[require_roles("ops")])
async def admin_prewarm_image(
    image_id: int, session: DbSession, request: Request
) -> PrewarmEnqueuedOut:
    """Prewarm now: non-cached rows set to pending and enqueued in the same transaction."""
    enqueued = await catalog_service.admin_prewarm_image(session, image_id)
    set_audit_target(request, f"image:{image_id}", detail={"enqueued": enqueued})
    return PrewarmEnqueuedOut(enqueued=enqueued)


@router.get("/images/{image_id}/nodes", dependencies=[require_roles("ops", "readonly")])
async def admin_image_nodes(image_id: int, session: DbSession) -> list[ImageNodeCacheOut]:
    """Per-node cache details with the node's pool (failed rows carry last_error)."""
    return await catalog_service.image_node_rows(session, image_id)


@router.get("/custom-images", dependencies=[require_roles("ops", "readonly")])
async def admin_list_custom_images(
    session: DbSession,
    user_id: Annotated[int | None, Query(ge=1)] = None,
    status: Annotated[ImageStatus | None, Query()] = None,
) -> list[AdminCustomImageOut]:
    """Images users uploaded, newest 200, filterable by user and status."""
    rows = await customimages_service.admin_list(session, user_id=user_id, status=status)
    return [
        AdminCustomImageOut.model_validate({**out.model_dump(), "user_id": row.user_id})
        for row, out in rows
    ]


@router.get("/custom-images/usage", dependencies=[require_roles("ops", "readonly")])
async def admin_custom_image_usage(session: DbSession) -> CustomImageUsageListOut:
    """Per-user quota usage of uploaded images (largest 200) with the per-user limits."""
    return await customimages_service.admin_usage(session)


@router.delete("/custom-images/{uuid}", dependencies=[require_roles("ops")], status_code=204)
async def admin_delete_custom_image(
    uuid: str, body: ImageDeleteRequest, session: DbSession, request: Request
) -> None:
    """Remove an uploaded image (abuse, policy): its registry artifact is deleted even while
    instances use it; their next start cannot pull it. reason required."""
    set_audit_target(request, f"custom-image:{uuid}", detail={"reason": body.reason})
    await customimages_service.admin_delete(session, uuid)
