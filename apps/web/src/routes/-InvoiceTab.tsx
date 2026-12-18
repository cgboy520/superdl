/** Invoice tab: what can be invoiced, the request dialog, saved titles and my invoices (withdraw, red-flush, files). */

import { useTranslation } from "react-i18next";
import {
  App,
  Button,
  Card,
  Dropdown,
  Input,
  InputNumber,
  Modal,
  Radio,
  Select,
  Space,
  Statistic,
  Tag,
  Typography,
} from "antd";
import { useMemo, useState } from "react";

import {
  getInvoiceFileApiV1BillingInvoicesInvoiceIdFilesFileIdGet,
  type InvoiceOut,
  type InvoiceReverseRequestReason,
  type InvoiceSummaryOut,
  type InvoiceTitleOut,
} from "@superdl/api-client";
import {
  compareAmounts,
  flattenPages,
  fontSize,
  formatDateTime,
  idemKeyOf,
  invoiceKindMap,
  invoiceStatusMap,
  metaOf,
  saveBase64File,
  space,
  useApiErrorText,
} from "@superdl/ui";
import { DataErrorAlert, moneyOr } from "@superdl/ui/components";
import { useFormat } from "@superdl/ui";

import { useCancelInvoice, useCreateInvoice, useRequestInvoiceReverse } from "../api/mutations";
import { useInvoicePages, useInvoiceSummary, useInvoiceTitles, useMe } from "../api/queries";
import { ResponsiveCursorTable } from "../components/ResponsiveTable";
import { HelpLink } from "../features/help/HelpLink";
import { InvoiceTitlesModal, titleLabel } from "./-InvoiceTitles";

export const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const MONTHS_SHOWN = 6;

