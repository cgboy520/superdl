/** Spec text of a service row: SKU title, GPU multiplier only above one. */
import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useSpecLine } from "./useSpecLine";

describe("useSpecLine", () => {
  const line = () => renderHook(() => useSpecLine()).result.current;

  it("GPU spec: model and VRAM, with a multiplier only for more than one GPU", () => {
    const spec = { tier: "full", display_model: "RTX 4090", vram_gb: 24, sku_name: "RTX4090-FULL" };
    expect(line()({ spec, gpu_count: 1 })).toBe("RTX 4090 · 24G");
    expect(line()({ spec, gpu_count: 2 })).toBe("RTX 4090 · 24G × 2");
  });

  it("CPU spec: cores and memory, never a GPU multiplier or the SKU name", () => {
    const spec = { tier: "cpu", vcpu: 8, mem_gb: 16, sku_name: "CPU-8C16G" };
    expect(line()({ spec, gpu_count: 0 })).toBe("8 核 · 16G"); // cjk-ok
  });
});
