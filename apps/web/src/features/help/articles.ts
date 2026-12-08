/** Help articles: one Markdown file per topic and locale, loaded on demand. A line `## Title {#id}` starts a section; `{{token}}` is replaced with the deployment's live policy value. Links: `topic.md#id` to another article, `#id` inside one, `{{console}}/path` to a console page. */

import type { PoliciesOut } from "@superdl/api-client";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { usePolicies } from "../../api/queries";
import { HELP_TOPICS, type HelpTopic } from "./topics";

export interface HelpSection {
  id: string;
  title: string;
  body: string;
}

export interface HelpArticle {
  topic: HelpTopic;
  sections: HelpSection[];
}

const LOADERS = import.meta.glob<string>("../../locales/*/help/*.md", { query: "?raw", import: "default" });

const SECTION_RE = /^## (.+?) \{#([a-z0-9-]+)\}\s*$/;
/** Base path of the console in article links; the console and the help centre share one origin. */
const CONSOLE_TOKEN = "{{console}}";
const TOKEN_RE = /\{\{(\w+)\}\}/g;

export function parseArticle(topic: HelpTopic, markdown: string): HelpArticle {
  const sections: HelpSection[] = [];
  let lines: string[] = [];
  const close = () => {
    const last = sections[sections.length - 1];
    if (last) last.body = lines.join("\n").trim();
    lines = [];
  };
  for (const line of markdown.replaceAll(CONSOLE_TOKEN, "").split("\n")) {
    const heading = SECTION_RE.exec(line);
    if (heading) {
      close();
      sections.push({ title: heading[1] ?? "", id: heading[2] ?? "", body: "" });
    } else {
      lines.push(line);
    }
  }
  close();
  return { topic, sections };
}

export async function loadArticle(lang: string, topic: HelpTopic): Promise<HelpArticle> {
  const load = LOADERS[`../../locales/${lang}/help/${topic}.md`];
  if (!load) throw new Error(`help article missing: ${lang}/${topic}`);
  return parseArticle(topic, await load());
}

/** Tokens an article may use; each maps to one field of GET /policies. */
export const ARTICLE_TOKENS = [
  "periodPctDay",
  "periodPctWeek",
  "periodPctMonth",
  "periodPctYear",
  "expireWarnDays",
  "spotPct",
  "spotGraceSeconds",
  "freezeHours",
  "diskGraceDays",
  "diskFrozenDays",
  "billingTimezone",
  "diskMinGb",
  "diskMaxGb",
  "imageMaxUploadGb",
  "imageMaxCount",
  "imageMaxTotalGb",
] as const;

export type ArticleToken = (typeof ARTICLE_TOKENS)[number];

export type TokenValues = Partial<Record<string, number | string>>;

export function policyValues(p: PoliciesOut): Record<ArticleToken, number | string> {
  return {
    periodPctDay: p.period_discount_day,
    periodPctWeek: p.period_discount_week,
    periodPctMonth: p.period_discount_month,
    periodPctYear: p.period_discount_year,
    expireWarnDays: p.period_expire_warn_days,
    spotPct: p.spot_discount_pct,
    spotGraceSeconds: p.spot_grace_seconds,
    freezeHours: p.freeze_grace_hours,
    diskGraceDays: p.disk_grace_days,
    diskFrozenDays: p.disk_frozen_days,
    billingTimezone: p.billing_timezone,
    diskMinGb: p.disk_min_gb,
    diskMaxGb: p.disk_max_gb,
    imageMaxUploadGb: p.custom_image_max_upload_gb,
    imageMaxCount: p.custom_image_max_count,
    imageMaxTotalGb: p.custom_image_max_total_gb,
  };
}

function usesTokens(article: HelpArticle): boolean {
  return article.sections.some((s) => s.body.search(TOKEN_RE) >= 0);
}

/** Token → value; a token without a value becomes `fallback`. */
export function fillTokens(text: string, values: TokenValues, fallback = "—"): string {
  return text.replace(TOKEN_RE, (_, name: string) => {
    const value = values[name];
    return value === undefined ? fallback : String(value);
  });
}

function fillArticle(article: HelpArticle, values: TokenValues): HelpArticle {
  return { ...article, sections: article.sections.map((s) => ({ ...s, body: fillTokens(s.body, values) })) };
}

function useLang(): string {
  const { i18n } = useTranslation();
  return i18n.resolvedLanguage ?? i18n.language;
}

/** One article in the current language; an article that quotes policy values waits for them. */
export function useHelpArticle(topic: HelpTopic) {
  const lang = useLang();
  const raw = useQuery({
    queryKey: ["help-article", lang, topic],
    queryFn: () => loadArticle(lang, topic),
    staleTime: Infinity,
  });
  const policies = usePolicies();
  const needsValues = raw.data ? usesTokens(raw.data) : false;
  const article =
    raw.data && (!needsValues || policies.data)
      ? fillArticle(raw.data, policies.data ? policyValues(policies.data) : {})
      : undefined;
  const policiesFailed = needsValues && policies.isError;
  return {
    article,
    isError: raw.isError || policiesFailed,
    refetch: () => {
      if (raw.isError) void raw.refetch();
      if (policiesFailed) void policies.refetch();
    },
  };
}

/** Every article of the current language, for search; loaded once `enabled`. */
export function useHelpIndex(enabled: boolean) {
  const lang = useLang();
  const raw = useQuery({
    queryKey: ["help-index", lang],
    queryFn: () => Promise.all(HELP_TOPICS.map((topic) => loadArticle(lang, topic))),
    staleTime: Infinity,
    enabled,
  });
  const policies = usePolicies();
  const values = policies.data ? policyValues(policies.data) : {};
  return {
    articles: raw.data?.map((a) => fillArticle(a, values)),
    isError: raw.isError,
    refetch: () => void raw.refetch(),
  };
}

/** Markdown source reduced to the text a reader sees, for search and snippets. */
export function plainText(markdown: string): string {
  return markdown
    .replace(/```/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*`]/g, "")
    .replace(/^\s*(?:-|\d+\.)\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

export interface HelpHit {
  topic: HelpTopic;
  sectionId: string;
  sectionTitle: string;
  snippet: string;
}

const SNIPPET_BEFORE = 24;
const SNIPPET_LENGTH = 96;

/** Sections whose title or text contains the query; a matching topic title brings all of its sections. */
export function searchHelp(
  articles: HelpArticle[],
  topicTitle: (topic: HelpTopic) => string,
  query: string,
): HelpHit[] {
  const needle = query.trim().toLowerCase();
  if (needle === "") return [];
  const hits: HelpHit[] = [];
  for (const article of articles) {
    const topicMatches = topicTitle(article.topic).toLowerCase().includes(needle);
    for (const section of article.sections) {
      const text = plainText(section.body);
      const at = text.toLowerCase().indexOf(needle);
      if (!topicMatches && at < 0 && !section.title.toLowerCase().includes(needle)) continue;
      const start = at > SNIPPET_BEFORE ? at - SNIPPET_BEFORE : 0;
      const end = start + SNIPPET_LENGTH;
      hits.push({
        topic: article.topic,
        sectionId: section.id,
        sectionTitle: section.title,
        snippet: `${start > 0 ? "…" : ""}${text.slice(start, end)}${end < text.length ? "…" : ""}`,
      });
    }
  }
  return hits;
}
