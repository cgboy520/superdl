/** Phone side of identity verification (public; the QR token in the URL fragment authenticates):
 *  starts the provider's face check with this phone's MetaInfo and opens it; the provider page
 *  returns to /kyc/done. Opened on a computer, it asks for a phone instead. */

import { space } from "@superdl/ui";
import { createFileRoute } from "@tanstack/react-router";
import { App, Button, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useKycScanStart } from "../api/mutations";
import { KycPhoneShell } from "../features/kyc/KycPhoneShell";
import { faceVerifyDevice, faceVerifyMetaInfo, preloadFaceVerify, takeScanToken } from "../lib/faceVerify";

export const Route = createFileRoute("/kyc/scan")({
  component: KycScanPage,
});

function KycScanPage() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [token] = useState(() => takeScanToken());
  const [onPhone] = useState(() => faceVerifyDevice() === "mobile");
  const [preparing, setPreparing] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const start = useKycScanStart({
    onSuccess: (r) => {
      setLeaving(true);
      window.location.assign(r.verify_url);
    },
  });
  useEffect(() => {
    if (token && onPhone) preloadFaceVerify();
  }, [token, onPhone]);
  const begin = async () => {
    if (!token) return;
    setPreparing(true);
    let metaInfo: string;
    try {
      metaInfo = await faceVerifyMetaInfo();
    } catch {
      message.error(t("kycScan.sdkFailed"));
      return;
    } finally {
      setPreparing(false);
    }
    start.mutate({ token, meta_info: metaInfo });
  };

  return (
    <KycPhoneShell>
      {!token ? (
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
            loading={preparing || start.isPending || leaving}
            onClick={() => void begin()}
          >
            {t("kycScan.start")}
          </Button>
        </Space>
      )}
    </KycPhoneShell>
  );
}
