import { POLL } from "@superdl/ui";
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LogsTab } from "./LogsTab";

const refetch = vi.fn();
vi.mock("../../api/queries", () => ({
  useWorkloadLogs: () => ({ data: { lines: [], truncated: false }, error: null, refetch }),
}));
vi.mock("./LogsPanel", () => ({ LogsPanel: () => null }));

const subject = { kind: "instance", uuid: "i-1" } as const;

describe("LogsTab", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    refetch.mockClear();
  });
  afterEach(() => vi.useRealTimers());

  it("reads once more after the workload stops", () => {
    // Fails when the lines printed just before a stop or a crash never reach an open tab.
    const view = render(<LogsTab subject={subject} live />);
    view.rerender(<LogsTab subject={subject} live={false} />);
    act(() => void vi.advanceTimersByTime(POLL.logs));
    expect(refetch).toHaveBeenCalledTimes(1);
    act(() => void vi.advanceTimersByTime(POLL.logs * 3));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("does not read again for a workload that was already stopped", () => {
    render(<LogsTab subject={subject} live={false} />);
    act(() => void vi.advanceTimersByTime(POLL.logs * 3));
    expect(refetch).not.toHaveBeenCalled();
  });
});
