/** Regression of the service transitional set and the isServiceStatus allow-list. */
import { describe, expect, it } from "vitest";

import {
  instanceEventReasonMap,
  isNodeStatus,
  isServiceStatus,
  isTransientServiceStatus,
  metaOf,
  serviceStatusMap,
  SEVERITY_ORDER,
  severityMap,
} from "./status";

describe("serviceStatusMap", () => {
  it("transitional states are only deploying / stopping / releasing; unready may never become ready and is not transitional", () => {
    const transient = Object.keys(serviceStatusMap).filter(isTransientServiceStatus);
    expect(transient).toEqual(["deploying", "stopping", "releasing"]);
    expect(isTransientServiceStatus("unready")).toBe(false);
  });

  it("isServiceStatus accepts only table values (the ?status= allow-list on the URL relies on it)", () => {
    expect(isServiceStatus("running")).toBe(true);
    expect(isServiceStatus("creating")).toBe(false);
    expect(isServiceStatus("toString")).toBe(false);
    expect(isServiceStatus(1)).toBe(false);
  });
});

describe("nodeStatusMap / severityMap", () => {
  it("isNodeStatus accepts only table values (the /nodes?status= allow-list relies on it)", () => {
    expect(isNodeStatus("Cordoned")).toBe(true);
    expect(isNodeStatus("ready")).toBe(false);
    expect(isNodeStatus(null)).toBe(false);
  });

  it("SEVERITY_ORDER covers exactly the severityMap keys", () => {
    expect([...SEVERITY_ORDER].sort()).toEqual(Object.keys(severityMap).sort());
  });
});

/** Every `reason` the backend writes to instance_events (orchestrator transitions and reconciler, billing and service callers). */
const BACKEND_EVENT_REASONS = [
  "create",
  "pod_ready",
  "schedule_timeout",
  "pod_deleted",
  "pod_lost",
  "pod_unready",
  "node_lost",
  "user_start",
  "user_stop",
  "user_release",
  "restart",
  "failed_recover",
  "released",
  "retention_reclaim",
  "failed_retention_reclaim",
  "subscription_renew",
  "subscription_expired",
  "subscription_freeze",
  "arrears_stop",
  "arrears_freeze",
  "arrears_reclaim",
  "recharge_unfreeze",
  "admin_force_stop",
  "tenant_frozen",
  "preempted",
  "rollout",
  "rollout_retire",
];

describe("instanceEventReasonMap", () => {
  it("every reason the backend writes has copy (a missing one shows as an empty reason in the instance event list)", () => {
    expect(BACKEND_EVENT_REASONS.filter((reason) => !metaOf(instanceEventReasonMap, reason))).toEqual([]);
  });
});
