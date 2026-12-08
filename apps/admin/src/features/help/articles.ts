/** Admin help articles: one Markdown file per group and locale under locales/<lang>/help, parsed by the shared help module. */

import { parseArticle, type HelpArticle } from "@superdl/ui";
import { useTranslation } from "react-i18next";

import { HELP_GROUPS, type HelpGroup } from "./topics";

export type AdminHelpArticle = HelpArticle<HelpGroup>;

const FILES = import.meta.glob<string>("../../locales/*/help/*.md", { query: "?raw", import: "default", eager: true });
const FALLBACK_LANG = "zh-CN";
const cache = new Map<string, AdminHelpArticle[]>();

function hasLang(lang: string): boolean {
  return `../../locales/${lang}/help/${HELP_GROUPS[0]}.md` in FILES;
}

/** Every article of a language in group order; a language without articles gets the zh-CN ones. */
export function helpArticles(lang: string): AdminHelpArticle[] {
  const use = hasLang(lang) ? lang : FALLBACK_LANG;
  let articles = cache.get(use);
  if (!articles) {
    articles = HELP_GROUPS.map((group) => parseArticle(group, FILES[`../../locales/${use}/help/${group}.md`] ?? ""));
    cache.set(use, articles);
  }
  return articles;
}

/** Articles in the console's current language. */
export function useHelpArticles(): AdminHelpArticle[] {
  const { i18n } = useTranslation();
  return helpArticles(i18n.resolvedLanguage ?? i18n.language);
}

export function groupTitle(articles: AdminHelpArticle[], group: HelpGroup): string {
  return articles.find((a) => a.topic === group)?.title ?? group;
}
