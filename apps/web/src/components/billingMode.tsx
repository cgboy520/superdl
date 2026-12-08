/** Billing-mode chips of the order forms: on-demand, the periods and spot the chosen spec supports, with the term length for periods. */

import {
  BILLING_PERIODS,
  fontSize,
  isBillingPeriod,
  marketMap,
  MAX_PERIOD_COUNT,
  periodMap,
  space,
  type BillingPeriod,
} from "@superdl/ui";
import { ChipRow, type ChipOption } from "@superdl/ui/components";
import { InputNumber, Space, Typography } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { discountOff, PeriodCountUnit, usePeriodDiscounts } from "./periodBilling";
import { SpotOffLabel, useSpotPolicy } from "./spotBilling";

/** Spot and the periods exclude each other (an instance has one market). */
export type BillingMode = "on_demand" | "spot" | BillingPeriod;

function ChipLabel({ label, off }: { label: string; off?: ReactNode }) {
  return (
    <span>
      {label}
      {off && (
        <>
          {" "}
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {off}
          </Typography.Text>
        </>
      )}
    </span>
  );
}

/** Modes the spec does not offer are not rendered. */
export function BillingModeChips({
  value,
  onChange,
  periodEnabled,
  spotEnabled,
  count,
  onCountChange,
  spotNote,
}: {
  value: BillingMode;
  onChange: (v: BillingMode) => void;
  periodEnabled: boolean;
  spotEnabled: boolean;
  count: number;
  onCountChange: (n: number) => void;
  /** Line under the chips while spot is selected (the deploy form warns about the endpoint instead). */
  spotNote?: string;
}) {
  const { t } = useTranslation(["web", "shared"]);
  const discounts = usePeriodDiscounts();
  const spotPolicy = useSpotPolicy();
  const options: ChipOption<BillingMode>[] = [
    { value: "on_demand", label: t(marketMap.on_demand.labelKey) },
    ...(periodEnabled
      ? BILLING_PERIODS.map((p) => {
          const off = discounts ? discountOff(discounts[p]) : 0;
          return {
            value: p,
            label: (
              <ChipLabel label={t(periodMap[p].labelKey)} off={off > 0 ? t("period.offPct", { off }) : undefined} />
            ),
          };
        })
      : []),
    ...(spotEnabled && spotPolicy
      ? [
          {
            value: "spot" as const,
            label: <ChipLabel label={t(marketMap.spot.labelKey)} off={<SpotOffLabel policy={spotPolicy} />} />,
          },
        ]
      : []),
  ];
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      <ChipRow<BillingMode>
        hideLabel
        label={t("sku.billingModeTitle")}
        value={value}
        onChange={onChange}
        options={options}
      />
      {isBillingPeriod(value) && (
        <Space size={space.sm} align="center" wrap>
          <Typography.Text>{t("sku.termLabel")}</Typography.Text>
          <InputNumber
            min={1}
            max={MAX_PERIOD_COUNT}
            value={count}
            aria-label={t("sku.termLabel")}
            onChange={(v) => onCountChange(typeof v === "number" ? v : 1)}
            style={{ width: 96 }}
          />
          <PeriodCountUnit period={value} />
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {t("sku.periodNote")}
          </Typography.Text>
        </Space>
      )}
      {value === "spot" && (
        <Typography.Text type="warning" style={{ fontSize: fontSize.caption }}>
          {spotNote ?? t("sku.spotNote")}
        </Typography.Text>
      )}
    </Space>
  );
}
