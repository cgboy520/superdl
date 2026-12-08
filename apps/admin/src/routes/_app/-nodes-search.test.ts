/** Node route deep link and the q / tier / status filter allow-lists. */
import { describe, expect, it } from "vitest";

import { links } from "../../lib/links";
import { Route } from "./nodes";

const validate = Route.options.validateSearch as (search: Record<string, unknown>) => Record<string, unknown>;

describe("nodes validateSearch", () => {
  it("node and q are kept when non-empty; tier and status follow their allow-lists", () => {
    expect(validate({ node: "gpu-a3-01", q: "gpu", tier: "shared", status: "Cordoned" })).toEqual({
      node: "gpu-a3-01",
      q: "gpu",
      tier: "shared",
      status: "Cordoned",
    });
  });

  it("blanks, unknown types and statuses are stripped, unknown parameters never land", () => {
    expect(validate({ node: "", q: "  ", tier: "hami", status: "Broken", pool: "kata", foo: "bar" })).toEqual({});
  });

  it("accepts what other pages link with: a broken link would open the list unfiltered", () => {
    expect(validate(links.node("gpu-a3-01").search ?? {})).toEqual({ node: "gpu-a3-01" });
    expect(validate(links.nodes({ tier: "dedicated", status: "NotReady" }).search ?? {})).toEqual({
      tier: "dedicated",
      status: "NotReady",
    });
  });
});
