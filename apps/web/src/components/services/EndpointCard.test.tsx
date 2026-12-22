/** Endpoint card: the single status banner and its actions. */
import type { ServiceOut } from "@superdl/api-client";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { EndpointCard } from "./EndpointCard";

vi.mock("@tanstack/react-router", () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
  useLocation: () => "/services/svc-1",
  useRouter: () => ({ history: { push: vi.fn() } }),
}));

function renderCard(status: string, onShowLogs = vi.fn(), onShowEvents = vi.fn()) {
  const service = {
    slug: "svc-1",
    name: "qwen",
    status,
    url: "https://svc-1.svc.superdl.local",
    require_api_key: true,
    ready: status === "running",
  } as ServiceOut;
  render(
    <App>
      <EndpointCard service={service} onShowLogs={onShowLogs} onShowEvents={onShowEvents} />
    </App>,
  );
  return { onShowLogs, onShowEvents };
}

describe("EndpointCard", () => {
  it.each(["running", "deploying", "stopped"])("%s service shows no banner (the status badge already says it)", (s) => {
    renderCard(s);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("frozen service: one banner that leads to the top-up page", () => {
    renderCard("frozen");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("link", { name: /充\s*值/ })).toHaveAttribute("href", "/billing"); // cjk-ok
  });

  it("failed service: the banner opens logs and events", async () => {
    const user = userEvent.setup();
    const { onShowLogs, onShowEvents } = renderCard("failed");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "看日志" })); // cjk-ok
    await user.click(screen.getByRole("button", { name: "查看事件" })); // cjk-ok
    expect(onShowLogs).toHaveBeenCalledTimes(1);
    expect(onShowEvents).toHaveBeenCalledTimes(1);
  });

  it("unready service: the banner offers the logs, the endpoint stays openable", async () => {
    const user = userEvent.setup();
    const { onShowLogs } = renderCard("unready");
    await user.click(screen.getByRole("button", { name: "看日志" })); // cjk-ok
    expect(onShowLogs).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: /打\s*开/ })).toBeEnabled(); // cjk-ok
  });
});
