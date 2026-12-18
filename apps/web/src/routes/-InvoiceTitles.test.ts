import { describe, expect, it } from "vitest";

import { titleFormProblem, titleLabel } from "./-InvoiceTitles";

const company = { title_type: "company" as const, name: "Example Co.", tax_id: "91310000MA1K0000X0" };

describe("titleFormProblem", () => {
  it("accepts what the server accepts", () => {
    expect(titleFormProblem(company, true)).toBeNull();
    expect(titleFormProblem({ ...company, tax_id: "91310000ma1k0000x0" }, true)).toBeNull();
    expect(titleFormProblem({ ...company, tax_id: "DE123456789" }, false)).toBeNull();
    expect(titleFormProblem({ title_type: "personal", name: "Zhang San" }, true)).toBeNull();
  });

  it("names the field the server would refuse", () => {
    expect(titleFormProblem({ ...company, name: " A " }, false)).toBe("name");
    expect(titleFormProblem({ ...company, tax_id: "X" }, false)).toBe("taxId");
    expect(titleFormProblem({ ...company, tax_id: "DE123456789" }, true)).toBe("taxIdCn");
  });
});

describe("titleLabel", () => {
  it("shows the tax id of a company and the type of a person", () => {
    const base = { id: 1, is_default: false, special_ready: false, updated_at: "", address: null, phone: null };
    const bank = { bank_name: null, bank_account: null };
    expect(titleLabel({ ...base, ...bank, ...company }, "Personal")).toBe("Example Co. · 91310000MA1K0000X0");
    expect(titleLabel({ ...base, ...bank, title_type: "personal", name: "Li", tax_id: null }, "Personal")).toBe(
      "Li · Personal",
    );
  });
});
