/** Account sign-in: one account box (phone or email), then a code or the password; a link on the label row switches between the two. A code for a sign-up handle of the site without an account signs up. Signing in and asking for a code both need the consent (`useAgreeTerms`). */

import type { TokenPairOut } from "@superdl/api-client";
import { HandleField } from "@superdl/ui/components";
import { Button, Form, Input } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useLogin } from "../../api/mutations";
import { useSiteConfig } from "../../api/queries";
import { CodeField } from "../../components/CodeField";
import { useVerificationCode } from "../../lib/useVerificationCode";
import { isEmail, isPhone } from "./handles";
import { LabelRow } from "./LabelRow";
import { useAgreeTerms } from "./useAgreeTerms";
import { useHandleField } from "./useHandleField";

type Method = "code" | "password";

export function LoginForm({
  onLoggedIn,
  onForgot,
}: {
  onLoggedIn: (pair: TokenPairOut) => void;
  onForgot: () => void;
}) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ handle: string; code?: string; password?: string }>();
  const [method, setMethod] = useState<Method>("code");
  const { data: site } = useSiteConfig();
  const handleField = useHandleField();
  const codes = useVerificationCode("login", t("login.codeSent"));
  const login = useLogin({ onSuccess: (data) => onLoggedIn(data as TokenPairOut) });
  const terms = useAgreeTerms(form, method === "code" ? (site?.signup_handles ?? ["email"]) : []);

  const switchLink = (
    <Button
      type="link"
      size="small"
      style={{ padding: 0, height: "auto" }}
      onClick={() => {
        setMethod(method === "code" ? "password" : "code");
        form.setFieldsValue({ code: undefined, password: undefined });
      }}
    >
      {method === "code" ? t("login.usePassword") : t("login.useCode")}
    </Button>
  );

  return (
    <Form
      form={form}
      layout="vertical"
      requiredMark={false}
      onFinish={(v) => {
        const credential = method === "code" ? { code: v.code } : { password: v.password };
        terms.whenAgreed(() => login.mutate({ handle: v.handle, ...credential, accept_terms: true }));
      }}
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
      {method === "code" ? (
        <CodeField
          code={codes}
          label={t("login.codeLabel")}
          labelExtra={switchLink}
          placeholder={t("login.codePlaceholder")}
          requiredMessage={t("login.codeRequired")}
          getCodeLabel={t("login.getCode")}
          onSend={() => {
            form.validateFields(["handle"]).then(
              ({ handle }) => terms.whenAgreed(() => codes.send(handle)),
              () => undefined,
            );
          }}
        />
      ) : (
        <Form.Item>
          <LabelRow htmlFor="password" label={t("login.passwordLabel")} extra={switchLink} />
          <Form.Item name="password" rules={[{ required: true, message: t("login.passwordRequired") }]} noStyle>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <div style={{ textAlign: "right" }}>
            <Button type="link" size="small" style={{ padding: 0 }} onClick={onForgot}>
              {t("login.forgotPassword")}
            </Button>
          </div>
        </Form.Item>
      )}
      <Button type="primary" htmlType="submit" block size="large" loading={login.isPending}>
        {t("login.submitLogin")}
      </Button>
      {terms.field}
    </Form>
  );
}
