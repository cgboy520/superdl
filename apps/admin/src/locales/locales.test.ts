/** Admin console copy: zh/en key sets, non-empty values and placeholder parity; zh-CN values stay short. */
import { assertLocaleParity } from "@superdl/ui/localeParity";
import { expect, it } from "vitest";

import enUS from "./en-US/admin.json";
import opsEn from "./en-US/ops.json";
import zhCN from "./zh-CN/admin.json";
import opsZh from "./zh-CN/ops.json";

/** A zh-CN value may hold this many Han characters; longer explanations belong in a help article. */
const MAX_HAN = 40;

/** Keys allowed past MAX_HAN, one by one; keep it under ten. */
const LONG_VALUE_ALLOW: readonly string[] = [];

function flatten(node: object, prefix = ""): [string, string][] {
  return Object.entries(node).flatMap(([k, v]: [string, unknown]) => {
    const key = prefix ? `${prefix}.${k}` : k;
    if (typeof v === "string") return [[key, v] satisfies [string, string]];
    return v && typeof v === "object" ? flatten(v, key) : [];
  });
}

function hanCounts(...catalogues: [string, object][]): [string, number][] {
  return catalogues.flatMap(([name, catalogue]) =>
    flatten(catalogue).map(
      ([key, value]) => [`${name}:${key}`, (value.match(/[一-鿿]/g) ?? []).length] as [string, number],
    ),
  );
}

it("admin namespace zh/en parity (key set, non-empty values, placeholders)", () => {
  assertLocaleParity(zhCN, enUS, {
    allowCjkInEn: ["settings.field.icp_number", "settings.field.police_record_number"],
  });
});

it("ops namespace zh/en parity (codes of audit actions, alerts, causes, checks, tasks and jobs)", () => {
  assertLocaleParity(opsZh, opsEn);
});

it(`no zh-CN value of the admin or ops namespace is longer than ${MAX_HAN} Han characters`, () => {
  const long = hanCounts(["admin", zhCN], ["ops", opsZh])
    .filter(([key, han]) => han > MAX_HAN && !LONG_VALUE_ALLOW.includes(key))
    .map(([key, han]) => `${key} (${han})`);
  expect(long, "shorten the copy or move the explanation into a help article").toEqual([]);
});

it("the long-value allow-list names only keys that exist and still need it", () => {
  const han = new Map(hanCounts(["admin", zhCN], ["ops", opsZh]));
  expect(LONG_VALUE_ALLOW.filter((key) => (han.get(key) ?? 0) <= MAX_HAN)).toEqual([]);
  expect(LONG_VALUE_ALLOW.length).toBeLessThanOrEqual(10);
});
