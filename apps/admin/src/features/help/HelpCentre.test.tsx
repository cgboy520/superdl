/** HelpCentre: the topic from the URL, the default topic, the group navigation, search and the links out of a topic.
 *  react-dom/client + act drive jsdom directly. */

import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import enUSShared from "@superdl/ui/locales/en-US/shared.json";
import { HelpCentre } from "./HelpCentre";
import { HELP_GROUPS } from "./topics";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

beforeAll(async () => {
  // jsdom has no scrollIntoView; the centre brings a newly chosen topic into view
  Element.prototype.scrollIntoView = vi.fn();
  await i18n.use(initReactI18next).init({
    lng: "en-US",
    resources: { "en-US": { shared: enUSShared } },
    defaultNS: "shared",
    returnNull: false,
  });
});

let container: HTMLDivElement;
let root: Root;
const onTopic = vi.fn<(topicId: string) => void>();
const onPage = vi.fn<(path: string) => void>();

beforeEach(() => {
  onTopic.mockReset();
  onPage.mockReset();
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

async function mount(topic: string | undefined) {
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <HelpCentre topic={topic} onTopic={onTopic} onPage={onPage} />
      </I18nextProvider>,
    );
    await Promise.resolve();
  });
}

async function click(el: Element | null | undefined) {
  expect(el).toBeTruthy();
  await act(async () => {
    el?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    await Promise.resolve();
  });
}

async function type(input: HTMLInputElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await Promise.resolve();
  });
}

const heading = () => container.querySelector("article h2")?.textContent;
const contents = () => container.querySelector<HTMLElement>('nav[aria-label="Help contents"]');
const menuItems = () => [...(contents()?.querySelectorAll('[role="menuitem"]') ?? [])];

describe("HelpCentre", () => {
  it("shows the topic from the URL in its group, with the group's other topics below", async () => {
    await mount("alerts.oncall");
    expect(heading()).toBe("On-call SMS");
    expect(container.querySelector("article")?.textContent).toContain("Alerts");
    const related = container.querySelector<HTMLElement>('nav[aria-label="In the same topic"]');
    expect([...(related?.querySelectorAll("button") ?? [])].map((b) => b.textContent)).toEqual([
      "How alerts are merged and resolved",
      "Critical versus warning",
      "Runbook: node offline",
      "No alerts arrive",
    ]);
    await click(related?.querySelector("button"));
    expect(onTopic).toHaveBeenCalledWith("alerts.model");
  });

  it("an absent or unknown topic opens the getting-started checklist", async () => {
    await mount(undefined);
    expect(heading()).toBe("Getting-started checklist");
    await mount("nodes.nope");
    expect(heading()).toBe("Getting-started checklist");
  });

  it("the navigation lists every group and picks a topic of the open group", async () => {
    await mount("nodes.add");
    expect(contents()?.querySelectorAll(".ant-menu-submenu").length).toBe(HELP_GROUPS.length);
    const offline = menuItems().find((item) => item.textContent === "What to do when a node is offline");
    await click(offline);
    expect(onTopic).toHaveBeenCalledWith("nodes.offline");
  });

  it("search replaces the navigation with matching topics from every group", async () => {
    await mount("nodes.add");
    const search = container.querySelector<HTMLInputElement>('input[aria-label="Search help"]');
    expect(search).toBeTruthy();
    if (!search) return;
    await type(search, "cooling-off");
    expect(contents()?.textContent).toContain("Search results");
    expect(menuItems().map((item) => item.textContent)).toEqual(["How account deletion is handledUsers"]);
    await click(menuItems()[0]);
    expect(onTopic).toHaveBeenCalledWith("users.delete");
    await type(search, "zzzz");
    expect(contents()?.textContent).toContain("No matching help");
    expect(menuItems()).toEqual([]);
  });

  it("links inside a topic go to another topic or to a console page", async () => {
    await mount("help.start");
    await click(container.querySelector('.help-article a[href="/skus"]'));
    expect(onPage).toHaveBeenCalledWith("/skus");
    await mount("help.roles");
    const link = container.querySelector<HTMLAnchorElement>(".help-article a");
    expect(link?.getAttribute("href")).toBe("/help?topic=admins.new");
    await click(link);
    expect(onTopic).toHaveBeenCalledWith("admins.new");
  });
});
