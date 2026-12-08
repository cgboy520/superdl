/** HelpLink: a public new-tab link on its own, the in-page drawer once the console mounts HelpDrawer. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { helpDrawerStore } from "./drawerStore";
import { HelpDrawer } from "./HelpDrawer";
import { HelpLink } from "./HelpLink";

vi.mock("../../api/queries", () => ({
  usePolicies: () => ({ data: { disk_min_gb: 10, disk_max_gb: 4096 }, isError: false, refetch: () => undefined }),
}));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
}));

function renderIn(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("HelpLink", () => {
  beforeEach(() => {
    helpDrawerStore.setState({ topic: null, anchor: undefined });
    Element.prototype.scrollIntoView = vi.fn();
  });

  it("outside the console it is a plain new-tab link to the public article", () => {
    renderIn(<HelpLink topic="billing" anchor="spot" />);
    const link = screen.getByRole("link", { name: "了解更多" }); // cjk-ok
    expect(link).toHaveAttribute("href", "/help/billing#spot");
    expect(link).toHaveAttribute("target", "_blank");
    expect(fireEvent.click(link)).toBe(true);
    expect(helpDrawerStore.getState().topic).toBeNull();
  });

  it("in the console a click opens the article in a labelled dialog and Esc closes it", async () => {
    const user = userEvent.setup();
    renderIn(
      <>
        <HelpLink topic="data" anchor="data-disk">
          storage help
        </HelpLink>
        <HelpDrawer />
      </>,
    );
    await user.click(screen.getByRole("link", { name: "storage help" }));
    const dialog = await screen.findByRole("dialog", { name: "存储与数据" }); // cjk-ok
    expect(await within(dialog).findByRole("heading", { name: "数据盘" })).toBeInTheDocument(); // cjk-ok
    expect(within(dialog).getByRole("link", { name: "在新窗口打开" })).toHaveAttribute("href", "/help/data#data-disk"); // cjk-ok

    await user.keyboard("{Escape}");
    await waitFor(() => expect(helpDrawerStore.getState().topic).toBeNull());
  });

  it("a link inside the article moves the drawer to that article", async () => {
    const user = userEvent.setup();
    renderIn(
      <>
        <HelpLink topic="data">storage help</HelpLink>
        <HelpDrawer />
      </>,
    );
    await user.click(screen.getByRole("link", { name: "storage help" }));
    const dialog = await screen.findByRole("dialog", { name: "存储与数据" }); // cjk-ok
    await user.click(await within(dialog).findByRole("link", { name: "租户与成员" })); // cjk-ok
    expect(helpDrawerStore.getState()).toMatchObject({ topic: "org", anchor: "storage" });
  });

  it("a modified click keeps the browser's own new-tab behaviour", () => {
    renderIn(
      <>
        <HelpLink topic="data">storage help</HelpLink>
        <HelpDrawer />
      </>,
    );
    expect(fireEvent.click(screen.getByRole("link", { name: "storage help" }), { ctrlKey: true })).toBe(true);
    expect(helpDrawerStore.getState().topic).toBeNull();
  });
});
