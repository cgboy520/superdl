/** Invoice dialogs: issue by hand (with the buyer in full and the owner's invoiceable amount), red-flush or complete one, attach a layout file. */

import { App, Alert, Button, DatePicker, Form, Input, Select, Upload } from "antd";
import type { Dayjs } from "dayjs";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { fileToBase64, invoiceKindMap, useFormat } from "@superdl/ui";
import { KeyValue } from "@superdl/ui/components";

import { type InvoiceRow, useInvoiceDetail, useIssueInvoice, useReverseInvoice, useUploadInvoiceFile } from "../../api";
import { RowActionModal } from "../../components/RowActionModal";
import { REASON_MAX_LEN } from "../../lib/validators";
import {
  FILE_FORMATS,
  type FileFormat,
  type FileRole,
  INVOICE_FILE_MAX_BYTES,
  fileRolesFor,
  formatOfName,
} from "./-invoiceModel";

/** What an invoice is, in one line: request number and amount. */
export function useInvoiceTarget() {
  const { formatMoney } = useFormat();
  return (r: InvoiceRow) => `${r.request_no} · ${formatMoney(r.amount)}`;
}

/** Issue by hand: the number from the tax system and, optionally, its date. */
export function IssueInvoiceModal({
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
  const [form] = Form.useForm<{ invoice_number: string; issued_at?: Dayjs | null }>();
  const issue = useIssueInvoice();
  const detailQ = useInvoiceDetail(target?.id ?? null);
  if (!target) return null;
  const inv = detailQ.data?.invoice;
  const summary = detailQ.data?.summary;
  return (
    <RowActionModal
      title={t("finance.invoiceIssue")}
      okText={t("finance.invoiceIssue")}
      note={
        <>
          <KeyValue
            items={[
              { label: t("finance.colRequestNo"), value: target.request_no, mono: true },
              { label: t("finance.colKind"), value: t(invoiceKindMap[target.kind].labelKey) },
              { label: t("finance.colAmount"), value: formatMoney(target.amount) },
              { label: t("finance.colTitle"), value: inv?.title },
              { label: t("finance.invoiceTaxId"), value: inv?.tax_id, mono: true },
              { label: t("finance.invoiceAddress"), value: joinParts([inv?.buyer_address, inv?.buyer_phone]) },
              { label: t("finance.invoiceBank"), value: joinParts([inv?.buyer_bank, inv?.buyer_account]) },
              { label: t("finance.invoiceEmail"), value: inv?.email },
              { label: t("finance.invoiceRemark"), value: inv?.remark },
            ]}
          />
          {summary && Number(summary.shortfall) > 0 && (
            <Alert
              type="warning"
              showIcon
              title={t("finance.invoiceShortfall", { amount: formatMoney(summary.shortfall) })}
            />
          )}
        </>
      }
      form={form}
      submit={(values) =>
        issue.mutateAsync({
          invoiceId: target.id,
          data: {
            invoice_number: values.invoice_number.trim(),
            issued_at: values.issued_at ? values.issued_at.toISOString() : null,
          },
        })
      }
      successText={t("common.actionDone", { action: t("finance.invoiceIssue") })}
      failText={t("common.actionFailed", { action: t("finance.invoiceIssue") })}
      onClose={onClose}
      onDone={onDone}
    >
      <Form.Item
        name="invoice_number"
        label={t("finance.colInvoiceNo")}
        rules={[{ required: true, whitespace: true, min: 2, message: t("finance.invoiceNoRule") }]}
      >
        <Input maxLength={64} />
      </Form.Item>
      <Form.Item name="issued_at" label={t("finance.invoiceIssuedAt")}>
        <DatePicker showTime style={{ width: "100%" }} />
      </Form.Item>
    </RowActionModal>
  );
}

function joinParts(parts: (string | null | undefined)[]): string | null {
  const kept = parts.filter((p): p is string => Boolean(p));
  return kept.length > 0 ? kept.join(" · ") : null;
}

/** Red-flush: on an issued invoice the red number is optional (without it the e-invoice system is asked); completing a request needs it. */
export function ReverseInvoiceModal({
  target,
  complete,
  onClose,
  onDone,
}: {
  target: InvoiceRow | null;
  complete: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const describe = useInvoiceTarget();
  const [form] = Form.useForm<{ reason: string; red_invoice_number?: string }>();
  const reverse = useReverseInvoice();
  if (!target) return null;
  const title = complete ? t("finance.invoiceReverseComplete") : t("finance.invoiceReverse");
  return (
    <RowActionModal
      title={title}
      okText={title}
      note={
        <KeyValue
          items={[
            { label: t("finance.invoiceTarget"), value: describe(target) },
            { label: t("finance.colInvoiceNo"), value: target.invoice_number, mono: true },
            { label: t("finance.invoiceRedConfirmation"), value: target.red_confirmation_no, mono: true },
            { label: t("finance.invoiceReverseAsked"), value: joinParts([target.reverse_reason]) },
          ]}
        />
      }
      form={form}
      submit={(values) =>
        reverse.mutateAsync({
          invoiceId: target.id,
          data: {
            reason: values.reason.trim(),
            red_invoice_number: values.red_invoice_number?.trim() || null,
          },
        })
      }
      successText={t("common.actionDone", { action: title })}
      failText={t("common.actionFailed", { action: title })}
      onClose={onClose}
      onDone={onDone}
    >
      <Form.Item
        name="reason"
        label={t("finance.colReason")}
        rules={[{ required: true, whitespace: true, min: 2, message: t("common.reasonRule") }]}
      >
        <Input.TextArea rows={2} maxLength={REASON_MAX_LEN} />
      </Form.Item>
      <Form.Item
        name="red_invoice_number"
        label={t("finance.invoiceRedNumber")}
        extra={complete ? undefined : t("finance.invoiceRedNumberHint")}
        rules={
          complete ? [{ required: true, whitespace: true, min: 2, message: t("finance.invoiceRedNumberRule") }] : []
        }
      >
        <Input maxLength={64} />
      </Form.Item>
    </RowActionModal>
  );
}

/** Attach a PDF / OFD / XML file: the invoice's, or the red-flush's once reversed. */
export function UploadInvoiceFileModal({
  target,
  onClose,
  onDone,
}: {
  target: InvoiceRow | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const { message } = App.useApp();
  const describe = useInvoiceTarget();
  const [form] = Form.useForm<{ role: FileRole; format: FileFormat }>();
  const [file, setFile] = useState<File | null>(null);
  const upload = useUploadInvoiceFile();
  if (!target) return null;
  const roles = fileRolesFor(target.status);
  const action = t("finance.invoiceUpload");
  return (
    <RowActionModal
      title={action}
      okText={action}
      note={describe(target)}
      form={form}
      submit={async (values) => {
        if (!file) throw new Error(t("finance.invoiceFileMissing"));
        await upload.mutateAsync({
          invoiceId: target.id,
          data: {
            role: values.role,
            format: values.format,
            filename: file.name.slice(0, 128),
            content_base64: await fileToBase64(file),
          },
        });
        setFile(null);
      }}
      successText={t("common.actionDone", { action })}
      failText={t("common.actionFailed", { action })}
      onClose={() => {
        setFile(null);
        onClose();
      }}
      onDone={onDone}
    >
      <Form.Item name="role" label={t("finance.invoiceFileRole")} initialValue={roles[0]} hidden={roles.length < 2}>
        <Select
          options={roles.map((r) => ({
            value: r,
            label: r === "red" ? t("finance.invoiceFileRed") : t("finance.invoiceFileBlue"),
          }))}
        />
      </Form.Item>
      <Form.Item
        name="format"
        label={t("finance.invoiceFileFormat")}
        rules={[{ required: true, message: t("finance.invoiceFileFormatRule") }]}
      >
        <Select options={FILE_FORMATS.map((f) => ({ value: f, label: f.toUpperCase() }))} />
      </Form.Item>
      <Form.Item label={t("finance.invoiceFile")} required>
        <Upload
          accept=".pdf,.ofd,.xml"
          maxCount={1}
          fileList={file ? [{ uid: "-1", name: file.name, status: "done" }] : []}
          beforeUpload={(f) => {
            if (f.size > INVOICE_FILE_MAX_BYTES) {
              message.error(t("finance.invoiceFileTooLarge", { kb: INVOICE_FILE_MAX_BYTES / 1024 }));
              return Upload.LIST_IGNORE;
            }
            setFile(f);
            const fmt = formatOfName(f.name);
            if (fmt) form.setFieldValue("format", fmt);
            return false;
          }}
          onRemove={() => setFile(null)}
        >
          <Button>{t("finance.invoiceFilePick")}</Button>
        </Upload>
      </Form.Item>
    </RowActionModal>
  );
}
