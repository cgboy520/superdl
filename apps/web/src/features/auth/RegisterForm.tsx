/** Sign-up: the deployment's primary handle (phone under profile cn, email otherwise) + its code + the terms. */

import type { TokenPairOut } from "@superdl/api-client";
import { DataErrorAlert, HandleField } from "@superdl/ui/components";
import { Button, Checkbox, Form, Skeleton } from "antd";
import { Trans, useTranslation } from "react-i18next";

import { useRegister } from "../../api/mutations";
import { useSiteConfig } from "../../api/queries";
import { CodeField } from "../../components/CodeField";
import { useVerificationCode } from "../../lib/useVerificationCode";
import { isEmail, isPhone } from "./handles";
import { useHandleField } from "./useHandleField";

export function RegisterForm({ onLoggedIn }: { onLoggedIn: (pair: TokenPairOut) => void }) {
  const { t } = useTranslation();
  const [form] = Form.useForm<{ handle: string; code: string; accept_terms?: boolean }>();
  const siteQ = useSiteConfig();
  const site = siteQ.data;
  const handleField = useHandleField();
  const codes = useVerificationCode("register", t("login.codeSent"));
  const register = useRegister({ onSuccess: (data) => onLoggedIn(data as TokenPairOut) });
  if (!site) {
    if (siteQ.isError) return <DataErrorAlert onRetry={() => void siteQ.refetch()} />;
    return <Skeleton active paragraph={{ rows: 5 }} />;
  }
  const byPhone = site.primary_handle === "phone";
  return (
    <Form
      form={form}
      layout="vertical"
      requiredMark={false}
      onFinish={(v) =>
        register.mutate(
          byPhone
            ? { phone: v.handle, phone_code: v.code, accept_terms: v.accept_terms === true }
            : { email: v.handle, email_code: v.code, accept_terms: v.accept_terms === true },
        )
      }
    >
      <Form.Item
        name="handle"
        label={byPhone ? t("login.phoneLabel") : t("login.emailLabel")}
        rules={[
          {
            validator: (_, v: string | undefined) =>
              v && (byPhone ? isPhone(v) : isEmail(v))
                ? Promise.resolve()
                : Promise.reject(new Error(byPhone ? t("login.phoneInvalid") : t("login.emailInvalid"))),
          },
        ]}
      >
        <HandleField {...handleField} accept={byPhone ? "phone" : "email"} />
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
        name="accept_terms"
        valuePropName="checked"
        rules={[
          {
            validator: (_, v) => (v === true ? Promise.resolve() : Promise.reject(new Error(t("login.termsRequired")))),
          },
        ]}
      >
        <Checkbox>
          <Trans
            i18nKey="login.terms"
            components={{
              terms: <a href="/legal/terms" target="_blank" rel="noreferrer" />,
              privacy: <a href="/legal/privacy" target="_blank" rel="noreferrer" />,
            }}
          />
        </Checkbox>
      </Form.Item>
      <Button type="primary" htmlType="submit" block size="large" loading={register.isPending}>
        {t("login.submitRegister")}
      </Button>
    </Form>
  );
}
