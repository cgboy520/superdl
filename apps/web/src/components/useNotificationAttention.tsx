/** Site-wide AttentionBar items: pending organization invitations, then those derived from unread notifications (announcements / balance warnings / arrears); expiring / frozen / failed items live in InstanceAttention. */

import type { AttentionItem } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Button } from "antd";
import { useTranslation } from "react-i18next";

import { useMyOrg, useNotifications } from "../api/queries";
import { TopUpLink } from "./Detour";

export function useNotificationAttention(): AttentionItem[] {
  const { t } = useTranslation();
  const { data: unread } = useNotifications({ unread: true });
  const { data: my } = useMyOrg();
  const items: AttentionItem[] = [];
  if (my && my.received_invitations > 0) {
    items.push({
      key: "org_invitations",
      severity: "info",
      title: t("attention.orgInvitations", { n: my.received_invitations }),
      action: (
        <Link to="/org">
          <Button size="small">{t("attention.viewOrg")}</Button>
        </Link>
      ),
    });
  }
  const list = unread?.items ?? [];
  const announcement = list.find((n) => n.type === "announcement");
  if (announcement) {
    items.push({
      key: `announcement:${announcement.id}`,
      severity: "info",
      title: t("attention.announcement", { title: announcement.title }),
      description: announcement.content,
      action: (
        <Link to="/notifications">
          <Button size="small">{t("attention.viewNotifications")}</Button>
        </Link>
      ),
    });
  }
  if (list.some((n) => n.type === "arrears")) {
    items.push({
      key: "arrears",
      severity: "error",
      title: t("attention.arrears"),
      action: (
        <TopUpLink>
          <Button size="small" type="primary" danger>
            {t("attention.goRecharge")}
          </Button>
        </TopUpLink>
      ),
    });
  } else if (list.some((n) => n.type === "balance_warn")) {
    items.push({
      key: "balance_warn",
      severity: "warning",
      title: t("attention.balanceWarn"),
      action: (
        <TopUpLink>
          <Button size="small" type="primary">
            {t("attention.goRecharge")}
          </Button>
        </TopUpLink>
      ),
    });
  }
  return items;
}
