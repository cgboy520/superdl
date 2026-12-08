/** Spec form → API payloads: what each type sends, the share arithmetic, and the edit diff. */
import { describe, expect, it } from "vitest";

import type { GpuModelAggregate, MigOption, SkuAdminOut } from "../../api";
import {
  buildSkuCreate,
  buildSkuUpdate,
  cardOptions,
  CPU_CARD,
  CPU_CONTEXT,
  previewParams,
  shareCompute,
  sharePctBounds,
  sharesExceedCard,
  sharesPerGpu,
  skuToFormValues,
  type CardContext,
  type SkuFormValues,
} from "./-skuForm";

const V100: CardContext = { vramGb: 32, slices: null };
const SLICES: MigOption[] = [
  { profile: "1g.10gb", slices_per_gpu: 7, vram_gb: 10, gpu_cores_pct: 14 },
  { profile: "1g.20gb", slices_per_gpu: 4, vram_gb: 20, gpu_cores_pct: 14 },
];
const A100: CardContext = { vramGb: 80, slices: SLICES };

const VALUES: SkuFormValues = {
  card: "V100-32G",
  tier: "dedicated",
  vcpu: 14,
  mem_gb: 20,
  disk_gb: 100,
  price_hourly: "1.00",
  max_gpus_per_instance: 8,
  period_enabled: true,
  spot_enabled: false,
};

const SKU: SkuAdminOut = {
  id: 7,
  tier: "dedicated",
  gpu_model: "V100-32G",
  display_model: null,
  mig_profile: null,
  gpu_cores_pct: 100,
  vram_gb: 32,
  oversell_cores: "1.00",
  pool_label: "kata",
  vcpu: 14,
  mem_gb: 20,
  disk_gb: 100,
  price_hourly: "1.0000",
  max_gpus_per_instance: 8,
  cuda_max: null,
  period_enabled: true,
  spot_enabled: false,
  status: "on",
  created_at: "2026-01-01T00:00:00Z",
};

describe("buildSkuCreate", () => {
  it("dedicated: the whole card, VRAM taken from the card, no share fields from the form", () => {
    expect(buildSkuCreate({ ...VALUES, share_vram_gb: 8, shares_per_gpu: 4, slice: "1g.10gb" }, V100)).toEqual({
      tier: "dedicated",
      gpu_model: "V100-32G",
      display_model: null,
      mig_profile: null,
      gpu_cores_pct: 100,
      vram_gb: 32,
      oversell_cores: "1.00",
      max_gpus_per_instance: 8,
      vcpu: 14,
      mem_gb: 20,
      disk_gb: 100,
      price_hourly: "1.00",
      period_enabled: true,
      spot_enabled: false,
    });
  });

  it("shared without slices: VRAM per share is sent, compute share and oversell come from the share count", () => {
    const payload = buildSkuCreate({ ...VALUES, tier: "shared", share_vram_gb: 8, shares_per_gpu: 4 }, V100);
    expect(payload).toMatchObject({
      tier: "shared",
      mig_profile: null,
      vram_gb: 8,
      gpu_cores_pct: 25,
      oversell_cores: "1.00",
    });
    const custom = buildSkuCreate(
      { ...VALUES, tier: "shared", share_vram_gb: 8, shares_per_gpu: 4, gpu_cores_pct: 50 },
      V100,
    );
    expect(custom).toMatchObject({ gpu_cores_pct: 50, oversell_cores: "2.00" });
  });

  it("shared on a sliced card: only the slice is sent, VRAM and compute are left to the server", () => {
    const payload = buildSkuCreate(
      { ...VALUES, card: "A100-80G", tier: "shared", slice: "1g.20gb", share_vram_gb: 8, shares_per_gpu: 4 },
      A100,
    );
    expect(payload.mig_profile).toBe("1g.20gb");
    expect(payload).not.toHaveProperty("vram_gb");
    expect(payload).not.toHaveProperty("gpu_cores_pct");
    expect(payload).not.toHaveProperty("oversell_cores");
  });

  it("CPU: tier cpu and every card field empty or zero, whatever the form still holds", () => {
    const payload = buildSkuCreate({ ...VALUES, card: CPU_CARD, display_model: "X", slice: "1g.10gb" }, CPU_CONTEXT);
    expect(payload).toMatchObject({
      tier: "cpu",
      gpu_model: "",
      display_model: null,
      mig_profile: null,
      gpu_cores_pct: 0,
      vram_gb: 0,
      max_gpus_per_instance: 0,
      oversell_cores: "1.00",
      vcpu: 14,
      mem_gb: 20,
    });
  });

  it("display model is trimmed and blank becomes null", () => {
    expect(buildSkuCreate({ ...VALUES, display_model: " V100 " }, V100).display_model).toBe("V100");
    expect(buildSkuCreate({ ...VALUES, display_model: "  " }, V100).display_model).toBeNull();
  });
});

