/** Account settings: tab allow-list. */
import { describe, expect, it } from "vitest";

import { settingsValidateSearch } from "./_console.settings";

describe("settingsValidateSearch", () => {
  it("the four valid tabs are kept; unknown values and non-strings are stripped (the page defaults to ssh)", () => {
    for (const tab of ["ssh", "notify", "realname", "account"]) {
      expect(settingsValidateSearch({ tab })).toEqual({ tab });
    }
    expect(settingsValidateSearch({ tab: "billing" })).toEqual({});
    expect(settingsValidateSearch({ tab: 3 })).toEqual({});
    expect(settingsValidateSearch({})).toEqual({});
  });
});
