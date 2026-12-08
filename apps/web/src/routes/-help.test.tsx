/** Help centre page: topic navigation, search across every article, live policy values and the sign-in-aware ticket entry. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { lazy, Suspense, type ComponentType, type MouseEvent, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { HelpCentre } from "../features/help/HelpCentre";
import { HELP_TOPICS } from "../features/help/topics";
import { Route } from "./help";

const HelpPage = (Route as unknown as { component: ComponentType }).component;

const LAZY = { timeout: 10_000 };

const { loggedIn, policies } = vi.hoisted(() => ({
  loggedIn: { current: false },
  policies: {
    period_discount_day: 96,
    period_discount_week: 91,
    period_discount_month: 83,
    period_discount_year: 71,
    period_expire_warn_days: 3,
    spot_discount_pct: 37,
    spot_grace_seconds: 45,
    freeze_grace_hours: 72,
    disk_grace_days: 7,
    disk_frozen_days: 30,
    disk_min_gb: 10,
    disk_max_gb: 4096,
    custom_image_max_upload_gb: 50,
    custom_image_max_count: 20,
    custom_image_max_total_gb: 200,
  },
}));

vi.mock("../stores/auth", () => ({ useIsLoggedIn: () => loggedIn.current }));
vi.mock("../api/queries", () => ({
  usePolicies: () => ({ data: policies, isError: false, refetch: () => undefined }),
  useSiteConfig: () => ({ data: {} }),
}));

vi.mock("../components/layout/AppTopBar", () => ({ AppTopBar: () => null }));
vi.mock("../components/layout/SiteFooter", () => ({ SiteFooter: () => null }));

interface LinkProps {
  to: string;
  params?: { topic?: string };
  hash?: string;
  search?: { redirect?: string };
  onClick?: (e: MouseEvent) => void;
  "aria-current"?: "page";
  children: ReactNode;
}

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (opts: unknown) => opts,
  lazyRouteComponent: (loader: () => Promise<Record<string, ComponentType>>, name: string) =>
    lazy(async () => ({ default: (await loader())[name] as ComponentType })),
  useRouterState: () => "",
  useNavigate: () => () => undefined,
  useRouter: () => ({ history: { push: () => undefined } }),
  Link: ({ to, params, hash, search, onClick, children, "aria-current": current }: LinkProps) => {
    const path = to.replace("$topic", params?.topic ?? "");
    const query = search?.redirect ? `?redirect=${search.redirect}` : "";
    return (
      <a
        href={`${path}${query}${hash ? `#${hash}` : ""}`}
        aria-current={current}
        onClick={(e) => {
          e.preventDefault();
          onClick?.(e);
        }}
      >
        {children}
      </a>
    );
  },
}));

function renderIn(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <App>
        <Suspense fallback={null}>{node}</Suspense>
      </App>
    </QueryClientProvider>,
  );
}

describe("help centre", () => {
  beforeEach(() => {
    loggedIn.current = false;
    vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
  });

  it("/help opens the quick-start article and links every topic", async () => {
    renderIn(<HelpPage />);
    expect(await screen.findByRole("heading", { name: "四步开机" }, LAZY)).toBeInTheDocument(); // cjk-ok
    const nav = screen.getByRole("navigation", { name: "帮助主题" }); // cjk-ok
    const hrefs = within(nav)
      .getAllByRole("link")
      .map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(HELP_TOPICS.map((topic) => `/help/${topic}`));
    expect(within(nav).getByRole("link", { name: "快速开始" })).toHaveAttribute("aria-current", "page"); // cjk-ok
  });

  it("search reaches the body of another topic and links straight to that section", async () => {
    const user = userEvent.setup();
    renderIn(<HelpPage />);
    const input = await screen.findByLabelText("搜索帮助", undefined, LAZY); // cjk-ok
    await user.type(input, "allowedips");
    const hit = await screen.findByRole("link", { name: "私网连接 › 子网互通的两种模式" }, LAZY); // cjk-ok
    expect(hit).toHaveAttribute("href", "/help/network#modes");
    expect(screen.queryByRole("heading", { name: "四步开机" })).not.toBeInTheDocument(); // cjk-ok

    await user.click(hit);
    expect(input).toHaveValue("");
    expect(await screen.findByRole("heading", { name: "四步开机" }, LAZY)).toBeInTheDocument(); // cjk-ok
  });

  it("no match shows the empty state with a clear-search exit", async () => {
    const user = userEvent.setup();
    renderIn(<HelpPage />);
    await user.type(await screen.findByLabelText("搜索帮助", undefined, LAZY), "zzzz"); // cjk-ok
    expect(await screen.findByText("没有匹配的内容", undefined, LAZY)).toBeInTheDocument(); // cjk-ok

    await user.click(screen.getByRole("button", { name: "清除搜索" })); // cjk-ok
    expect(await screen.findByRole("heading", { name: "四步开机" }, LAZY)).toBeInTheDocument(); // cjk-ok
  });

  it("an article quotes the deployment's live policy values, never a placeholder", async () => {
    renderIn(<HelpCentre topic="billing" />);
    expect(await screen.findByText(/竞价实例的价格是按量价的 37%/, undefined, LAZY)).toBeInTheDocument(); // cjk-ok
    expect(screen.getByText(/提前 45 秒发站内信/)).toBeInTheDocument(); // cjk-ok
    expect(document.body.textContent).not.toContain("{{");
  });

  it("the signed-out not-solved link carries a /support return", async () => {
    renderIn(<HelpPage />);
    const link = await screen.findByRole("link", { name: "没解决?提交工单" }, LAZY); // cjk-ok
    expect(link).toHaveAttribute("href", "/login?redirect=/support");
  });

  it("the signed-in not-solved link goes straight to the ticket page", async () => {
    loggedIn.current = true;
    renderIn(<HelpPage />);
    const link = await screen.findByRole("link", { name: "没解决?提交工单" }, LAZY); // cjk-ok
    expect(link).toHaveAttribute("href", "/support");
  });
});
