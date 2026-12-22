/** PRC resident ID check: a wrong digit is caught before the form is submitted. */
import { describe, expect, it } from "vitest";

import { isIdNumber } from "./idNumber";

describe("isIdNumber", () => {
  it("accepts numbers whose check character matches, X in either case", () => {
    for (const id of ["110101199001011237", "110101199001010007", "11010519491231002X", "11010519491231002x"]) {
      expect(isIdNumber(id), id).toBe(true);
    }
  });

  it("refuses a wrong check character and a wrong shape", () => {
    for (const id of ["110101199001011238", "110105194912310021", "11010119900101123", "", "X10101199001011237"]) {
      expect(isIdNumber(id), id).toBe(false);
    }
  });
});
