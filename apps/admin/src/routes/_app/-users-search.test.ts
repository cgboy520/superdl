/** URL allow-list of the users route: tabs, user search and drawer, deletion and organization filters. */
import { describe, expect, it } from "vitest";

import { links } from "../../lib/links";
import { usersValidateSearch as validate } from "./users";

const clean = (search: Record<string, unknown>) => JSON.parse(JSON.stringify(validate(search))) as unknown;

describe("users validateSearch", () => {
  it("keeps valid tab, search, status, order and drawer values", () => {
    expect(clean({ tab: "deletions", q: "13800001111", tstatus: "frozen", order: "asc", dtab: "billing" })).toEqual({
      tab: "deletions",
      q: "13800001111",
      tstatus: "frozen",
      order: "asc",
      dtab: "billing",
    });
    expect(clean({ dtab: "instances" })).toEqual({ dtab: "instances" });
    expect(clean({ dtab: "services" })).toEqual({ dtab: "services" });
  });

  it("drops the default tab values, unknown tabs, blank search and unknown parameters", () => {
    expect(clean({ tab: "users", dtab: "profile" })).toEqual({});
    expect(clean({ tab: "instances", q: "", dtab: "events", tstatus: "deleted", order: "desc", foo: "bar" })).toEqual(
      {},
    );
  });

  it("accepts what links.user sends: the id as search and as the open drawer", () => {
    expect(clean(links.user(7).search ?? {})).toEqual({ q: "7", tenant: 7 });
    expect(clean({ tenant: "0" })).toEqual({});
    expect(clean({ tenant: "abc" })).toEqual({});
  });

  it("deletion filter follows the deletion status list", () => {
    expect(clean({ dstatus: "pending" })).toEqual({ dstatus: "pending" });
    expect(clean({ dstatus: "bogus" })).toEqual({});
  });

  it("organizations tab: search kept when non-empty, status is active or dissolved, the drawer id is a 32-hex uuid", () => {
    const org = "0123456789abcdef0123456789abcdef";
    expect(clean({ tab: "orgs", oq: "acme", ostatus: "dissolved", org })).toEqual({
      tab: "orgs",
      oq: "acme",
      ostatus: "dissolved",
      org,
    });
    expect(clean({ ostatus: "deleted", org: "nope", oq: "" })).toEqual({});
  });
});
