/** Invoices tab: filters (status / kind / number / user, in the URL), issue, send to the e-invoice system, reject, red-flush and files per row, a switch between masked and unmasked buyer details; the rest in the expanded row. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Input, Select, Space, Tooltip, Typography } from "antd";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  adminColors,
  controlWidth,
  flattenPages,
  fontSize,
  formatDateTime,
  invoiceKindMap,
  invoiceStatusMap,
  layout,
  space,
  useApiErrorText,
  useCsvExport,
  useFormat,
  useUrlCommittedInput,
  useUrlFilters,
} from "@superdl/ui";
import {
  CursorTable,
  EmptyState,
  FilterBar,
  GatedButton,
  KeyValue,
  Mono,
  RowActions,
  RowMoreMenu,
  StatusTag,
} from "@superdl/ui/components";

import {
  type InvoiceRow,
  downloadInvoiceFile,
  exportInvoicesCsv,
  useDeclineInvoiceReverse,
  useDeleteInvoiceFile,
  useInvoices,
  usePlatformConfig,
  useRejectInvoice,
  useSendInvoice,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { tenantColumn } from "../../components/TenantLink";
import { canWriteFinance, useAdminRole } from "../../stores/auth";
import { INVOICE_KINDS, idParam, useFinanceFilters } from "./-financeFilters";
import { IssueInvoiceModal, ReverseInvoiceModal, UploadInvoiceFileModal, useInvoiceTarget } from "./-InvoiceModals";
import { type InvoiceAction, invoiceActions, taxRatePercent } from "./-invoiceModel";
import { useSettingsCopy } from "./-settingsFields";

type Dialog = { kind: "issue" | "reverse" | "complete" | "upload"; row: InvoiceRow } | null;

/** The configured invoice provider when this role can read the configuration, else undefined. */
function useConfiguredProvider(): string | null | undefined {
  const role = useAdminRole();
  const configQ = usePlatformConfig({ enabled: role === "admin" });
  if (role !== "admin" || !configQ.data) return undefined;
  return configQ.data.items.find((it) => it.key === "invoice_provider")?.value ?? null;
}

function FileLinks({ row, gate, onChanged }: { row: InvoiceRow; gate?: string; onChanged: () => void }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { message } = App.useApp();
  const errText = useApiErrorText();
  const remove = useDeleteInvoiceFile();
  const files = row.files ?? [];
  if (files.length === 0) return null;
  return (
    <Space wrap size={space.sm}>
      {files.map((f) => (
        <Space key={f.id} size={space.xs}>
          <Button
            type="link"
            size="small"
            style={{ paddingInline: 0 }}
            onClick={() =>
              void downloadInvoiceFile(row.id, f.id).catch((e: unknown) =>
                message.error(errText(e, t("finance.invoiceDownloadFailed"))),
              )
            }
          >
            {`${f.role === "red" ? t("finance.invoiceFileRed") : t("finance.invoiceFileBlue")} · ${f.format.toUpperCase()}`}
          </Button>
          <ActionButton
            label={t("finance.invoiceFileDelete")}
            title={t("finance.invoiceFileDelete")}
            mode="confirm"
            type="link"
            danger
            target={f.filename}
            disabledReason={gate}
            onSubmit={async () => {
              await remove.mutateAsync({ invoiceId: row.id, fileId: f.id });
              onChanged();
            }}
          />
        </Space>
      ))}
    </Space>
  );
}

