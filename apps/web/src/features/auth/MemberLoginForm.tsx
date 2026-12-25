/** Sign-in of an account a tenant created: tenant code + username + password, sent as `<code>.<name>`. */

import type { TokenPairOut } from "@superdl/api-client";
import { fontSize } from "@superdl/ui";
import { Button, Form, Input, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { useLogin } from "../../api/mutations";
import { isMemberName, isTenantCode, lastTenantCode, memberHandle, rememberTenantCode } from "./handles";
import { useAgreeTerms } from "./useAgreeTerms";

interface Values {
  tenant: string;
  name: string;
  password: string;
}

export function MemberLoginForm({
  tenantCode,
  onLoggedIn,
}: {
  /** Tenant code from the sign-in link; the last one used on this browser otherwise. */
  tenantCode?: string;
  onLoggedIn: (pair: TokenPairOut) => void;
}) {
  const { t } = useTranslation();
  const [form] = Form.useForm<Values>();
  const login = useLogin({
    onSuccess: (data) => {
      rememberTenantCode(form.getFieldValue("tenant") as string);
      onLoggedIn(data as TokenPairOut);
    },
  });
  const terms = useAgreeTerms(form);
  const rule = (ok: (v: string) => boolean, message: string) => ({
    validator: (_: unknown, v: string | undefined) =>
      v && ok(v) ? Promise.resolve() : Promise.reject(new Error(message)),
  });
  return (
    <Form
      form={form}
      layout="vertical"
      requiredMark={false}
      initialValues={{ tenant: tenantCode ?? lastTenantCode() }}
      onFinish={(v) =>
        terms.whenAgreed(() =>
          login.mutate({ handle: memberHandle(v.tenant, v.name), password: v.password, accept_terms: true }),
        )
      }
    >
      <Form.Item name="tenant" label={t("login.tenantCode")} rules={[rule(isTenantCode, t("login.tenantCodeInvalid"))]}>
        <Input
          autoComplete="organization"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={20}
          placeholder={t("login.tenantCodePlaceholder")}
        />
      </Form.Item>
      <Form.Item name="name" label={t("login.memberName")} rules={[rule(isMemberName, t("login.memberNameInvalid"))]}>
        <Input
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={32}
          placeholder={t("login.memberNamePlaceholder")}
        />
      </Form.Item>
      <Form.Item
        name="password"
        label={t("login.passwordLabel")}
        rules={[{ required: true, message: t("login.passwordRequired") }]}
        extra={
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {t("login.memberHint")}
          </Typography.Text>
        }
      >
        <Input.Password autoComplete="current-password" />
      </Form.Item>
      <Button type="primary" htmlType="submit" block size="large" loading={login.isPending}>
        {t("login.submitLogin")}
      </Button>
      {terms.field}
    </Form>
  );
}
