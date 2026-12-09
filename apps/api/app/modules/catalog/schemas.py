from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from app.core.gpu_adapter import (
    POOL_MIG,
    TIER_CPU,
    TIER_SHARED,
    TIERS,
    resolve_pool,
    tier_block,
)
from app.core.gpu_models import canonical_gpu_model, mig_family, mig_profile, mig_profiles
from app.core.messages import render_message
from app.core.money import MoneyOut
from app.core.registry import is_valid_image_ref

_TIER_PATTERN = f"^({'|'.join(TIERS)})$"


class PaymentChannelOut(BaseModel):
    """An enabled payment channel and how the console presents it (`qr` code or `redirect`)."""

    name: str
    presentation: Literal["qr", "redirect"]


class SiteConfigOut(BaseModel):
    """Public site configuration (site name and slogan, footer filing numbers, operator information
    etc., no login); empty site_name / site_slogan = the frontends' built-in copy."""

    site_name: str | None
    site_slogan: str | None
    icp_number: str | None
    police_record_number: str | None
    support_email: str | None
    support_wechat: str | None
    company_name: str | None = None
    company_address: str | None = None
    company_phone: str | None = None
    business_license_url: str | None = None
    payment_channels: list[PaymentChannelOut]
    compliance_profile: str
    primary_handle: Literal["email", "phone"]
    phone_required: bool
    phone_dial_codes: list[str]
    kyc_form: str | None
    default_locale: str
    currency: str
    billing_timezone: str


class SkuMarketOut(BaseModel):
    """Market card view (user console); display_model is the model tenants see, gpu_model when the
    SKU sets none; archs are the CPU architectures of the Ready nodes the SKU lands on (an
    uploaded image must match one). The mechanism behind the type is not exposed."""

    id: int
    gpu_model: str
    display_model: str
    tier: str
    gpu_cores_pct: int
    vram_gb: int
    vcpu: int
    mem_gb: int
    disk_gb: int
    price_hourly: MoneyOut
    max_gpus_per_instance: int
    cuda_max: str | None
    period_enabled: bool
    spot_enabled: bool
    available_count: int = 0
    archs: list[str] = []

    model_config = {"from_attributes": True}

    @field_validator("display_model", mode="before")
    @classmethod
    def _shown_model(cls, v: str | None, info: ValidationInfo) -> str:
        return v or info.data.get("gpu_model", "")


class SkuAdminOut(BaseModel):
    """Admin full view. pool_label is the computed mechanism (diagnostics only);
    mig_slices_per_gpu is set for MIG SKUs; sold_units / capacity_units count in the SKU's own
    unit (shares of a card, MIG slices, CPU instances) over Ready nodes."""

    id: int
    gpu_model: str
    display_model: str | None
    tier: str
    mig_profile: str | None
    gpu_cores_pct: int
    vram_gb: int
    oversell_cores: MoneyOut
    pool_label: str
    vcpu: int
    mem_gb: int
    disk_gb: int
    price_hourly: MoneyOut
    max_gpus_per_instance: int
    cuda_max: str | None
    period_enabled: bool
    spot_enabled: bool
    status: str
    created_at: datetime
    capacity_gpus: int = 0
    sold_share: str | None = None
    actual_oversell: str | None = None
    mig_slices_per_gpu: int | None = None
    sold_units: int = 0
    capacity_units: int = 0

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def _mig_slices(self) -> "SkuAdminOut":
        found = (
            mig_profile(canonical_gpu_model(self.gpu_model), self.mig_profile)
            if self.pool_label == POOL_MIG
            else None
        )
        self.mig_slices_per_gpu = found.slices_per_gpu if found else None
        return self


SpecError = tuple[str, dict[str, Any] | None]


def _mig_spec_error(
    tier: str, model: str | None, raw_model: str, profile: str | None
) -> SpecError | None:
    """The slice rule: required and in the model's table exactly when the type shares through
    MIG, null otherwise; a bare MIG family name must carry its VRAM first."""
    if tier == TIER_SHARED and mig_family(model):
        return "catalog.migModelNeedsVram", {"model": raw_model}
    if resolve_pool(tier, model) != POOL_MIG:
        if profile:
            return "catalog.migProfileUnsupported", {"model": raw_model, "profile": profile}
        return None
    if not profile:
        return "catalog.migProfileRequired", {"model": raw_model}
    if mig_profile(model, profile) is None:
        return "catalog.migProfileUnsupported", {"model": raw_model, "profile": profile}
    return None


