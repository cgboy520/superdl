/** PRC resident ID check: a wrong digit is caught before the form is submitted. */
import { describe, expect, it } from "vitest";

import { isIdNumber, isOldEnough } from "./idNumber";

describe("isIdNumber", () => {
  it("accepts numbers whose check character matches, X in either case", () => {
    for (const id of ["110101199001011237", "110101199001010007", "11010519491231002X", "11010519491231002x"]) {
      expect(isIdNumber(id), id).toBe(true);
    }
  });

  it("refuses a wrong check character, a wrong shape and an impossible birth date", () => {
    for (const id of [
      "110101199001011238",
      "110105194912310021",
      "11010119900101123",
      "",
      "X10101199001011237",
      "110101199013010004",
    ]) {
      expect(isIdNumber(id), id).toBe(false);
    }
  });
});

describe("isOldEnough", () => {
  it("opens on the 14th birthday, not the day before", () => {
    const born20121225 = "110101201212250019";
    expect(isOldEnough(born20121225, new Date(2026, 11, 24, 23, 59))).toBe(false);
    expect(isOldEnough(born20121225, new Date(2026, 11, 25))).toBe(true);
  });
});
