/** Instance items of the AttentionBar: expiring subscriptions ("Renew now" / "Enable auto-renew") and instances frozen for arrears. Failed instances are rows of the list, not banner items. */

import { isBillingPeriod, periodMap, space } from "@superdl/ui";
import { Link } from "@tanstack/react-router";
import { App, Button, Space } from "antd";
import { useTranslation } from "react-i18next";

import type { InstanceOut } from "@superdl/api-client";
import { formatDateTime } from "@superdl/ui";
import { useFormat } from "@superdl/ui";
import { useSetAutoRenew } from "../api/mutations";
import { useExpiringInstances, usePolicies } from "../api/queries";
import type { AttentionItem } from "@superdl/ui/components";

export function useInstanceAttention(rows: InstanceOut[], onRenew: (i: InstanceOut) => void): AttentionItem[] {
  const { t } = useTranslation(["web", "shared"]);
  const { formatExpiry, formatReclaimCountdown } = useFormat();
  const { message } = App.useApp();
  const { data: policies } = usePolicies();
  const { data: soon } = useExpiringInstances(policies?.period_expire_warn_days);
  const autoRenew = useSetAutoRenew(soon?.[0]?.uuid ?? "", {
    onSuccess: () => {
      message.success(t("period.autoRenewOn"));
    },
  });
  const items: AttentionItem[] = [];
  for (const inst of (soon ?? []).slice(0, 3)) {
    const sub = inst.subscription;
    if (!sub) continue;
    const periodKey = isBillingPeriod(sub.period) ? periodMap[sub.period].labelKey : null;
    items.push({
      key: `expiring:${inst.uuid}`,
      severity: "warning",
      title: t("attention.expiring", {
        name: inst.name,
        period: periodKey ? t(periodKey) : sub.period,
        left: formatExpiry(sub.expires_at) ?? "",
        time: formatDateTime(sub.expires_at),
      }),
      action: (
        <Space size={space.sm}>
          <Button size="small" type="primary" onClick={() => onRenew(inst)}>
            {t("period.renewNow")}
          </Button>
          {!sub.auto_renew && inst.uuid === soon?.[0]?.uuid && (
            <Button size="small" loading={autoRenew.isPending} onClick={() => autoRenew.mutate(true)}>
              {t("period.autoRenewOnMenu")}
            </Button>
          )}
        </Space>
      ),
    });
  }
  for (const inst of rows.filter((r) => r.status === "frozen").slice(0, 3)) {
    items.push({
      key: `frozen:${inst.uuid}`,
      severity: "error",
      title: t("attention.frozen", {
        name: inst.name,
        left: inst.frozen_deadline ? formatReclaimCountdown(inst.frozen_deadline) : "",
      }),
      action: (
        <Link to="/billing">
          <Button size="small" type="primary" danger>
            {t("attention.goRecharge")}
          </Button>
        </Link>
      ),
    });
  }
  return items;
}