def sku_spec_error(
    *,
    tier: str,
    gpu_model: str,
    gpu_cores_pct: int,
    vram_gb: int,
    max_gpus_per_instance: int,
    mig_profile: str | None,
    display_model: str | None,
) -> SpecError | None:
    """The single shape rule of a SKU, returning (error copy key, params) or None.

    CPU requires model, display model, compute, VRAM, max cards and slice empty or zero; GPU
    requires model, compute, VRAM and max cards non-empty and non-zero. Dedicated needs a
    recognised model that passes through whole; the slice follows _mig_spec_error. The type and
    slice rules are judged before the zero fields, which a missing slice leaves unset.
    """
    if tier != TIER_CPU and gpu_model.strip():
        model = canonical_gpu_model(gpu_model)
        if tier_block(tier, model) is not None:
            return "catalog.dedicatedUnsupported", {"model": gpu_model}
        mig_error = _mig_spec_error(tier, model, gpu_model, mig_profile)
        if mig_error is not None:
            return mig_error
    key = cpu_spec_error(
        tier=tier,
        gpu_model=gpu_model,
        gpu_cores_pct=gpu_cores_pct,
        vram_gb=vram_gb,
        max_gpus_per_instance=max_gpus_per_instance,
        mig_profile=mig_profile,
        display_model=display_model,
    )
    return (key, None) if key is not None else None


def mig_share(gpu_model: str, tier: str, profile: str | None) -> tuple[int, int] | None:
    """(VRAM GB, compute percent) of a MIG SKU's slice from the profile table; None when the SKU
    does not share through MIG or the slice is not in the table."""
    model = canonical_gpu_model(gpu_model)
    if tier != TIER_SHARED or not mig_profiles(model):
        return None
    found = mig_profile(model, profile)
    return (found.vram_gb, found.compute_pct) if found else None


def cpu_spec_error(
    *,
    tier: str,
    gpu_model: str,
    gpu_cores_pct: int,
    vram_gb: int,
    max_gpus_per_instance: int,
    mig_profile: str | None,
    display_model: str | None,
) -> str | None:
    """Validate the CPU/GPU field combination, returning the error copy key or None.

    CPU requires model, display model, compute, VRAM, max cards and slice empty or zero; GPU
    requires model, compute, VRAM and max cards non-empty and non-zero.
    """
    if tier == TIER_CPU:
        if (
            gpu_model
            or display_model
            or gpu_cores_pct
            or vram_gb
            or max_gpus_per_instance
            or mig_profile
        ):
            return "catalog.cpuSkuGpuFieldsMustBeZero"
        return None
    if not gpu_model or not gpu_cores_pct or not vram_gb or not max_gpus_per_instance:
        return "catalog.gpuSkuNeedsGpuFields"
    return None


def _blank_to_none(v: str | None) -> str | None:
    v = v.strip() if isinstance(v, str) else v
    return v or None


