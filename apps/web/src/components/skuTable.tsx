/** Spec list shared by the market and the deploy form: kind / type / model filters, a table on wide screens and one card per spec on narrow ones. */

import type { SkuMarketOut } from "@superdl/api-client";
import {
  compareAmounts,
  fontSize,
  fontWeight,
  gpuTypeOf,
  gpuTypeMap,
  quoteSubscription,
  space,
  statusColors,
  useFormat,
  type BillingPeriod,
  type GpuType,
} from "@superdl/ui";
import { ChipRow, TableErrorEmpty, type ChipOption } from "@superdl/ui/components";
import { Button, Card, Grid, Segmented, Skeleton, Space, Table, Typography } from "antd";
import type { ComponentProps, ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useSkuTitle } from "../lib/useSkuTitle";
import { GpuTypeTag } from "./common";
import { usePeriodDiscounts } from "./periodBilling";

export type SkuKind = "gpu" | "cpu";

/** Spec filter state; null = unrestricted. */
export interface SkuFilters {
  kind: SkuKind;
  type: GpuType | null;
  model: string | null;
}

export const DEFAULT_SKU_FILTERS: SkuFilters = { kind: "gpu", type: null, model: null };

export function matchesSkuFilters(s: SkuMarketOut, f: SkuFilters): boolean {
  if ((s.tier === "cpu") !== (f.kind === "cpu")) return false;
  if (f.kind === "cpu") return true;
  return (!f.type || gpuTypeOf(s.tier) === f.type) && (!f.model || s.display_model === f.model);
}

/** Filters that can match something: the kind falls back to the one on sale, a type / model no spec has is dropped. */
export function normalizeSkuFilters(skus: readonly SkuMarketOut[], f: SkuFilters): SkuFilters {
  const hasKind = (kind: SkuKind) => skus.some((s) => (s.tier === "cpu") === (kind === "cpu"));
  const kind: SkuKind =
    hasKind(f.kind) || !hasKind(f.kind === "cpu" ? "gpu" : "cpu") ? f.kind : f.kind === "cpu" ? "gpu" : "cpu";
  if (kind === "cpu") return { kind, type: null, model: null };
  const gpu = skus.filter((s) => s.tier !== "cpu");
  return {
    kind,
    type: f.type && gpu.some((s) => gpuTypeOf(s.tier) === f.type) ? f.type : null,
    model: f.model && gpu.some((s) => s.display_model === f.model) ? f.model : null,
  };
}

/** In stock first, then cheapest first. */
export function sortSkus(skus: readonly SkuMarketOut[]): SkuMarketOut[] {
  return [...skus].sort(
    (a, b) =>
      Number((b.available_count ?? 0) > 0) - Number((a.available_count ?? 0) > 0) ||
      compareAmounts(a.price_hourly, b.price_hourly),
  );
}

/** Hourly price under the monthly discount; undefined when the spec has no period billing or the month carries no discount. */
export function monthlyHourlyPrice(
  sku: Pick<SkuMarketOut, "price_hourly" | "period_enabled">,
  discounts: Record<BillingPeriod, number> | undefined,
): string | undefined {
  if (!sku.period_enabled || !discounts || discounts.month >= 100) return undefined;
  return quoteSubscription(sku.price_hourly, {
    units: 1,
    period: "month",
    periodCount: 1,
    discountPct: discounts.month,
  }).unitPrice;
}

/** Configuration line of a spec ("16 vCPU · 64G RAM · 100G disk"); vCPU and memory scale with the card count, shared specs lead with their compute share. */
export function useSkuConfig(): (sku: SkuMarketOut, cards?: number) => string {
  const { t } = useTranslation();
  return (sku, cards = 1) => {
    if (sku.tier === "cpu") return t("sku.configCpu", { disk: sku.disk_gb });
    const base = { vcpu: sku.vcpu * cards, mem: sku.mem_gb * cards, disk: sku.disk_gb };
    return sku.tier === "shared" && sku.gpu_cores_pct < 100
      ? t("sku.configShared", { ...base, pct: sku.gpu_cores_pct })
      : t("sku.config", base);
  };
}

