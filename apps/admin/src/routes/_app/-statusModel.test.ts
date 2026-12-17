import { describe, expect, it } from "vitest";

import type { HealthCheck, OutboxType } from "../../api";
import {
  busyTypes,
  checkAction,
  journeyHeadline,
  listedChecks,
  mainCause,
  processCounts,
  processQueue,
} from "./-statusModel";

const check = (key: string, state: HealthCheck["state"], causes: HealthCheck["causes"] = []): HealthCheck => ({
  key,
  state,
  causes,
  since: "2026-01-01T00:00:00Z",
  observed_at: "2026-01-01T00:00:00Z",
  source: "db",
});

const queue = (type: string, component: string, over: Partial<OutboxType> = {}): OutboxType => ({
  type,
  component,
  pending: 0,
  running: 0,
  retrying: 0,
  dead: 0,
  oldest_pending_age_seconds: 0,
  state: "ok",
  ...over,
});

describe("journey lines", () => {
  it("lists only checks that need a look, the unavailable one first", () => {
    const listed = listedChecks([
      check("sell.dedicated", "ok"),
      check("sell.shared", "degraded"),
      check("config.create", "down"),
      check("sell.cpu", "disabled"),
      check("ports.ssh", "unknown"),
    ]);
    expect(listed.map((c) => c.key)).toEqual(["config.create", "sell.shared", "ports.ssh"]);
  });

  it("headline is the main cause of the worst check plus the count of the other lines", () => {
    const headline = journeyHeadline({
      checks: [
        check("sell.shared", "degraded", [{ code: "sell.nodes_offline", level: "degraded" }]),
        check("config.create", "down", [
          { code: "config.captcha_off", level: "info" },
          { code: "config.registry_secret", level: "down" },
        ]),
      ],
    });
    expect(headline).toEqual({ cause: { code: "config.registry_secret", level: "down" }, more: 1 });
    expect(journeyHeadline({ checks: [check("sell.dedicated", "ok")] })).toEqual({ cause: null, more: 0 });
  });

  it("a check with only side notes still shows one", () => {
    expect(mainCause(check("x", "ok", [{ code: "config.captcha_off", level: "info" }]))?.code).toBe(
      "config.captcha_off",
    );
    expect(mainCause(check("x", "ok"))).toBeNull();
  });
});

describe("where a check is handled", () => {
  it("settings group, node type and spec type carry their filter", () => {
    expect(checkAction({ kind: "platform_config", id: "payment_alipay" })).toEqual({
      kind: "link",
      label: "settings",
      link: { to: "/settings", search: { s: "payment" } },
    });
    expect(checkAction({ kind: "nodes", id: "shared" })).toMatchObject({
      label: "nodes",
      link: { to: "/nodes", search: { tier: "shared" } },
    });
    expect(checkAction({ kind: "skus", id: "dedicated" })).toMatchObject({
      label: "skus",
      link: { to: "/skus", search: { tier: "dedicated" } },
    });
  });

  it("process and queue checks stay on the page; unknown kinds get no link", () => {
    expect(checkAction({ kind: "workers" })).toMatchObject({ kind: "anchor", label: "background" });
    expect(checkAction({ kind: "queue", id: "instance.converge" })).toMatchObject({ kind: "anchor" });
    expect(checkAction({ kind: "mystery", id: "1" })).toBeNull();
    expect(checkAction(null)).toBeNull();
  });
});

describe("background tasks", () => {
  it("counts reporting processes from the worker checks only", () => {
    expect(
      processCounts([
        check("worker.core", "ok"),
        check("worker.prewarm", "down"),
        check("queue.instance.converge", "ok"),
      ]),
    ).toEqual({ alive: 1, total: 2 });
  });

  it("a process's queue is the sum and the longest wait of its own task types", () => {
    const types = [
      queue("instance.converge", "tenant-mgr", { pending: 2, oldest_pending_age_seconds: 40 }),
      queue("instance.disk_cleanup", "tenant-mgr", { pending: 1, oldest_pending_age_seconds: 90 }),
      queue("image.prewarm", "prewarm", { pending: 7, oldest_pending_age_seconds: 5 }),
    ];
    expect(processQueue("tenant-mgr", types)).toEqual({ pending: 3, oldest: 90 });
    expect(processQueue("core", types)).toEqual({ pending: 0, oldest: 0 });
  });

  it("the queue table shows only types with tasks, failed ones first", () => {
    const rows = busyTypes([
      queue("a", "core"),
      queue("b", "core", { pending: 1 }),
      queue("c", "core", { dead: 1, state: "dead" }),
      queue("d", "core", { pending: 9, state: "stuck" }),
    ]);
    expect(rows.map((r) => r.type)).toEqual(["c", "d", "b"]);
  });
});
