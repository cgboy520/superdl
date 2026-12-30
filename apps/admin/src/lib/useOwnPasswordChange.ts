/** Change the signed-in admin's password; every session ends with it, so the console goes to the sign-in page. */

import { useApiErrorText } from "@superdl/ui";
import { useNavigate } from "@tanstack/react-router";
import { App } from "antd";
import { useTranslation } from "react-i18next";

import { useChangeOwnPassword } from "../api";
import { useAuth } from "../stores/auth";

export const MIN_PASSWORD = 12;

export function useOwnPasswordChange(onChanged?: () => void) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const navigate = useNavigate();
  const { logout } = useAuth();
  const change = useChangeOwnPassword();
  const submit = async (values: { current_password: string; new_password: string }) => {
    try {
      await change.mutateAsync({
        data: { current_password: values.current_password, new_password: values.new_password },
      });
      message.success(t("admins.ownPasswordChanged"));
      onChanged?.();
      // Leave first: without a session the console would render once more and ask for its data.
      await navigate({ to: "/login" });
      await logout();
    } catch (e) {
      message.error(errText(e));
    }
  };
  return { submit, pending: change.isPending };
}
