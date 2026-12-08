/** Spec pieces of the order forms: the one-line summary of the chosen spec, the GPU-count chips, and the deploy form's picker (price list with a "select" action until a spec is chosen). */

import type { SkuMarketOut } from "@superdl/api-client";
import { fontSize, GPU_COUNT_STEPS, space, useFormat } from "@superdl/ui";
import { ChipRow } from "@superdl/ui/components";
import { Button, Space, Typography } from "antd";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useSkuTitle } from "../../lib/useSkuTitle";
import { GpuTypeTag } from "../common";
import {
  DEFAULT_SKU_FILTERS,
  matchesSkuFilters,
  normalizeSkuFilters,
  SkuFilterBar,
  SkuList,
  sortSkus,
  useSkuConfig,
  type SkuFilters,
} from "../skuTable";

/** Title, type tag and configuration of a spec on one line; `extra` trails it (price, "change" link). */
export function SpecLine({ sku, cards = 1, extra }: { sku: SkuMarketOut; cards?: number; extra?: ReactNode }) {
  const title = useSkuTitle();
  const config = useSkuConfig();
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        flexWrap: "wrap",
        gap: `${space.xs}px ${space.md}px`,
        minHeight: 32,
      }}
    >
      <Typography.Text strong style={{ fontSize: fontSize.sectionTitle }}>
        {title(sku)}
      </Typography.Text>
      <GpuTypeTag tier={sku.tier} />
      <Typography.Text type="secondary">{config(sku, cards)}</Typography.Text>
      {extra}
    </div>
  );
}

/** Card counts on offer for a spec: 1 / 2 / 4 / 8 up to its per-instance limit, plus the limit itself. */
export function gpuCountOptions(sku: Pick<SkuMarketOut, "tier" | "max_gpus_per_instance">): number[] {
  if (sku.tier === "cpu") return [];
  const max = sku.max_gpus_per_instance;
  return Array.from({ length: max }, (_, i) => i + 1).filter((n) => GPU_COUNT_STEPS.includes(n) || n === max);
}

/** Counts beyond the stock stay visible, greyed with the reason. */
export function GpuCountChips({
  sku,
  value,
  onChange,
}: {
  sku: SkuMarketOut;
  value: number;
  onChange: (n: number) => void;
}) {
  const { t } = useTranslation();
  return (
    <ChipRow<number>
      hideLabel
      label={t("create.qtyRow")}
      value={value}
      onChange={onChange}
      options={gpuCountOptions(sku).map((n) => ({
        value: n,
        label: t("create.cards", { n }),
        disabled: n > (sku.available_count ?? 0),
        disabledReason: t("copy.noStockForGpuCount"),
      }))}
    />
  );
}

export function SkuPicker({
  skus,
  isLoading,
  isError,
  onRetry,
  value,
  onChange,
  cards = 1,
}: {
  skus: SkuMarketOut[] | undefined;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  value: number | undefined;
  onChange: (sku: SkuMarketOut) => void;
  /** Card count the summary line scales with. */
  cards?: number;
}) {
  const { t } = useTranslation();
  const { formatHourlyPrice } = useFormat();
  const [picked, setPicked] = useState<SkuFilters>(DEFAULT_SKU_FILTERS);
  const [changing, setChanging] = useState(false);
  const all = skus ?? [];
  const selected = all.find((s) => s.id === value);
  if (selected && !changing) {
    return (
      <SpecLine
        sku={selected}
        cards={cards}
        extra={
          <>
            <Typography.Text strong>{formatHourlyPrice(selected.price_hourly)}</Typography.Text>
            <Button type="link" style={{ paddingInline: 0 }} onClick={() => setChanging(true)}>
              {t("create.change")}
            </Button>
          </>
        }
      />
    );
  }
  const filters = normalizeSkuFilters(all, picked);
  const filtered = picked.type !== null || picked.model !== null;
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      <SkuFilterBar skus={all} value={filters} onChange={setPicked} />
      <SkuList
        compact
        skus={sortSkus(all.filter((s) => matchesSkuFilters(s, filters)))}
        kind={filters.kind}
        isLoading={isLoading}
        isError={isError}
        onRetry={onRetry}
        {...(filtered ? { onClearFilters: () => setPicked({ ...DEFAULT_SKU_FILTERS, kind: filters.kind }) } : {})}
        action={(s) =>
          (s.available_count ?? 0) > 0 ? (
            <Button
              type={s.id === value ? "primary" : "default"}
              onClick={() => {
                onChange(s);
                setChanging(false);
              }}
            >
              {t("create.selectSpec")}
            </Button>
          ) : (
            <Button disabled>{t("market.soldOut")}</Button>
          )
        }
      />
    </Space>
  );
}
