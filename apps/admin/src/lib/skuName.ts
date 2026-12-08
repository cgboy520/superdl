/** One-line name of a spec, built the way the server names it: model + type (+ share), or the CPU shape. */

import { useCallback } from "react";
import { useTranslation } from "react-i18next";

export interface SpecShape {
  tier?: unknown;
  gpu_model?: unknown;
  display_model?: unknown;
  vram_gb?: unknown;
  vcpu?: unknown;
  mem_gb?: unknown;
}

export function useSkuName() {
  const { t } = useTranslation();
  return useCallback(
    (spec: SpecShape, gpuCount?: number): string => {
      const text = (v: unknown) => (typeof v === "string" ? v : "");
      const model = text(spec.display_model) || text(spec.gpu_model);
      const times = gpuCount && gpuCount > 1 ? ` × ${gpuCount}` : "";
      if (spec.tier === "cpu") return t("skus.name.cpu", { vcpu: Number(spec.vcpu), mem: Number(spec.mem_gb) });
      if (spec.tier === "shared") return t("skus.name.shared", { model, vram: Number(spec.vram_gb), times });
      return t("skus.name.dedicated", { model, times });
    },
    [t],
  );
}
