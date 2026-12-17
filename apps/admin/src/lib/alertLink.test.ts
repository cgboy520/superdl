import { describe, expect, it } from "vitest";

import { alertGroupTitle, alertRowTitle } from "./alertLink";

const catalog = (rule: string, fallback: string) => (rule === "NodeDown" ? `catalog:${rule}` : fallback);

describe("alertRowTitle", () => {
  it("catalogued rules read the catalogue, unknown ones keep the source text", () => {
    expect(alertRowTitle({ rule: "NodeDown", title: "node down" }, catalog)).toBe("catalog:NodeDown");
    expect(alertRowTitle({ rule: "SomeVendorRule", title: "vendor text" }, catalog)).toBe("vendor text");
    expect(alertRowTitle({ rule: "SomeVendorRule", title: "" }, catalog)).toBe("SomeVendorRule");
  });
});

describe("alertGroupTitle", () => {
  it("a catalogued rule shows the catalogue title, not the rule code", () => {
    expect(alertGroupTitle("NodeDown", catalog)).toBe("catalog:NodeDown");
  });

  it("a rule outside the catalogue keeps its name", () => {
    expect(alertGroupTitle("SomeVendorRule", catalog)).toBe("SomeVendorRule");
  });
});
