import { adminColors, adminSeriesColors, tierSeriesColors } from "@superdl/ui";
import { describe, expect, it } from "vitest";

import type { MonitoringPanel } from "../api";
import { drawnSeries, formatPanelValue, panelOption } from "./panelChart";

const panel = (name: string, keys: string[], over: Partial<MonitoringPanel> = {}): MonitoringPanel => ({
  panel: name,
  range: "24h",
  available: true,
  bucketed: false,
  unit: "count",
  step_seconds: 300,
  generated_at: "2026-01-01T00:00:00Z",
  series: keys.map((key) => ({ key, points: [[1, 1]] })),
  ...over,
});

describe("panel series", () => {
  it("a node type keeps its colour whichever types report", () => {
    const both = drawnSeries(panel("gpu_util_by_tier", ["dedicated", "shared"]));
    const sharedOnly = drawnSeries(panel("gpu_util_by_tier", ["shared", "mystery"]));
    expect(both.map((s) => s.color)).toEqual([tierSeriesColors.dedicated, tierSeriesColors.shared]);
    expect(sharedOnly.map((s) => [s.key, s.color])).toEqual([["shared", tierSeriesColors.shared]]);
  });

  it("failures are the same colour on every panel and unlisted series are not drawn", () => {
    const instances = drawnSeries(panel("instances_by_status", ["failed", "running", "stopped", "creating"]));
    const queue = drawnSeries(panel("queue_backlog", ["dead", "pending"]));
    expect(instances.map((s) => s.key)).toEqual(["running", "creating", "failed"]);
    expect(instances.find((s) => s.key === "failed")?.color).toBe(adminSeriesColors[1]);
    expect(queue.find((s) => s.key === "dead")?.color).toBe(adminSeriesColors[1]);
  });

  it("capacity draws rented and online cards per type and leaves the inventory total out", () => {
    const drawn = drawnSeries(
      panel("capacity_by_tier", ["dedicated/total", "dedicated/ready", "dedicated/rented", "shared/rented"]),
    );
    expect(drawn.map((s) => [s.key, s.dashed])).toEqual([
      ["dedicated/rented", false],
      ["dedicated/ready", true],
      ["shared/rented", false],
    ]);
  });

  it("a reference total is neutral and dashed", () => {
    const total = drawnSeries(panel("nodes_ready", ["total", "ready"])).find((s) => s.key === "total");
    expect(total).toMatchObject({ color: adminColors.chartNeutral, dashed: true });
  });
});

describe("panel option", () => {
  it("per-bucket counts are stacked bars, everything else lines; a single series has no legend", () => {
    const counts = panel("instance_create_outcomes", ["running", "failed"], { bucketed: true });
    const bars = panelOption(counts, drawnSeries(counts), ["ok", "failed"], "#000");
    expect((bars.series as { type: string; stack?: string }[]).map((s) => [s.type, s.stack])).toEqual([
      ["bar", "total"],
      ["bar", "total"],
    ]);
    const single = panel("api_request_rate", ["requests"], { unit: "per_second" });
    const line = panelOption(single, drawnSeries(single), ["requests"], "#000");
    expect((line.series as { type: string }[])[0]?.type).toBe("line");
    expect(line.legend).toBeUndefined();
  });

  it("values carry their unit", () => {
    expect(formatPanelValue("percent", 42)).toBe("42%");
    expect(formatPanelValue("celsius", 71.6)).toBe("72°C");
    expect(formatPanelValue("seconds", 0.25)).toBe("250 ms");
    expect(formatPanelValue("seconds", 600)).toBe("10 min");
    expect(formatPanelValue("count", 3)).toBe("3");
  });
});
