/** Return address of the provider's face check on the phone (public): settles the attempt with the
 *  QR token kept in sessionStorage (the provider's `response` parameter is not trusted) and says
 *  the outcome; the console picks it up by polling. A result not settled yet is asked again a few
 *  times. */

import type { KycScanFinishOut } from "@superdl/api-client";
import { space } from "@superdl/ui";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Result, Space, Spin, Typography } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useKycScanFinish } from "../api/mutations";
import { KycPhoneShell } from "../features/kyc/KycPhoneShell";
import { forgetScanToken, readScanToken } from "../lib/faceVerify";
import { authStore } from "../stores/auth";

const RETRIES = 3;
const RETRY_DELAY_MS = 1500;

export const Route = createFileRoute("/kyc/done")({
  component: KycDonePage,
});

type Outcome = KycScanFinishOut["state"] | "unknown";

function KycDonePage() {
  const { t } = useTranslation();
  const { mutateAsync: finish } = useKycScanFinish({ silentError: true });
  const [token] = useState(() => readScanToken());
  const [outcome, setOutcome] = useState<Outcome | null>(() => (token ? null : "unknown"));
  const started = useRef(false);

  useEffect(() => {
    if (started.current || !token) return;
    started.current = true;
    void (async () => {
      let last: Outcome = "unknown";
      for (let attempt = 1; attempt <= RETRIES; attempt++) {
        try {
          last = (await finish({ token })).state;
        } catch {
          last = "unknown";
          break;
        }
        if (last !== "pending") break;
        if (attempt < RETRIES) await new Promise((r) => setTimeout(r, RETRY_DELAY_MS));
      }
      if (last === "passed" || last === "failed") forgetScanToken();
      setOutcome(last);
    })();
  }, [finish, token]);

  const signedIn = Boolean(authStore.getState().accessToken);
  return (
    <KycPhoneShell>
      {outcome === null ? (
        <Space size={space.sm}>
          <Spin />
          <Typography.Text type="secondary">{t("kycScan.checking")}</Typography.Text>
        </Space>
      ) : (
        <Result
          status={outcome === "passed" ? "success" : outcome === "failed" ? "error" : "info"}
          title={
            outcome === "passed"
              ? t("kycScan.passed")
              : outcome === "failed"
                ? t("kycScan.failed")
                : t("kycScan.pending")
          }
          extra={
            signedIn ? (
              <Link to="/settings" search={{ tab: "realname" }}>
                {t("kycScan.toSettings")}
              </Link>
            ) : undefined
          }
        />
      )}
    </KycPhoneShell>
  );
}
