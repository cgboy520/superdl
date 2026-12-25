/** Account deletion request: the notes, a reason and the code sent to the account's own handle. */

import { fontSize, maskHandle, space } from "@superdl/ui";
import { Link } from "@tanstack/react-router";
import { Alert, App, Form, Input, Modal, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { useCreateDeletionRequest } from "../../api/mutations";
import { useVerificationCode } from "../../lib/useVerificationCode";
import { CodeField } from "../CodeField";

export function DeleteAccountModal({ open, handle, onClose }: { open: boolean; handle: string; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<{ reason: string; code: string }>();
  const codes = useVerificationCode("delete_account", t("settings.codeSent"));
  const create = useCreateDeletionRequest({
    onSuccess: () => {
      message.success(t("settings.deletion.submitted"));
      onClose();
    },
  });
  return (
    <Modal
      title={t("settings.deletion.modalTitle")}
      open={open}
      onCancel={onClose}
      okText={t("settings.deletion.confirmText")}
      okButtonProps={{ danger: true }}
      confirmLoading={create.isPending}
      onOk={() => {
        form.validateFields().then(
          (v) => create.mutate({ handle, code: v.code, reason: v.reason.trim() }),
          () => undefined,
        );
      }}
      destroyOnHidden
    >
      <Alert
        type="error"
        showIcon
        style={{ marginBottom: space.lg }}
        title={t("settings.deletion.notesTitle")}
        description={
          <>
            <ul style={{ margin: 0, paddingInlineStart: 20 }}>
              <li>{t("settings.deletion.noteResources")}</li>
              <li>{t("settings.deletion.noteCooldown")}</li>
            </ul>
            <Link to="/legal/deletion-notice" target="_blank" style={{ fontSize: fontSize.caption }}>
              {t("settings.deletion.viewFullNotice")}
            </Link>
          </>
        }
      />
      <Form form={form} layout="vertical" requiredMark={false} preserve={false}>
        <Form.Item
          name="reason"
          label={t("settings.deletion.reasonLabel")}
          rules={[{ required: true, whitespace: true, min: 2, message: t("settings.deletion.reasonRequired") }]}
        >
          <Input.TextArea rows={2} maxLength={256} />
        </Form.Item>
        <CodeField
          code={codes}
          label={t("login.codeLabel")}
          placeholder={t("login.codePlaceholder")}
          requiredMessage={t("settings.codeRequired")}
          getCodeLabel={t("settings.getCode")}
          onSend={() => codes.send(handle)}
        />
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("settings.changePasswordDesc", { handle: maskHandle(handle) })}
        </Typography.Text>
      </Form>
    </Modal>
  );
}
