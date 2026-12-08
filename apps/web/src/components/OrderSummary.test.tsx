/** Order summary: side panel on wide screens, bottom bar on narrow ones, and the pending-balance rendering. */
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OrderSummary } from "./OrderSummary";

const breakpoints = vi.hoisted(() => ({ current: { xl: true } }));

vi.mock("antd", async (importOriginal) => {
  const antd = await importOriginal<typeof import("antd")>();
  return { ...antd, Grid: { ...antd.Grid, useBreakpoint: () => breakpoints.current } };
});

const base = {
  title: "RTX4090 · 24G × 1",
  mode: "按量", // cjk-ok
  price: "¥3.99/时", // cjk-ok
  rows: [{ label: "数据盘", value: "约 ¥0.12/日" }], // cjk-ok
  action: () => <button>立即创建</button>, // cjk-ok
};

describe("OrderSummary", () => {
  beforeEach(() => {
    breakpoints.current = { xl: true };
  });

  it("wide screen: the panel lists the order, the data-disk row and the balance next to the primary button", () => {
    render(<OrderSummary {...base} balance="4998.27" />);
    const panel = screen.getByRole("region", { name: "订单" }); // cjk-ok
    expect(panel).toHaveTextContent("RTX4090 · 24G × 1");
    expect(panel).toHaveTextContent("¥3.99/时"); // cjk-ok
    expect(panel).toHaveTextContent("约 ¥0.12/日"); // cjk-ok
    expect(panel).toHaveTextContent("¥4,998.27");
    expect(screen.getByRole("button", { name: "立即创建" })).toBeInTheDocument(); // cjk-ok
  });

  it("a pending balance renders — instead of a made-up ¥0.00", () => {
    render(<OrderSummary {...base} balance={null} balanceReady={false} />);
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.queryByText(/¥0\.00/)).not.toBeInTheDocument();
  });

  it("narrow screen: only the price, the one-line order and the primary button stay in the bottom bar", () => {
    breakpoints.current = { xl: false };
    render(<OrderSummary {...base} balance="4998.27" />);
    const bar = screen.getByRole("region", { name: "订单" }); // cjk-ok
    expect(bar).toHaveTextContent("¥3.99/时"); // cjk-ok
    expect(bar).toHaveTextContent("RTX4090 · 24G × 1 · 按量"); // cjk-ok
    expect(screen.getByRole("button", { name: "立即创建" })).toBeInTheDocument(); // cjk-ok
    expect(screen.queryByText("数据盘")).not.toBeInTheDocument(); // cjk-ok
    expect(screen.queryByText("¥4,998.27")).not.toBeInTheDocument();
  });
});
