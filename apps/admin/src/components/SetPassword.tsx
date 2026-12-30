/** In place of the console while the account still uses a password another admin set: choose one's own, or sign out. */

import { adminColors } from "@superdl/ui";
import { adminLogoutApiAdminV1AuthLogoutPost } from "@superdl/api-client";
import { useNavigate } from "@tanstack/react-router";
import { Button, Card, Form, Input } from "antd";
import { useTranslation } from "react-i18next";

import { MIN_PASSWORD, useOwnPasswordChange } from "../lib/useOwnPasswordChange";
import { useAuth } from "../stores/auth";

interface Values {
  current_password: string;
  new_password: string;
  confirm: string;
}

export function SetPassword() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { logout } = useAuth();
  const { submit, pending } = useOwnPasswordChange();
  const signOut = async () => {
    await adminLogoutApiAdminV1AuthLogoutPost().catch(() => undefined);
    await navigate({ to: "/login" });
    await logout();
  };
  return (
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: adminColors.bgBase,
      }}
    >
      <Card style={{ width: "min(380px, 92vw)" }} title={t("admins.setPasswordTitle")}>
        <Form<Values> layout="vertical" requiredMark={false} onFinish={(v) => void submit(v)}>
          <Form.Item
            name="current_password"
            label={t("admins.password")}
            rules={[{ required: true, message: t("admins.passwordRequired") }]}
          >
            <Input.Password autoComplete="current-password" autoFocus />
          </Form.Item>
          <Form.Item
            name="new_password"
            label={t("admins.newPassword")}
            rules={[{ required: true, min: MIN_PASSWORD, message: t("admins.passwordRule", { min: MIN_PASSWORD }) }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="confirm"
            label={t("admins.confirmPassword")}
            dependencies={["new_password"]}
            rules={[
              ({ getFieldValue }) => ({
                validator: (_, value: string | undefined) =>
                  value && getFieldValue("new_password") === value
                    ? Promise.resolve()
                    : Promise.reject(new Error(t("admins.passwordMismatch"))),
              }),
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={pending}>
            {t("admins.setPasswordSubmit")}
          </Button>
          <Button type="link" block onClick={() => void signOut()}>
            {t("shell.logout")}
          </Button>
        </Form>
      </Card>
    </div>
  );
}
