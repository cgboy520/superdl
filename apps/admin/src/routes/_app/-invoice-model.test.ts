/** Invoices tab model: the actions a row offers per state, file roles and formats, the tax rate label. */
import { describe, expect, it } from "vitest";

import { canSend, fileRolesFor, formatOfName, invoiceActions, taxRatePercent } from "./-invoiceModel";

const row = (status: string, provider_pending = false) => ({ status, provider: null, provider_pending });

describe("invoiceActions", () => {
  it("a pending invoice is issued by hand; sending is offered unless the provider is known to be manual", () => {
    expect(invoiceActions(row("pending"), "manual")).toEqual({ primary: "issue", more: ["reject"] });
    expect(invoiceActions(row("pending"), undefined)).toEqual({ primary: "issue", more: ["send", "reject"] });
    expect(invoiceActions(row("pending"), "nuonuo")).toEqual({ primary: "issue", more: ["send", "reject"] });
  });

  it("issued, reversing and reversed invoices offer red-flush, completion and files", () => {
    expect(invoiceActions(row("issued"), "manual")).toEqual({ primary: null, more: ["reverse", "upload"] });
    expect(invoiceActions(row("reversing"), "manual")).toEqual({ primary: "complete", more: ["decline", "upload"] });
    expect(invoiceActions(row("reversed"), "manual")).toEqual({ primary: null, more: ["upload"] });
  });

  it("nothing while the e-invoice system holds the invoice, nothing on closed states", () => {
    expect(invoiceActions(row("issuing", true), "manual")).toEqual({ primary: null, more: [] });
    expect(invoiceActions(row("reversing", true), "manual")).toEqual({ primary: null, more: [] });
    for (const s of ["rejected", "cancelled"])
      expect(invoiceActions(row(s), "manual")).toEqual({ primary: null, more: [] });
  });
});

describe("helpers", () => {
  it("canSend is off only for a known manual or missing provider", () => {
    expect([canSend(undefined), canSend("manual"), canSend(null), canSend("x")]).toEqual([true, false, false, true]);
  });

  it("file roles: blue once issued, red first once reversed, none before", () => {
    expect(fileRolesFor("pending")).toEqual([]);
    expect(fileRolesFor("issued")).toEqual(["blue"]);
    expect(fileRolesFor("reversed")).toEqual(["red", "blue"]);
  });

  it("format comes from the extension, case-insensitive", () => {
    expect([formatOfName("a.PDF"), formatOfName("b.ofd"), formatOfName("c.xml"), formatOfName("d.zip")]).toEqual([
      "pdf",
      "ofd",
      "xml",
      undefined,
    ]);
  });

  it("tax rate is shown in percent", () => {
    expect([taxRatePercent("0.0600"), taxRatePercent("0.1350"), taxRatePercent(null)]).toEqual(["6%", "13.5%", null]);
  });
});
