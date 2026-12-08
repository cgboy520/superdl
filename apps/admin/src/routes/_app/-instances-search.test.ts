/** URL allow-list of the instances route: instance filters and drawer, service filters. */
import { describe, expect, it } from "vitest";

import { links } from "../../lib/links";
import { instancesValidateSearch as validate } from "./instances";

const clean = (search: Record<string, unknown>) => JSON.parse(JSON.stringify(validate(search))) as unknown;
const UUID = "0123456789abcdef0123456789abcdef";

describe("instances validateSearch", () => {
  it("keeps instance search, status, node, user and the open drawer", () => {
    expect(clean({ q: "train", status: "running", node: "gpu-a3-01", user_id: "7", instance: UUID })).toEqual({
      q: "train",
      status: "running",
      node: "gpu-a3-01",
      user_id: 7,
      instance: UUID,
    });
  });

  it("accepts what links.instance sends: the uuid as search and as the open drawer", () => {
    expect(clean(links.instance(UUID).search ?? {})).toEqual({ q: UUID, instance: UUID });
  });

  it("drops an unknown status, a malformed uuid, a non-positive user id and unknown parameters", () => {
    expect(clean({ status: "bogus", instance: "abc", user_id: "0", node: " ", foo: "bar" })).toEqual({});
    expect(clean({ user_id: "abc" })).toEqual({});
  });

  it("services tab: search, user and released=1 are kept; other tab and released values are dropped", () => {
    expect(clean({ tab: "services", sq: "svc-ab", suser: "7", released: "1" })).toEqual({
      tab: "services",
      sq: "svc-ab",
      suser: 7,
      released: "1",
    });
    expect(clean({ tab: "instances", sq: "  ", suser: "-1", released: "yes" })).toEqual({});
  });
});