/** Kind switch and type / model chips; a filter with fewer than two values is not rendered. */
export function SkuFilterBar({
  skus,
  value,
  onChange,
}: {
  skus: readonly SkuMarketOut[];
  value: SkuFilters;
  onChange: (next: SkuFilters) => void;
}) {
  const { t } = useTranslation(["web", "shared"]);
  const hasGpu = skus.some((s) => s.tier !== "cpu");
  const hasCpu = skus.some((s) => s.tier === "cpu");
  const gpuSkus = skus.filter((s) => s.tier !== "cpu");
  const types = (["dedicated", "shared"] as const).filter((ty) => gpuSkus.some((s) => gpuTypeOf(s.tier) === ty));
  const models = Array.from(new Set(gpuSkus.map((s) => s.display_model))).sort();
  const isGpu = value.kind === "gpu";
  const showKind = hasGpu && hasCpu;
  const showType = isGpu && types.length > 1;
  const showModel = isGpu && models.length > 1;
  if (!showKind && !showType && !showModel) return null;
  const typeOptions: ChipOption<string>[] = [
    { value: "", label: t("market.all") },
    ...types.map((ty) => ({ value: ty, label: t(gpuTypeMap[ty].labelKey) })),
  ];
  const modelOptions: ChipOption<string>[] = [
    { value: "", label: t("market.all") },
    ...models.map((m) => ({ value: m, label: m })),
  ];
  return (
    <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: `${space.md}px ${space.xl}px` }}>
      {showKind && (
        <Segmented<SkuKind>
          aria-label={t("market.kindLabel")}
          value={value.kind}
          options={[
            { value: "gpu", label: t("market.kindGpu") },
            { value: "cpu", label: t("market.kindCpu") },
          ]}
          onChange={(kind) => onChange({ ...DEFAULT_SKU_FILTERS, kind })}
        />
      )}
      {showType && (
        <FilterChips
          label={t("market.filterType")}
          value={value.type ?? ""}
          options={typeOptions}
          onChange={(v) => onChange({ ...value, type: gpuTypeOf(v) })}
        />
      )}
      {showModel && (
        <FilterChips
          label={t("market.filterModel")}
          value={value.model ?? ""}
          options={modelOptions}
          onChange={(v) => onChange({ ...value, model: v || null })}
        />
      )}
    </div>
  );
}

function FilterChips({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: ChipOption<string>[];
  onChange: (v: string) => void;
}) {
  return (
    <Space size={space.sm} align="center" wrap>
      <Typography.Text type="secondary">{label}</Typography.Text>
      <ChipRow hideLabel label={label} value={value} options={options} onChange={onChange} />
    </Space>
  );
}

function Availability({ sku }: { sku: SkuMarketOut }) {
  const n = sku.available_count ?? 0;
  if (n === 0) return <Typography.Text type="secondary">0</Typography.Text>;
  return <span style={{ color: statusColors.green, fontWeight: fontWeight.semibold }}>{n}</span>;
}

