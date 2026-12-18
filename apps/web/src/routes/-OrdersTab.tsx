/** Orders tab: prepaid purchase orders and top-up orders (continue or close an unpaid one). */

import { useTranslation } from "react-i18next";
import { Button, Segmented, Space, Tag } from "antd";
import { useMemo, useState } from "react";

import { type PurchaseOut, type RechargeListOut } from "@superdl/api-client";
import {
  compareAmounts,
  flattenPages,
  formatDateTime,
  metaOf,
  orderStatusMap,
  periodMap,
  purchaseKindMap,
  purchaseStatusMap,
  space,
} from "@superdl/ui";
import { useFormat } from "@superdl/ui";

import { useCloseRecharge } from "../api/mutations";
import { usePurchasePages, useRechargePages } from "../api/queries";
import { ResponsiveCursorTable } from "../components/ResponsiveTable";
import { useChannelLabel } from "./-RechargeModal";

type OrdersView = "purchases" | "recharges";

function isPeriod(v: unknown): v is keyof typeof periodMap {
  return typeof v === "string" && Object.hasOwn(periodMap, v);
}

/** What was bought: the instance and its term, or the public IP address. */
function usePurchaseItem() {
  const { t } = useTranslation(["web", "shared"]);
  return (p: PurchaseOut): string => {
    const d = p.detail;
    if (p.kind.startsWith("public_ip")) return typeof d.address === "string" ? d.address : "—";
    const name = p.instance_name ?? "—";
    if (!isPeriod(d.period)) return name;
    return t("billing.orderTerm", { name, period: t(periodMap[d.period].labelKey), n: d.period_count ?? 1 });
  };
}

function PurchasesTable() {
  const { t } = useTranslation(["web", "shared"]);
  const { formatMoney } = useFormat();
  const item = usePurchaseItem();
  const pages = usePurchasePages(20);
  const rows = useMemo(() => flattenPages(pages.data), [pages.data]);
  return (
    <ResponsiveCursorTable
      query={pages}
      rows={rows}
      empty={t("billing.orderNonePurchases")}
      rowKey="id"
      size="small"
      scroll={{ x: 860 }}
      columns={[
        { title: t("billing.colOrderNo"), dataIndex: "order_no" },
        { title: t("billing.colTime"), dataIndex: "created_at", render: formatDateTime },
        {
          title: t("billing.colType"),
          render: (_, r) => {
            const m = metaOf(purchaseKindMap, r.kind);
            return <Tag color={m?.color}>{m ? t(m.labelKey) : r.kind}</Tag>;
          },
        },
        { title: t("billing.orderItem"), render: (_, r) => item(r), ellipsis: true },
        { title: t("billing.colAmount"), render: (_, r) => formatMoney(r.amount) },
        {
          title: t("billing.colStatus"),
          render: (_, r) => {
            const m = metaOf(purchaseStatusMap, r.status);
            const label = m ? t(m.labelKey) : r.status;
            return r.status === "refunded" ? `${label} ${formatMoney(r.refunded_amount)}` : label;
          },
        },
      ]}
    />
  );
}

function RechargesTable({ onResume }: { onResume: (orderNo: string) => void }) {
  const { t } = useTranslation(["web", "shared"]);
  const { formatMoney } = useFormat();
  const pages = useRechargePages(undefined, 20);
  const rows = useMemo(() => flattenPages(pages.data), [pages.data]);
  const close = useCloseRecharge();
  const channelLabel = useChannelLabel();
  const open = (r: RechargeListOut) => r.status === "pending" && new Date(r.expires_at).getTime() > Date.now();
  return (
    <ResponsiveCursorTable
      query={pages}
      rows={rows}
      empty={t("billing.orderNoneRecharges")}
      rowKey="order_no"
      size="small"
      scroll={{ x: 860 }}
      columns={[
        { title: t("billing.colOrderNo"), dataIndex: "order_no" },
        { title: t("billing.colTime"), dataIndex: "created_at", render: formatDateTime },
        {
          title: t("billing.orderChannel"),
          render: (_, r) => channelLabel(r.channel),
        },
        { title: t("billing.colAmount"), render: (_, r) => formatMoney(r.amount) },
        {
          title: t("billing.colStatus"),
          render: (_, r) => {
            const m = metaOf(orderStatusMap, r.status);
            const label = <Tag color={m?.color}>{m ? t(m.labelKey) : r.status}</Tag>;
            if (compareAmounts(r.refunded, "0") <= 0) return label;
            return (
              <Space size={space.xs}>
                {label}
                {t("billing.orderRefunded", { amount: formatMoney(r.refunded) })}
              </Space>
            );
          },
        },
        {
          title: t("billing.colAction"),
          render: (_, r) =>
            open(r) ? (
              <Space size={0}>
                <Button size="small" type="link" onClick={() => onResume(r.order_no)}>
                  {t("billing.orderContinue")}
                </Button>
                <Button size="small" type="link" loading={close.isPending} onClick={() => close.mutate(r.order_no)}>
                  {t("billing.orderClose")}
                </Button>
              </Space>
            ) : null,
        },
      ]}
    />
  );
}

export function OrdersTab({ onResume }: { onResume: (orderNo: string) => void }) {
  const { t } = useTranslation(["web", "shared"]);
  const [view, setView] = useState<OrdersView>("purchases");
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      <Segmented<OrdersView>
        value={view}
        onChange={setView}
        options={[
          { value: "purchases", label: t("billing.orderPurchases") },
          { value: "recharges", label: t("billing.orderRecharges") },
        ]}
      />
      {view === "purchases" ? <PurchasesTable /> : <RechargesTable onResume={onResume} />}
    </Space>
  );
}
