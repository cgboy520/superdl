from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from app.core.gpu_adapter import TIER_CPU, TIERS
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
    SKU sets none; archs are the CPU architectures of the pool's Ready nodes (an uploaded image
    must match one)."""

    id: int
    name: str
    gpu_model: str
    display_model: str
    tier: str
    mig_profile: str | None
    gpu_cores_pct: int
    vram_gb: int
    vcpu: int
    mem_gb: int
    disk_gb: int
    price_hourly: MoneyOut
    max_gpus_per_instance: int
    cuda_max: str | None
    pool_label: str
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
    """Admin full view (with oversell parameters and pool label)."""

    id: int
    name: str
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

    model_config = {"from_attributes": True}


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
    name: str = Field(min_length=1, max_length=64)
    gpu_model: str = Field(max_length=32)
    display_model: str | None = Field(default=None, max_length=32)
    tier: str = Field(pattern=_TIER_PATTERN)
    mig_profile: str | None = None
    gpu_cores_pct: int = Field(default=100, ge=0, le=100)
    vram_gb: int = Field(ge=0)
    oversell_cores: Decimal = Field(default=Decimal("1.00"), ge=Decimal("1.00"), le=Decimal("9.99"))
    pool_label: str = Field(min_length=1, max_length=32)
    vcpu: int = Field(ge=1)
    mem_gb: int = Field(ge=1)
    disk_gb: int = Field(default=100, ge=10)
    price_hourly: Decimal = Field(gt=Decimal("0"))
    max_gpus_per_instance: int = Field(default=1, ge=0, le=8)
    cuda_max: str | None = None
    period_enabled: bool = True
    spot_enabled: bool = False

    @model_validator(mode="after")
    def _tier_matches_gpu_fields(self) -> "SkuCreate":
        key = cpu_spec_error(
            tier=self.tier,
            gpu_model=self.gpu_model,
            gpu_cores_pct=self.gpu_cores_pct,
            vram_gb=self.vram_gb,
            max_gpus_per_instance=self.max_gpus_per_instance,
            mig_profile=self.mig_profile,
            display_model=self.display_model,
        )
        if key is not None:
            raise ValueError(render_message(key, None))
        return self

    @field_validator("display_model", mode="before")
    @classmethod
    def _display_model(cls, v: str | None) -> str | None:
        return _blank_to_none(v)


class SkuUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    display_model: str | None = Field(default=None, max_length=32)
    mig_profile: str | None = None
    gpu_cores_pct: int | None = Field(default=None, ge=0, le=100)
    vram_gb: int | None = Field(default=None, ge=0)
    oversell_cores: Decimal | None = Field(default=None, ge=Decimal("1.00"), le=Decimal("9.99"))
    pool_label: str | None = None
    vcpu: int | None = Field(default=None, ge=1)
    mem_gb: int | None = Field(default=None, ge=1)
    disk_gb: int | None = Field(default=None, ge=10)
    price_hourly: Decimal | None = Field(default=None, gt=Decimal("0"))
    max_gpus_per_instance: int | None = Field(default=None, ge=0, le=8)
    cuda_max: str | None = None
    period_enabled: bool | None = None
    spot_enabled: bool | None = None
    status: str | None = Field(default=None, pattern="^(on|off)$")
    reason: str = Field(min_length=2, max_length=200)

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


class ImageNodeCacheOut(BaseModel):
    node_name: str
    pool_label: str | None = None
    status: str
    last_error: str | None
    checked_at: datetime | None
    updated_at: datetime

    model_config = {"from_attributes": True}


class PrewarmEnqueuedOut(BaseModel):
    enqueued: int


class CapacityWarningOut(BaseModel):
    """Structured warning (the frontend maps copy by code, params are for interpolation)."""

    code: Literal["unrecognized_model", "no_ready_node", "vram_exceeds_node"]
    params: dict[str, Any] = {}


class CapacityPreviewOut(BaseModel):
    """SKU form capacity preview (pure inventory estimate)."""

    matching_nodes: int
    ready_gpus: int
    total_gpus: int
    est_instances: int
    warnings: list[CapacityWarningOut]
