import { describe, expect, it } from "vitest";

import { alertDurationSeconds, alertsValidateSearch } from "./alerts";

describe("alerts search", () => {
  it("the open view is the default and stays out of the URL", () => {
    expect(alertsValidateSearch({})).toEqual({});
    expect(alertsValidateSearch({ view: "open" })).toEqual({});
    expect(alertsValidateSearch({ view: "resolved" })).toEqual({ view: "resolved" });
    expect(alertsValidateSearch({ view: "all", severity: "critical", rule: "NodeDown" })).toEqual({
      view: "all",
      severity: "critical",
      rule: "NodeDown",
    });
  });

  it("values outside the lists and unknown parameters never land", () => {
    expect(alertsValidateSearch({ view: "firing", severity: "info", rule: "", acked: "unacked", type: "x" })).toEqual(
      {},
    );
    expect(alertsValidateSearch({ rule: 7 })).toEqual({});
  });
});

describe("alert duration", () => {
  it("a resolved alert lasted from its last firing to its recovery; a firing one has no duration", () => {
    const base = { last_fired_at: "2026-01-01T00:00:00Z", resolved_at: "2026-01-01T00:10:00Z" };
    expect(alertDurationSeconds(base)).toBe(600);
    expect(alertDurationSeconds({ ...base, resolved_at: null })).toBeNull();
  });
});
