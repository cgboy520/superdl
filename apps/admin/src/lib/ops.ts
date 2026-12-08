/** Operator copy keyed by backend codes (the `ops` namespace): audit actions, alert rules, health causes and
 *  checks, journeys, processes, components, task types, scheduled jobs and image pull failures. Unknown codes fall back to the raw value. */

import { paymentChannelLabelKey } from "@superdl/ui";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

export type OpsSection =
  | "audit"
  | "category"
  | "check"
  | "journey"
  | "process"
  | "component"
  | "task"
  | "job"
  | "enroll"
  | "pull";

/** Codes carry dots; the namespace stores them with underscores. */
export function opsLeaf(code: string): string {
  return code.replaceAll(".", "_");
}

/** The check families whose key carries the object: `worker.core`, `queue.core`, `component.storage`. */
const CHECK_FAMILY: Record<string, OpsSection> = { worker: "process", queue: "process", component: "component" };

/** Settlement kinds of `billing.settlement_behind`, worded as on the finance page. */
const SETTLEMENT_KIND_KEY: Record<string, string> = {
  hourly: "admin:finance.gapKindHourly",
  daily_disk: "admin:finance.gapKindDailyDisk",
};

type LooseT = (key: string, options?: Record<string, unknown>) => string;

export interface OpsCause {
  code: string;
  params?: Record<string, unknown> | null;
}

export function useOps() {
  const { t, i18n } = useTranslation(["ops", "shared"]);
  return useMemo(() => {
    const loose = t as unknown as LooseT;
    const has = (key: string) => i18n.exists(key, { ns: "ops" });
    const label = (section: OpsSection, code: string | null | undefined, fallback?: string): string => {
      if (!code) return fallback ?? "";
      const key = `${section}.${opsLeaf(code)}`;
      return has(key) ? loose(key) : (fallback ?? code);
    };
    /** Name of a health check: catalogue checks by key, family checks by the object they watch. */
    const check = (key: string): string => {
      const dot = key.indexOf(".");
      const family = dot > 0 ? CHECK_FAMILY[key.slice(0, dot)] : undefined;
      if (!family) return label("check", key);
      const name = label(family, key.slice(dot + 1));
      // The queue check of a process sits beside its worker check: the prefix tells them apart.
      return key.startsWith("queue.") ? `${loose("admin:status.bg.sectionQueue")} · ${name}` : name;
    };
    /** Parameters that are themselves codes are rendered through their own tables. */
    const causeParams = (params: Record<string, unknown>): Record<string, unknown> => {
      const out = { ...params };
      if (typeof out.job === "string") out.job = label("job", out.job);
      if (typeof out.task_type === "string") out.task_type = label("task", out.task_type);
      if (typeof out.kind === "string") {
        const key = SETTLEMENT_KIND_KEY[out.kind];
        if (key) out.kind = loose(key);
      }
      if (typeof out.channel === "string") {
        const key = paymentChannelLabelKey(out.channel);
        if (key) out.channel = loose(key);
      }
      return out;
    };
    const cause = (c: OpsCause): string => {
      const key = `cause.${opsLeaf(c.code)}`;
      return has(key) ? loose(key, causeParams(c.params ?? {})) : c.code;
    };
    /** Title of an alert rule; rules outside the catalogue keep the text the source sent. */
    const alertTitle = (rule: string, fallback: string): string => {
      const key = `alert.${opsLeaf(rule)}.title`;
      return has(key) ? loose(key) : fallback;
    };
    const alertAction = (rule: string): string | null => {
      const key = `alert.${opsLeaf(rule)}.action`;
      return has(key) ? loose(key) : null;
    };
    return { label, check, cause, alertTitle, alertAction };
  }, [t, i18n]);
}
