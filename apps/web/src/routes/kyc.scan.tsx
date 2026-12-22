/** Phone side of identity verification (public; the QR token in the URL fragment authenticates):
 *  starts the provider's face check with this phone's MetaInfo and opens it; the provider page
 *  returns to /kyc/done. When the form was submitted on this phone it starts by itself. Opened on
 *  a computer, it asks for a phone instead. */

import { isApiError } from "@superdl/api-client";
import { space, useApiErrorText } from "@superdl/ui";
import { createFileRoute } from "@tanstack/react-router";
import { App, Button, Space, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useKycScanStart } from "../api/mutations";
import { KycPhoneShell } from "../features/kyc/KycPhoneShell";
import { isHandheld } from "../lib/device";
import {
  autoStartRequested,
  faceVerifyMetaInfo,
  forgetAutoStart,
  preloadFaceVerify,
  takeScanToken,
} from "../lib/faceVerify";
import { useLeavePage } from "../lib/useLeavePage";

export const Route = createFileRoute("/kyc/scan")({
  component: KycScanPage,
});

function KycScanPage() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [token] = useState(() => takeScanToken());
  const [onPhone] = useState(() => isHandheld());
  const [autoStart] = useState(() => token !== null && onPhone && autoStartRequested());
  const [preparing, setPreparing] = useState(autoStart);
  const [expired, setExpired] = useState(false);
  const opened = useRef(false);
  const errText = useApiErrorText();
  const { leaving, leave } = useLeavePage();
  const { mutateAsync: start } = useKycScanStart({ silentError: true });
  const begin = useCallback(
    (scanToken: string) =>
      faceVerifyMetaInfo()
        .then(
          (metaInfo) => start({ token: scanToken, meta_info: metaInfo }),
          () => Promise.reject(new Error(t("kycScan.sdkFailed"))),
        )
        .then(
          (out) => leave(out.verify_url),
          (err: unknown) => {
            if (isApiError(err) && err.message_key === "account.kycScanExpired") setExpired(true);
            else message.error(isApiError(err) ? errText(err) : (err as Error).message);
          },
        )
        .finally(() => setPreparing(false)),
    [start, leave, message, errText, t],
  );

  useEffect(() => {
    if (!token || !onPhone || opened.current) return;
    opened.current = true;
    forgetAutoStart();
    if (autoStart) void begin(token);
    else preloadFaceVerify();
  }, [token, onPhone, autoStart, begin]);

  return (
    <KycPhoneShell>
      {!token || expired ? (
        <Typography.Text type="danger">{t("kycScan.noToken")}</Typography.Text>
      ) : !onPhone ? (
        <Typography.Text type="secondary">{t("kycScan.usePhone")}</Typography.Text>
      ) : (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          <Typography.Text type="secondary">{t("kycScan.hint")}</Typography.Text>
          <Button
            type="primary"
            block
            size="large"
            loading={preparing || leaving}
            onClick={() => {
              setPreparing(true);
              void begin(token);
            }}
          >
            {t("kycScan.start")}
          </Button>
        </Space>
      )}
    </KycPhoneShell>
  );
}
