/** Table of common GPU models in the GPU types article: theoretical peak compute and, for models on sale, the lowest dedicated price per card-hour / FP16 peak. */

import { amountToScaledNumber, compareAmounts, gpuSpecs, normalizeGpuModel, useFormat } from "@superdl/ui";
import { Table } from "antd";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useSkus } from "../../api/queries";

/** Id of the article section the table belongs to. */
export const GPU_REFERENCE_SECTION = "models";

interface Row {
  key: string;
  label: string;
  vramGb: number;
  fp32Tflops: number;
  fp16Tflops: number;
  /** Hourly price per FP16 TFLOPS; null when no dedicated spec of the model is on sale. */
  perTflops: number | null;
}

/** By price; models without one stay last in either direction. */
function byPrice(a: Row, b: Row, order?: "ascend" | "descend" | null): number {
  if (a.perTflops === null || b.perTflops === null) {
    const unpricedLast = Number(a.perTflops === null) - Number(b.perTflops === null);
    return order === "descend" ? -unpricedLast : unpricedLast;
  }
  return a.perTflops - b.perTflops;
}

export function GpuReference() {
  const { t } = useTranslation();
  const { formatPrice } = useFormat();
  const { data: skus } = useSkus();

  const rows = useMemo<Row[]>(() => {
    const lowest = new Map<string, string>();
    for (const sku of skus ?? []) {
      if (sku.tier !== "dedicated" || !sku.gpu_model) continue;
      const model = normalizeGpuModel(sku.gpu_model);
      const current = lowest.get(model);
      if (current === undefined || compareAmounts(sku.price_hourly, current) < 0) lowest.set(model, sku.price_hourly);
    }
    return Object.entries(gpuSpecs)
      .map(([key, spec]) => {
        const price = lowest.get(key);
        const perTflops = price === undefined ? null : amountToScaledNumber(price) / 10000 / spec.fp16Tflops;
        return { key, ...spec, perTflops };
      })
      .sort((a, b) => b.fp16Tflops - a.fp16Tflops);
  }, [skus]);

  return (
    <Table<Row>
      size="small"
      pagination={false}
      dataSource={rows}
      scroll={{ x: "max-content" }}
      columns={[
        { title: t("help.gpuRef.colModel"), dataIndex: "label" },
        { title: t("help.gpuRef.colVram"), dataIndex: "vramGb", align: "right", render: (v: number) => `${v} GB` },
        {
          title: t("help.gpuRef.colFp32"),
          dataIndex: "fp32Tflops",
          align: "right",
          sorter: (a, b) => a.fp32Tflops - b.fp32Tflops,
        },
        {
          title: t("help.gpuRef.colFp16"),
          dataIndex: "fp16Tflops",
          align: "right",
          sorter: (a, b) => a.fp16Tflops - b.fp16Tflops,
        },
        {
          title: t("help.gpuRef.colPrice"),
          dataIndex: "perTflops",
          align: "right",
          sorter: byPrice,
          render: (v: number | null) => (v === null ? "—" : formatPrice(v.toFixed(4))),
        },
      ]}
    />
  );
}
