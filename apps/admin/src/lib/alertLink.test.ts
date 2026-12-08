import { describe, expect, it } from "vitest";

import { alertGroupTitle, alertRowTitle } from "./alertLink";

const catalog = (rule: string, fallback: string) =>
  rule === "NodeDown" || rule === "legacy" ? `catalog:${rule}` : fallback;

describe("alertRowTitle", () => {
  it("a carried-over notice shows the title stored with it, not the catalogue's generic one", () => {
    expect(alertRowTitle({ rule: "legacy", title: "Price changed: V100" }, catalog)).toBe("Price changed: V100");
    expect(alertRowTitle({ rule: "legacy", title: "" }, catalog)).toBe("catalog:legacy");
  });

  it("catalogued rules read the catalogue, unknown ones keep the source text", () => {
    expect(alertRowTitle({ rule: "NodeDown", title: "node down" }, catalog)).toBe("catalog:NodeDown");
    expect(alertRowTitle({ rule: "SomeVendorRule", title: "vendor text" }, catalog)).toBe("vendor text");
    expect(alertRowTitle({ rule: "SomeVendorRule", title: "" }, catalog)).toBe("SomeVendorRule");
  });
});

describe("alertGroupTitle", () => {
  it("a group of carried-over notices shows the catalogue title, not the rule code", () => {
    expect(alertGroupTitle("legacy", catalog)).toBe("catalog:legacy");
    expect(alertGroupTitle("NodeDown", catalog)).toBe("catalog:NodeDown");
  });

  it("a rule outside the catalogue keeps its name", () => {
    expect(alertGroupTitle("SomeVendorRule", catalog)).toBe("SomeVendorRule");
  });
});
