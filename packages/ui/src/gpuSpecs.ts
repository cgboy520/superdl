/** Display-only GPU spec sheet (FP32 shader and dense FP16 Tensor peak TFLOPS, VRAM) for pricing
 *  pages and rankings. Pool-switch capabilities are NOT derived from it: the API reports
 *  `NodeOut.supports_mig` / `supports_passthrough` from `core/gpu_models`. */

export interface GpuSpec {
  /** Display name (with spacing) */
  label: string;
  vramGb: number;
  fp32Tflops: number;
  fp16Tflops: number;
  arch: string;
}

export const gpuSpecs: Record<string, GpuSpec> = {
  H100: { label: "H100 SXM", vramGb: 80, fp32Tflops: 67, fp16Tflops: 989.4, arch: "Hopper" },
  H800: { label: "H800", vramGb: 80, fp32Tflops: 51.2, fp16Tflops: 756.5, arch: "Hopper" },
  H20: { label: "H20", vramGb: 96, fp32Tflops: 44, fp16Tflops: 148, arch: "Hopper" },
  A100: { label: "A100 SXM4", vramGb: 80, fp32Tflops: 19.5, fp16Tflops: 312, arch: "Ampere" },
  A800: { label: "A800", vramGb: 80, fp32Tflops: 19.5, fp16Tflops: 312, arch: "Ampere" },
  L40: { label: "L40", vramGb: 48, fp32Tflops: 90.5, fp16Tflops: 181.05, arch: "Ada" },
  RTX5090: { label: "RTX 5090", vramGb: 32, fp32Tflops: 104.8, fp16Tflops: 209.5, arch: "Blackwell" },
  RTX4090: { label: "RTX 4090", vramGb: 24, fp32Tflops: 82.6, fp16Tflops: 165.2, arch: "Ada" },
  RTX3090: { label: "RTX 3090", vramGb: 24, fp32Tflops: 35.6, fp16Tflops: 71, arch: "Ampere" },
  V100: { label: "V100", vramGb: 32, fp32Tflops: 15.7, fp16Tflops: 125, arch: "Volta" },
};

/** Selectable card-count tiers (shared by the market filter and the create page); the create page adds a tier when the SKU cap is not among them. */
export const GPU_COUNT_STEPS: readonly number[] = [1, 2, 4, 8];

/** Key of `gpuSpecs` for a model name: spacing and hyphens dropped, a trailing capacity ("V100-32G", "A100 80G") ignored. */
export function normalizeGpuModel(model: string): string {
  return model
    .replace(/[\s-]+\d+\s*GB?$/i, "")
    .replace(/[\s-]/g, "")
    .toUpperCase();
}

/** Lookup after normalisation; undefined when not found. */
export function getGpuSpec(model: string | null | undefined): GpuSpec | undefined {
  if (!model) return undefined;
  return gpuSpecs[normalizeGpuModel(model)];
}
