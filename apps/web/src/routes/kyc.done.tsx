/** Return address of the provider's face check on the phone (public): settles the attempt with the
 *  QR token kept in sessionStorage (the provider's `response` parameter is not trusted) and says
 *  the outcome; the console picks it up by polling. A result not settled yet is asked again a few
 *  times, then on request; without a usable token there is nothing to confirm. */

import { isApiError, type KycScanFinishOut } from "@superdl/api-client";
import { space } from "@superdl/ui";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Button, Result, Space, Spin, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useKycScanFinish } from "../api/mutations";
import { ContinueButton } from "../components/Detour";
import { KycPhoneShell } from "../features/kyc/KycPhoneShell";
import { forgetScanToken, nextAfterVerify, readScanToken } from "../lib/faceVerify";
import { authStore } from "../stores/auth";

const RETRIES = 3;
const RETRY_DELAY_MS = 1500;

export const Route = createFileRoute("/kyc/done")({
  component: KycDonePage,
});

/** invalid = no token or a voided one; unknown = the question itself failed. */
type Outcome = KycScanFinishOut["state"] | "invalid" | "unknown";

const RESULT_STATUS = {
  passed: "success",
  failed: "error",
  pending: "info",
  invalid: "warning",
  unknown: "warning",
} as const satisfies Record<Outcome, string>;

function KycDonePage() {
  const { t } = useTranslation();
  const { mutateAsync: finish } = useKycScanFinish({ silentError: true });
  const [token] = useState(() => readScanToken());
  const [signedIn] = useState(() => Boolean(authStore.getState().accessToken));
  const [next] = useState(nextAfterVerify);
  const [outcome, setOutcome] = useState<Outcome | null>(() => (token ? null : "invalid"));
  const started = useRef(false);

  const settle = useCallback(async () => {
    if (!token) return;
    let last: Outcome = "unknown";
    for (let attempt = 1; attempt <= RETRIES; attempt++) {
      try {
        last = (await finish({ token })).state;
      } catch (err) {
        last = isApiError(err) && err.message_key === "account.kycScanExpired" ? "invalid" : "unknown";
        break;
      }
      if (last !== "pending") break;
      if (attempt < RETRIES) await new Promise((r) => setTimeout(r, RETRY_DELAY_MS));
    }
    if (last === "passed" || last === "failed" || last === "invalid") forgetScanToken();
    setOutcome(last);
  }, [finish, token]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void settle();
  }, [settle]);

  const title = {
    passed: signedIn ? t("kycScan.passed") : t("kycScan.passedOnComputer"),
    failed: t("kycScan.failed"),
    pending: t("kycScan.pending"),
    invalid: t("kycScan.noToken"),
    unknown: t("kycScan.unknown"),
  };
  const askAgain = outcome === "pending" || outcome === "unknown";
  const goOn = outcome === "passed" && signedIn ? next : undefined;
  return (
    <KycPhoneShell>
      {outcome === null ? (
        <Space size={space.sm}>
          <Spin />
          <Typography.Text type="secondary">{t("kycScan.checking")}</Typography.Text>
        </Space>
      ) : (
        <Result
          status={RESULT_STATUS[outcome]}
          title={title[outcome]}
          extra={
            <Space wrap style={{ justifyContent: "center" }}>
              {askAgain && (
                <Button
                  type="primary"
                  onClick={() => {
                    setOutcome(null);
                    void settle();
                  }}
                >
                  {t("kycScan.checkAgain")}
                </Button>
              )}
              {goOn && <ContinueButton to={goOn} />}
              {signedIn && (
                <Link to="/settings" search={{ tab: "realname", ...(next ? { next } : {}) }}>
                  <Button type={askAgain || goOn ? "default" : "primary"}>{t("kycScan.toSettings")}</Button>
                </Link>
              )}
            </Space>
          }
        />
      )}
    </KycPhoneShell>
  );
}
