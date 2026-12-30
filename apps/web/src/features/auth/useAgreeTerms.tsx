/** Consent to the Terms and the Privacy Policy on the sign-in forms: a checkbox (form field `agree`), unticked at first, and a dialog that asks when an action needs it; agreeing there ticks the box and goes on with the action. */

import { fontSize, space } from "@superdl/ui";
import { Checkbox, Form, Modal, type FormInstance } from "antd";
import { useState, type ReactNode } from "react";
import { Trans, useTranslation } from "react-i18next";

export function useAgreeTerms(
  form: FormInstance,
  /** Kinds of handle this form signs up when they have no account. */
  signsUp: readonly ("phone" | "email")[] = [],
): { whenAgreed: (action: () => void) => void; field: ReactNode } {
  const { t } = useTranslation();
  const [waiting, setWaiting] = useState<{ action: () => void } | null>(null);
  const text = (
    <Trans
      i18nKey={signsUp.length === 0 ? "login.agree" : signsUp.length > 1 ? "login.agreeAny" : "login.agreeEmail"}
      components={{
        terms: <a href="/legal/terms" target="_blank" rel="noreferrer" />,
        privacy: <a href="/legal/privacy" target="_blank" rel="noreferrer" />,
      }}
    />
  );
  return {
    whenAgreed: (action) => {
      if (form.getFieldValue("agree") === true) action();
      else setWaiting({ action });
    },
    field: (
      <>
        <Form.Item name="agree" valuePropName="checked" style={{ marginTop: space.sm, marginBottom: 0 }}>
          <Checkbox style={{ fontSize: fontSize.caption }}>{text}</Checkbox>
        </Form.Item>
        <Modal
          title={t("login.agreeTitle")}
          open={waiting !== null}
          width={400}
          // The second click of a double click lands on the mask.
          mask={{ closable: false }}
          okText={t("login.agreeOk")}
          cancelText={t("login.agreeCancel")}
          onOk={() => {
            form.setFieldValue("agree", true);
            setWaiting(null);
            waiting?.action();
          }}
          onCancel={() => setWaiting(null)}
        >
          {text}
        </Modal>
      </>
    ),
  };
}
