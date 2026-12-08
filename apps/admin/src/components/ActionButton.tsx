/** Row or header action. mode: omitted = runs at once; "confirm" = one confirmation;
 *  "note" = dialog with an optional note; "reason" = dialog with a required reason. */

import { fontSize, space, useApiErrorText } from "@superdl/ui";
import { GatedButton } from "@superdl/ui/components";
import { App, Form, Input, Modal, Typography } from "antd";
import type { ButtonProps } from "antd";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { REASON_MAX_LEN } from "../lib/validators";

export type ActionMode = "confirm" | "note" | "reason";

interface Props {
  label: ReactNode;
  /** Action name: dialog title and the result message. */
  title: string;
  mode?: ActionMode;
  /** What happens, in one sentence (dialog body). */
  consequence?: ReactNode;
  /** Object acted on, echoed at the top of the dialog. */
  target?: ReactNode;
  /** Red confirm button. */
  danger?: boolean;
  /** Red trigger button, follows danger by default. */
  triggerDanger?: boolean;
  /** Non-empty = the trigger is gated and shows this as its tooltip. */
  disabledReason?: string;
  size?: ButtonProps["size"];
  type?: ButtonProps["type"];
  icon?: ButtonProps["icon"];
  /** Label of the note / reason field. */
  fieldLabel?: string;
  /** A non-empty string result becomes the success message. */
  onSubmit: (reason: string | undefined) => Promise<unknown>;
}

export function ActionButton({
  label,
  title,
  mode,
  consequence,
  target,
  danger,
  triggerDanger = danger,
  disabledReason,
  size = "small",
  type,
  icon,
  fieldLabel,
  onSubmit,
}: Props) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [form] = Form.useForm<{ reason?: string }>();
  const withField = mode === "note" || mode === "reason";

  const run = async (reason: string | undefined) => {
    setLoading(true);
    try {
      const custom = await onSubmit(reason);
      message.success(typeof custom === "string" && custom ? custom : t("common.actionDone", { action: title }));
      setOpen(false);
      form.resetFields();
    } catch (e) {
      message.error(errText(e, t("common.actionFailed", { action: title })));
    } finally {
      setLoading(false);
    }
  };

  const submit = async () => {
    if (!withField) {
      await run(undefined);
      return;
    }
    let values: { reason?: string };
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    await run(values.reason?.trim() || undefined);
  };

  return (
    <>
      <GatedButton
        reason={disabledReason || undefined}
        danger={triggerDanger}
        size={size}
        type={type}
        icon={icon}
        loading={!mode && loading}
        onClick={() => (mode ? setOpen(true) : void run(undefined))}
      >
        {label}
      </GatedButton>
      {mode && (
        <Modal
          title={title}
          open={open}
          onCancel={() => !loading && setOpen(false)}
          mask={{ closable: !loading }}
          keyboard={!loading}
          onOk={() => void submit()}
          okText={t("common.confirmExecute")}
          okButtonProps={{ danger, loading }}
          cancelButtonProps={{ disabled: loading }}
          destroyOnHidden
        >
          {target ? (
            <Typography.Text
              type="secondary"
              style={{ display: "block", fontSize: fontSize.caption, marginBottom: space.sm }}
            >
              {target}
            </Typography.Text>
          ) : null}
          {consequence ? <Typography.Paragraph>{consequence}</Typography.Paragraph> : null}
          {withField && (
            <Form form={form} layout="vertical">
              <Form.Item
                name="reason"
                label={fieldLabel ?? (mode === "reason" ? t("common.reasonLabel") : t("common.noteLabel"))}
                rules={
                  mode === "reason"
                    ? [{ required: true, whitespace: true, min: 2, message: t("common.reasonRule") }]
                    : undefined
                }
              >
                <Input.TextArea
                  rows={3}
                  maxLength={REASON_MAX_LEN}
                  showCount
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                      e.preventDefault();
                      void submit();
                    }
                  }}
                />
              </Form.Item>
            </Form>
          )}
        </Modal>
      )}
    </>
  );
}
