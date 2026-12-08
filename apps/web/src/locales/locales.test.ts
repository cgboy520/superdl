/** Locale directory guard: equal zh/en key sets, non-empty values, matching {{placeholders}} (assertion in packages/ui); zh-CN values stay short. */
import { assertLocaleParity } from "@superdl/ui/localeParity";
import { expect, it } from "vitest";

import enUS from "./en-US/web.json";
import zhCN from "./zh-CN/web.json";

/** A zh-CN value may hold this many Han characters; longer explanations belong in a help article. */
const MAX_HAN = 40;

/** Keys allowed past MAX_HAN, one by one; keep it under eight. `org.disclosure.never` is the consent text a member accepts and names every item in full. */
const LONG_VALUE_ALLOW: readonly string[] = ["org.disclosure.never"];

function flatten(node: object, prefix = ""): [string, string][] {
  return Object.entries(node).flatMap(([k, v]: [string, unknown]) => {
    const key = prefix ? `${prefix}.${k}` : k;
    if (typeof v === "string") return [[key, v] satisfies [string, string]];
    return v && typeof v === "object" ? flatten(v, key) : [];
  });
}

it("web catalogue: zh and en agree on keys, non-empty values and placeholders", () => {
  assertLocaleParity(zhCN, enUS);
});

it(`web catalogue: no zh-CN value is longer than ${MAX_HAN} Han characters`, () => {
  const long = flatten(zhCN)
    .map(([key, value]) => ({ key, han: (value.match(/[一-鿿]/g) ?? []).length }))
    .filter((e) => e.han > MAX_HAN && !LONG_VALUE_ALLOW.includes(e.key))
    .map((e) => `${e.key} (${e.han})`);
  expect(long, "shorten the copy or move the explanation into a help article").toEqual([]);
});

it("the long-value allow-list names only keys that exist and still need it", () => {
  const han = new Map(flatten(zhCN).map(([key, value]) => [key, (value.match(/[一-鿿]/g) ?? []).length]));
  expect(LONG_VALUE_ALLOW.filter((key) => (han.get(key) ?? 0) <= MAX_HAN)).toEqual([]);
  expect(LONG_VALUE_ALLOW.length).toBeLessThanOrEqual(8);
});
