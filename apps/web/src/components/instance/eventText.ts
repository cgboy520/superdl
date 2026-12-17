/** Plain-language wording of an instance event: what happened, an optional cause, and whether metered billing starts or stops at it. */

import type { InstanceEventOut } from "@superdl/api-client";
import { useTranslation } from "react-i18next";

export type EventBilling = "start" | "stop" | null;

/** Metered billing follows the edges around `running`; prepaid (subscription) instances have none. */
export function eventBilling(e: Pick<InstanceEventOut, "from_status" | "to_status">, metered: boolean): EventBilling {
  if (!metered) return null;
  if (e.to_status === "running") return "start";
  if (e.from_status === "running") return "stop";
  return null;
}

export function useEventText(): (e: InstanceEventOut, metered: boolean) => string {
  const { t } = useTranslation();
  const what = (status: string): string => {
    switch (status) {
      case "creating":
        return t("instances.event.creating");
      case "starting":
        return t("instances.event.starting");
      case "running":
        return t("instances.event.running");
      case "stopping":
        return t("instances.event.stopping");
      case "stopped":
        return t("instances.event.stopped");
      case "frozen":
        return t("instances.event.frozen");
      case "failed":
        return t("instances.event.failed");
      case "releasing":
        return t("instances.event.releasing");
      case "released":
        return t("instances.event.released");
      default:
        return status;
    }
  };
  /** Reasons that only repeat the status (create, pod_ready, user_start…) and unknown ones have no cause. A restart the platform made names what it was for. */
  const cause = (reason: string, metadata: InstanceEventOut["event_metadata"]): string | null => {
    if (reason === "restart" && metadata?.cause === "public_ip_released")
      return t("instances.event.cause.publicIpReleased");
    switch (reason) {
      case "arrears_stop":
      case "arrears_freeze":
      case "arrears_reclaim":
        return t("instances.event.cause.arrears");
      case "subscription_expired":
      case "subscription_freeze":
        return t("instances.event.cause.subscriptionExpired");
      case "preempted":
        return t("instances.event.cause.spotReclaim");
      case "admin_force_stop":
        return t("instances.event.cause.admin");
      case "restart":
        return t("instances.event.cause.restart");
      case "rollout":
      case "rollout_retire":
        return t("instances.event.cause.update");
      case "tenant_frozen":
        return t("instances.event.cause.accountFrozen");
      case "schedule_timeout":
        return t("instances.event.cause.prepareTimeout");
      case "pod_lost":
        return t("instances.event.cause.exited");
      case "pod_unready":
        return t("instances.event.cause.unresponsive");
      case "node_lost":
        return t("instances.event.cause.hostFailure");
      case "retention_reclaim":
      case "failed_retention_reclaim":
        return t("instances.event.cause.retention");
      case "recharge_unfreeze":
        return t("instances.event.cause.recharged");
      case "subscription_renew":
        return t("instances.event.cause.renewed");
      case "failed_recover":
        return t("instances.event.cause.recovered");
      default:
        return null;
    }
  };
  return (e, metered) => {
    const c = cause(e.reason, e.event_metadata);
    const line = c ? t("instances.event.withCause", { what: what(e.to_status), cause: c }) : what(e.to_status);
    const billing = eventBilling(e, metered);
    if (billing === "start")
      return t("instances.event.withNote", { what: line, note: t("instances.event.billingStart") });
    if (billing === "stop")
      return t("instances.event.withNote", { what: line, note: t("instances.event.billingStop") });
    return line;
  };
}
