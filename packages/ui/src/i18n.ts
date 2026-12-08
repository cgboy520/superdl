/** Shared i18n bootstrap for both consoles: `shared` / `errors` come from ui. Language order:
 *  localStorage("superdl.lang") → navigator → the deployment default (applyDeploymentLocale);
 *  missing translations fall back to en-US. */

import i18n, { type i18n as I18nInstance, type Resource } from "i18next";
import LanguageDetector from "i18next-browser-languagedetector";
import { initReactI18next } from "react-i18next";

import errorsEn from "../locales/en-US/errors.json";
import sharedEn from "../locales/en-US/shared.json";
import errorsZh from "../locales/zh-CN/errors.json";
import sharedZh from "../locales/zh-CN/shared.json";

export const SUPPORTED_LANGS = ["zh-CN", "en-US"] as const;
export type AppLang = (typeof SUPPORTED_LANGS)[number];

const LANG_KEY = "superdl.lang";

/** True until the deployment default is applied, when neither a stored choice nor the browser picked a language. */
let awaitingDeploymentLocale = false;

function undecidedByUserOrBrowser(): boolean {
  try {
    if (localStorage.getItem(LANG_KEY) !== null) return false;
    const primaries = SUPPORTED_LANGS.map((l) => l.split("-")[0]);
    return !navigator.languages.some((l) => primaries.includes(l.toLowerCase().split("-")[0]));
  } catch {
    return false;
  }
}

/** Switch to the deployment's default locale (site-config) when nothing else chose a language; otherwise a no-op. */
export function applyDeploymentLocale(locale: string | null | undefined): void {
  if (!awaitingDeploymentLocale || !locale) return;
  awaitingDeploymentLocale = false;
  if ((SUPPORTED_LANGS as readonly string[]).includes(locale)) void i18n.changeLanguage(locale);
}

/** The user's own language choice: it also cancels a deployment default that has not arrived yet. */
export function chooseLanguage(lang: string): void {
  awaitingDeploymentLocale = false;
  void i18n.changeLanguage(lang);
}

export function initAppI18n(opts: {
  /** Default ns of the console ("web" / "admin") */
  appNs: string;
  appResources: { "zh-CN": unknown; "en-US": unknown };
  /** Further namespaces of the console, by name. */
  extraNs?: Record<string, { "zh-CN": unknown; "en-US": unknown }>;
}): I18nInstance {
  const extra = (lang: AppLang) =>
    Object.fromEntries(Object.entries(opts.extraNs ?? {}).map(([ns, bundles]) => [ns, bundles[lang]]));
  const resources = {
    "zh-CN": { [opts.appNs]: opts.appResources["zh-CN"], ...extra("zh-CN"), shared: sharedZh, errors: errorsZh },
    "en-US": { [opts.appNs]: opts.appResources["en-US"], ...extra("en-US"), shared: sharedEn, errors: errorsEn },
  } as Resource;
  awaitingDeploymentLocale = undecidedByUserOrBrowser();
  void i18n
    .use(LanguageDetector)
    .use(initReactI18next)
    .init({
      resources,
      fallbackLng: "en-US",
      supportedLngs: [...SUPPORTED_LANGS],
      defaultNS: opts.appNs,
      interpolation: { escapeValue: false },
      detection: {
        order: ["localStorage", "navigator"],
        caches: ["localStorage"],
        lookupLocalStorage: LANG_KEY,
      },
      returnNull: false,
    });
  return i18n;
}

export default i18n;
