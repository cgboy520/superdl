/** Spec form: form values, their mapping to SkuCreate / SkuUpdate, and the share arithmetic of shared specs. */

import type { GpuModelAggregate, MigOption, SkuAdminOut, SkuCreate, SkuUpdate, useSkuCapacityPreview } from "../../api";

/** Card select value of a CPU spec. */
export const CPU_CARD = "cpu";
/** Most shares the form cuts one card into. */
export const MAX_SHARES = 100;

export type GpuTier = "dedicated" | "shared";

export interface SkuFormValues {
  /** Card model, or CPU_CARD. */
  card: string;
  /** Type of a GPU spec; unused for CPU. */
  tier: GpuTier;
  /** Slice (profile name) of a shared spec on a card cut into fixed slices. */
  slice?: string | null;
  /** VRAM per share (GB) of a shared spec on any other card. */
  share_vram_gb?: number | null;
  /** Shares per card of a shared spec on any other card. */
  shares_per_gpu?: number | null;
  /** Compute per share (%); empty = the default of the share count. */
  gpu_cores_pct?: number | null;
  vcpu: number;
  mem_gb: number;
  disk_gb: number;
  price_hourly: string;
  max_gpus_per_instance: number;
  period_enabled: boolean;
  spot_enabled: boolean;
  /** Model users see; empty shows the card model. */
  display_model?: string | null;
}

/** What the platform says about the chosen card. */
export interface CardContext {
  /** VRAM of one whole card (GB), 0 when unknown. */
  vramGb: number;
  /** Slices on offer when the card is cut into fixed slices, null otherwise. */
  slices: readonly MigOption[] | null;
}

export const CPU_CONTEXT: CardContext = { vramGb: 0, slices: null };

export const NEW_SPEC_DEFAULTS: Partial<SkuFormValues> = {
  tier: "dedicated",
  vcpu: 8,
  mem_gb: 32,
  disk_gb: 100,
  max_gpus_per_instance: 1,
  period_enabled: true,
  spot_enabled: false,
};

export interface CardOption {
  model: string;
  /** Cards of the model in the cluster, every type. */
  total: number;
  vramGb: number;
  /** Types the model's nodes serve today. */
  tiers: GpuTier[];
}

/** Recognised card models of the cluster, one option per model across node types. */
export function cardOptions(aggregates: readonly GpuModelAggregate[]): CardOption[] {
  const byModel = new Map<string, CardOption>();
  for (const a of aggregates) {
    if (!a.gpu_model || a.gpu_total <= 0) continue;
    const item = byModel.get(a.gpu_model) ?? { model: a.gpu_model, total: 0, vramGb: 0, tiers: [] };
    item.total += a.gpu_total;
    item.vramGb = Math.max(item.vramGb, a.vram_gb);
    if ((a.tier === "dedicated" || a.tier === "shared") && !item.tiers.includes(a.tier)) item.tiers.push(a.tier);
    byModel.set(a.gpu_model, item);
  }
  return [...byModel.values()].sort((x, y) => x.model.localeCompare(y.model));
}

/** VRAM a model name carries ("V100-32G" → 32), 0 when it has none. */
export function vramOfModelName(model: string): number {
  const m = /-(\d+)G$/i.exec(model);
  return m ? Number(m[1]) : 0;
}

/** Range and default of the compute share (%) with which one card sells exactly `shares` shares. */
export function sharePctBounds(shares: number): { min: number; max: number; fallback: number } {
  const min = Math.floor(100 / (shares + 1)) + 1;
  return { min, max: Math.min(100, Math.floor(999 / shares)), fallback: Math.max(min, Math.floor(100 / shares)) };
}

/** Compute share and oversell the API takes for `shares` shares per card; pct empty = the default. */
export function shareCompute(shares: number, pct?: number | null): { gpu_cores_pct: number; oversell_cores: string } {
  const { min, max, fallback } = sharePctBounds(shares);
  const share = Math.min(max, Math.max(min, pct ?? fallback));
  return { gpu_cores_pct: share, oversell_cores: (Math.max(100, shares * share) / 100).toFixed(2) };
}

/** Shares one card sells for a stored compute share and oversell (the server's stock rule). */
export function sharesPerGpu(gpuCoresPct: number, oversellCores: string): number {
  const hundredths = Math.round(Number(oversellCores) * 100);
  return Math.max(1, Math.floor(hundredths / Math.max(1, gpuCoresPct)));
}

/** Whether the shares of one card ask for more VRAM than the card has (unknown card VRAM never does). */
export function sharesExceedCard(values: Partial<SkuFormValues>, card: CardContext): boolean {
  if (!card.vramGb || !values.share_vram_gb || !values.shares_per_gpu) return false;
  return values.share_vram_gb * values.shares_per_gpu > card.vramGb;
}