/** Request dialog: kind, a saved title, the amount (everything available by default), email and remark. */
export function InvoiceApplyModal({
  summary,
  titles,
  open,
  onClose,
  onManageTitles,
}: {
  summary: InvoiceSummaryOut;
  titles: InvoiceTitleOut[];
  open: boolean;
  onClose: () => void;
  onManageTitles: () => void;
}) {
  const { t } = useTranslation(["web", "shared"]);
  const { currencySymbol, formatMoney, minorUnits } = useFormat();
  const { message } = App.useApp();
  const { data: me } = useMe();
  const [kind, setKind] = useState<"ordinary" | "special">("ordinary");
  const [titleId, setTitleId] = useState<number>();
  const [amount, setAmount] = useState<string | null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const [remark, setRemark] = useState("");
  const [submitSeq, setSubmitSeq] = useState(0);
  const create = useCreateInvoice({
    onSuccess: () => {
      message.success(t("billing.invoiceCreated"));
      setAmount(null);
      setRemark("");
      setSubmitSeq((s) => s + 1);
      onClose();
    },
  });

  const chosenId = titleId ?? titles.find((x) => x.is_default)?.id ?? titles[0]?.id;
  const title = titles.find((x) => x.id === chosenId);
  const value = amount ?? summary.available;
  const mail = (email ?? me?.email ?? "").trim();
  const special = kind === "special";
  const titleProblem = !title
    ? t("billing.invoiceNeedTitle")
    : special && !title.special_ready
      ? t("billing.invoiceSpecialNeedsTitle")
      : undefined;
  const amountOk =
    compareAmounts(value, "0") > 0 &&
    compareAmounts(value, summary.available) <= 0 &&
    compareAmounts(value, summary.min_amount) >= 0;
  const canSubmit = !titleProblem && amountOk && EMAIL_RE.test(mail);

  const submit = () => {
    if (!canSubmit || chosenId == null) return;
    const body = {
      kind,
      title_id: chosenId,
      amount: value,
      email: mail,
      remark: remark.trim() || null,
    };
    create.mutate({
      body,
      idempotencyKey: idemKeyOf("invoice", [submitSeq, kind, chosenId, value, mail, body.remark]),
    });
  };

  return (
    <Modal
      title={t("billing.invoiceApplyTitle")}
      open={open}
      onCancel={onClose}
      okText={t("billing.invoiceSubmit")}
      okButtonProps={{ disabled: !canSubmit, loading: create.isPending }}
      onOk={submit}
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        {summary.kinds.length > 1 && (
          <Radio.Group
            optionType="button"
            value={kind}
            onChange={(e) => setKind(e.target.value as "ordinary" | "special")}
            options={summary.kinds.map((k) => ({ value: k, label: t(invoiceKindMap[k].labelKey) }))}
          />
        )}
        <Space.Compact style={{ width: "100%" }}>
          <Select
            style={{ width: "100%" }}
            placeholder={t("billing.invoiceTitleSelect")}
            aria-label={t("billing.invoiceTitleLabel")}
            value={chosenId}
            onChange={(v: number) => setTitleId(v)}
            options={titles.map((x) => ({ value: x.id, label: titleLabel(x, t("billing.invoiceTitleTypePersonal")) }))}
            notFoundContent={t("billing.invoiceNoTitles")}
          />
          <Button onClick={onManageTitles}>{t("billing.invoiceTitlesManage")}</Button>
        </Space.Compact>
        {titleProblem && (
          <Typography.Text type="danger" style={{ fontSize: fontSize.caption }}>
            {titleProblem}
          </Typography.Text>
        )}
        <Space wrap align="center">
          <InputNumber
            style={{ width: 200 }}
            stringMode
            precision={minorUnits}
            min={summary.min_amount === "0.00" ? undefined : summary.min_amount}
            max={summary.available}
            value={value}
            onChange={(v) => setAmount(v ?? "0")}
            prefix={currencySymbol}
            aria-label={t("billing.invoiceAmount")}
          />
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {t("billing.invoiceMaxHint", { amount: formatMoney(summary.available) })}
          </Typography.Text>
        </Space>
        <Input
          value={email ?? me?.email ?? ""}
          onChange={(e) => setEmail(e.target.value)}
          placeholder={t("billing.invoiceEmailPlaceholder")}
          maxLength={128}
          status={mail !== "" && !EMAIL_RE.test(mail) ? "error" : undefined}
          aria-label={t("billing.invoiceEmail")}
        />
        <Input
          value={remark}
          onChange={(e) => setRemark(e.target.value)}
          placeholder={t("billing.invoiceRemarkPlaceholder")}
          maxLength={100}
          aria-label={t("billing.invoiceRemark")}
        />
      </Space>
    </Modal>
  );
}

const REVERSE_REASONS: readonly InvoiceReverseRequestReason[] = ["title_error", "amount_error", "refund", "other"];

/** Red-flush request: a reason, an optional note and, for a special invoice the buyer already used, the red-letter confirmation number. */
function ReverseModal({ target, onClose }: { target: InvoiceOut | null; onClose: () => void }) {
  const { t } = useTranslation(["web", "shared"]);
  const { message } = App.useApp();
  const [reason, setReason] = useState<InvoiceReverseRequestReason>("title_error");
  const [note, setNote] = useState("");
  const [confirmNo, setConfirmNo] = useState("");
  const reverse = useRequestInvoiceReverse({
    onSuccess: () => {
      message.success(t("billing.invoiceReverseRequested"));
      setNote("");
      setConfirmNo("");
      onClose();
    },
  });
  const reasonLabel = (r: InvoiceReverseRequestReason) =>
    r === "title_error"
      ? t("billing.invoiceReverseReasonTitle")
      : r === "amount_error"
        ? t("billing.invoiceReverseReasonAmount")
        : r === "refund"
          ? t("billing.invoiceReverseReasonRefund")
          : t("billing.invoiceReverseReasonOther");
  const confirmOk = confirmNo.trim() === "" || /^[0-9A-Za-z]{8,32}$/.test(confirmNo.trim());
  return (
    <Modal
      title={t("billing.invoiceReverseTitle")}
      open={target != null}
      onCancel={onClose}
      okText={t("billing.invoiceReverseSubmit")}
      okButtonProps={{ disabled: !confirmOk, loading: reverse.isPending }}
      onOk={() =>
        target &&
        reverse.mutate({
          invoiceId: target.id,
          body: {
            reason,
            note: note.trim() || null,
            red_confirmation_no: confirmNo.trim() || null,
          },
        })
      }
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        <Select
          style={{ width: "100%" }}
          value={reason}
          onChange={(v: InvoiceReverseRequestReason) => setReason(v)}
          aria-label={t("billing.invoiceReverseReason")}
          options={REVERSE_REASONS.map((r) => ({ value: r, label: reasonLabel(r) }))}
        />
        <Input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={200}
          placeholder={t("billing.invoiceReverseNote")}
          aria-label={t("billing.invoiceReverseNote")}
        />
        {target?.kind === "special" && (
          <Input
            value={confirmNo}
            onChange={(e) => setConfirmNo(e.target.value)}
            maxLength={32}
            status={confirmOk ? undefined : "error"}
            placeholder={t("billing.invoiceRedConfirmPlaceholder")}
            aria-label={t("billing.invoiceRedConfirm")}
          />
        )}
      </Space>
    </Modal>
  );
}

