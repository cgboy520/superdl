/** Alert rows in words: translated title, the object it names, and where it is handled. */

import { useQueryClient } from "@tanstack/react-query";
import { App } from "antd";
import { useTranslation } from "react-i18next";

import { useApiErrorText } from "@superdl/ui";

import { adminKeys, type AlertRow, useAckAlert, useAckAlerts } from "../api";
import { type AppLink, targetLink } from "./links";
import { useOps } from "./ops";

/** Refreshes everything an acknowledgement changes: lists, groups, counts and the health verdict. */
function useAlertsChanged() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: adminKeys.alerts });
    void qc.invalidateQueries({ queryKey: adminKeys.health });
  };
}

/** Acknowledge one alert, with the result message. */
export function useAckAlertWithFeedback() {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const changed = useAlertsChanged();
  return useAckAlert({
    mutation: {
      onSuccess: () => {
        message.success(t("alerts.ackDone"));
        changed();
      },
      onError: (e) => message.error(errText(e, t("alerts.ackFailed"))),
    },
  });
}

/** Acknowledge by ids, rule or severity, with the result message. */
export function useAckAlertsWithFeedback() {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const changed = useAlertsChanged();
  return useAckAlerts({
    mutation: {
      onSuccess: (out) => {
        message.success(t("alerts.ackManyDone", { count: out.acked }));
        changed();
      },
      onError: (e) => message.error(errText(e, t("alerts.ackFailed"))),
    },
  });
}

export function alertLink(a: Pick<AlertRow, "target_kind" | "target_id">): AppLink | null {
  return targetLink(a.target_kind, a.target_id);
}

/** Rule of the notices carried over from before alert rules existed. */
const LEGACY_RULE = "legacy";

/** Title of an alert row: a carried-over notice keeps the title stored with it, the rest read the catalogue. */
export function alertRowTitle(
  a: Pick<AlertRow, "rule" | "title">,
  catalogTitle: (rule: string, fallback: string) => string,
): string {
  if (a.rule === LEGACY_RULE && a.title) return a.title;
  return catalogTitle(a.rule, a.title || a.rule);
}

/** Title of an alert group: a rule has no stored title, so even the carried-over one reads the catalogue. */
export function alertGroupTitle(rule: string, catalogTitle: (rule: string, fallback: string) => string): string {
  return catalogTitle(rule, rule);
}

/** Title and object of an alert row, and the title of a group of rows of one rule. */
export function useAlertText() {
  const { t } = useTranslation();
  const ops = useOps();
  const title = (a: Pick<AlertRow, "rule" | "title">) => alertRowTitle(a, ops.alertTitle);
  const groupTitle = (rule: string) => alertGroupTitle(rule, ops.alertTitle);
  const object = (a: Pick<AlertRow, "labels" | "target_kind" | "target_id">): string => {
    const labels = a.labels ?? {};
    const pick = (key: string) => (typeof labels[key] === "string" && labels[key] ? labels[key] : null);
    if ((a.target_kind === "node" || a.target_kind === "admin") && a.target_id) return a.target_id;
    if (a.target_kind === "ticket" && a.target_id) return t("alerts.objTicket", { id: a.target_id });
    if ((a.target_kind === "tenant" || a.target_kind === "user") && a.target_id) {
      return t("alerts.objUser", { id: a.target_id });
    }
    const taskType = pick("task_type");
    if (taskType) return ops.label("task", taskType);
    const component = pick("component");
    if (component) return ops.label("process", component, ops.label("component", component));
    const job = pick("job_id");
    if (job) return ops.label("job", job);
    return (
      pick("daemonset") ??
      pick("deployment") ??
      pick("statefulset") ??
      pick("name") ??
      pick("pod") ??
      pick("namespace") ??
      ""
    );
  };
  return { title, groupTitle, object, action: ops.alertAction };
}
