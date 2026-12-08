/** Real-name block of the user drawer: status, masked name and ID number, how and when it was verified; ops and super admins set or withdraw it by hand. */

import { formatDateTime, space, useApiErrorText } from "@superdl/ui";
import { KeyValue, type KeyValueItem } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Form, Input, Modal, Space, Spin, Tag } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  adminKeys,
  isApiError,
  type TenantRow,
  useClearTenantRealName,
  useSetTenantRealName,
  useSiteConfig,
  useTenantFullName,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";

/** API errors that belong under the ID number field. */
const IDENTITY_ERRORS = new Set(["account.kycIdentityInvalid", "account.realNameIdentityLimit"]);

/** What a role may do with a user's identity record; a deployment without an identity form has nothing to edit. */
export function realNameAccess(role: string, kycForm: string | null | undefined): { edit: boolean; reveal: boolean } {
  return { edit: canWriteOps(role) && kycForm != null, reveal: role !== "readonly" };
}

/** The verified name in full, fetched only while shown. */
function FullName({ userId, masked }: { userId: number; masked: string }) {
  const q = useTenantFullName(userId);
  if (q.isLoading) return <Spin size="small" />;
  return <>{q.data ?? masked}</>;
}

interface RealNameValues {
  full_name: string;
  identity_number: string;
}

function RealNameModal({ tenant, open, onClose }: { tenant: TenantRow; open: boolean; onClose: () => void }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { message } = App.useApp();
  const errText = useApiErrorText();
  const qc = useQueryClient();
  const save = useSetTenantRealName();
  const [form] = Form.useForm<RealNameValues>();
  const verified = tenant.kyc_status === "verified";

  const submit = async () => {
    let values: RealNameValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    try {
      await save.mutateAsync({
        userId: tenant.id,
        data: { full_name: values.full_name.trim(), identity_number: values.identity_number.trim() },
      });
      message.success(t("tenants.kyc.saved"));
      await qc.invalidateQueries({ queryKey: adminKeys.tenants });
      onClose();
    } catch (e) {
      const text = errText(e, t("tenants.kyc.saveFailed"));
      if (isApiError(e) && e.message_key && IDENTITY_ERRORS.has(e.message_key)) {
        form.setFields([{ name: "identity_number", errors: [text] }]);
      } else {
        message.error(text);
      }
    }
  };

  return (
    <Modal
      title={verified ? t("tenants.kyc.edit") : t("tenants.kyc.set")}
      open={open}
      onCancel={() => !save.isPending && onClose()}
      onOk={() => void submit()}
      okText={t("tenants.kyc.save")}
      okButtonProps={{ loading: save.isPending }}
      cancelButtonProps={{ disabled: save.isPending }}
      destroyOnHidden
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item
          name="full_name"
          label={t("tenants.kyc.name")}
          rules={[{ required: true, whitespace: true, min: 2, max: 128, message: t("tenants.kyc.nameRule") }]}
        >
          <Input maxLength={128} autoComplete="off" />
        </Form.Item>
        <Form.Item
          name="identity_number"
          label={t("tenants.kyc.identity")}
          rules={[{ required: true, whitespace: true, message: t("tenants.kyc.identityRule") }]}
        >
          <Input maxLength={64} autoComplete="off" placeholder={t("tenants.kyc.identityPlaceholder")} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function RealNameCard({ tenant }: { tenant: TenantRow }) {
  const { t } = useTranslation(["admin", "shared"]);
  const role = useAdminRole();
  const site = useSiteConfig();
  const access = realNameAccess(role, site.data?.kyc_form);
  const qc = useQueryClient();
  const clear = useClearTenantRealName();
  const [revealed, setRevealed] = useState(false);
  const [editing, setEditing] = useState(false);
  const verified = tenant.kyc_status === "verified";
  const masked = tenant.kyc_name ?? "";

  const items: KeyValueItem[] = [
    {
      label: t("tenants.colStatus"),
      value: verified ? <Tag color="green">{t("tenants.kyc.verified")}</Tag> : <Tag>{t("tenants.kyc.unverified")}</Tag>,
    },
    ...(verified
      ? [
          {
            label: t("tenants.kyc.name"),
            value: (
              <Space size={space.sm}>
                <span>{revealed ? <FullName userId={tenant.id} masked={masked} /> : masked}</span>
                {access.reveal && (
                  <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setRevealed((v) => !v)}>
                    {revealed ? t("common.hide", { ns: "shared" }) : t("common.reveal", { ns: "shared" })}
                  </Button>
                )}
              </Space>
            ),
          },
          { label: t("tenants.kyc.identity"), value: tenant.kyc_identity_masked, mono: true },
          {
            label: t("tenants.kyc.method"),
            value: tenant.kyc_provider === "manual" ? t("tenants.kyc.methodManual") : t("tenants.kyc.methodProvider"),
          },
          {
            label: t("tenants.kyc.verifiedAt"),
            value: tenant.kyc_verified_at ? formatDateTime(tenant.kyc_verified_at) : null,
          },
        ]
      : []),
  ];

  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      <KeyValue items={items} labelWidth={96} />
      <Space size={space.md} wrap>
        {access.edit && (
          <Button size="small" onClick={() => setEditing(true)}>
            {verified ? t("tenants.kyc.edit") : t("tenants.kyc.set")}
          </Button>
        )}
        {access.edit && verified && (
          <ActionButton
            label={t("tenants.kyc.clear")}
            title={t("tenants.kyc.clear")}
            mode="confirm"
            danger
            consequence={t("tenants.kyc.clearConsequence")}
            onSubmit={async () => {
              await clear.mutateAsync({ userId: tenant.id });
              setRevealed(false);
              await qc.invalidateQueries({ queryKey: adminKeys.tenants });
              return t("tenants.kyc.cleared");
            }}
          />
        )}
        <HelpLink topic="users.kyc">{t("tenants.kyc.rules")}</HelpLink>
        {access.reveal && verified && <HelpLink topic="users.reveal">{t("tenants.kyc.revealRules")}</HelpLink>}
      </Space>
      {access.edit && <RealNameModal tenant={tenant} open={editing} onClose={() => setEditing(false)} />}
    </Space>
  );
}
