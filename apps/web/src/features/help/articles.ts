/** Help articles of the user console: one Markdown file per topic and locale, loaded on demand and parsed by the shared help module; `{{token}}` is replaced with the deployment's live policy value. */

import type { PoliciesOut } from "@superdl/api-client";
import { fillArticle, parseArticle, usesTokens, type HelpArticle as SharedHelpArticle } from "@superdl/ui";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { usePolicies } from "../../api/queries";
import { HELP_TOPICS, type HelpTopic } from "./topics";

export type HelpArticle = SharedHelpArticle<HelpTopic>;

const LOADERS = import.meta.glob<string>("../../locales/*/help/*.md", { query: "?raw", import: "default" });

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
