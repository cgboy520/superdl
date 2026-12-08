/** Payment issues tab: orders whose channel result and order state disagree, channel reversals and negative balances, each with its handling action. */

import { useQueryClient } from "@tanstack/react-query";
import { Button, Table, Tag } from "antd";
import { useTranslation } from "react-i18next";

import { formatDateTime, space, useFormat } from "@superdl/ui";
import { EmptyState, GatedButton, Mono, RowActions, TableErrorEmpty } from "@superdl/ui/components";

import { type AnomalyRow, isApiError, useAnomalies, useResolveReversal } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { BackfillButton, useOrderActions } from "../../components/orderActions";
import { tenantColumn } from "../../components/TenantLink";
import { useFinanceFilters } from "./-financeFilters";

const ANOMALY_META = {
  lost_callback: { labelKey: "finance.anomalyLostCallback", color: "orange" },
  closed_order: { labelKey: "finance.anomalyClosedOrder", color: "default" },
  failed_order: { labelKey: "finance.anomalyFailedOrder", color: "volcano" },
  channel_reversed: { labelKey: "finance.anomalyChannelReversed", color: "magenta" },
  negative_balance: { labelKey: "finance.anomalyNegativeBalance", color: "red" },
} as const;

export function AnomaliesTab() {
  const { t } = useTranslation();
  const { formatMoney } = useFormat();
  const qc = useQueryClient();
  const { setFilters } = useFinanceFilters();
  const { data, queryKey, isLoading, isError, error, refetch } = useAnomalies();
  const rows: AnomalyRow[] = data ?? [];
  const refresh = () => void qc.invalidateQueries({ queryKey });
  const actions = useOrderActions(refresh);
  const reversal = useResolveReversal();

  const reversalButton = (r: AnomalyRow, orderNo: string, action: "release" | "chargeback") => (
    <ActionButton
      label={action === "release" ? t("finance.reversalRelease") : t("finance.reversalChargeback")}
      title={action === "release" ? t("finance.reversalRelease") : t("finance.reversalChargeback")}
      mode="reason"
      type={action === "release" ? "primary" : undefined}
      danger={action === "chargeback"}
      target={`${orderNo} · ${formatMoney(r.amount)}`}
      consequence={action === "release" ? t("finance.reversalReleaseNote") : t("finance.reversalChargebackNote")}
      disabledReason={actions.gate}
      onSubmit={async (reason) => {
        await reversal.mutateAsync({ orderNo, action, reason: reason ?? "" });
        refresh();
      }}
    />
  );

  return (
    <>
      <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: space.md }}>
        <HelpLink topic="finance.anomaly">{t("finance.anomalyHelp")}</HelpLink>
      </div>
      <Table<AnomalyRow>
        rowKey={(r) => `${r.kind}:${r.order_no ?? r.user_id}`}
        loading={isLoading}
        dataSource={rows}
        locale={{
          emptyText: isError ? (
            <TableErrorEmpty
              isError
              isForbidden={isApiError(error) && error.status === 403}
              onRetry={() => void refetch()}
            />
          ) : (
            <EmptyState scene="list" compact description={t("finance.anomalyEmpty")} />
          ),
        }}
        columns={[
          {
            title: t("finance.colKind"),
            dataIndex: "kind",
            width: 150,
            render: (v: AnomalyRow["kind"]) => <Tag color={ANOMALY_META[v].color}>{t(ANOMALY_META[v].labelKey)}</Tag>,
          },
          {
            title: t("finance.colOrderNo"),
            dataIndex: "order_no",
            render: (v: string | null) => (v ? <Mono>{v}</Mono> : "-"),
          },
          tenantColumn(t("finance.colUser")),
          {
            title: t("finance.colAmount"),
            dataIndex: "amount",
            width: 120,
            align: "right",
            render: (v: string) => formatMoney(v),
          },
          { title: t("finance.colFoundAt"), dataIndex: "created_at", width: 170, render: formatDateTime },
          {
            title: t("finance.colAction"),
            width: 190,
            render: (_, r) => {
              if (r.kind === "negative_balance") {
                return (
                  <Button size="small" onClick={() => setFilters({ tab: "adjustments", a_uid: r.user_id })}>
                    {t("finance.toAdjust")}
                  </Button>
                );
              }
              const orderNo = r.order_no;
              if (!orderNo) return null;
              if (r.kind === "channel_reversed") {
                return (
                  <RowActions
                    primary={reversalButton(r, orderNo, "release")}
                    secondary={reversalButton(r, orderNo, "chargeback")}
                  />
                );
              }
              return (
                <RowActions
                  primary={<BackfillButton orderNo={orderNo} amount={r.amount} actions={actions} type="primary" />}
                  secondary={
                    <GatedButton size="small" reason={actions.gate} onClick={() => actions.verify(orderNo)}>
                      {t("finance.verify")}
                    </GatedButton>
                  }
                />
              );
            },
          },
        ]}
      />
    </>
  );
}
