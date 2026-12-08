/** Where email is the primary handle, an account without one gets a one-line prompt to add it
 *  (dismissible for the browser session). Tenant-created accounts sign in with a username and are
 *  not prompted. */

import { space } from "@superdl/ui";
import { useNavigate } from "@tanstack/react-router";
import { Alert, Button } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useMe, useSiteConfig } from "../../api/queries";
import { useIsLoggedIn } from "../../stores/auth";

const DISMISSED_KEY = "superdl.web.emailClaimDismissed";

function wasDismissed(): boolean {
  try {
    return sessionStorage.getItem(DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

export function EmailClaimBanner() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const loggedIn = useIsLoggedIn();
  const { data: me } = useMe({ enabled: loggedIn });
  const { data: site } = useSiteConfig();
  const [dismissed, setDismissed] = useState(wasDismissed);
  if (dismissed || !me || me.email || me.managed || site?.primary_handle !== "email") return null;
  return (
    <Alert
      type="info"
      showIcon
      title={t("emailClaim.title")}
      action={
        <Button size="small" onClick={() => void navigate({ to: "/settings", search: { tab: "account" } })}>
          {t("emailClaim.action")}
        </Button>
      }
      closable={{
        "aria-label": t("emailClaim.dismiss"),
        onClose: () => {
          setDismissed(true);
          try {
            sessionStorage.setItem(DISMISSED_KEY, "1");
          } catch {
            /* storage unavailable */
          }
        },
      }}
      style={{ marginBottom: space.lg }}
    />
  );
}
