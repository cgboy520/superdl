import { useSkuTitle } from "../../lib/useSkuTitle";

/** Spec of a service's instance for display: the SKU title, with "× n" when it holds more than one GPU. */
export function useSpecLine(): (inst: { spec: Record<string, unknown>; gpu_count: number }) => string {
  const skuTitle = useSkuTitle();
  return (inst) => {
    const title = skuTitle(inst.spec);
    return inst.gpu_count > 1 ? `${title} × ${inst.gpu_count}` : title;
  };
}