function PriceCell({ sku, align }: { sku: SkuMarketOut; align: "left" | "right" }) {
  const { t } = useTranslation();
  const { formatHourlyPrice } = useFormat();
  const monthly = monthlyHourlyPrice(sku, usePeriodDiscounts());
  return (
    <div style={{ textAlign: align }}>
      <div style={{ fontSize: fontSize.sectionTitle + 2, fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
        {formatHourlyPrice(sku.price_hourly)}
      </div>
      {monthly && (
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("sku.monthlyFrom", { price: formatHourlyPrice(monthly) })}
        </Typography.Text>
      )}
    </div>
  );
}

/** Spec rows: spec | type | configuration | available | price | action; `action` renders the row's button (rent / select). `compact` folds type and configuration into the spec cell for a narrow container. */
export function SkuList({
  skus,
  kind,
  isLoading,
  isError,
  onRetry,
  onClearFilters,
  action,
  compact,
}: {
  skus: readonly SkuMarketOut[];
  kind: SkuKind;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  /** Passed while a filter is active: the empty state offers to clear it. */
  onClearFilters?: () => void;
  action: (sku: SkuMarketOut) => ReactNode;
  compact?: boolean;
}) {
  const { t } = useTranslation(["web", "shared"]);
  const wide = Grid.useBreakpoint().md ?? false;
  const title = useSkuTitle();
  const config = useSkuConfig();
  const empty = isError ? (
    <TableErrorEmpty isError onRetry={onRetry} />
  ) : (
    <Space orientation="vertical" size={space.sm} align="center">
      <Typography.Text type="secondary">{t("market.noMatch")}</Typography.Text>
      {onClearFilters && (
        <Button type="link" onClick={onClearFilters}>
          {t("market.clearFilters")}
        </Button>
      )}
    </Space>
  );

  if (!wide) {
    if (isLoading) {
      return (
        <Card>
          <Skeleton active paragraph={{ rows: 3 }} />
        </Card>
      );
    }
    if (skus.length === 0) {
      return (
        <Card>
          <div style={{ display: "flex", justifyContent: "center", padding: space.lg }}>{empty}</div>
        </Card>
      );
    }
    return (
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: space.md }}>
        {skus.map((s) => (
          <li key={s.id}>
            <Card data-sku-id={s.id} styles={{ body: { padding: space.lg } }}>
              <div style={{ display: "flex", flexDirection: "column", gap: space.sm }}>
                <div style={{ display: "flex", alignItems: "center", gap: space.sm, flexWrap: "wrap" }}>
                  <Typography.Text strong style={{ fontSize: fontSize.sectionTitle + 2 }}>
                    {title(s)}
                  </Typography.Text>
                  <GpuTypeTag tier={s.tier} />
                  {(s.available_count ?? 0) > 0 && (
                    <span
                      style={{
                        marginInlineStart: "auto",
                        fontSize: fontSize.caption + 1,
                        color: statusColors.green,
                        fontWeight: fontWeight.semibold,
                      }}
                    >
                      {t("sku.availableCount", { n: s.available_count ?? 0 })}
                    </span>
                  )}
                </div>
                <Typography.Text type="secondary">{config(s)}</Typography.Text>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: space.md }}>
                  <PriceCell sku={s} align="left" />
                  {action(s)}
                </div>
              </div>
            </Card>
          </li>
        ))}
      </ul>
    );
  }

  const columns: NonNullable<ComponentProps<typeof Table<SkuMarketOut>>["columns"]> = [
    {
      title: t("sku.colSpec"),
      render: (_: unknown, s: SkuMarketOut) =>
        compact ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            <Space size={space.sm} wrap>
              <Typography.Text strong style={{ fontSize: fontSize.sectionTitle }}>
                {title(s)}
              </Typography.Text>
              <GpuTypeTag tier={s.tier} />
            </Space>
            <Typography.Text type="secondary">{config(s)}</Typography.Text>
          </div>
        ) : (
          <Typography.Text strong style={{ fontSize: fontSize.sectionTitle, whiteSpace: "nowrap" }}>
            {title(s)}
          </Typography.Text>
        ),
    },
    ...(compact || kind === "cpu"
      ? []
      : [
          {
            title: t("sku.colType"),
            width: 110,
            render: (_: unknown, s: SkuMarketOut) => <GpuTypeTag tier={s.tier} />,
          },
        ]),
    ...(compact ? [] : [{ title: t("sku.colConfig"), render: (_: unknown, s: SkuMarketOut) => config(s) }]),
    {
      title: t("sku.colAvailable"),
      width: 90,
      render: (_: unknown, s: SkuMarketOut) => <Availability sku={s} />,
    },
    {
      title: t("sku.colPrice"),
      align: "right" as const,
      width: 190,
      render: (_: unknown, s: SkuMarketOut) => <PriceCell sku={s} align="right" />,
    },
    {
      key: "action",
      align: "right" as const,
      width: 120,
      render: (_: unknown, s: SkuMarketOut) => action(s),
    },
  ];
  return (
    <Table<SkuMarketOut>
      rowKey="id"
      loading={isLoading}
      dataSource={[...skus]}
      columns={columns}
      pagination={false}
      scroll={{ x: compact ? 520 : 760 }}
      locale={{ emptyText: isLoading ? <Skeleton active title={false} paragraph={{ rows: 3 }} /> : empty }}
    />
  );
}
