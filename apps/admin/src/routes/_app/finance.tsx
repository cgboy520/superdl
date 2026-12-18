/** Finance page: daily reconciliation card (?day=) and the tabs (orders / refunds / invoices / adjustments / missed periods / payment issues), each in a sibling -Xxx.tsx; filter state in the URL (-financeFilters); the header refresh reloads every finance list on screen. */

import { WarningOutlined } from "@ant-design/icons";
import { type Query, useIsFetching, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Alert, Card, Space, Tabs, Tag, Tooltip } from "antd";
import dayjs from "dayjs";
import { useTranslation } from "react-i18next";

import {
  adminColors,
  invoiceStatusMap,
  orderStatusMap,
  payoutChannelMap,
  purchaseKindMap,
  refundStatusMap,
  space,
} from "@superdl/ui";
import { PageContainer } from "@superdl/ui/components";

import { useAnomalies } from "../../api";
import { canReadInvoices, useAdminRole } from "../../stores/auth";
import { SettlementGapsTab } from "./-SettlementGapsTab";
import {
  DAY_RE,
  FINANCE_TABS,
  FinanceSearch,
  FinanceTab,
  GAP_KINDS,
  GapKind,
  idParam,
  INVOICE_KINDS,
  InvoiceKindFilter,
  textParam,
} from "./-financeFilters";
import { ReconciliationCard } from "./-ReconciliationCard";
import { OrdersTab } from "./-OrdersTab";
import { AdjustmentsTab } from "./-AdjustmentsTab";
import { AnomaliesTab } from "./-AnomaliesTab";
import { RefundsTab } from "./-RefundsTab";
import { InvoicesTab } from "./-InvoicesTab";

const FINANCE_QUERIES = [
  "orders",
  "purchases",
  "invoice",
  "refunds",
  "invoices",
  "adjustments",
  "settlement-gaps",
  "anomalies",
  "reconciliation",
];
const isFinanceQuery = (q: Query) => q.queryKey[0] === "admin" && FINANCE_QUERIES.includes(String(q.queryKey[1]));

export const Route = createFileRoute("/_app/finance")({
  validateSearch: (search: Record<string, unknown>): FinanceSearch => ({
    tab: FINANCE_TABS.includes(search.tab as FinanceTab) ? (search.tab as FinanceTab) : undefined,
    day: typeof search.day === "string" && DAY_RE.test(search.day) ? search.day : undefined,
    o_status: typeof search.o_status === "string" && search.o_status in orderStatusMap ? search.o_status : undefined,
    o_no: typeof search.o_no === "string" && search.o_no ? search.o_no : undefined,
    o_day: typeof search.o_day === "string" && DAY_RE.test(search.o_day) ? search.o_day : undefined,
    o_view: search.o_view === "purchases" ? "purchases" : undefined,
    p_uid: idParam(search.p_uid),
    p_no: textParam(search.p_no),
    p_kind: typeof search.p_kind === "string" && search.p_kind in purchaseKindMap ? search.p_kind : undefined,
    p_day: typeof search.p_day === "string" && DAY_RE.test(search.p_day) ? search.p_day : undefined,
    r_status: typeof search.r_status === "string" && search.r_status in refundStatusMap ? search.r_status : undefined,
    r_day: typeof search.r_day === "string" && DAY_RE.test(search.r_day) ? search.r_day : undefined,
    r_channel:
      typeof search.r_channel === "string" && search.r_channel in payoutChannelMap ? search.r_channel : undefined,
    i_status: typeof search.i_status === "string" && search.i_status in invoiceStatusMap ? search.i_status : undefined,
    i_kind: INVOICE_KINDS.includes(search.i_kind as InvoiceKindFilter)
      ? (search.i_kind as InvoiceKindFilter)
      : undefined,
    i_q: textParam(search.i_q),
    i_uid: idParam(search.i_uid),
    a_day: typeof search.a_day === "string" && DAY_RE.test(search.a_day) ? search.a_day : undefined,
    a_uid: idParam(search.a_uid),
    g_kind: GAP_KINDS.includes(search.g_kind as GapKind) ? (search.g_kind as GapKind) : undefined,
    g_open: search.g_open === "0" ? "0" : undefined,
  }),
  component: FinancePage,
});

function FinancePage() {
  const { t } = useTranslation(["admin", "shared"]);
  const navigate = useNavigate({ from: "/finance" });
  const tab = Route.useSearch({ select: (s) => s.tab });
  const day = Route.useSearch({ select: (s) => s.day });
  const role = useAdminRole();
  const qc = useQueryClient();
  const fetching = useIsFetching({ predicate: isFinanceQuery });
  const updatedAt = qc
    .getQueryCache()
    .findAll({ predicate: isFinanceQuery, type: "active" })
    .reduce((at, q) => Math.max(at, q.state.dataUpdatedAt), 0);
  const anomaliesQ = useAnomalies();
  const { data: anomalies, isError: anomaliesError } = anomaliesQ;
  const anomalyCount = anomalies?.length ?? 0;
  const showInvoices = canReadInvoices(role);
  const activeTab = tab ?? "orders";
  const invoicesDenied = activeTab === "invoices" && !showInvoices;
  return (
    <PageContainer
      width="full"
      title={t("menu.finance")}
      freshness={{
        updatedAt,
        intervalMs: false,
        onRefresh: () => void qc.invalidateQueries({ predicate: isFinanceQuery }),
        refreshing: fetching > 0,
      }}
    >
      <ReconciliationCard
        day={day}
        onDayChange={(d) =>
          void navigate({
            to: "/finance",
            replace: true,
            search: (prev) => ({ ...prev, day: d === dayjs().format("YYYY-MM-DD") ? undefined : d }),
          })
        }
      />
      <Card style={{ marginTop: 16 }}>
        {invoicesDenied && (
          <Alert type="warning" showIcon style={{ marginBottom: 12 }} title={t("finance.invoicesDenied")} />
        )}
        <Tabs
          activeKey={invoicesDenied ? "orders" : activeTab}
          onChange={(key) =>
            void navigate({
              to: "/finance",
              replace: true,
              search: (prev) => (key === "orders" ? { day: prev.day } : { day: prev.day, tab: key as FinanceTab }),
            })
          }
          items={[
            { key: "orders", label: t("finance.tabOrders"), children: <OrdersTab /> },
            { key: "refunds", label: t("finance.tabRefunds"), children: <RefundsTab /> },
            ...(showInvoices ? [{ key: "invoices", label: t("finance.tabInvoices"), children: <InvoicesTab /> }] : []),
            { key: "adjustments", label: t("finance.tabAdjustments"), children: <AdjustmentsTab /> },
            { key: "gaps", label: t("finance.tabGaps"), children: <SettlementGapsTab /> },
            {
              key: "anomalies",
              label: (
                <Space size={space.sm}>
                  {t("finance.tabAnomalies")}
                  {anomaliesError ? (
                    <Tooltip title={t("common.loadFailed", { ns: "shared" })}>
                      <WarningOutlined style={{ color: adminColors.alertAccent }} />
                    </Tooltip>
                  ) : (
                    anomalyCount > 0 && <Tag color="red">{anomalyCount}</Tag>
                  )}
                </Space>
              ),
              children: <AnomaliesTab />,
            },
          ]}
        />
      </Card>
    </PageContainer>
  );
}
