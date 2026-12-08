/** AdminQuickHelp in a router: the panel lists the topics of the current page, expands one, opens on a topic from anywhere in the console and leaves for the help centre.
 *  react-dom/client + act drive jsdom directly. */

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from "@tanstack/react-router";
import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import zhCNShared from "@superdl/ui/locales/zh-CN/shared.json";
import { openHelp } from "../../lib/helpBus";
import { AdminQuickHelp } from "./AdminQuickHelp";
import { helpArticles } from "./articles";
import { PAGE_TOPICS } from "./topics";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

beforeAll(async () => {
  // the router restores scroll on navigation; jsdom has no scrollTo
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { shared: zhCNShared } },
    defaultNS: "shared",
    returnNull: false,
  });
});

function testRouter(path: string) {
  const root = createRootRoute({
    component: () => (
      <>
        <Outlet />
        <AdminQuickHelp />
      </>
    ),
  });
  const page = (at: string) =>
    createRoute({ getParentRoute: () => root, path: at, component: () => <main>{at}</main> });
  return createRouter({
    routeTree: root.addChildren([page("/"), page("/nodes"), page("/users"), page("/settings"), page("/help")]),
    history: createMemoryHistory({ initialEntries: [path] }),
  });
}

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

async function mount(path: string) {
  const router = testRouter(path);
  await router.load();
  root = createRoot(container);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    await Promise.resolve();
  });
  return router;
}

const panel = () => document.querySelector<HTMLElement>('[role="dialog"]');
const toggle = () => document.querySelector<HTMLButtonElement>('button[aria-label="帮助"]');
const button = (label: string) =>
  [...(panel()?.querySelectorAll("button") ?? [])].find((b) => b.textContent.includes(label));

async function click(el: Element | null | undefined) {
  expect(el).toBeTruthy();
  await act(async () => {
    el?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    await Promise.resolve();
  });
}

async function open(send: () => void) {
  await act(async () => {
    send();
    await Promise.resolve();
  });
}

function sectionTitle(id: string): string {
  const [group, section] = id.split(".");
  return (
    helpArticles("zh-CN")
      .find((a) => a.topic === group)
      ?.sections.find((s) => s.id === section)?.title ?? ""
  );
}

describe("AdminQuickHelp", () => {
  it("lists the topics of the current page in order and expands one in place", async () => {
    await mount("/nodes");
    expect(panel()).toBeNull();
    await click(toggle());
    const rows = [...(panel()?.querySelectorAll("button") ?? [])].map((b) => b.textContent).filter(Boolean);
    expect(rows).toEqual(PAGE_TOPICS["/nodes"].map(sectionTitle));

    await click(button("添加节点的步骤"));
    expect(panel()?.querySelector("h2")?.textContent).toBe("添加节点的步骤");
    expect(panel()?.textContent).toContain("生成安装命令");
    expect(panel()?.querySelector("ol")?.children.length).toBe(3);

    await click(button("返回"));
    expect(panel()?.querySelector("h2")).toBeNull();
    expect(button("添加节点的步骤")).toBeTruthy();
  });

  it("openHelp opens the panel on that topic from any page; without a topic it shows the page list", async () => {
    await mount("/users");
    await open(() => openHelp("alerts.node-down"));
    expect(panel()?.querySelector("h2")?.textContent).toBe("处理说明：节点离线");
    await open(() => openHelp());
    expect(panel()?.querySelector("h2")).toBeNull();
    expect(button("修改用户的实名")).toBeTruthy();
  });

  it("the list follows the page when the route changes", async () => {
    const router = await mount("/nodes");
    await click(toggle());
    await act(async () => {
      await router.navigate({ to: "/users" });
    });
    expect(button("冻结和解冻")).toBeTruthy();
    expect(button("添加节点的步骤")).toBeUndefined();
  });

  it("on a settings section the list starts with that section's topics", async () => {
    await mount("/settings?s=captcha");
    await click(toggle());
    const rows = [...(panel()?.querySelectorAll("button") ?? [])].map((b) => b.textContent).filter(Boolean);
    expect(rows[0]).toBe("如何获取人机验证凭据");
    expect(rows).toHaveLength(4);
  });

  it("the way out goes to the help centre on the topic being read, where the widget is hidden", async () => {
    const router = await mount("/users");
    await open(() => openHelp("users.kyc"));
    const out = panel()?.querySelector<HTMLAnchorElement>('a[href^="/help"]');
    expect(out?.getAttribute("href")).toBe("/help?topic=users.kyc");
    await click(out);
    expect(router.state.location.pathname).toBe("/help");
    expect(router.state.location.search).toEqual({ topic: "users.kyc" });
    expect(toggle()).toBeNull();
    expect(panel()).toBeNull();
  });

  it("a console page link inside a topic navigates and keeps the panel open", async () => {
    const router = await mount("/");
    await open(() => openHelp("help.start"));
    await click(panel()?.querySelector('.help-article a[href="/nodes"]'));
    expect(router.state.location.pathname).toBe("/nodes");
    expect(panel()?.querySelector("h2")?.textContent).toBe("上手清单");
  });
});