export function InvoicesTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const role = useAdminRole();
  const gate = canWriteFinance(role) ? undefined : t("finance.financeOnly");
  const qc = useQueryClient();
  const provider = useConfiguredProvider();
  const copy = useSettingsCopy();
  const describe = useInvoiceTarget();
  const { search, setFilters } = useFinanceFilters();
  const { i_status: status, i_kind: kind, i_q: urlQ, i_uid: uid } = search;
  const filters = useUrlFilters({
    search: { i_status: status, i_kind: kind, i_q: urlQ, i_uid: uid },
    keys: ["i_status", "i_kind", "i_q", "i_uid"],
    commit: setFilters,
  });
  const commitQ = useCallback((next: string | undefined) => setFilters({ i_q: next }), [setFilters]);
  const { value: qInput, setValue: setQInput } = useUrlCommittedInput(urlQ, commitQ);
  const commitUid = useCallback((next: string | undefined) => setFilters({ i_uid: idParam(next) }), [setFilters]);
  const { value: uidInput, setValue: setUidInput } = useUrlCommittedInput(
    uid === undefined ? undefined : String(uid),
    commitUid,
  );
  const [reveal, setReveal] = useState(false);
  const params = {
    ...(status ? { status: status as InvoiceRow["status"] } : {}),
    ...(kind ? { kind } : {}),
    ...(urlQ ? { q: urlQ } : {}),
    ...(uid ? { user_id: uid } : {}),
    ...(reveal ? { reveal: true } : {}),
  };
  const invoicesQ = useInvoices(params);
  const { doExport, exporting } = useCsvExport((tz, lang) => exportInvoicesCsv(params, tz, lang));
  const rows = flattenPages(invoicesQ.data);
  const total = invoicesQ.data?.pages[0]?.total ?? undefined;
  const [dialog, setDialog] = useState<Dialog>(null);
  const reject = useRejectInvoice();
  const decline = useDeclineInvoiceReverse();
  const send = useSendInvoice();
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["admin", "invoices"] });
    void qc.invalidateQueries({ queryKey: ["admin", "invoice"] });
  };

  const actionNode = (r: InvoiceRow, action: InvoiceAction, primary: boolean) => {
    switch (action) {
      case "issue":
      case "complete":
        return (
          <GatedButton
            key={action}
            size="small"
            type={primary ? "primary" : "text"}
            reason={gate}
            onClick={() => setDialog({ kind: action, row: r })}
          >
            {action === "issue" ? t("finance.invoiceIssue") : t("finance.invoiceReverseComplete")}
          </GatedButton>
        );
      case "reverse":
      case "upload":
        return (
          <GatedButton
            key={action}
            size="small"
            type="text"
            reason={gate}
            onClick={() => setDialog({ kind: action, row: r })}
          >
            {action === "reverse" ? t("finance.invoiceReverse") : t("finance.invoiceUpload")}
          </GatedButton>
        );
      case "send":
        return (
          <ActionButton
            key={action}
            label={t("finance.invoiceSend")}
            title={t("finance.invoiceSend")}
            type="text"
            target={describe(r)}
            disabledReason={gate}
            onSubmit={async () => {
              await send.mutateAsync({ invoiceId: r.id });
              refresh();
            }}
          />
        );
      case "reject":
        return (
          <ActionButton
            key={action}
            label={t("finance.invoiceReject")}
            title={t("finance.invoiceRejectTitle")}
            mode="reason"
            type="text"
            danger
            target={describe(r)}
            consequence={t("finance.invoiceRejectNote")}
            disabledReason={gate}
            onSubmit={async (reason) => {
              await reject.mutateAsync({ invoiceId: r.id, data: { reason: reason ?? "" } });
              refresh();
            }}
          />
        );
      case "decline":
        return (
          <ActionButton
            key={action}
            label={t("finance.invoiceReverseDecline")}
            title={t("finance.invoiceReverseDecline")}
            mode="reason"
            type="text"
            danger
            target={describe(r)}
            consequence={t("finance.invoiceReverseDeclineNote")}
            disabledReason={gate}
            onSubmit={async (reason) => {
              await decline.mutateAsync({ invoiceId: r.id, data: { reason: reason ?? "" } });
              refresh();
            }}
          />
        );
    }
  };

  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        count={total}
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
        <Select
          allowClear
          placeholder={t("finance.colKind")}
          style={{ width: controlWidth.sm }}
          value={kind}
          onChange={(v) => setFilters({ i_kind: v })}
          options={INVOICE_KINDS.map((v) => ({ value: v, label: t(invoiceKindMap[v].labelKey) }))}
        />
        <Input.Search
          allowClear
          placeholder={t("finance.invoiceSearch")}
          style={{ width: controlWidth.md }}
          value={qInput}
          onChange={(e) => setQInput(e.target.value)}
          onSearch={(v) => commitQ(v.trim() || undefined)}
        />
        <Input.Search
          allowClear
          placeholder={t("finance.userId")}
          style={{ width: controlWidth.sm }}
          value={uidInput}
          onChange={(e) => setUidInput(e.target.value.replace(/\D/g, ""))}
          onSearch={(v) => commitUid(v.trim() || undefined)}
        />
      </FilterBar>
      <CursorTable<InvoiceRow>
        query={invoicesQ}
        rows={rows}
        emptyNode={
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
        }
        scroll={{ x: 1180 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        expandable={{
          expandedRowRender: (r) => (
            <KeyValue
              layout="inline"
              columns={{ xs: 1, md: 2, xl: 3 }}
              items={[
                { label: t("finance.invoiceEmail"), value: r.email },
                { label: t("finance.invoiceTaxId"), value: r.tax_id, mono: true },
                { label: t("finance.invoiceAddress"), value: joined([r.buyer_address, r.buyer_phone]) },
                { label: t("finance.invoiceBank"), value: joined([r.buyer_bank, r.buyer_account]) },
                { label: t("finance.invoiceRemark"), value: r.remark },
                {
                  label: t("finance.invoiceTax"),
                  value: r.tax_amount ? joined([taxRatePercent(r.tax_rate), formatMoney(r.tax_amount)]) : null,
                },
                {
                  label: t("finance.invoiceIssuedBy"),
                  value: r.issued_at
                    ? joined([
                        r.issued_by ? (r.issued_by_name ?? `#${r.issued_by}`) : r.provider && copy.option(r.provider),
                        formatDateTime(r.issued_at),
                      ])
                    : null,
                },
                { label: t("finance.invoiceRejectReason"), value: r.reject_reason },
                { label: t("finance.invoiceReverseAsked"), value: r.reverse_reason },
                { label: t("finance.invoiceRedConfirmation"), value: r.red_confirmation_no, mono: true },
                { label: t("finance.invoiceReverseComment"), value: r.reverse_comment },
                {
                  label: t("finance.invoiceRedNumber"),
                  value: r.red_invoice_number
                    ? joined([
                        r.red_invoice_number,
                        r.reversed_by ? (r.reversed_by_name ?? `#${r.reversed_by}`) : null,
                        r.reversed_at ? formatDateTime(r.reversed_at) : null,
                      ])
                    : null,
                },
                { label: t("finance.invoiceProviderSerial"), value: r.provider_serial, mono: true },
                { label: t("finance.invoiceLastError"), value: r.last_error },
                {
                  label: t("finance.invoiceFiles"),
                  value: (r.files ?? []).length > 0 ? <FileLinks row={r} gate={gate} onChanged={refresh} /> : null,
                },
              ]}
            />
          ),
        }}
        columns={[
          {
            title: t("finance.colRequestNo"),
            dataIndex: "request_no",
            width: 220,
            render: (v: string) => <Mono>{v}</Mono>,
          },
          tenantColumn(t("finance.colUser")),
          {
            title: t("finance.colKind"),
            dataIndex: "kind",
            width: 130,
            render: (v: InvoiceRow["kind"]) => t(invoiceKindMap[v].labelKey),
          },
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
            width: 150,
            render: (v: string, r) => (
              <Space orientation="vertical" size={0}>
                <StatusTag map={invoiceStatusMap} value={v} />
                {r.provider_pending && (
                  <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                    {t("finance.invoiceWithProvider")}
                  </Typography.Text>
                )}
                {!r.provider_pending && r.last_error && (
                  <Typography.Text type="danger" ellipsis style={{ fontSize: fontSize.caption, maxWidth: 140 }}>
                    {r.last_error}
                  </Typography.Text>
                )}
              </Space>
            ),
          },
          {
            title: t("finance.colInvoiceNo"),
            dataIndex: "invoice_number",
            width: 190,
            render: (v: string | null) => (v ? <Mono>{v}</Mono> : "-"),
          },
          { title: t("finance.colAppliedAt"), dataIndex: "created_at", width: 160, render: formatDateTime },
          {
            title: t("finance.colAction"),
            width: 170,
            fixed: "right",
            render: (_, r) => {
              const { primary, more } = invoiceActions(r, provider);
              if (!primary && more.length === 0) return null;
              return (
                <RowActions
                  primary={primary ? actionNode(r, primary, true) : undefined}
                  more={
                    more.length > 0 ? <RowMoreMenu>{more.map((a) => actionNode(r, a, false))}</RowMoreMenu> : undefined
                  }
                />
              );
            },
          },
        ]}
      />
      <IssueInvoiceModal
        target={dialog?.kind === "issue" ? dialog.row : null}
        onClose={() => setDialog(null)}
        onDone={refresh}
      />
      <ReverseInvoiceModal
        target={dialog?.kind === "reverse" || dialog?.kind === "complete" ? dialog.row : null}
        complete={dialog?.kind === "complete"}
        onClose={() => setDialog(null)}
        onDone={refresh}
      />
      <UploadInvoiceFileModal
        target={dialog?.kind === "upload" ? dialog.row : null}
        onClose={() => setDialog(null)}
        onDone={refresh}
      />
    </>
  );
}

function joined(parts: (string | null | undefined)[]): string | null {
  const kept = parts.filter((p): p is string => Boolean(p));
  return kept.length > 0 ? kept.join(" · ") : null;
}
