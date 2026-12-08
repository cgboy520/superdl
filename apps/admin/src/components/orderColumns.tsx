/** Recharge order columns (order list and user drawer): withTenant adds the user column, actions adds check / backfill. */

import { formatDateTime, metaOf, orderStatusMap, paymentChannelMap, useFormat } from "@superdl/ui";
import { GatedButton, Mono, RowActions, StatusTag } from "@superdl/ui/components";
import type { TableColumnsType } from "antd";
import { useTranslation } from "react-i18next";

import type { OrderRow } from "../api";
import { BackfillButton, type OrderActions } from "./orderActions";
import { tenantColumn } from "./TenantLink";

export function useOrderColumns({
  withTenant,
  actions,
}: {
  withTenant: boolean;
  /** Given = the action column is rendered. */
  actions?: OrderActions;
}): TableColumnsType<OrderRow> {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  return [
    {
      title: t("finance.colOrderNo"),
      dataIndex: "order_no",
      ...(actions ? { fixed: "left" as const, width: 232 } : {}),
      render: (v: string) => <Mono>{v}</Mono>,
    },
    ...(withTenant ? [tenantColumn<OrderRow>(t("finance.colUser"))] : []),
    { title: t("finance.colAmount"), dataIndex: "amount", align: "right", render: (v: string) => formatMoney(v) },
    {
      title: t("finance.colMethod"),
      dataIndex: "channel",
      render: (v: string) => {
        const m = metaOf(paymentChannelMap, v);
        return m ? t(m.labelKey) : v;
      },
    },
    {
      title: t("finance.colStatus"),
      dataIndex: "status",
      render: (v: string) => <StatusTag map={orderStatusMap} value={v} />,
    },
    { title: t("finance.colCreatedAt"), dataIndex: "created_at", render: formatDateTime },
    ...(actions
      ? [
          {
            title: t("finance.colAction"),
            key: "actions",
            fixed: "right" as const,
            width: 150,
            render: (_: unknown, r: OrderRow) => (
              <RowActions
                primary={
                  <GatedButton size="small" reason={actions.gate} onClick={() => actions.verify(r.order_no)}>
                    {t("finance.verify")}
                  </GatedButton>
                }
                secondary={
                  r.status === "paid" ? undefined : (
                    <BackfillButton orderNo={r.order_no} amount={r.amount} actions={actions} />
                  )
                }
              />
            ),
          },
        ]
      : []),
  ];
}
