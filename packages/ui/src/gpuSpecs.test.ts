/** GPU reference lookup: a SKU's model name resolves to its row whatever its spacing or capacity suffix. */
import { describe, expect, it } from "vitest";

import { getGpuSpec, normalizeGpuModel } from "./gpuSpecs";

describe("normalizeGpuModel", () => {
  it("drops spacing, hyphens and a trailing capacity", () => {
    expect(normalizeGpuModel("RTX 4090")).toBe("RTX4090");
    expect(normalizeGpuModel("rtx-4090")).toBe("RTX4090");
    expect(normalizeGpuModel("V100-32G")).toBe("V100");
    expect(normalizeGpuModel("A100 80GB")).toBe("A100");
    expect(normalizeGpuModel("H20")).toBe("H20");
  });

  it("keeps a model whose own name ends in digits", () => {
    expect(normalizeGpuModel("L40")).toBe("L40");
    expect(getGpuSpec("H100-80G")?.label).toBe("H100 SXM");
    expect(getGpuSpec("unknown-16G")).toBeUndefined();
  });
});
