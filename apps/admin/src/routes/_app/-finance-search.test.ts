/** URL parsing of the finance route: reconciliation day, tab, adjustment and missed-period filters. */
import { describe, expect, it } from "vitest";

import { Route } from "./finance";

const validate = Route.options.validateSearch as (search: Record<string, unknown>) => Record<string, unknown>;

describe("finance validateSearch", () => {
  it("g_kind follows the kind allow-list, g_open accepts only 0 (the unresolved-only default stays out of the URL)", () => {
    expect(validate({ tab: "gaps", g_kind: "daily_disk", g_open: "0" })).toEqual({
      tab: "gaps",
      g_kind: "daily_disk",
      g_open: "0",
    });
    expect(validate({ g_kind: "weekly", g_open: "1" })).toEqual({});
  });

  it("the reconciliation day accepts only YYYY-MM-DD", () => {
    expect(validate({ day: "2026-09-13" })).toEqual({ day: "2026-09-13" });
    expect(validate({ day: "2026-9-13" })).toEqual({});
  });

  it("only the six finance tabs are valid: anything else falls back to orders", () => {
    expect(validate({ tab: "audit" })).toEqual({});
    expect(validate({ tab: "anomalies" })).toEqual({ tab: "anomalies" });
    expect(validate({ tab: "gaps" })).toEqual({ tab: "gaps" });
  });

  it("adjustments filter by user and day only: a status filter in an old link is dropped", () => {
    expect(validate({ tab: "adjustments", a_status: "pending", a_uid: "12", a_day: "2026-09-13" })).toEqual({
      tab: "adjustments",
      a_uid: 12,
      a_day: "2026-09-13",
    });
    expect(validate({ a_uid: "0x1f", a_day: "yesterday" })).toEqual({});
  });

  it("invoice filters: status and kind follow their allow-lists, q is trimmed text, the user is a positive id", () => {
    expect(validate({ tab: "invoices", i_status: "reversing", i_kind: "special", i_q: " I2026 ", i_uid: "7" })).toEqual(
      {
        tab: "invoices",
        i_status: "reversing",
        i_kind: "special",
        i_q: "I2026",
        i_uid: 7,
      },
    );
    expect(validate({ i_status: "submitted", i_kind: "paper", i_q: "  ", i_uid: "0", i_period: "2026-08" })).toEqual(
      {},
    );
  });

  it("orders switch to purchases only by o_view=purchases, with their own filters", () => {
    expect(
      validate({ o_view: "purchases", p_kind: "instance_renew", p_no: "P1", p_uid: 3, p_day: "2026-12-18" }),
    ).toEqual({
      o_view: "purchases",
      p_kind: "instance_renew",
      p_no: "P1",
      p_uid: 3,
      p_day: "2026-12-18",
    });
    expect(validate({ o_view: "topups", p_kind: "refund", p_day: "today" })).toEqual({});
  });
});