function FilesButton({ invoice }: { invoice: InvoiceOut }) {
  const { t } = useTranslation(["web", "shared"]);
  const { message } = App.useApp();
  const errText = useApiErrorText();
  const files = invoice.files ?? [];
  if (files.length === 0) return null;
  const download = async (fileId: number) => {
    try {
      saveBase64File(await getInvoiceFileApiV1BillingInvoicesInvoiceIdFilesFileIdGet(invoice.id, fileId));
    } catch (e) {
      message.error(errText(e));
    }
  };
  return (
    <Dropdown
      menu={{
        items: files.map((f) => ({
          key: String(f.id),
          label: `${f.role === "red" ? t("billing.invoiceFileRed") : t("billing.invoiceFileBlue")} · ${f.format.toUpperCase()}`,
        })),
        onClick: ({ key }) => void download(Number(key)),
      }}
    >
      <Button size="small" type="link">
        {t("billing.invoiceDownload")}
      </Button>
    </Dropdown>
  );
}

/** Invoices: amount card, request and titles dialogs, my invoice list. */
export function InvoiceTab() {
  const { t } = useTranslation(["web", "shared"]);
  const { formatMoney } = useFormat();
  const summaryQ = useInvoiceSummary();
  const titlesQ = useInvoiceTitles();
  const titles = useMemo<InvoiceTitleOut[]>(() => titlesQ.data ?? [], [titlesQ.data]);
  const summary = summaryQ.data;
  const [applyOpen, setApplyOpen] = useState(false);
  const [titlesOpen, setTitlesOpen] = useState(false);
  const [reverseTarget, setReverseTarget] = useState<InvoiceOut | null>(null);
  const invoices = useInvoicePages(20);
  const rows = useMemo(() => flattenPages(invoices.data), [invoices.data]);
  const cancel = useCancelInvoice();
  const canApply = summary != null && compareAmounts(summary.available, "0") > 0;
  const shortfall = summary != null && compareAmounts(summary.shortfall, "0") > 0;

  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      <Card size="small">
        {summaryQ.isError ? (
          <DataErrorAlert onRetry={() => void summaryQ.refetch()} />
        ) : (
          <>
            <Space style={{ width: "100%", justifyContent: "space-between" }} align="start" wrap>
              <Space size={space.xl} wrap>
                <Statistic
                  title={t("billing.invoiceAvailable")}
                  value={moneyOr(formatMoney(summary?.available ?? "0.00"), summary != null)}
                />
                <Statistic
                  title={t("billing.invoiceInvoiced")}
                  value={moneyOr(formatMoney(summary?.invoiced ?? "0.00"), summary != null)}
                />
              </Space>
              <Space wrap>
                <Button onClick={() => setTitlesOpen(true)}>{t("billing.invoiceTitlesManage")}</Button>
                <Button type="primary" disabled={!canApply} onClick={() => setApplyOpen(true)}>
                  {t("billing.invoiceApply")}
                </Button>
              </Space>
            </Space>
            {shortfall && (
              <Typography.Text type="warning" style={{ display: "block", marginTop: 12 }}>
                {t("billing.invoiceShortfallLine", { amount: formatMoney(summary.shortfall) })}
              </Typography.Text>
            )}
            {summary && summary.months.length > 0 && (
              <Space wrap size={space.sm} style={{ marginTop: 12 }}>
                <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                  {t("billing.invoiceMonthly")}
                </Typography.Text>
                {summary.months.slice(0, MONTHS_SHOWN).map((m) => (
                  <Tag key={m.month}>{`${m.month} · ${formatMoney(m.consumed)}`}</Tag>
                ))}
              </Space>
            )}
            <Typography.Text type="secondary" style={{ display: "block", marginTop: 8, fontSize: fontSize.caption }}>
              {t("billing.invoiceRule")} <HelpLink topic="billing" anchor="invoice" />
            </Typography.Text>
          </>
        )}
      </Card>
      <ResponsiveCursorTable
        query={invoices}
        rows={rows}
        empty={t("billing.invoiceNone")}
        rowKey="id"
        size="small"
        scroll={{ x: 980 }}
        expandable={{
          rowExpandable: (r) => Boolean(r.reject_reason || r.reverse_comment || r.red_invoice_number || r.remark),
          expandedRowRender: (r) => (
            <Space orientation="vertical" size={space.xs}>
              {r.reject_reason && <span>{t("billing.invoiceRejectedBecause", { reason: r.reject_reason })}</span>}
              {r.reverse_comment && <span>{t("billing.invoiceReverseComment", { reason: r.reverse_comment })}</span>}
              {r.red_invoice_number && <span>{t("billing.invoiceRedNumber", { no: r.red_invoice_number })}</span>}
              {r.remark && <span>{t("billing.invoiceRemarkLine", { remark: r.remark })}</span>}
            </Space>
          ),
        }}
        columns={[
          { title: t("billing.colTime"), dataIndex: "created_at", render: formatDateTime },
          {
            title: t("billing.colType"),
            render: (_, r) => t(invoiceKindMap[r.kind].labelKey),
          },
          { title: t("billing.colTitle"), dataIndex: "title", ellipsis: true },
          { title: t("billing.colAmount"), render: (_, r) => formatMoney(r.amount) },
          {
            title: t("billing.colStatus"),
            render: (_, r) => {
              const m = metaOf(invoiceStatusMap, r.status);
              return <Tag color={m?.color}>{m ? t(m.labelKey) : r.status}</Tag>;
            },
          },
          { title: t("billing.colInvoiceNo"), render: (_, r) => r.invoice_number ?? "—" },
          {
            title: t("billing.colAction"),
            render: (_, r) => (
              <Space size={0} wrap>
                <FilesButton invoice={r} />
                {r.status === "pending" && (
                  <Button size="small" type="link" loading={cancel.isPending} onClick={() => cancel.mutate(r.id)}>
                    {t("billing.invoiceWithdraw")}
                  </Button>
                )}
                {r.status === "issued" && (
                  <Button size="small" type="link" onClick={() => setReverseTarget(r)}>
                    {t("billing.invoiceReverse")}
                  </Button>
                )}
              </Space>
            ),
          },
        ]}
      />
      {summary && (
        <InvoiceApplyModal
          summary={summary}
          titles={titles}
          open={applyOpen}
          onClose={() => setApplyOpen(false)}
          onManageTitles={() => setTitlesOpen(true)}
        />
      )}
      <InvoiceTitlesModal
        open={titlesOpen}
        titles={titles}
        loading={titlesQ.isLoading}
        cnRules={summary?.kinds.includes("special") ?? false}
        onClose={() => setTitlesOpen(false)}
      />
      <ReverseModal target={reverseTarget} onClose={() => setReverseTarget(null)} />
    </Space>
  );
}