class SkuCreate(BaseModel):
    """tier is the type; the mechanism is derived from it and the model. A shared SKU on a MIG
    model names its slice (mig_profile) and takes VRAM and compute from the profile table."""

    gpu_model: str = Field(max_length=32)
    display_model: str | None = Field(default=None, max_length=32)
    tier: str = Field(pattern=_TIER_PATTERN)
    mig_profile: str | None = None
    gpu_cores_pct: int = Field(default=100, ge=0, le=100)
    vram_gb: int = Field(default=0, ge=0)
    oversell_cores: Decimal = Field(default=Decimal("1.00"), ge=Decimal("1.00"), le=Decimal("9.99"))
    vcpu: int = Field(ge=1)
    mem_gb: int = Field(ge=1)
    disk_gb: int = Field(default=100, ge=10)
    price_hourly: Decimal = Field(gt=Decimal("0"))
    max_gpus_per_instance: int = Field(default=1, ge=0, le=8)
    cuda_max: str | None = None
    period_enabled: bool = True
    spot_enabled: bool = False

    @model_validator(mode="after")
    def _shape(self) -> "SkuCreate":
        share = mig_share(self.gpu_model, self.tier, self.mig_profile)
        if share is not None:
            self.vram_gb, self.gpu_cores_pct = share
            self.oversell_cores = Decimal("1.00")
        error = sku_spec_error(
            tier=self.tier,
            gpu_model=self.gpu_model,
            gpu_cores_pct=self.gpu_cores_pct,
            vram_gb=self.vram_gb,
            max_gpus_per_instance=self.max_gpus_per_instance,
            mig_profile=self.mig_profile,
            display_model=self.display_model,
        )
        if error is not None:
            raise ValueError(render_message(*error))
        return self

    @field_validator("display_model", mode="before")
    @classmethod
    def _display_model(cls, v: str | None) -> str | None:
        return _blank_to_none(v)


class SkuUpdate(BaseModel):
    display_model: str | None = Field(default=None, max_length=32)
    mig_profile: str | None = None
    gpu_cores_pct: int | None = Field(default=None, ge=0, le=100)
    vram_gb: int | None = Field(default=None, ge=0)
    oversell_cores: Decimal | None = Field(default=None, ge=Decimal("1.00"), le=Decimal("9.99"))
    vcpu: int | None = Field(default=None, ge=1)
    mem_gb: int | None = Field(default=None, ge=1)
    disk_gb: int | None = Field(default=None, ge=10)
    price_hourly: Decimal | None = Field(default=None, gt=Decimal("0"))
    max_gpus_per_instance: int | None = Field(default=None, ge=0, le=8)
    cuda_max: str | None = None
    period_enabled: bool | None = None
    spot_enabled: bool | None = None
    status: str | None = Field(default=None, pattern="^(on|off)$")

    @field_validator("display_model", mode="before")
    @classmethod
    def _display_model(cls, v: str | None) -> str | None:
        return _blank_to_none(v)


class ImageOut(BaseModel):
    """is_prewarmed: cached on enough of the target nodes (with sku_id: of that SKU's pool; never
    for a CPU pool). download_bytes: compressed bytes a node downloads on a cold start (with
    sku_id: the largest among the pool's architectures), null until the size patrol read it."""

    id: int
    framework: str
    framework_version: str
    python_version: str
    cuda_version: str
    image_ref: str
    is_prewarmed: bool
    download_bytes: int | None = None

    model_config = {"from_attributes": True}


def _check_image_ref(v: str) -> str:
    """Image reference shape check, rejected at admin write time."""
    v = v.strip()
    if not is_valid_image_ref(v):
        raise ValueError(
            "image_ref is malformed (expected <host>[:port]/<path>[:tag][@sha256:<64 lowercase"
            " hex>])"
        )
    return v


class ImageCreate(BaseModel):
    framework: str = Field(min_length=1, max_length=32)
    framework_version: str = Field(min_length=1, max_length=32)
    python_version: str = Field(min_length=1, max_length=16)
    cuda_version: str = Field(min_length=1, max_length=16)
    image_ref: str = Field(min_length=3, max_length=256)
    prewarm_enabled: bool = True
    sort: int = Field(default=0, ge=0, le=9999)

    @field_validator("image_ref")
    @classmethod
    def _valid_ref(cls, v: str) -> str:
        return _check_image_ref(v)


class ImageUpdate(BaseModel):
    framework: str | None = Field(default=None, min_length=1, max_length=32)
    framework_version: str | None = Field(default=None, min_length=1, max_length=32)
    python_version: str | None = Field(default=None, min_length=1, max_length=16)
    cuda_version: str | None = Field(default=None, min_length=1, max_length=16)
    image_ref: str | None = Field(default=None, min_length=3, max_length=256)
    prewarm_enabled: bool | None = None
    sort: int | None = Field(default=None, ge=0, le=9999)

    @field_validator("image_ref")
    @classmethod
    def _valid_ref(cls, v: str | None) -> str | None:
        return None if v is None else _check_image_ref(v)


