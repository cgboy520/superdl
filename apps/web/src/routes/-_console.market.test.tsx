/** URL round trip of the market page filters. */
import { describe, expect, it } from "vitest";

import { marketValidateSearch } from "./_console.market";

describe("market validateSearch", () => {
  it("keeps the three filters when valid: a shared or bookmarked filter link opens the same list", () => {
    expect(marketValidateSearch({ kind: "cpu", type: "shared", model: "H100" })).toEqual({
      kind: "cpu",
      type: "shared",
      model: "H100",
    });
    expect(marketValidateSearch({ type: "dedicated" })).toEqual({ type: "dedicated" });
  });

  it("strips defaults and invalid values: kind=gpu, an unknown type and an empty model stay out of the URL", () => {
    expect(marketValidateSearch({ kind: "gpu", type: "cpu", model: "" })).toEqual({});
    expect(marketValidateSearch({ kind: "tpu", type: "shared_hami", model: 4090 })).toEqual({});
  });

  it("drops parameters the page no longer reads: a stale link cannot smuggle a selection or a purchase quantity", () => {
    expect(marketValidateSearch({ sku: "42", qty: "4", mode: "spot", count: "3", tier: "dedicated" })).toEqual({});
  });
});
