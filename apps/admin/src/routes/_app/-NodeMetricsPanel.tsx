/** Node curves: per-card utilisation, memory and temperature over the range the drawer picks. */

import { Card, Space, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { fontSize, space, useChartTheme } from "@superdl/ui";
import { EChart } from "@superdl/ui/components";

import { type NodeMetricsOut } from "../../api";

type Series = "util" | "mem_used_mb" | "temp";

export function NodeMetricsPanel({ metrics }: { metrics: NodeMetricsOut | undefined }) {
  const { t } = useTranslation();
  const chartTheme = useChartTheme();
  const gpus = metrics?.gpus ?? [];
  if (!metrics?.available || gpus.length === 0) {
    return <Typography.Text type="secondary">{t("nodes.noMetrics")}</Typography.Text>;
  }
  /** scale: divisor applied to each sample (memory arrives in MB and is drawn in GB). */
  const chart = (key: Series, title: string, unit: string, scale = 1) => (
    <Card size="small" title={title}>
      <EChart
        style={{ height: 200 }}
        theme={chartTheme}
        ariaLabel={title}
        option={{
          grid: { left: 48, right: 16, top: 28, bottom: 24 },
          legend: { top: 0, textStyle: { fontSize: fontSize.caption } },
          xAxis: { type: "time" },
          yAxis: { type: "value", axisLabel: { formatter: `{value}${unit}` } },
          tooltip: { trigger: "axis" },
          series: gpus.map((g) => ({
            name: `GPU ${g.index}`,
            type: "line",
            showSymbol: false,
            data: (g[key] ?? []).map(([ts, v]) => [ts * 1000, Math.round((v / scale) * 10) / 10]),
          })),
        }}
      />
    </Card>
  );
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      {chart("util", t("nodes.utilChart"), "%")}
      {chart("mem_used_mb", t("nodes.vramChart"), "G", 1024)}
      {chart("temp", t("nodes.tempChart"), "°C")}
    </Space>
  );
}
