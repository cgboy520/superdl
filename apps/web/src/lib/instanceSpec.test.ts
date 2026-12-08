/** GPU model shown on instance pages. */
import { describe, expect, it } from "vitest";

import { gpuTitle, specGpuModel } from "./instanceSpec";

describe("specGpuModel", () => {
  it("shows the snapshotted display model, gpu_model for snapshots that predate it", () => {
    expect(specGpuModel({ gpu_model: "CMP170HX", display_model: "GA100-PCIE-64GB" })).toBe("GA100-PCIE-64GB");
    expect(specGpuModel({ gpu_model: "RTX4090" })).toBe("RTX4090");
    expect(specGpuModel({})).toBe("");
  });
});

describe("gpuTitle", () => {
  it("joins model and VRAM and drops a VRAM suffix repeated in the model name", () => {
    expect(gpuTitle({ display_model: "V100 32G", vram_gb: 32, tier: "dedicated" })).toBe("V100 · 32G");
    expect(gpuTitle({ display_model: "GA100-PCIE-64GB", vram_gb: 64, tier: "dedicated" })).toBe("GA100-PCIE · 64G");
    expect(gpuTitle({ gpu_model: "RTX4090", vram_gb: 24, tier: "shared" })).toBe("RTX4090 · 24G");
    expect(gpuTitle({ display_model: "V100", vram_gb: 8, tier: "shared" })).toBe("V100 · 8G");
  });

  it("is empty for CPU specs and keeps the bare model without a VRAM figure", () => {
    expect(gpuTitle({ tier: "cpu", vcpu: 8, mem_gb: 16 })).toBe("");
    expect(gpuTitle({ display_model: "V100", tier: "dedicated" })).toBe("V100");
  });
});
