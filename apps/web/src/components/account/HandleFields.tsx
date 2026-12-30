/** Form items `handle` and `code` that bind an email or a phone to the signed-in account: the code goes to the new handle. */

import { HandleField } from "@superdl/ui/components";
import { Form, type FormInstance } from "antd";
import { useTranslation } from "react-i18next";

import { isEmail, isPhone } from "../../features/auth/handles";
import { useHandleField } from "../../features/auth/useHandleField";
import type { VerificationCodeSender } from "../../lib/useVerificationCode";
import { CodeField } from "../CodeField";

export interface HandleValues {
  handle: string;
  code: string;
}

export function HandleFields({
  form,
  kind,
  codes,
}: {
  form: FormInstance<HandleValues>;
  kind: "email" | "phone";
  codes: VerificationCodeSender;
}) {
  const { t } = useTranslation();
  const handleField = useHandleField();
  const email = kind === "email";
  return (
    <>
      <Form.Item
        name="handle"
        label={email ? t("login.emailLabel") : t("login.phoneLabel")}
        rules={[
          {
            validator: (_, v: string | undefined) =>
              v && (email ? isEmail(v) : isPhone(v))
                ? Promise.resolve()
                : Promise.reject(new Error(email ? t("login.emailInvalid") : t("login.phoneInvalid"))),
          },
        ]}
      >
        <HandleField {...handleField} accept={kind} />
      </Form.Item>
      <CodeField
        code={codes}
        label={t("login.codeLabel")}
        placeholder={t("login.codePlaceholder")}
        requiredMessage={t("settings.codeRequired")}
        getCodeLabel={t("settings.getCode")}
        onSend={() => {
          form.validateFields(["handle"]).then(
            ({ handle }) => codes.send(handle),
            () => undefined,
          );
        }}
      />
    </>
  );
}
