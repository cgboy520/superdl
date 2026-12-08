import { describe, expect, it } from "vitest";

import { environmentOf } from "./environment";

describe("environment badge", () => {
  it("follows what the deployment reports; nothing is shown until it has answered", () => {
    expect(environmentOf("prod")).toBe("prod");
    expect(environmentOf("dev")).toBe("nonprod");
    expect(environmentOf("test")).toBe("nonprod");
    expect(environmentOf(undefined)).toBeNull();
  });
});
