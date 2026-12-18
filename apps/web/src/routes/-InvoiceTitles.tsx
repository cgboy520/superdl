/** Saved invoice titles: list, add, edit, set default, delete. */

import { useTranslation } from "react-i18next";
import { App, Button, Checkbox, Input, List, Modal, Popconfirm, Radio, Space, Tag, Typography } from "antd";
import { useState } from "react";

import { type InvoiceTitleIn, type InvoiceTitleOut } from "@superdl/api-client";
import { fontSize, space } from "@superdl/ui";

import { useDeleteInvoiceTitle, useSaveInvoiceTitle } from "../api/mutations";

/** PRC unified social credit code; enforced client-side only under the `cn` rules. */
export const CN_USCC_RE = /^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$/;

/** "name · tax id", or "name · personal" for a personal title. */
export function titleLabel(title: InvoiceTitleOut, personal: string): string {
  return `${title.name} · ${title.tax_id ?? personal}`;
}

const EMPTY: InvoiceTitleIn = {
  title_type: "company",
  name: "",
  tax_id: "",
  address: "",
  phone: "",
  bank_name: "",
  bank_account: "",
  is_default: false,
};

function toForm(title: InvoiceTitleOut): InvoiceTitleIn {
  return {
    title_type: title.title_type === "personal" ? "personal" : "company",
    name: title.name,
    tax_id: title.tax_id ?? "",
    address: title.address ?? "",
    phone: title.phone ?? "",
    bank_name: title.bank_name ?? "",
    bank_account: title.bank_account ?? "",
    is_default: title.is_default,
  };
}

export type TitleProblem = "name" | "taxId" | "taxIdCn";

/** The checks the server makes, so the button only lights up for a title it will accept. */
export function titleFormProblem(form: InvoiceTitleIn, cnRules: boolean): TitleProblem | null {
  if (form.name.trim().length < 2) return "name";
  if (form.title_type === "personal") return null;
  const taxId = (form.tax_id ?? "").trim();
  if (cnRules ? !CN_USCC_RE.test(taxId.toUpperCase()) : taxId.length < 2) {
    return cnRules ? "taxIdCn" : "taxId";
  }
  return null;
}

function TitleForm({
  initial,
  cnRules,
  onDone,
}: {
  initial: { id?: number; form: InvoiceTitleIn };
  cnRules: boolean;
  onDone: () => void;
}) {
  const { t } = useTranslation(["web", "shared"]);
  const { message } = App.useApp();
  const [form, setForm] = useState<InvoiceTitleIn>(initial.form);
  const save = useSaveInvoiceTitle({
    onSuccess: () => {
      message.success(t("billing.invoiceTitleSaved"));
      onDone();
    },
  });
  const set = (patch: Partial<InvoiceTitleIn>) => setForm((f) => ({ ...f, ...patch }));
  const problem = titleFormProblem(form, cnRules);
  const company = form.title_type === "company";
  const text = (key: keyof InvoiceTitleIn, label: string, max: number) => (
    <Input
      value={(form[key] as string | null | undefined) ?? ""}
      onChange={(e) => set({ [key]: key === "tax_id" && cnRules ? e.target.value.toUpperCase() : e.target.value })}
      placeholder={label}
      aria-label={label}
      maxLength={max}
    />
  );
  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      <Radio.Group
        optionType="button"
        value={form.title_type}
        onChange={(e) => set({ title_type: e.target.value as "personal" | "company" })}
        options={[
          { value: "company", label: t("billing.invoiceTitleTypeCompany") },
          { value: "personal", label: t("billing.invoiceTitleTypePersonal") },
        ]}
      />
      {text("name", company ? t("billing.invoiceTitleCompanyName") : t("billing.invoiceTitlePersonName"), 128)}
      {company && (
        <>
          {text(
            "tax_id",
            cnRules ? t("billing.invoiceTaxIdPlaceholderCn") : t("billing.invoiceTaxId"),
            cnRules ? 18 : 32,
          )}
          {text("address", t("billing.invoiceTitleAddress"), 128)}
          {text("phone", t("billing.invoiceTitlePhone"), 32)}
          {text("bank_name", t("billing.invoiceTitleBank"), 128)}
          {text("bank_account", t("billing.invoiceTitleAccount"), 64)}
          {cnRules && (
            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
              {t("billing.invoiceTitleSpecialHint")}
            </Typography.Text>
          )}
        </>
      )}
      <Checkbox checked={form.is_default ?? false} onChange={(e) => set({ is_default: e.target.checked })}>
        {t("billing.invoiceTitleDefault")}
      </Checkbox>
      {problem && form.name !== "" && (
        <Typography.Text type="danger" style={{ fontSize: fontSize.caption }}>
          {problem === "name"
            ? t("billing.invoiceTitleInvalid")
            : problem === "taxIdCn"
              ? t("billing.invoiceTaxIdInvalidCn")
              : t("billing.invoiceTaxIdInvalid")}
        </Typography.Text>
      )}
      <Space>
        <Button onClick={onDone}>{t("shared:common.cancel")}</Button>
        <Button
          type="primary"
          disabled={problem != null}
          loading={save.isPending}
          onClick={() =>
            save.mutate({
              titleId: initial.id,
              body: { ...form, name: form.name.trim(), tax_id: form.tax_id?.trim() || null },
            })
          }
        >
          {t("billing.invoiceTitleSave")}
        </Button>
      </Space>
    </Space>
  );
}

