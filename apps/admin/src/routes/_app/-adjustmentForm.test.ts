/** Mapping of the balance adjustment form to the request body. */
import { describe, expect, it } from "vitest";

import { balanceAfter, isZeroAmount, normalizeAmount, toAdjustmentCreate } from "./-adjustmentForm";

describe("toAdjustmentCreate", () => {
  it("keeps the sign and the decimals of the amount as a string and trims the reason", () => {
    expect(toAdjustmentCreate({ user_id: 7, amount: "-10.00", reason: "  duplicate charge \n" })).toEqual({
      user_id: 7,
      amount: "-10.00",
      reason: "duplicate charge",
    });
    expect(toAdjustmentCreate({ user_id: 7, amount: " +25.5 ", reason: "goodwill" }).amount).toBe("25.5");
  });

  it("a numeric amount is sent as its decimal string, never as a float in JSON", () => {
    const body = toAdjustmentCreate({ user_id: 1, amount: 3, reason: "ok" });
    expect(body.amount).toBe("3");
    expect(typeof body.amount).toBe("string");
  });
});

describe("isZeroAmount", () => {
  it("zero in any spelling is refused before the request, a signed cent is not", () => {
    for (const zero of ["0", "0.00", "-0", "-0.0", "+0.00", " 0 "]) expect(isZeroAmount(zero)).toBe(true);
    for (const value of ["0.01", "-0.01", "10", "-100000.00"]) expect(isZeroAmount(value)).toBe(false);
    expect(normalizeAmount("-0.01")).toBe("-0.01");
  });
});

describe("balanceAfter", () => {
  it("previews the balance with exact cents, and shows nothing for an empty, half-typed or zero amount", () => {
    expect(balanceAfter("100.10", "0.20")).toBe("100.30");
    expect(balanceAfter("5.00", "-10.00")).toBe("-5.00");
    for (const amount of [undefined, null, "", "-", "1.", "0.00"]) expect(balanceAfter("100.00", amount)).toBeNull();
  });
});
