/** Port editor rows → request body, and the poll condition: a wrong row sends ports the API refuses, and a wrong condition leaves a new port without its outside address until a reload. */
import { describe, expect, it } from "vitest";

import { mappedPortsOf, portsPending } from "./PortMappingCard";

describe("mappedPortsOf", () => {
  it("returns the rows in order, and an empty list when every port was removed", () => {
    expect(mappedPortsOf([8080, 6006, 65535])).toEqual([8080, 6006, 65535]);
    expect(mappedPortsOf([])).toEqual([]);
  });

  it("refuses an unfilled, out-of-range or repeated port and the SSH port", () => {
    expect(mappedPortsOf([null])).toBeNull();
    expect(mappedPortsOf([0])).toBeNull();
    expect(mappedPortsOf([65536])).toBeNull();
    expect(mappedPortsOf([80.5])).toBeNull();
    expect(mappedPortsOf([8080, 8080])).toBeNull();
    expect(mappedPortsOf([22])).toBeNull();
  });
});

describe("portsPending", () => {
  it("is true until every mapped port has an outside port", () => {
    expect(portsPending({ ports: [8080], node_ports: { "22": 30001 } })).toBe(true);
    expect(portsPending({ ports: [8080], node_ports: { "22": 30001, "8080": 30002 } })).toBe(false);
    expect(portsPending({ ports: [], node_ports: {} })).toBe(false);
    expect(portsPending({})).toBe(false);
  });
});
