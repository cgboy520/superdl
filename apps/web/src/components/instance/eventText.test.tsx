/** Event wording: every timeline line is a plain sentence; billing notes follow the edges around running and never appear on prepaid instances. */
import type { InstanceEventOut } from "@superdl/api-client";
import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { eventBilling, useEventText } from "./eventText";

function ev(from_status: string | null, to_status: string, reason: string): InstanceEventOut {
  return {
    id: 1,
    from_status,
    to_status,
    reason,
    actor: "system",
    event_metadata: null,
    created_at: "2026-12-08T09:29:00Z",
  };
}

function text(e: InstanceEventOut, metered = true): string {
  const { result } = renderHook(() => useEventText());
  return result.current(e, metered);
}

describe("eventBilling", () => {
  it("billing starts when the instance enters running and stops when it leaves it", () => {
    expect(eventBilling(ev("creating", "running", "pod_ready"), true)).toBe("start");
    expect(eventBilling(ev("running", "stopping", "user_stop"), true)).toBe("stop");
    expect(eventBilling(ev("stopping", "stopped", "pod_deleted"), true)).toBeNull();
    expect(eventBilling(ev(null, "creating", "create"), true)).toBeNull();
  });

  it("a prepaid instance has no billing edges (a note there would promise per-second charges it never gets)", () => {
    expect(eventBilling(ev("creating", "running", "pod_ready"), false)).toBeNull();
    expect(eventBilling(ev("running", "stopping", "user_stop"), false)).toBeNull();
  });
});

describe("useEventText", () => {
  it("creation and first run read as plain sentences, with the billing note on the running edge", () => {
    expect(text(ev(null, "creating", "create"))).toBe("创建"); // cjk-ok
    expect(text(ev("creating", "running", "pod_ready"))).toBe("开始运行(开始计费)"); // cjk-ok
  });

  it("a stop the user did not ask for names its cause and still marks the end of billing", () => {
    expect(text(ev("running", "stopping", "user_stop"))).toBe("关机(停止计费)"); // cjk-ok
    expect(text(ev("running", "stopping", "arrears_stop"))).toBe("关机 · 余额不足(停止计费)"); // cjk-ok
    expect(text(ev("running", "stopping", "preempted"))).toBe("关机 · 竞价回收(停止计费)"); // cjk-ok
  });

  it("a restart the platform made for a released public IP says so instead of reading as the owner's own restart", () => {
    const e = { ...ev("running", "stopping", "restart"), event_metadata: { cause: "public_ip_released" } };
    expect(text(e)).toBe("关机 · 公网 IP 已收回(停止计费)"); // cjk-ok
    expect(text(ev("running", "stopping", "restart"))).toBe("关机 · 重启(停止计费)"); // cjk-ok
  });

  it("a creation that timed out says so without scheduler wording", () => {
    expect(text(ev("creating", "failed", "schedule_timeout"))).toBe("失败 · 资源准备超时"); // cjk-ok
  });

  it("a running instance that dies says why in plain words and marks the end of billing", () => {
    expect(text(ev("running", "failed", "pod_lost"))).toBe("失败 · 异常退出(停止计费)"); // cjk-ok
    expect(text(ev("running", "failed", "node_lost"))).toBe("失败 · 主机故障(停止计费)"); // cjk-ok
  });

  it("an unknown reason or status never leaks a raw reason key: the status alone is shown", () => {
    expect(text(ev("running", "stopping", "mystery_reason"))).toBe("关机(停止计费)"); // cjk-ok
    expect(text(ev("stopped", "archived", "whatever"))).toBe("archived");
  });

  it("prepaid instances get the same sentences without billing notes", () => {
    expect(text(ev("creating", "running", "pod_ready"), false)).toBe("开始运行"); // cjk-ok
    expect(text(ev("running", "stopping", "subscription_expired"), false)).toBe("关机 · 包周期到期"); // cjk-ok
  });
});
