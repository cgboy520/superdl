/** Freshness: the full row for the admin console, one refresh button inside FreshnessCompact (user console). */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import i18n from "i18next";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { Freshness, FreshnessCompact } from "./Freshness";
import { PageHeader } from "./PageHeader";

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "en-US",
    resources: {
      "en-US": {
        shared: {
          freshness: {
            autoRefresh: "Auto-refresh every {{seconds}}s",
            noData: "Not loaded yet",
            pause: "Pause auto-refresh",
            paused: "Auto-refresh paused",
            refresh: "Refresh now",
            resume: "Resume auto-refresh",
            updatedAt: "Updated at {{time}}",
            updatedSecondsAgo: "Updated {{count}} seconds ago",
          },
        },
      },
    },
    defaultNS: "shared",
    returnNull: false,
  });
});

const props = { updatedAt: Date.now(), intervalMs: 30_000 as const, paused: false, onTogglePause: () => {} };

describe("Freshness", () => {
  it("full form shows the updated text, the interval and the pause / refresh buttons", () => {
    render(
      <I18nextProvider i18n={i18n}>
        <Freshness {...props} onRefresh={() => {}} />
      </I18nextProvider>,
    );
    expect(screen.getByText(/Updated \d+ seconds ago/)).toBeInTheDocument();
    expect(screen.getByText("Auto-refresh every 30s")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause auto-refresh" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh now" })).toBeInTheDocument();
  });

  it("compact form is the refresh button alone; the updated text only appears on hover", async () => {
    const onRefresh = vi.fn();
    render(
      <I18nextProvider i18n={i18n}>
        <FreshnessCompact>
          <Freshness {...props} onRefresh={onRefresh} />
        </FreshnessCompact>
      </I18nextProvider>,
    );
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.queryByText(/Updated \d+ seconds ago/)).not.toBeInTheDocument();
    expect(screen.queryByText("Auto-refresh every 30s")).not.toBeInTheDocument();
    const refresh = screen.getByRole("button", { name: "Refresh now" });
    await userEvent.hover(refresh);
    expect(await screen.findByText(/Updated \d+ seconds ago/)).toBeInTheDocument();
    await userEvent.click(refresh);
    expect(onRefresh).toHaveBeenCalledOnce();
  });

  it("compact form without a refresh handler renders nothing", () => {
    const { container } = render(
      <I18nextProvider i18n={i18n}>
        <FreshnessCompact>
          <Freshness {...props} />
        </FreshnessCompact>
      </I18nextProvider>,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("PageHeader freshness placement", () => {
  it("compact: the refresh button joins the action group and no freshness row is rendered", () => {
    render(
      <I18nextProvider i18n={i18n}>
        <FreshnessCompact>
          <PageHeader
            title="Instances"
            extra={<button type="button">Rent</button>}
            freshness={{ ...props, onRefresh: () => {} }}
          />
        </FreshnessCompact>
      </I18nextProvider>,
    );
    const buttons = screen.getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent);
    expect(buttons).toEqual(["Refresh now", "Rent"]);
    expect(screen.queryByText("Auto-refresh every 30s")).not.toBeInTheDocument();
  });
});
