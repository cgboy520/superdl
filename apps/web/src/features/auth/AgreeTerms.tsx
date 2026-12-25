/** Consent checkbox of the sign-in forms (form field `agree`): unticked at first, and a submit without it is refused with a prompt. */

import { fontSize, space } from "@superdl/ui";
import { Checkbox, Form } from "antd";
import { Trans, useTranslation } from "react-i18next";

export function AgreeTerms({
  signsUp,
}: {
  /** Kind of handle this form signs up when it has no account. */ signsUp?: "phone" | "email";
}) {
  const { t } = useTranslation();
  const key = signsUp === undefined ? "login.agree" : signsUp === "phone" ? "login.agreePhone" : "login.agreeEmail";
  return (
    <Form.Item
      name="agree"
      valuePropName="checked"
      style={{ marginTop: space.sm, marginBottom: 0 }}
      rules={[
        {
          validator: (_, v) => (v === true ? Promise.resolve() : Promise.reject(new Error(t("login.agreeRequired")))),
        },
      ]}
    >
      <Checkbox style={{ fontSize: fontSize.caption }}>
        <Trans
          i18nKey={key}
          components={{
            terms: <a href="/legal/terms" target="_blank" rel="noreferrer" />,
            privacy: <a href="/legal/privacy" target="_blank" rel="noreferrer" />,
          }}
        />
      </Checkbox>
    </Form.Item>
  );
}
