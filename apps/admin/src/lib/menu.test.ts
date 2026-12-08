/** Menu key set and role visibility matrix. */
import { describe, expect, it } from "vitest";

import { MENU, MENU_GROUP_ORDER, MENU_ROLES, canSeeMenu } from "./menu";

describe("menu single source of truth", () => {
  it("MENU and MENU_ROLES have the same key set (nothing unregistered / left over)", () => {
    const menuKeys = MENU.map((m) => m.key).sort();
    const roleKeys = Object.keys(MENU_ROLES).sort();
    expect(menuKeys).toEqual(roleKeys);
  });

  it("every item sits in a rendered group", () => {
    expect(MENU.filter((m) => !MENU_GROUP_ORDER.includes(m.group))).toEqual([]);
  });

  it("finance sees no node pages; status, alerts and logs are open to every role", () => {
    expect(canSeeMenu("/nodes", "finance")).toBe(false);
    expect(canSeeMenu("/images", "finance")).toBe(false);
    expect(canSeeMenu("/finance", "ops")).toBe(false);
    for (const role of ["admin", "ops", "finance", "readonly"]) {
      expect(canSeeMenu("/status", role)).toBe(true);
      expect(canSeeMenu("/alerts", role)).toBe(true);
      expect(canSeeMenu("/logs", role)).toBe(true);
    }
  });
});
