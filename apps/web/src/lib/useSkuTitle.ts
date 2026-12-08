import { useTranslation } from "react-i18next";

import { gpuTitle, type SkuLike } from "./instanceSpec";

/** Spec title for the user console: "V100 · 32G" for GPU specs, vCPU · memory for CPU specs. The admin-typed SKU name is never shown. */
export function useSkuTitle(): (sku: SkuLike) => string {
  const { t } = useTranslation();
  return (sku) =>
    sku.tier === "cpu"
      ? t("sku.titleCpu", { vcpu: Number(sku.vcpu ?? 0), mem: Number(sku.mem_gb ?? 0) })
      : gpuTitle(sku);
}
