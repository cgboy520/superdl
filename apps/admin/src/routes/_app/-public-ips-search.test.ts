/** URL allow-list of the public IP page: tab, IPv4 address, user id and binding status. */
import { describe, expect, it } from "vitest";

import { publicIpsValidateSearch } from "./public-ips";

describe("public-ips validateSearch", () => {
  it("keeps the records tab, an IPv4 address, a positive user id and a known status; drops anything else", () => {
    expect(
      publicIpsValidateSearch({ tab: "records", address: "203.0.113.7", user_id: "7", status: "released" }),
    ).toEqual({
      tab: "records",
      address: "203.0.113.7",
      user_id: 7,
      status: "released",
    });
    expect(publicIpsValidateSearch({ tab: "x", address: "203.0.113.999", user_id: "-1", status: "gone" })).toEqual({});
  });
});
