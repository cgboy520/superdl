/** One chart of the fixed monitoring catalogue: fetches the panel, draws it, and says so when the source has no data. */

import { adminColors, fontSize, isTier, space, tierMap, useChartTheme } from "@superdl/ui";
import { EChart } from "@superdl/ui/components";
import { Card, Typography } from "antd";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { type PanelRange, useMonitoringPanel } from "../api";
import { type DrawnSeries, drawnSeries, panelOption } from "./panelChart";

type LooseT = (key: string, options?: Record<string, unknown>) => string;

export function PanelChart({
  panel,
  range,
  height = 200,
  bare = false,
}: {
  panel: string;
  range: PanelRange;
  height?: number;
  /** No card frame and no title (the caller provides them). */
  bare?: boolean;
}) {
  const { t, i18n } = useTranslation(["admin", "shared"]);
  const chartTheme = useChartTheme();
  const { data, isLoading, isError } = useMonitoringPanel(panel, range);
  const loose = t as unknown as LooseT;
  const title = loose(`monitoring.panel.${panel}`);

  const drawn = useMemo(() => (data ? drawnSeries(data) : []), [data]);
  const names = useMemo(() => {
    const name = (s: DrawnSeries): string => {
      if (s.label.kind === "tier") return isTier(s.label.tier) ? loose(tierMap[s.label.tier].labelKey) : s.label.tier;
      if (s.label.kind === "raw") return s.label.text;
      const key = `monitoring.series.${s.label.panel}.${s.label.key}`;
      return i18n.exists(key) ? loose(key) : s.label.key;
    };
    return drawn.map(name);
  }, [drawn, i18n, loose]);
  const option = useMemo(
    () => (data ? panelOption(data, drawn, names, adminColors.bgElevated) : {}),
    [data, drawn, names],
  );
  const hasPoints = drawn.some((s) => s.points.length > 0);
  const partial = Object.entries(data?.coverage ?? {}).filter(([, c]) => c.nodes_reporting < c.nodes_total);

  const chart = (
    <>
      <EChart
        option={option}
        style={{ height }}
        theme={chartTheme}
        ariaLabel={title}
        group="admin-monitoring"
        loading={isLoading}
        degraded={isError || data?.available === false}
        empty={!hasPoints}
      />
      {partial.map(([tier, c]) => (
        <Typography.Text
          key={tier}
          type="secondary"
          style={{ display: "block", fontSize: fontSize.caption, marginTop: space.xs }}
        >
          {t("monitoring.coverage", {
            tier: isTier(tier) ? loose(tierMap[tier].labelKey) : tier,
            reporting: c.nodes_reporting,
            total: c.nodes_total,
          })}
        </Typography.Text>
      ))}
    </>
  );
  if (bare) return chart;
  return (
    <Card size="small" title={title} styles={{ body: { paddingTop: space.sm } }}>
      {chart}
    </Card>
  );
}
