/** Invoices tab: filters (status / period, in the URL), issue and reject per row, a switch between masked and unmasked title and email; email, tax ID and handling facts in the expanded row. */

import { useQueryClient } from "@tanstack/react-query";
import { Button, Form, Input, Select, Table, Tooltip } from "antd";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  adminColors,
  controlWidth,
  fontSize,
  formatDateTime,
  invoiceStatusMap,
  layout,
  useCsvExport,
  useFormat,
  useUrlCommittedInput,
  useUrlFilters,
} from "@superdl/ui";
import {
  EmptyState,
  FilterBar,
  GatedButton,
  KeyValue,
  Mono,
  RowActions,
  RowMoreMenu,
  StatusTag,
  TableErrorEmpty,
} from "@superdl/ui/components";

import {
  type InvoiceRow,
  exportInvoicesCsv,
  isApiError,
  useInvoices,
  useIssueInvoice,
  useRejectInvoice,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { LIST_CAPS, ListCapNote } from "../../components/ListCapNote";
import { RowActionModal } from "../../components/RowActionModal";
import { tenantColumn } from "../../components/TenantLink";
import { canWriteFinance, useAdminRole } from "../../stores/auth";
import { PERIOD_RE, useFinanceFilters } from "./-financeFilters";

/** Issue dialog: what to invoice, and the number of the invoice issued for it. */
function IssueInvoiceModal({
  target,
  onClose,
  onDone,
}: {
  target: InvoiceRow | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const [form] = Form.useForm<{ invoice_no: string }>();
  const issue = useIssueInvoice();
  if (!target) return null;
  return (
    <RowActionModal
      title={t("finance.invoiceIssue")}
      okText={t("finance.invoiceIssue")}
      note={
        <KeyValue
          items={[
            { label: t("finance.colPeriod"), value: target.period },
            { label: t("finance.colAmount"), value: formatMoney(target.amount) },
            { label: t("finance.colTitle"), value: target.title },
            { label: t("finance.invoiceTaxId"), value: target.tax_id },
            { label: t("finance.invoiceEmail"), value: target.email },
          ]}
        />
      }
      form={form}
      submit={(values) => issue.mutateAsync({ invoiceId: target.id, data: values })}
      successText={t("common.actionDone", { action: t("finance.invoiceIssue") })}
      failText={t("common.actionFailed", { action: t("finance.invoiceIssue") })}
      onClose={onClose}
      onDone={onDone}
    >
      <Form.Item
        name="invoice_no"
        label={t("finance.colInvoiceNo")}
        rules={[{ required: true, min: 2, message: t("finance.invoiceNoRule") }]}
      >
        <Input maxLength={64} />
      </Form.Item>
    </RowActionModal>
  );
}

export function InvoicesTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const role = useAdminRole();
  const gate = canWriteFinance(role) ? undefined : t("finance.financeOnly");
  const qc = useQueryClient();
  const { search, setFilters } = useFinanceFilters();
  const status = search.i_status;
  const urlPeriod = search.i_period;
  const filters = useUrlFilters({
    search: { i_status: status, i_period: urlPeriod },
    keys: ["i_status", "i_period"],
    commit: setFilters,
  });
  const commitPeriod = useCallback((next: string | undefined) => setFilters({ i_period: next }), [setFilters]);
  const { value: periodInput, setValue: setPeriodInput } = useUrlCommittedInput(urlPeriod, commitPeriod);
  const periodBad = periodInput.trim() !== "" && !PERIOD_RE.test(periodInput.trim());
  const [reveal, setReveal] = useState(false);
  const params = {
    ...(status ? { status } : {}),
    ...(urlPeriod ? { period: urlPeriod } : {}),
    ...(reveal ? { reveal: true } : {}),
  };
  const { data, queryKey, isLoading, isError, error, refetch } = useInvoices(params);
  const { doExport, exporting } = useCsvExport((tz, lang) => exportInvoicesCsv(params, tz, lang));
  const rows: InvoiceRow[] = data ?? [];
  const [issueTarget, setIssueTarget] = useState<InvoiceRow | null>(null);
  const reject = useRejectInvoice();
  const refresh = () => void qc.invalidateQueries({ queryKey });

  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        extra={
          <>
            <Button onClick={() => setReveal((on) => !on)}>
              {reveal ? t("finance.revealOff") : t("finance.revealOn")}
            </Button>
            <Tooltip title={reveal ? t("finance.exportPlain") : ""}>
              <Button onClick={() => void doExport()} loading={exporting}>
                {t("common.exportCsv")}
              </Button>
            </Tooltip>
          </>
        }
      >
        <Select
          allowClear
          placeholder={t("finance.colStatus")}
          style={{ width: controlWidth.sm }}
          value={status}
          onChange={(v) => setFilters({ i_status: v })}
          options={Object.entries(invoiceStatusMap).map(([v, m]) => ({ value: v, label: t(m.labelKey) }))}
        />
        <Form.Item
          style={{ marginBottom: 0 }}
          validateStatus={periodBad ? "error" : undefined}
          help={periodBad ? t("finance.periodRule") : undefined}
        >
          <Input.Search
            allowClear
            placeholder={t("finance.periodPlaceholder")}
            style={{ width: controlWidth.sm }}
            value={periodInput}
            onChange={(e) => setPeriodInput(e.target.value)}
            onSearch={(v) => commitPeriod(v.trim() || undefined)}
          />
        </Form.Item>
      </FilterBar>
      <Table<InvoiceRow>
        scroll={{ x: 980 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        loading={isLoading}
        locale={{
          emptyText: isError ? (
            <TableErrorEmpty
              isError
              isForbidden={isApiError(error) && error.status === 403}
              onRetry={() => void refetch()}
            />
          ) : (
            <EmptyState
              scene={filters.hasFilter ? "search" : "list"}
              compact
              secondaryAction={
                filters.hasFilter ? (
                  <Button size="small" onClick={filters.clear}>
                    {t("filter.clear", { ns: "shared" })}
                  </Button>
                ) : undefined
              }
            />
          ),
        }}
        dataSource={rows}
        expandable={{
          expandedRowRender: (r) => (
            <KeyValue
              layout="inline"
              columns={{ xs: 1, md: 2, xl: 4 }}
              items={[
                { label: t("finance.invoiceEmail"), value: r.email },
                { label: t("finance.invoiceTaxId"), value: r.tax_id, mono: true },
                {
                  label: t("finance.invoiceIssuedBy"),
                  value: r.issued_by
                    ? `${r.issued_by_name ?? `#${r.issued_by}`}${r.issued_at ? ` · ${formatDateTime(r.issued_at)}` : ""}`
                    : null,
                },
                { label: t("finance.invoiceRejectReason"), value: r.reject_reason },
              ]}
            />
          ),
        }}
        columns={[
          { title: t("finance.colPeriod"), dataIndex: "period", width: 100 },
          tenantColumn(t("finance.colUser")),
          {
            title: t("finance.colAmount"),
            dataIndex: "amount",
            width: 110,
            align: "right",
            render: (v: string) => formatMoney(v),
          },
          {
            title: t("finance.colTitle"),
            ellipsis: true,
            render: (_, r) => (
              <>
                {r.title}
                <span style={{ color: adminColors.textMuted, fontSize: fontSize.caption }}>
                  {" · "}
                  {r.title_type === "company" ? t("finance.invoiceCompany") : t("finance.invoicePersonal")}
                </span>
              </>
            ),
          },
          {
            title: t("finance.colStatus"),
            dataIndex: "status",
            width: 100,
            render: (v: string) => <StatusTag map={invoiceStatusMap} value={v} />,
          },
          {
            title: t("finance.colInvoiceNo"),
            dataIndex: "invoice_no",
            width: 170,
            render: (v: string | null) => (v ? <Mono>{v}</Mono> : "-"),
          },
          { title: t("finance.colAppliedAt"), dataIndex: "created_at", width: 160, render: formatDateTime },
          {
            title: t("finance.colAction"),
            width: 140,
            fixed: "right",
            render: (_, r) => {
              if (r.status !== "submitted") return null;
              return (
                <RowActions
                  primary={
                    <GatedButton size="small" type="primary" reason={gate} onClick={() => setIssueTarget(r)}>
                      {t("finance.invoiceIssue")}
                    </GatedButton>
                  }
                  more={
                    <RowMoreMenu>
                      <ActionButton
                        label={t("finance.invoiceReject")}
                        title={t("finance.invoiceRejectTitle")}
                        mode="reason"
                        type="text"
                        danger
                        target={`${r.period} · ${formatMoney(r.amount)}`}
                        consequence={t("finance.invoiceRejectNote")}
                        disabledReason={gate}
                        onSubmit={async (reason) => {
                          await reject.mutateAsync({ invoiceId: r.id, data: { reason: reason ?? "" } });
                          refresh();
                        }}
                      />
                    </RowMoreMenu>
                  }
                />
              );
            },
          },
        ]}
      />
      <ListCapNote rows={rows.length} cap={LIST_CAPS.invoices} />
      <IssueInvoiceModal target={issueTarget} onClose={() => setIssueTarget(null)} onDone={refresh} />
    </>
  );
}