export function skuToFormValues(sku: SkuAdminOut): SkuFormValues {
  const cpu = sku.tier === "cpu";
  const split = sku.tier === "shared" && !sku.mig_profile;
  const shares = sharesPerGpu(sku.gpu_cores_pct, sku.oversell_cores);
  return {
    card: cpu ? CPU_CARD : sku.gpu_model,
    tier: sku.tier === "shared" ? "shared" : "dedicated",
    slice: sku.mig_profile,
    share_vram_gb: split ? sku.vram_gb : null,
    shares_per_gpu: split ? shares : null,
    gpu_cores_pct: split && sku.gpu_cores_pct !== sharePctBounds(shares).fallback ? sku.gpu_cores_pct : null,
    vcpu: sku.vcpu,
    mem_gb: sku.mem_gb,
    disk_gb: sku.disk_gb,
    price_hourly: sku.price_hourly,
    max_gpus_per_instance: cpu ? 1 : sku.max_gpus_per_instance,
    period_enabled: sku.period_enabled,
    spot_enabled: sku.spot_enabled,
    display_model: sku.display_model,
  };
}

type SpecFields = Omit<SkuCreate, "tier" | "gpu_model" | "cuda_max">;

/** API fields of the form, type and model aside. A sliced card sends its slice only: the server fills VRAM and compute. */
function specFields(values: SkuFormValues, card: CardContext): SpecFields {
  const common = {
    vcpu: values.vcpu,
    mem_gb: values.mem_gb,
    disk_gb: values.disk_gb,
    price_hourly: values.price_hourly,
    period_enabled: values.period_enabled,
    spot_enabled: values.spot_enabled,
  };
  if (values.card === CPU_CARD) {
    return {
      ...common,
      display_model: null,
      mig_profile: null,
      gpu_cores_pct: 0,
      vram_gb: 0,
      max_gpus_per_instance: 0,
      oversell_cores: "1.00",
    };
  }
  const gpu = {
    ...common,
    display_model: values.display_model?.trim() || null,
    max_gpus_per_instance: values.max_gpus_per_instance,
  };
  if (values.tier === "dedicated") {
    return { ...gpu, mig_profile: null, gpu_cores_pct: 100, vram_gb: card.vramGb, oversell_cores: "1.00" };
  }
  if (card.slices) return { ...gpu, mig_profile: values.slice ?? null };
  return {
    ...gpu,
    mig_profile: null,
    vram_gb: values.share_vram_gb ?? 0,
    ...shareCompute(values.shares_per_gpu ?? 1, values.gpu_cores_pct),
  };
}

export function buildSkuCreate(values: SkuFormValues, card: CardContext): SkuCreate {
  const cpu = values.card === CPU_CARD;
  return { tier: cpu ? "cpu" : values.tier, gpu_model: cpu ? "" : values.card, ...specFields(values, card) };
}

const DECIMAL_FIELDS = new Set(["price_hourly", "oversell_cores"]);
const trimDecimal = (v: unknown) =>
  String(v)
    .replace(/(\.\d*?)0+$/, "$1")
    .replace(/\.$/, "");

/** Fields the form changed against the stored spec; compute share and oversell travel together. */
export function buildSkuUpdate(values: SkuFormValues, sku: SkuAdminOut, card: CardContext): SkuUpdate {
  const before: Record<string, unknown> = specFields(skuToFormValues(sku), card);
  const after: Record<string, unknown> = specFields(values, card);
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(after)) {
    const same = DECIMAL_FIELDS.has(key) ? trimDecimal(before[key]) === trimDecimal(value) : before[key] === value;
    if (!same) out[key] = value;
  }
  if ("gpu_cores_pct" in out || "oversell_cores" in out) {
    out.gpu_cores_pct = after.gpu_cores_pct;
    out.oversell_cores = after.oversell_cores;
  }
  return out;
}

export type PreviewParams = NonNullable<Parameters<typeof useSkuCapacityPreview>[0]>;

/** Query of the stock estimate for the form as it stands; null until the form says enough. */
export function previewParams(values: Partial<SkuFormValues>, card: CardContext | null): PreviewParams | null {
  if (!values.card) return null;
  if (values.card === CPU_CARD) return { tier: "cpu", vcpu: values.vcpu, mem_gb: values.mem_gb };
  if (!values.tier || card === null) return null;
  const base = { tier: values.tier, gpu_model: values.card };
  if (values.tier === "dedicated") return base;
  if (card.slices) return values.slice ? { ...base, mig_profile: values.slice } : null;
  if (!values.shares_per_gpu) return null;
  return {
    ...base,
    vram_gb: values.share_vram_gb ?? undefined,
    ...shareCompute(values.shares_per_gpu, values.gpu_cores_pct),
  };
}
