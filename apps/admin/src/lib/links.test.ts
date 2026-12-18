/** Deep links named by the backend: an invoice notice opens the invoices tab on that request. */
import { describe, expect, it } from "vitest";

import { settingsSectionOfGroup, targetLink } from "./links";

describe("targetLink", () => {
  it("an invoice target opens the invoices tab searched by its request number", () => {
    expect(targetLink("invoice", "I20261218120000abcd1234")).toEqual({
      to: "/finance",
      search: { tab: "invoices", i_q: "I20261218120000abcd1234" },
    });
    expect(targetLink("invoice", null)).toEqual({ to: "/finance", search: { tab: "invoices" } });
  });

  it("the invoice configuration group has its own settings section", () => {
    expect(settingsSectionOfGroup("invoice")).toBe("invoice");
    expect(targetLink("platform_config", "invoice")).toEqual({ to: "/settings", search: { s: "invoice" } });
  });
});