describe("share arithmetic", () => {
  it("every share count from 1 to 100 lands on exactly that many shares under the server's stock rule", () => {
    for (let shares = 1; shares <= 100; shares += 1) {
      const { min, max, fallback } = sharePctBounds(shares);
      expect(min).toBeLessThanOrEqual(max);
      for (const pct of [undefined, min, fallback, max]) {
        const derived = shareCompute(shares, pct);
        expect(sharesPerGpu(derived.gpu_cores_pct, derived.oversell_cores)).toBe(shares);
        expect(Number(derived.oversell_cores)).toBeGreaterThanOrEqual(1);
        expect(Number(derived.oversell_cores)).toBeLessThanOrEqual(9.99);
      }
    }
  });

  it("the default compute share is 100 ÷ shares rounded down wherever that sells the right count", () => {
    expect(shareCompute(4)).toEqual({ gpu_cores_pct: 25, oversell_cores: "1.00" });
    expect(shareCompute(3)).toEqual({ gpu_cores_pct: 33, oversell_cores: "1.00" });
    expect(shareCompute(13)).toEqual({ gpu_cores_pct: 8, oversell_cores: "1.04" });
  });

  it("a compute share outside the range is pulled back into it", () => {
    expect(shareCompute(4, 10).gpu_cores_pct).toBe(sharePctBounds(4).min);
  });

  it("shares that ask for more VRAM than the card has are flagged, an unknown card is not", () => {
    expect(sharesExceedCard({ share_vram_gb: 8, shares_per_gpu: 4 }, V100)).toBe(false);
    expect(sharesExceedCard({ share_vram_gb: 9, shares_per_gpu: 4 }, V100)).toBe(true);
    expect(sharesExceedCard({ share_vram_gb: 99, shares_per_gpu: 4 }, { vramGb: 0, slices: null })).toBe(false);
  });
});

describe("skuToFormValues", () => {
  it("a shared spec reads back as VRAM per share and shares per card; a non-default compute share is kept", () => {
    const shared = { ...SKU, tier: "shared", vram_gb: 8, gpu_cores_pct: 25, oversell_cores: "1.00" };
    expect(skuToFormValues(shared)).toMatchObject({
      tier: "shared",
      share_vram_gb: 8,
      shares_per_gpu: 4,
      gpu_cores_pct: null,
    });
    expect(skuToFormValues({ ...shared, gpu_cores_pct: 50, oversell_cores: "1.50" })).toMatchObject({
      shares_per_gpu: 3,
      gpu_cores_pct: 50,
    });
  });

  it("a CPU spec picks the CPU card, a sliced spec keeps its slice and no free share", () => {
    expect(skuToFormValues({ ...SKU, tier: "cpu", gpu_model: "", max_gpus_per_instance: 0 }).card).toBe(CPU_CARD);
    const sliced = skuToFormValues({ ...SKU, tier: "shared", gpu_model: "A100-80G", mig_profile: "1g.10gb" });
    expect(sliced).toMatchObject({ slice: "1g.10gb", share_vram_gb: null, shares_per_gpu: null });
  });
});