class SkuImpactOut(BaseModel):
    """Price-change impact: active (creating/starting/running) instances / users / cards of the
    SKU."""

    sku_id: int
    active_instances: int
    active_users: int
    active_gpus: int


class ImageCoverageOut(BaseModel):
    """Prewarm coverage: cached/total node counts and percentage (total = target nodes registered by
    the patrol)."""

    cached: int
    total: int
    pct: int


class PoolCoverageOut(ImageCoverageOut):
    """Coverage of one pool; pool_label is empty for nodes the node inventory does not know."""

    pool_label: str


class AdminImageOut(ImageOut):
    """Public catalog fields + admin prewarm view: coverage over every target node and per pool,
    download bytes per architecture."""

    prewarm_enabled: bool
    sort: int
    coverage: ImageCoverageOut
    coverage_by_pool: list[PoolCoverageOut] = []
    download_bytes_by_arch: dict[str, int] = {}
    failed_nodes: int


PrewarmErrorCode = Literal["denied", "not_found", "unreachable", "no_space", "failed"]

#: Fragments of the container runtime's pull error, first match wins.
_PREWARM_ERROR_MARKS: tuple[tuple[PrewarmErrorCode, tuple[str, ...]], ...] = (
    ("no_space", ("no space left",)),
    (
        "denied",
        ("unauthorized", "authentication required", "access denied", "insufficient_scope", "403"),
    ),
    ("not_found", ("not found", "manifest unknown", "404")),
    (
        "unreachable",
        (
            "no such host",
            "connection refused",
            "connection reset",
            "network is unreachable",
            "i/o timeout",
            "deadline exceeded",
            "dial tcp",
            "x509",
            "tls",
        ),
    ),
)


def prewarm_error_code(last_error: str | None) -> PrewarmErrorCode | None:
    """Why a prewarm failed, read from the stored runtime text; failed when nothing is known."""
    if not last_error:
        return None
    text = last_error.lower()
    for code, marks in _PREWARM_ERROR_MARKS:
        if any(mark in text for mark in marks):
            return code
    return "failed"


class ImageNodeCacheOut(BaseModel):
    """last_error is the runtime's own text, error_code what it means."""

    node_name: str
    pool_label: str | None = None
    status: str
    last_error: str | None
    error_code: PrewarmErrorCode | None = None
    checked_at: datetime | None
    updated_at: datetime

    model_config = {"from_attributes": True}


class PrewarmEnqueuedOut(BaseModel):
    enqueued: int


class CapacityWarningOut(BaseModel):
    """Structured warning (the frontend maps copy by code, params are for interpolation)."""

    code: Literal[
        "unrecognized_model",
        "no_ready_node",
        "vram_exceeds_node",
        "tier_blocked",
        "mig_layout_pending",
        "mig_layout_conflict",
    ]
    params: dict[str, Any] = {}


class MigOptionOut(BaseModel):
    """One slice a shared SKU of the model can sell."""

    profile: str
    slices_per_gpu: int
    vram_gb: int
    gpu_cores_pct: int


class MigPlacementOut(BaseModel):
    """layout_profile is the model's current layout (null = none claimed yet); layout_locked =
    another listed SKU or an unreleased instance holds it, so only that slice can be listed."""

    layout_profile: str | None
    layout_locked: bool
    options: list[MigOptionOut]


class SkuPlacementOut(BaseModel):
    """How a type lands on a model: the mechanism (diagnostics), why it cannot (blocked), and the
    MIG slices to choose from when it shares through MIG. gpu_model is the canonical name, null
    when unrecognised."""

    tier: str
    gpu_model: str | None
    pool: str
    blocked: Literal["model_unknown", "passthrough_unsupported", "needs_vram"] | None = None
    mig: MigPlacementOut | None = None


class CapacityPreviewOut(BaseModel):
    """SKU form capacity preview (pure inventory estimate)."""

    matching_nodes: int
    ready_gpus: int
    total_gpus: int
    est_instances: int
    warnings: list[CapacityWarningOut]
