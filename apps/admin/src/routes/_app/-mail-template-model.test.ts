/** Variables of the notification mails: what is stored, what the editor shows, what the preview fills in. */

import { describe, expect, it } from "vitest";

import { filled, unknownVariable, withLabels, withNames } from "./-mailTemplateModel";

const VARIABLES = ["site", "balance"];
const LABELS: Record<string, string> = { site: "Site name", balance: "Balance left" };
const label = (name: string) => LABELS[name] ?? name;

describe("mail template variables", () => {
  it("come back unchanged after editing (else a saved mail shows labels in braces to users)", () => {
    const stored = "{site}: {balance} { } {other}";
    const shown = withLabels(stored, VARIABLES, label);
    expect(shown).toBe("{Site name}: {Balance left} { } {other}");
    expect(withNames(shown, VARIABLES, label)).toBe(stored);
  });

  it("names the first one the mail does not have (else the server refuses the save without a hint)", () => {
    expect(unknownVariable("{site} {order_no} {x}", VARIABLES)).toBe("order_no");
    expect(unknownVariable("{site} {balance}", VARIABLES)).toBeNull();
  });

  it("are replaced by the samples in the preview", () => {
    expect(filled("{site} {balance} {site}", { site: "Acme", balance: "12.50 CNY" })).toBe("Acme 12.50 CNY Acme");
  });
});
