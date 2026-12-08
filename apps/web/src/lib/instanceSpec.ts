/** GPU model shown for an instance: the display model snapshotted at creation, gpu_model for instances whose snapshot predates it. */
export function specGpuModel(spec: Record<string, unknown>): string {
  const shown = spec.display_model ?? spec.gpu_model;
  return typeof shown === "string" ? shown : "";
}

/** Spec fields shared by a market SKU and an instance's spec snapshot. */
export interface SkuLike {
  display_model?: unknown;
  gpu_model?: unknown;
  vram_gb?: unknown;
  tier?: unknown;
  vcpu?: unknown;
  mem_gb?: unknown;
}

/** "V100 · 32G" from the structured fields; a VRAM suffix repeated inside the model name is dropped. Empty for CPU specs. */
export function gpuTitle(sku: SkuLike): string {
  if (sku.tier === "cpu") return "";
  const model = specGpuModel(sku as Record<string, unknown>);
  const vram = typeof sku.vram_gb === "number" ? sku.vram_gb : null;
  if (vram === null || vram <= 0) return model;
  const bare = model.replace(new RegExp(`[\\s·_-]*${vram}\\s*GB?$`, "i"), "").trim();
  return `${bare || model} · ${vram}G`;
}
