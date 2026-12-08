/** Monitoring panels → chart options: which series a panel shows, their order and colour, value formatting. */

import { adminColors, adminSeriesColors, isTier, tierSeriesColors } from "@superdl/ui";

import type { MonitoringPanel } from "../api";

/** Colour slot of the neutral series (a reference line such as a total). */
const NEUTRAL = -1;

/** Series a panel shows, in legend order, each with its colour slot; keys outside the list are not drawn.
 *  One meaning keeps one slot across panels: 0 the main count, 1 failures, 2 the secondary count. */
export const PANEL_SERIES: Record<string, readonly (readonly [key: string, slot: number])[]> = {
  nodes_ready: [
    ["ready", 0],
    ["total", NEUTRAL],
  ],
  instances_by_status: [
    ["running", 0],
    ["creating", 2],
    ["failed", 1],
  ],
  instance_create_outcomes: [
    ["running", 0],
    ["failed", 1],
  ],
  verification_sends: [
    ["sent", 0],
    ["failed", 1],
  ],
  queue_backlog: [
    ["pending", 0],
    ["running", 2],
    ["dead", 1],
  ],
  ssh_port_pool: [
    ["assigned", 0],
    ["free", 2],
    ["blocked", 1],
  ],
  settlement_lag: [
    ["hourly", 0],
    ["daily_disk", 3],
  ],
};

/** Panels whose series are node types (colour and label follow the type). */
const TIER_PANELS = new Set(["gpu_util_by_tier", "gpu_mem_by_tier"]);

/** Percent panels on a fixed 0–100 axis. */
const FULL_SCALE = new Set(["gpu_util_by_tier", "gpu_mem_by_tier"]);

export interface DrawnSeries {
  key: string;
  /** Locale-independent label parts: the caller renders them. */
  label: { kind: "tier"; tier: string } | { kind: "named"; panel: string; key: string } | { kind: "raw"; text: string };
  color: string;
  dashed: boolean;
  points: [number, number][];
}

/** `tier/state` series of the capacity panel: colour by type, ready cards dashed, the inventory total left out. */
function capacitySeries(series: NonNullable<MonitoringPanel["series"]>): DrawnSeries[] {
  const out: DrawnSeries[] = [];
  for (const tier of ["dedicated", "shared"] as const) {
    for (const state of ["rented", "ready"] as const) {
      const hit = series.find((s) => s.key === `${tier}/${state}`);
      if (!hit) continue;
      out.push({
        key: hit.key,
        label: { kind: "named", panel: "capacity_by_tier", key: `${tier}_${state}` },
        color: tierSeriesColors[tier],
        dashed: state === "ready",
        points: hit.points,
      });
    }
  }
  return out;
}

export function drawnSeries(panel: MonitoringPanel): DrawnSeries[] {
  const series = panel.series ?? [];
  if (panel.panel === "capacity_by_tier") return capacitySeries(series);
  if (TIER_PANELS.has(panel.panel)) {
    return series
      .filter((s) => isTier(s.key))
      .map((s) => ({
        key: s.key,
        label: { kind: "tier" as const, tier: s.key },
        color: tierSeriesColors[s.key as keyof typeof tierSeriesColors],
        dashed: false,
        points: s.points,
      }));
  }
  const listed = PANEL_SERIES[panel.panel];
  if (listed) {
    return listed.flatMap(([key, slot]) => {
      const hit = series.find((s) => s.key === key);
      return hit
        ? [
            {
              key,
              label: { kind: "named" as const, panel: panel.panel, key },
              color: adminSeriesColors[slot] ?? adminColors.chartNeutral,
              dashed: slot === NEUTRAL,
              points: hit.points,
            },
          ]
        : [];
    });
  }
  return series.slice(0, adminSeriesColors.length).map((s, i) => ({
    key: s.key,
    label: { kind: "raw" as const, text: s.key.replace("/", " #") },
    color: adminSeriesColors[i] ?? adminColors.chartNeutral,
    dashed: false,
    points: s.points,
  }));
}

export function formatPanelValue(unit: string, value: number): string {
  switch (unit) {
    case "percent":
      return `${value.toFixed(value < 10 && value % 1 !== 0 ? 1 : 0)}%`;
    case "celsius":
      return `${Math.round(value)}°C`;
    case "seconds":
      if (value < 1) return `${Math.round(value * 1000)} ms`;
      if (value < 120) return `${value.toFixed(1)} s`;
      return `${Math.round(value / 60)} min`;
    case "per_second":
      return `${value.toFixed(1)}/s`;
    default:
      return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }
}

/** ECharts option of one panel: lines for gauges and rates, stacked bars for per-bucket counts. */
export function panelOption(
  panel: MonitoringPanel,
  drawn: DrawnSeries[],
  names: string[],
  surface: string,
): Record<string, unknown> {
  const bars = panel.bucketed === true;
  return {
    backgroundColor: "transparent",
    tooltip: {
      trigger: "axis",
      axisPointer: { type: bars ? "shadow" : "line" },
      valueFormatter: (v: unknown) => (typeof v === "number" ? formatPanelValue(panel.unit, v) : "—"),
    },
    legend: drawn.length > 1 ? { top: 0, right: 0, icon: "roundRect", itemWidth: 12, itemHeight: 4 } : undefined,
    grid: { left: 48, right: 16, top: drawn.length > 1 ? 32 : 12, bottom: 24 },
    xAxis: { type: "time", axisLabel: { hideOverlap: true }, splitLine: { show: false } },
    yAxis: {
      type: "value",
      min: 0,
      max: FULL_SCALE.has(panel.panel) ? 100 : undefined,
      minInterval: panel.unit === "count" ? 1 : undefined,
      axisLabel: { formatter: (v: number) => formatPanelValue(panel.unit, v) },
    },
    series: drawn.map((s, i) => ({
      name: names[i],
      type: bars ? "bar" : "line",
      stack: bars ? "total" : undefined,
      barMaxWidth: 14,
      showSymbol: false,
      connectNulls: false,
      lineStyle: { width: 2, type: s.dashed ? "dashed" : "solid" },
      itemStyle: bars
        ? {
            color: s.color,
            borderColor: surface,
            borderWidth: 1,
            borderRadius: i === drawn.length - 1 ? [4, 4, 0, 0] : 0,
          }
        : { color: s.color },
      emphasis: { focus: "series" },
      data: s.points.map(([ts, v]) => [ts * 1000, v]),
    })),
  };
}
