/** Password recovery: a code sent to the account's phone or email, then the new password; signs in on success. */

import type { TokenPairOut } from "@superdl/api-client";
import { HandleField } from "@superdl/ui/components";
import { Button, Form, Input } from "antd";
import { useTranslation } from "react-i18next";

import { useResetPassword } from "../../api/mutations";
import { useSiteConfig } from "../../api/queries";
import { CodeField } from "../../components/CodeField";
import { useVerificationCode } from "../../lib/useVerificationCode";
import { isEmail, isPhone } from "./handles";
import { PasswordStrengthHint } from "./PasswordStrengthHint";
import { useHandleField } from "./useHandleField";

export function ResetForm({ onLoggedIn }: { onLoggedIn: (pair: TokenPairOut) => void }) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ handle: string; code: string; password: string }>();
  const password = (Form.useWatch("password", form) as string | undefined) ?? "";
  const { data: site } = useSiteConfig();
  const handleField = useHandleField();
  const codes = useVerificationCode("reset_password", t("login.codeSent"));
  const reset = useResetPassword({ onSuccess: (data) => onLoggedIn(data as TokenPairOut) });
  return (
    <Form
      form={form}
      layout="vertical"
      requiredMark={false}
      onFinish={(v) => reset.mutate({ handle: v.handle, code: v.code, new_password: v.password })}
    >
      <Form.Item
        name="handle"
        label={site?.primary_handle === "phone" ? t("login.handlePhoneOrEmail") : t("login.handleEmailOrPhone")}
        rules={[
          {
            validator: (_, v: string | undefined) =>
              v && (isEmail(v) || isPhone(v)) ? Promise.resolve() : Promise.reject(new Error(t("login.handleInvalid"))),
          },
        ]}
      >
        <HandleField {...handleField} />
      </Form.Item>
      <CodeField
        code={codes}
        label={t("login.codeLabel")}
        placeholder={t("login.codePlaceholder")}
        requiredMessage={t("login.codeRequired")}
        getCodeLabel={t("login.getCode")}
        onSend={() => {
          form.validateFields(["handle"]).then(
            ({ handle }) => codes.send(handle),
            () => undefined,
          );
        }}
      />
      <Form.Item
        name="password"
        label={t("login.passwordNewLabel")}
        rules={[{ required: true, min: 12, message: t("login.passwordMin") }]}
        {...(password !== "" ? { extra: <PasswordStrengthHint password={password} /> } : {})}
      >
        <Input.Password autoComplete="new-password" placeholder={t("login.passwordMin")} />
      </Form.Item>
      <Button type="primary" htmlType="submit" block size="large" loading={reset.isPending}>
        {t("login.submitReset")}
      </Button>
    </Form>
  );
}
