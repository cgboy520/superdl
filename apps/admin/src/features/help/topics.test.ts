/** Page → help topics: every console page has topics that exist, and a path resolves to its page. */
import { listSections } from "@superdl/ui";
import { describe, expect, it } from "vitest";

import { SETTINGS_SECTIONS } from "../../lib/links";
import { helpArticles } from "./articles";
import { DEFAULT_TOPICS, PAGE_TOPICS, SETTINGS_SECTION_TOPICS, helpHref, pageKeyOf, topicsForPath } from "./topics";

const PAGES = [
  "/",
  "/nodes",
  "/skus",
  "/images",
  "/users",
  "/instances",
  "/netgw",
  "/public-ips",
  "/finance",
  "/tickets",
  "/status",
  "/monitoring",
  "/alerts",
  "/logs",
  "/settings",
];

describe("page help topics", () => {
  it("every console page lists topics, all of them existing and none twice", () => {
    const ids = new Set(listSections(helpArticles("zh-CN")).map((entry) => entry.ref));
    expect(Object.keys(PAGE_TOPICS).sort()).toEqual([...PAGES].sort());
    for (const page of PAGES) {
      const topics = topicsForPath(page);
      expect(topics.length, page).toBeGreaterThan(0);
      expect(new Set(topics).size, page).toBe(topics.length);
      for (const id of topics) expect(ids.has(id), `${page} → ${id}`).toBe(true);
    }
    for (const id of DEFAULT_TOPICS) expect(ids.has(id), id).toBe(true);
  });

  it("a path belongs to the longest page path above it", () => {
    expect(pageKeyOf("/")).toBe("/");
    expect(pageKeyOf("/nodes")).toBe("/nodes");
    expect(pageKeyOf("/nodes/")).toBe("/nodes");
    expect(pageKeyOf("/nodes/gpu-a-01")).toBe("/nodes");
    expect(pageKeyOf("/settings/access/captcha")).toBe("/settings");
    expect(pageKeyOf("/nodesx")).toBeUndefined();
    expect(pageKeyOf("/login")).toBeUndefined();
  });

  it("a path outside every page gets the getting-started topics", () => {
    expect(topicsForPath("/nodes/gpu-a-01")).toBe(PAGE_TOPICS["/nodes"]);
    expect(topicsForPath("/somewhere")).toBe(DEFAULT_TOPICS);
  });

  it("a settings section lists its own topics, all existing; a section without any gets the page list", () => {
    const ids = new Set(listSections(helpArticles("zh-CN")).map((entry) => entry.ref));
    const sections: readonly string[] = SETTINGS_SECTIONS;
    for (const [section, topics] of Object.entries(SETTINGS_SECTION_TOPICS)) {
      expect(sections, section).toContain(section);
      expect(new Set(topics).size, section).toBe(topics.length);
      for (const id of topics) expect(ids.has(id), `${section} → ${id}`).toBe(true);
    }
    expect(topicsForPath("/settings", "captcha")[0]).toBe("settings.captcha");
    expect(topicsForPath("/settings", "legal")).toBe(PAGE_TOPICS["/settings"]);
    expect(topicsForPath("/settings")).toBe(PAGE_TOPICS["/settings"]);
    expect(topicsForPath("/nodes", "captcha")).toBe(PAGE_TOPICS["/nodes"]);
  });

  it("the help centre URL carries the topic", () => {
    expect(helpHref()).toBe("/help");
    expect(helpHref(null)).toBe("/help");
    expect(helpHref("alerts.node-down")).toBe("/help?topic=alerts.node-down");
  });
});
