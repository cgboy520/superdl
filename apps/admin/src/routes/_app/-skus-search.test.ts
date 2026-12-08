/** URL round trip of the specs route: type, sale status and search filters. */
import { describe, expect, it } from "vitest";

import { skusValidateSearch } from "./skus";

describe("skus validateSearch", () => {
  it("valid values are kept as-is: the three types, status on / off, any search text", () => {
    expect(skusValidateSearch({ tier: "shared", status: "off", q: "V100" })).toEqual({
      tier: "shared",
      status: "off",
      q: "V100",
    });
    expect(skusValidateSearch({ tier: "dedicated" })).toEqual({ tier: "dedicated" });
    expect(skusValidateSearch({ tier: "cpu", status: "on" })).toEqual({ tier: "cpu", status: "on" });
  });

  it("anything else is stripped: mechanism names as a type, other status values, blanks, unknown parameters", () => {
    expect(skusValidateSearch({ tier: "shared_hami", status: "all", q: "  ", model: "V100", foo: "bar" })).toEqual({});
    expect(skusValidateSearch({ tier: "kata", status: 1, q: 7 })).toEqual({});
  });
});
