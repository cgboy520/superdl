/** Port editor rows → request body: a wrong row here sends ports the API refuses, or silently drops one. */
import { describe, expect, it } from "vitest";

import { portsOf } from "./PublicIpCard";

describe("portsOf", () => {
  it("returns the rows in order when every port is valid and distinct", () => {
    expect(
      portsOf([
        { protocol: "TCP", port: 22 },
        { protocol: "UDP", port: 22 },
        { protocol: "TCP", port: 65535 },
      ]),
    ).toEqual([
      { protocol: "TCP", port: 22 },
      { protocol: "UDP", port: 22 },
      { protocol: "TCP", port: 65535 },
    ]);
  });

  it("refuses an empty list, an unfilled or out-of-range port, and a repeated protocol and port", () => {
    expect(portsOf([])).toBeNull();
    expect(portsOf([{ protocol: "TCP", port: null }])).toBeNull();
    expect(portsOf([{ protocol: "TCP", port: 0 }])).toBeNull();
    expect(portsOf([{ protocol: "TCP", port: 65536 }])).toBeNull();
    expect(portsOf([{ protocol: "TCP", port: 22.5 }])).toBeNull();
    expect(
      portsOf([
        { protocol: "TCP", port: 22 },
        { protocol: "TCP", port: 22 },
      ]),
    ).toBeNull();
  });
});