export function InvoiceTitlesModal({
  open,
  titles,
  loading,
  cnRules,
  onClose,
}: {
  open: boolean;
  titles: InvoiceTitleOut[];
  loading: boolean;
  cnRules: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation(["web", "shared"]);
  const [editing, setEditing] = useState<{ id?: number; form: InvoiceTitleIn } | null>(null);
  const remove = useDeleteInvoiceTitle();
  const save = useSaveInvoiceTitle();
  return (
    <Modal
      title={t("billing.invoiceTitlesManage")}
      open={open}
      onCancel={() => {
        setEditing(null);
        onClose();
      }}
      footer={null}
      destroyOnHidden
    >
      {editing ? (
        <TitleForm key={editing.id ?? "new"} initial={editing} cnRules={cnRules} onDone={() => setEditing(null)} />
      ) : (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          <List
            loading={loading}
            dataSource={titles}
            locale={{ emptyText: t("billing.invoiceNoTitles") }}
            renderItem={(x) => (
              <List.Item
                actions={[
                  !x.is_default && (
                    <Button
                      key="default"
                      size="small"
                      type="link"
                      onClick={() => save.mutate({ titleId: x.id, body: { ...toForm(x), is_default: true } })}
                    >
                      {t("billing.invoiceTitleSetDefault")}
                    </Button>
                  ),
                  <Button key="edit" size="small" type="link" onClick={() => setEditing({ id: x.id, form: toForm(x) })}>
                    {t("billing.invoiceTitleEdit")}
                  </Button>,
                  <Popconfirm
                    key="delete"
                    title={t("billing.invoiceTitleDeleteConfirm")}
                    onConfirm={() => remove.mutate(x.id)}
                  >
                    <Button size="small" type="link" danger>
                      {t("billing.invoiceTitleDelete")}
                    </Button>
                  </Popconfirm>,
                ].filter(Boolean)}
              >
                <List.Item.Meta
                  title={
                    <Space size={space.xs} wrap>
                      {x.name}
                      {x.is_default && <Tag color="blue">{t("billing.invoiceTitleDefaultTag")}</Tag>}
                      {cnRules && x.special_ready && <Tag>{t("billing.invoiceTitleSpecialReady")}</Tag>}
                    </Space>
                  }
                  description={x.tax_id ?? t("billing.invoiceTitleTypePersonal")}
                />
              </List.Item>
            )}
          />
          <Button type="dashed" block disabled={titles.length >= 20} onClick={() => setEditing({ form: { ...EMPTY } })}>
            {t("billing.invoiceTitleAdd")}
          </Button>
        </Space>
      )}
    </Modal>
  );
}