describe("buildSkuUpdate", () => {
  it("an untouched form sends nothing, the stored 4-decimal price included", () => {
    expect(buildSkuUpdate(skuToFormValues(SKU), SKU, V100)).toEqual({});
    expect(buildSkuUpdate({ ...skuToFormValues(SKU), price_hourly: "1.00" }, SKU, V100)).toEqual({});
  });

  it("only the changed fields are sent", () => {
    const values = { ...skuToFormValues(SKU), price_hourly: "1.20", spot_enabled: true, display_model: "V100" };
    expect(buildSkuUpdate(values, SKU, V100)).toEqual({
      price_hourly: "1.20",
      spot_enabled: true,
      display_model: "V100",
    });
  });

  it("a new share count sends compute share and oversell together and leaves the stored pair alone otherwise", () => {
    const stored = { ...SKU, tier: "shared", vram_gb: 8, gpu_cores_pct: 40, oversell_cores: "1.30" };
    const form = skuToFormValues(stored);
    expect(buildSkuUpdate({ ...form, vcpu: 16 }, stored, V100)).toEqual({ vcpu: 16 });
    expect(buildSkuUpdate({ ...form, shares_per_gpu: 4 }, stored, V100)).toEqual({
      gpu_cores_pct: 40,
      oversell_cores: "1.60",
    });
    expect(buildSkuUpdate({ ...form, share_vram_gb: 10 }, stored, V100)).toEqual({ vram_gb: 10 });
  });

  it("a sliced spec sends the new slice only", () => {
    const stored = { ...SKU, tier: "shared", gpu_model: "A100-80G", mig_profile: "1g.10gb", status: "off" };
    expect(buildSkuUpdate({ ...skuToFormValues(stored), slice: "1g.20gb" }, stored, A100)).toEqual({
      mig_profile: "1g.20gb",
    });
  });
});

describe("cardOptions", () => {
  const agg = (over: Partial<GpuModelAggregate>): GpuModelAggregate => ({
    gpu_model: "V100-32G",
    gpu_model_raw: "Tesla V100",
    gpu_total: 8,
    mem_gb_per_gpu: 0,
    node_count: 1,
    pool_label: "kata",
    ready_gpu_free: 0,
    ready_gpu_total: 0,
    tier: "dedicated",
    vcpu_per_gpu: 0,
    vram_gb: 32,
    ...over,
  });

  it("one option per recognised model, cards summed across node types; unrecognised and card-less rows dropped", () => {
    const options = cardOptions([
      agg({}),
      agg({ pool_label: "hami", tier: "shared", gpu_total: 8 }),
      agg({ gpu_model: "GA100-64G", tier: "shared", gpu_total: 64, vram_gb: 64 }),
      agg({ gpu_model: null, gpu_total: 2 }),
      agg({ gpu_model: null, pool_label: "cpu", tier: "cpu", gpu_total: 0 }),
    ]);
    expect(options).toEqual([
      { model: "GA100-64G", total: 64, vramGb: 64, tiers: ["shared"] },
      { model: "V100-32G", total: 16, vramGb: 32, tiers: ["dedicated", "shared"] },
    ]);
  });
});

describe("previewParams", () => {
  it("asks by type: CPU by shape, dedicated by model, shared by slice or by the derived share", () => {
    expect(previewParams({ card: CPU_CARD, vcpu: 8, mem_gb: 32 }, null)).toEqual({ tier: "cpu", vcpu: 8, mem_gb: 32 });
    expect(previewParams(VALUES, V100)).toEqual({ tier: "dedicated", gpu_model: "V100-32G" });
    expect(previewParams({ card: "A100-80G", tier: "shared", slice: "1g.20gb" }, A100)).toEqual({
      tier: "shared",
      gpu_model: "A100-80G",
      mig_profile: "1g.20gb",
    });
    expect(previewParams({ ...VALUES, tier: "shared", share_vram_gb: 8, shares_per_gpu: 4 }, V100)).toEqual({
      tier: "shared",
      gpu_model: "V100-32G",
      vram_gb: 8,
      gpu_cores_pct: 25,
      oversell_cores: "1.00",
    });
  });

  it("waits until the card, its placement and the share are known", () => {
    expect(previewParams({}, null)).toBeNull();
    expect(previewParams(VALUES, null)).toBeNull();
    expect(previewParams({ card: "A100-80G", tier: "shared" }, A100)).toBeNull();
    expect(previewParams({ ...VALUES, tier: "shared" }, V100)).toBeNull();
  });
});
