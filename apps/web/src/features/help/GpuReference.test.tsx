/** GpuReference: the price column is the lowest dedicated price per card-hour over the FP16 peak. */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { GpuReference } from "./GpuReference";

const sku = (gpu_model: string, tier: string, price_hourly: string) => ({ gpu_model, tier, price_hourly });

vi.mock("../../api/queries", () => ({
  useSkus: () => ({
    data: [
      sku("RTX 4090", "dedicated", "2.0000"),
      sku("RTX-4090", "dedicated", "1.6520"),
      sku("RTX 4090", "shared", "0.2000"),
      sku("A100", "shared", "0.5000"),
      sku("V100-32G", "dedicated", "1.2500"),
      sku("", "cpu", "0.1000"),
    ],
  }),
}));

function priceCell(model: string): HTMLElement {
  const cells = within(screen.getByRole("row", { name: new RegExp(`^${model}`) })).getAllByRole("cell");
  return cells[cells.length - 1] as HTMLElement;
}

describe("GpuReference", () => {
  it("prices a model from its cheapest dedicated spec and ignores shared ones", () => {
    render(<GpuReference />);
    // 1.6520 / 165.2 TFLOPS; the shared spec at 0.2 would give 0.0012.
    expect(priceCell("RTX 4090")).toHaveTextContent("0.01");
    expect(priceCell("RTX 4090")).not.toHaveTextContent("0.0012");
  });

  it("matches a model name that carries its capacity", () => {
    render(<GpuReference />);
    // 1.2500 / 125 TFLOPS.
    expect(priceCell("V100")).toHaveTextContent("0.01");
  });

  it("leaves the price empty for a model with no dedicated spec on sale", () => {
    render(<GpuReference />);
    expect(priceCell("A100 SXM4")).toHaveTextContent("—");
    expect(priceCell("H100 SXM")).toHaveTextContent("—");
  });
});
