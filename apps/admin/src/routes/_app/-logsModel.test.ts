import { describe, expect, it } from "vitest";

import {
  detailView,
  effectiveWindow,
  logsValidateSearch,
  parseTarget,
  recordFilters,
  recordView,
  targetText,
  windowSince,
} from "./-logsModel";

describe("logs URL", () => {
  it("defaults are left out of the URL and unknown values are dropped", () => {
    expect(
      logsValidateSearch({
        tab: "operations",
        source: "api",
        window: "1h",
        view: "nope",
        level: "fatal",
        result: "500",
        since: "yesterday",
      }),
    ).toEqual({});
  });

  it("keeps what links from other pages send", () => {
    expect(logsValidateSearch({ request_id: "req-1", actor: "ops-user" })).toMatchObject({
      request_id: "req-1",
      actor: "ops-user",
    });
    expect(logsValidateSearch({ tab: "runtime", source: "worker", request_id: "req-1" })).toMatchObject({
      tab: "runtime",
      source: "worker",
      request_id: "req-1",
    });
  });

  it("a request id searches every category unless a view is chosen", () => {
    expect(recordView({})).toBe("operator");
    expect(recordView({ request_id: "req-1" })).toBe("all");
    expect(recordView({ request_id: "req-1", view: "tenant" })).toBe("tenant");
    expect(recordView({ user: 7 })).toBe("all");
    expect(logsValidateSearch({ user: "7" }).user).toBe(7);
    expect(logsValidateSearch({ user: "x" }).user).toBeUndefined();
  });
});

describe("record detail", () => {
  it("splits reason, before / after pairs and the remaining facts", () => {
    const view = detailView({
      reason: "abuse",
      before: { status: "active", note: null },
      after: { status: "frozen", limit: 3 },
      amount: "12.00",
      empty: "",
    });
    expect(view.reason).toBe("abuse");
    expect(view.changes).toEqual([
      { key: "status", before: "active", after: "frozen" },
      { key: "note", before: "", after: "" },
      { key: "limit", before: "", after: "3" },
    ]);
    expect(view.facts).toEqual([{ key: "amount", value: "12.00" }]);
  });

  it("an empty detail shows nothing", () => {
    expect(detailView(null)).toEqual({ reason: null, changes: [], facts: [] });
  });

  it("targets split into kind and id", () => {
    expect(parseTarget("user:12")).toEqual({ kind: "user", id: "12" });
    expect(parseTarget("instance:ab:cd")).toEqual({ kind: "instance", id: "ab:cd" });
    expect(parseTarget("plain")).toEqual({ kind: null, id: "plain" });
    expect(parseTarget(null)).toBeNull();
  });

  it("a target reads its kind in words; one that is only a kind shows the label instead of the code", () => {
    const labels: Record<string, string> = {
      user: "User",
      policies: "Billing & quotas",
      "test-sms": "Test text message",
    };
    const kindLabel = (kind: string) => labels[kind] ?? null;
    expect(targetText({ kind: "user", id: "12" }, kindLabel)).toBe("User 12");
    expect(targetText({ kind: "test-sms", id: "138****0000" }, kindLabel)).toBe("Test text message 138****0000");
    expect(targetText({ kind: null, id: "policies" }, kindLabel)).toBe("Billing & quotas");
    expect(targetText({ kind: "vendor", id: "7" }, kindLabel)).toBe("vendor 7");
    expect(targetText({ kind: null, id: "plain" }, kindLabel)).toBe("plain");
  });

  it("an id that repeats the operation is dropped, an id that is a code is worded", () => {
    const labels: Record<string, string> = {
      audit: "Operation records",
      cluster: "Cluster",
      alert_rule: "Alert",
      legal: "Legal document",
    };
    const kindLabel = (kind: string) => labels[kind] ?? null;
    const idLabel = (kind: string, id: string) => (kind === "alert_rule" && id === "ApiDown" ? "API is down" : null);
    expect(targetText({ kind: "audit", id: "export" }, kindLabel, idLabel)).toBe("Operation records");
    expect(targetText({ kind: "cluster", id: "test-connection" }, kindLabel, idLabel)).toBe("Cluster");
    expect(targetText({ kind: "alert_rule", id: "ApiDown" }, kindLabel, idLabel)).toBe("Alert API is down");
    expect(targetText({ kind: "alert_rule", id: "Custom" }, kindLabel, idLabel)).toBe("Alert Custom");
    expect(targetText({ kind: "legal", id: "terms:zh-CN" }, kindLabel)).toBe("Legal document terms:zh-CN");
  });
});

describe("runtime log window", () => {
  it("the start is the window back from the moment of the query", () => {
    expect(windowSince("15m", Date.parse("2026-01-01T01:00:00Z"))).toBe("2026-01-01T00:45:00.000Z");
  });

  it("seven days is only searched with a request id", () => {
    expect(effectiveWindow(undefined, undefined)).toBe("1h");
    expect(effectiveWindow("7d", undefined)).toBe("24h");
    expect(effectiveWindow("7d", "req-1")).toBe("7d");
  });
});

describe("record filters", () => {
  it("a view asks for its category; one user's records ask by actor in every category", () => {
    expect(recordFilters({})).toMatchObject({ category: ["operator"] });
    expect(recordFilters({ view: "auth", result: "failed", action: "admin_login" })).toMatchObject({
      category: ["auth"],
      result: "failed",
      action_key: "admin_login",
    });
    const user = recordFilters({ user: 7 });
    expect(user).toMatchObject({ actor_type: "user", actor_id: "7" });
    expect(user.category).toBeUndefined();
    expect(recordFilters({ request_id: "req-1" }).category).toBeUndefined();
  });
});
