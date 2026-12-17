/** Return address of the face verification page: confirms the result with the server (the provider's
 *  `response` query parameter is not trusted), then goes back to the identity tab. A result the
 *  provider has not settled yet is asked again a few times. */

import { isApiError } from "@superdl/api-client";
import { PageContainer } from "@superdl/ui/components";
import { useApiErrorText } from "@superdl/ui";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { App, Card, Space, Spin, Typography } from "antd";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import { useCompleteKyc } from "../api/mutations";
import { requireAuth } from "../lib/guard";

const RETRIES = 3;
const RETRY_DELAY_MS = 1500;

export const Route = createFileRoute("/_console/settings_/kyc")({
  beforeLoad: requireAuth,
  component: KycReturnPage,
});

function isIncomplete(err: unknown): boolean {
  return isApiError(err) && err.message_key === "account.realNameIncomplete";
}

function KycReturnPage() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const errText = useApiErrorText();
  const navigate = useNavigate();
  const { mutateAsync: complete } = useCompleteKyc({ silentError: true });
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const back = () => void navigate({ to: "/settings", search: { tab: "realname" }, replace: true });
    void (async () => {
      for (let attempt = 1; ; attempt++) {
        try {
          await complete();
          message.success(t("settings.realNameDone"));
          break;
        } catch (err) {
          if (isIncomplete(err) && attempt < RETRIES) {
            await new Promise((r) => setTimeout(r, RETRY_DELAY_MS));
            continue;
          }
          message.error(errText(err));
          break;
        }
      }
      back();
    })();
  }, [complete, errText, message, navigate, t]);

  return (
    <PageContainer width="narrow" title={t("settings.realNameCard")}>
      <Card>
        <Space>
          <Spin />
          <Typography.Text type="secondary">{t("settings.realNameChecking")}</Typography.Text>
        </Space>
      </Card>
    </PageContainer>
  );
}
