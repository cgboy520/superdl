/** Node list cells and the nodes-being-added notice: what is counted as rented, shown as the card model, and listed. */

import { describe, expect, it } from "vitest";

import { shownEnrollments } from "./-EnrollmentsCard";
import { gpuText, isSwitching, mechanismDrift, offlineSince, rentedOf } from "./-nodeFacts";

const NOW = Date.parse("2026-12-08T12:00:00Z");

describe("rentedOf", () => {
  it("counts whole cards on a node without a split layout", () => {
    expect(rentedOf({ gpu_total: 8, gpu_used: 2, mig: null })).toEqual({ used: 2, total: 8, unit: "card" });
  });

  it("counts slices once the split layout is applied: cards would hide how much is sold", () => {
    const mig = { profile: "1g.10gb", wanted_profile: "1g.10gb", slices_total: 56, slices_used: 9, state: "applied" };
    expect(rentedOf({ gpu_total: 8, gpu_used: 3, mig: { ...mig, state: "applied" } })).toEqual({
      used: 9,
      total: 56,
      unit: "slice",
    });
  });

  it("stays on cards while the layout is pending, failed or reports no slices", () => {
    const mig = { profile: null, wanted_profile: "1g.10gb", slices_total: 0, slices_used: 0 };
    for (const state of ["pending", "failed", "mismatch", "disabled"] as const) {
      expect(rentedOf({ gpu_total: 8, gpu_used: 1, mig: { ...mig, state } })?.unit).toBe("card");
    }
    expect(rentedOf({ gpu_total: 8, gpu_used: 1, mig: { ...mig, state: "applied" } })?.unit).toBe("card");
  });

  it("a node without cards has nothing to rent", () => {
    expect(rentedOf({ gpu_total: 0, gpu_used: 0 })).toBeNull();
  });
});

describe("gpuText", () => {
  it("shows the recognised model with the card count", () => {
    expect(gpuText({ gpu_model: "V100-32G", gpu_total: 8 })).toBe("V100-32G × 8");
  });

  it("an unidentified model shows the text the node reported, not the placeholder", () => {
    expect(gpuText({ gpu_model: "GPU", gpu_model_raw: "Tesla-X9", gpu_total: 4 })).toBe("Tesla-X9 × 4");
    expect(gpuText({ gpu_model: "GPU", gpu_model_raw: "", gpu_total: 4 })).toBe("GPU × 4");
  });

  it("no cards, no text", () => {
    expect(gpuText({ gpu_model: "GPU", gpu_total: 0 })).toBeNull();
  });
});

describe("offlineSince", () => {
  it("gives the last sighting of an offline node once it is stale", () => {
    const seen = "2026-12-06T09:12:00Z";
    expect(offlineSince({ status: "Missing", last_seen: seen }, NOW)).toBe(seen);
    expect(offlineSince({ status: "NotReady", last_seen: seen }, NOW)).toBe(seen);
  });

  it("says nothing for a fresh sighting or an online node: the duration would be wrong", () => {
    expect(offlineSince({ status: "NotReady", last_seen: "2026-12-08T11:59:30Z" }, NOW)).toBeUndefined();
    expect(offlineSince({ status: "Ready", last_seen: "2026-12-06T09:12:00Z" }, NOW)).toBeUndefined();
    expect(offlineSince({ status: "Missing", last_seen: "" }, NOW)).toBeUndefined();
  });
});

describe("switch state", () => {
  it("a node is switching until it reports the pinned mechanism", () => {
    expect(isSwitching({ pool_label: "hami", desired_pool: "kata" })).toBe(true);
    expect(isSwitching({ pool_label: "kata", desired_pool: "kata" })).toBe(false);
    expect(isSwitching({ pool_label: "hami", desired_pool: "" })).toBe(false);
  });

  it("drift compares today's suggestion with the pinned mechanism, not the one still being replaced", () => {
    expect(mechanismDrift({ pool_label: "hami", desired_pool: "", expected_pool: "mig" })).toBe(true);
    expect(mechanismDrift({ pool_label: "hami", desired_pool: "", expected_pool: "hami" })).toBe(false);
    expect(mechanismDrift({ pool_label: "hami", desired_pool: "mig", expected_pool: "mig" })).toBe(false);
    expect(mechanismDrift({ pool_label: "", desired_pool: "", expected_pool: "" })).toBe(false);
  });
});

describe("shownEnrollments", () => {
  const row = (status: string, last_report_at: string | null = null, created_at = "2026-12-08T10:00:00Z") => ({
    status,
    last_report_at,
    created_at,
  });

  it("lists enrollments in progress and recent failures, nothing else", () => {
    const rows = [
      row("pending"),
      row("installing"),
      row("rebooting"),
      row("joining"),
      row("failed", "2026-12-07T10:00:00Z"),
      row("expired"),
      row("joined"),
      row("revoked"),
    ];
    expect(shownEnrollments(rows, NOW).map((r) => r.status)).toEqual([
      "pending",
      "installing",
      "rebooting",
      "joining",
      "failed",
    ]);
  });

  it("drops a failure a week after its last report, so the notice does not stay forever", () => {
    expect(shownEnrollments([row("failed", "2026-11-20T10:00:00Z")], NOW)).toEqual([]);
    expect(shownEnrollments([row("failed", null, "2026-11-20T10:00:00Z")], NOW)).toEqual([]);
    expect(shownEnrollments([row("failed", null, "2026-12-05T10:00:00Z")], NOW)).toHaveLength(1);
  });
});
