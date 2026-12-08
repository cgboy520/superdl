/** Help article files: both languages carry the same topics, headings and policy tokens; links and HelpLink anchors resolve. */
import { describe, expect, it } from "vitest";

import { ARTICLE_TOKENS, fillTokens, parseArticle, searchHelp, type HelpArticle } from "./articles";
import { HELP_TOPICS, isHelpTopic, type HelpTopic } from "./topics";

const FILES = import.meta.glob<string>("../../locales/*/help/*.md", { query: "?raw", import: "default", eager: true });
const SOURCES = import.meta.glob<string>(["../../**/*.tsx", "!../../**/*.test.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
});

const ROUTES = import.meta.glob("../../routes/*.tsx");

const LANGS = ["zh-CN", "en-US"] as const;

function raw(lang: string, topic: HelpTopic): string {
  return FILES[`../../locales/${lang}/help/${topic}.md`] ?? "";
}

function articles(lang: string): HelpArticle[] {
  return HELP_TOPICS.map((topic) => parseArticle(topic, raw(lang, topic)));
}

function tokens(text: string): string[] {
  return [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1] ?? "").sort();
}

function headingIds(lang: string): Map<HelpTopic, string[]> {
  return new Map(articles(lang).map((a) => [a.topic, a.sections.map((s) => s.id)]));
}

describe("help article files", () => {
  it("each language ships exactly one file per topic", () => {
    for (const lang of LANGS) {
      const found = Object.keys(FILES)
        .filter((path) => path.includes(`/${lang}/help/`))
        .map((path) => path.replace(/^.*\/help\/(.+)\.md$/, "$1"))
        .sort();
      expect(found, lang).toEqual([...HELP_TOPICS].sort());
    }
  });

  it("every file starts with a heading and every section has a unique id and a body", () => {
    for (const lang of LANGS) {
      for (const article of articles(lang)) {
        const where = `${lang}/${article.topic}`;
        expect(raw(lang, article.topic).startsWith("## "), where).toBe(true);
        const ids = article.sections.map((s) => s.id);
        expect(ids.length, where).toBeGreaterThan(0);
        expect(new Set(ids).size, where).toBe(ids.length);
        expect((raw(lang, article.topic).match(/^## /gm) ?? []).length, where).toBe(ids.length);
        for (const s of article.sections) expect(s.body, `${where}#${s.id}`).not.toBe("");
      }
    }
  });

  it("both languages have the same heading ids in the same order", () => {
    expect(headingIds("en-US")).toEqual(headingIds("zh-CN"));
  });

  it("policy tokens are known and identical per section in both languages", () => {
    const known: readonly string[] = ARTICLE_TOKENS;
    const zh = articles("zh-CN");
    const en = articles("en-US");
    zh.forEach((article, i) => {
      article.sections.forEach((s, j) => {
        const where = `${article.topic}#${s.id}`;
        for (const token of tokens(s.body)) expect(known, where).toContain(token);
        expect(tokens(en[i]?.sections[j]?.body ?? ""), where).toEqual(tokens(s.body));
      });
    });
  });

  it("links between articles point at a topic and heading that exist", () => {
    for (const lang of LANGS) {
      const ids = headingIds(lang);
      for (const article of articles(lang)) {
        for (const s of article.sections) {
          const where = `${lang}/${article.topic}#${s.id}`;
          for (const m of s.body.matchAll(/\]\((#[^)]*|[a-z]+\.md[^)]*)\)/g)) {
            const href = m[1] ?? "";
            const [file, anchor] = href.split("#");
            const topic = file === "" ? article.topic : (file ?? "").replace(/\.md$/, "");
            expect(isHelpTopic(topic), `${where} → ${href}`).toBe(true);
            if (anchor && isHelpTopic(topic)) expect(ids.get(topic), `${where} → ${href}`).toContain(anchor);
          }
        }
      }
    }
  });

  it("links to console pages name a route that exists, and no other link form is used", () => {
    const routes = new Set(
      Object.keys(ROUTES).map((path) => `/${path.replace(/^.*\/(?:_console\.)?([a-z]+)\.tsx$/, "$1")}`),
    );
    for (const lang of LANGS) {
      for (const topic of HELP_TOPICS) {
        for (const m of raw(lang, topic).matchAll(/\]\(([^)]*)\)/g)) {
          const href = m[1] ?? "";
          if (href.startsWith("#") || /^[a-z]+\.md(#|$)/.test(href)) continue;
          expect(href.startsWith("{{console}}/"), `${lang}/${topic} → ${href}`).toBe(true);
          expect(routes, `${lang}/${topic} → ${href}`).toContain(href.replace("{{console}}", ""));
        }
      }
    }
  });

  it("every HelpLink anchor used in the console exists in the article it opens", () => {
    const ids = headingIds("zh-CN");
    const used = Object.entries(SOURCES).flatMap(([file, code]) =>
      [...code.matchAll(/<HelpLink\s+topic="([a-z]+)"\s+anchor="([a-z0-9-]+)"/g)].map((m) => ({
        file,
        topic: m[1] ?? "",
        anchor: m[2] ?? "",
      })),
    );
    expect(used.length).toBeGreaterThan(0);
    for (const u of used) {
      expect(isHelpTopic(u.topic) ? ids.get(u.topic) : [], `${u.file} → ${u.topic}#${u.anchor}`).toContain(u.anchor);
    }
  });
});

describe("help article parsing and search", () => {
  const article = parseArticle(
    "billing",
    "## Spot {#spot}\n\nCosts {{spotPct}}% of **on-demand**.\n\n## Disks {#disk}\n\nBilled per day.",
  );

  it("splits sections on `## Title {#id}` lines", () => {
    expect(article.sections).toEqual([
      { id: "spot", title: "Spot", body: "Costs {{spotPct}}% of **on-demand**." },
      { id: "disk", title: "Disks", body: "Billed per day." },
    ]);
  });

  it("fills a token with its value and an unknown one with the fallback", () => {
    expect(fillTokens("{{spotPct}}% / {{nope}}", { spotPct: 40 })).toBe("40% / —");
  });

  it("matches section text case-insensitively and returns a readable snippet", () => {
    const hits = searchHelp([article], () => "Billing", "ON-DEMAND");
    expect(hits).toEqual([
      { topic: "billing", sectionId: "spot", sectionTitle: "Spot", snippet: "Costs {{spotPct}}% of on-demand." },
    ]);
  });

  it("a topic-title match returns all of its sections; a blank query returns none", () => {
    expect(searchHelp([article], () => "Billing", "billing").map((h) => h.sectionId)).toEqual(["spot", "disk"]);
    expect(searchHelp([article], () => "Billing", "  ")).toEqual([]);
  });
});
