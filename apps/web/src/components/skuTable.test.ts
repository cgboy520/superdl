/** Spec list helpers: filtering, ordering and the monthly-price sub-line. */
import type { SkuMarketOut } from "@superdl/api-client";
import { describe, expect, it } from "vitest";

import { matchesSkuFilters, monthlyHourlyPrice, normalizeSkuFilters, sortSkus } from "./skuTable";

function sku(over: Partial<SkuMarketOut>): SkuMarketOut {
  return {
    id: 1,
    name: "internal-name",
    gpu_model: "RTX4090",
    display_model: "RTX4090",
    tier: "dedicated",
    mig_profile: null,
    gpu_cores_pct: 100,
    vram_gb: 24,
    vcpu: 16,
    mem_gb: 64,
    disk_gb: 100,
    price_hourly: "3.9900",
    max_gpus_per_instance: 8,
    cuda_max: "13.2",
    pool_label: "kata",
    period_enabled: true,
    spot_enabled: true,
    available_count: 4,
    archs: ["amd64"],
    ...over,
  };
}

const DISCOUNTS = { day: 95, week: 90, month: 80, year: 70 };

describe("monthlyHourlyPrice", () => {
  it("applies the month discount of the policy to the hourly price: a wrong figure here misquotes the list", () => {
    expect(monthlyHourlyPrice(sku({ price_hourly: "3.9900" }), DISCOUNTS)).toBe("3.1920");
    expect(monthlyHourlyPrice(sku({ price_hourly: "3.9900" }), { ...DISCOUNTS, month: 75 })).toBe("2.9925");
  });

  it("shows nothing without a real offer: period billing off, policy pending, or no month discount", () => {
    expect(monthlyHourlyPrice(sku({ period_enabled: false }), DISCOUNTS)).toBeUndefined();
    expect(monthlyHourlyPrice(sku({}), undefined)).toBeUndefined();
    expect(monthlyHourlyPrice(sku({}), { ...DISCOUNTS, month: 100 })).toBeUndefined();
  });
});

describe("spec filters", () => {
  const dedicated = sku({ id: 1 });
  const shared = sku({ id: 2, tier: "shared", gpu_cores_pct: 30, vram_gb: 7, price_hourly: "0.9900" });
  const h100 = sku({ id: 3, tier: "shared", display_model: "H100", gpu_model: "H100", price_hourly: "2.5000" });
  const cpu = sku({ id: 4, tier: "cpu", gpu_model: "", display_model: "", price_hourly: "0.4900" });
  const all = [dedicated, shared, h100, cpu];

  it("kind, type and model narrow the list; CPU ignores the GPU filters", () => {
    const pick = (f: Parameters<typeof matchesSkuFilters>[1]) =>
      all.filter((s) => matchesSkuFilters(s, f)).map((s) => s.id);
    expect(pick({ kind: "gpu", type: null, model: null })).toEqual([1, 2, 3]);
    expect(pick({ kind: "gpu", type: "shared", model: null })).toEqual([2, 3]);
    expect(pick({ kind: "gpu", type: "shared", model: "RTX4090" })).toEqual([2]);
    expect(pick({ kind: "cpu", type: "shared", model: "H100" })).toEqual([4]);
  });

  it("a filter no spec can match is dropped, so a stale link never lands on an empty list", () => {
    expect(normalizeSkuFilters(all, { kind: "gpu", type: "shared", model: "A100" })).toEqual({
      kind: "gpu",
      type: "shared",
      model: null,
    });
    expect(normalizeSkuFilters([cpu], { kind: "gpu", type: "dedicated", model: null })).toEqual({
      kind: "cpu",
      type: null,
      model: null,
    });
    expect(normalizeSkuFilters([], { kind: "gpu", type: "dedicated", model: "H100" })).toEqual({
      kind: "gpu",
      type: null,
      model: null,
    });
  });

  it("orders specs in stock first, then by price: sold-out rows never push rentable ones down", () => {
    const soldOutCheap = sku({ id: 9, price_hourly: "0.1000", available_count: 0 });
    expect(sortSkus([dedicated, soldOutCheap, h100, shared]).map((s) => s.id)).toEqual([2, 3, 1, 9]);
  });
});
