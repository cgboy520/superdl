/** Admin help article files: both languages carry the same groups and topic ids, links resolve, search reaches them, and every topic a page opens exists. */
import { listSections, searchHelp } from "@superdl/ui";
import { describe, expect, it } from "vitest";

import { groupTitle, helpArticles } from "./articles";
import { HELP_GROUPS, HELP_PATH, PAGE_TOPICS, isHelpGroup, type HelpGroup } from "./topics";

const FILES = import.meta.glob<string>("../../locales/*/help/*.md", { query: "?raw", import: "default", eager: true });
const SOURCES = import.meta.glob<string>(["../../**/*.{ts,tsx}", "!../../**/*.test.*", "!../../types/**"], {
  query: "?raw",
  import: "default",
  eager: true,
});

const LANGS = ["zh-CN", "en-US"] as const;

function raw(lang: string, group: HelpGroup): string {
  return FILES[`../../locales/${lang}/help/${group}.md`] ?? "";
}

function topicIds(lang: string): string[] {
  return listSections(helpArticles(lang)).map((entry) => entry.ref);
}

describe("admin help article files", () => {
  it("each language ships exactly one file per group", () => {
    for (const lang of LANGS) {
      const found = Object.keys(FILES)
        .filter((path) => path.includes(`/${lang}/help/`))
        .map((path) => path.replace(/^.*\/help\/(.+)\.md$/, "$1"))
        .sort();
      expect(found, lang).toEqual([...HELP_GROUPS].sort());
    }
  });

  it("every file names its group, and every topic has a unique id and a body", () => {
    for (const lang of LANGS) {
      for (const article of helpArticles(lang)) {
        const where = `${lang}/${article.topic}`;
        expect(article.title?.trim(), where).toBeTruthy();
        const ids = article.sections.map((s) => s.id);
        expect(ids.length, where).toBeGreaterThan(0);
        expect(new Set(ids).size, where).toBe(ids.length);
        expect((raw(lang, article.topic).match(/^## /gm) ?? []).length, where).toBe(ids.length);
        for (const s of article.sections) {
          expect(s.title.trim(), `${where}#${s.id}`).not.toBe("");
          expect(s.body, `${where}#${s.id}`).not.toBe("");
        }
      }
    }
  });

  it("both languages have the same topic ids in the same order", () => {
    expect(topicIds("en-US")).toEqual(topicIds("zh-CN"));
  });

  it("the English files carry no Chinese text and no file uses a value token", () => {
    for (const group of HELP_GROUPS) {
      expect(raw("en-US", group), group).not.toMatch(/[\u3400-\u9fff]/);
      for (const lang of LANGS) {
        expect(raw(lang, group).replaceAll("{{console}}", ""), `${lang}/${group}`).not.toMatch(/\{\{/);
      }
    }
  });

  it("links between topics point at a group and a heading that exist, the same ones in both languages", () => {
    const links = (lang: string) =>
      helpArticles(lang).flatMap((article) =>
        article.sections.flatMap((s) =>
          [...s.body.matchAll(/\]\((#[^)]*|[a-z]+\.md[^)]*)\)/g)].map((m) => {
            const [file = "", anchor] = (m[1] ?? "").split("#");
            const group = file === "" ? article.topic : file.replace(/\.md$/, "");
            return { from: `${article.topic}.${s.id}`, to: anchor ? `${group}.${anchor}` : group, group };
          }),
        ),
      );
    for (const lang of LANGS) {
      const ids = topicIds(lang);
      for (const link of links(lang)) {
        expect(isHelpGroup(link.group), `${lang} ${link.from} → ${link.to}`).toBe(true);
        if (link.to !== link.group) expect(ids, `${lang} ${link.from} → ${link.to}`).toContain(link.to);
      }
    }
    expect(links("en-US")).toEqual(links("zh-CN"));
  });

  it("links to console pages name a page of the console, and no other link form is used", () => {
    const pages = new Set<string>([...Object.keys(PAGE_TOPICS), HELP_PATH]);
    for (const lang of LANGS) {
      for (const group of HELP_GROUPS) {
        for (const m of raw(lang, group).matchAll(/\]\(([^)]*)\)/g)) {
          const href = m[1] ?? "";
          if (href.startsWith("#") || /^[a-z]+\.md(#|$)/.test(href)) continue;
          expect(href.startsWith("{{console}}/"), `${lang}/${group} → ${href}`).toBe(true);
          expect(pages, `${lang}/${group} → ${href}`).toContain(href.replace("{{console}}", ""));
        }
      }
    }
  });

  it("every topic a console page opens exists", () => {
    const ids = topicIds("zh-CN");
    const used = Object.entries(SOURCES).flatMap(([file, code]) => {
      const direct = [...code.matchAll(/(?:<HelpLink\s+topic=|openHelp\()"([^"]+)"/g)].map((m) => m[1] ?? "");
      const mapped = [...code.matchAll(/const \w*HELP\w* = \{([^}]*)\}/g)].flatMap((block) =>
        [...(block[1] ?? "").matchAll(/:\s*"([^"]+)"/g)].map((m) => m[1] ?? ""),
      );
      return [...direct, ...mapped].map((id) => ({ file, id }));
    });
    expect(used.length).toBeGreaterThan(0);
    for (const u of used) expect(ids, `${u.file} → ${u.id}`).toContain(u.id);
  });
});

describe("admin help lookups", () => {
  it("a language without articles falls back to zh-CN", () => {
    expect(helpArticles("fr-FR")).toBe(helpArticles("zh-CN"));
  });

  it("search finds a topic by its text and names its group", () => {
    const zh = helpArticles("zh-CN");
    const hits = searchHelp(zh, (group) => groupTitle(zh, group), "值班手机号"); // cjk-ok
    expect(hits.map((h) => `${h.topic}.${h.sectionId}`)).toContain("alerts.oncall");
    const en = helpArticles("en-US");
    const found = searchHelp(en, (group) => groupTitle(en, group), "cooling-off");
    expect(found.map((h) => `${h.topic}.${h.sectionId}`)).toEqual(["users.delete"]);
    expect(groupTitle(en, "users")).toBe("Users");
  });
});
