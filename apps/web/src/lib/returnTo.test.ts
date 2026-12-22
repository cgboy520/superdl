/** Return addresses: a link must never lead off the site after a sign-in, verification or payment. */
import { describe, expect, it } from "vitest";

import { inSitePath, withDraft } from "./returnTo";

describe("inSitePath", () => {
  it("keeps path, query and fragment of this site", () => {
    expect(inSitePath("/billing?next=%2Fmarket#x")).toBe("/billing?next=%2Fmarket#x");
    expect(inSitePath(`${window.location.origin}/market`)).toBe("/market");
  });

  it.each([
    "https://evil.test/a",
    "//evil.test/a",
    "/\\evil.test",
    "javascript:alert(1)",
    "/.//evil.test",
    "",
    5,
    null,
  ])("refuses %j", (raw) => {
    expect(inSitePath(raw)).toBeUndefined();
  });
});

describe("withDraft", () => {
  it("marks the address once and keeps the chosen spec", () => {
    const once = withDraft("/market/create/3?gpus=2");
    expect(once).toBe("/market/create/3?gpus=2&draft=true");
    expect(withDraft(once)).toBe(once);
  });
});
