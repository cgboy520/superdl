/** Identity verification tab of account settings (shown only when the compliance profile offers a
 *  KYC form): skeleton / error with retry / verified tag / one line when not offered / the form.
 *  Submitting shows a QR code for the phone, which does the face check; the tab polls the state.
 *  Started on a phone, it opens the phone page directly. */

import type { KycStartOut, UserOut } from "@superdl/api-client";
import { POLL, space } from "@superdl/ui";
import { DataErrorAlert } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Card, Form, Input, QRCode, Skeleton, Space, Tag, Typography } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { keys } from "../../api/keys";
import { useCompleteKyc, useStartKyc } from "../../api/mutations";
import { useKycStatus } from "../../api/queries";
import { faceVerifyDevice } from "../../lib/faceVerify";
import { HelpLink } from "../help/HelpLink";

interface KycForm {
  full_name: string;
  identity_number: string;
}

export function KycTab({
  me,
  enabled,
  loading,
  error,
  onRetry,
}: {
  me: UserOut | undefined;
  enabled: boolean;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  const [form] = Form.useForm<KycForm>();
  const [qr, setQr] = useState<{ out: KycStartOut; body: KycForm } | null>(null);
  const [leaving, setLeaving] = useState(false);
  const start = useStartKyc();
  const submit = (v: KycForm) => {
    const body = { full_name: v.full_name.trim(), identity_number: v.identity_number.trim().toUpperCase() };
    start.mutate(body, {
      onSuccess: (out) => {
        if (faceVerifyDevice() === "mobile") {
          setLeaving(true);
          window.location.assign(out.scan_url);
          return;
        }
        setQr({ out, body });
      },
    });
  };
  const verified = me?.kyc_status === "verified";
  return (
    <Card>
      {loading ? (
        <Skeleton active paragraph={{ rows: 1 }} title={false} />
      ) : error ? (
        <DataErrorAlert onRetry={onRetry} />
      ) : verified ? (
        <Tag color="green">{t("settings.verified")}</Tag>
      ) : !enabled ? (
        <Typography.Text type="secondary">{t("settings.realNameDisabled")}</Typography.Text>
      ) : qr ? (
        <KycQrPanel
          scanUrl={qr.out.scan_url}
          regenerating={start.isPending}
          onRegenerate={() => submit(qr.body)}
          onClose={() => setQr(null)}
        />
      ) : (
        <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
          <Typography.Text type="secondary">
            {t("settings.realNameNote")}
            {" · "}
            <HelpLink topic="account" anchor="real-name" />
          </Typography.Text>
          <Form form={form} layout="inline" onFinish={submit}>
            <Form.Item name="full_name" rules={[{ required: true, min: 2, message: t("settings.realNameNameRule") }]}>
              <Input
                placeholder={t("settings.realNamePlaceholder")}
                aria-label={t("settings.realNamePlaceholder")}
                autoComplete="name"
                style={{ width: 160 }}
              />
            </Form.Item>
            <Form.Item
              name="identity_number"
              rules={[{ required: true, pattern: /^\d{17}[\dXx]$/, message: t("settings.idNumberRule") }]}
            >
              <Input
                placeholder={t("settings.idNumberPlaceholder")}
                aria-label={t("settings.idNumberPlaceholder")}
                style={{ width: 220 }}
                maxLength={18}
              />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={start.isPending || leaving}>
              {t("settings.submitVerify")}
            </Button>
          </Form>
        </Space>
      )}
    </Card>
  );
}

/** QR code for the phone, polled until the phone settles: scanned → "I finished on my phone"
 *  (asks the provider), verified → success, failed → back to the form, expired → refresh. */
function KycQrPanel({
  scanUrl,
  regenerating,
  onRegenerate,
  onClose,
}: {
  scanUrl: string;
  regenerating: boolean;
  onRegenerate: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const status = useKycStatus({ refetchInterval: POLL.payment, staleTime: 0 });
  const state = status.isFetchedAfterMount ? status.data?.state : undefined;
  const complete = useCompleteKyc({ onSuccess: () => message.success(t("settings.realNameDone")) });
  const handled = useRef<string | null>(null);

  useEffect(() => {
    if (state !== "verified" && state !== "failed") return;
    if (handled.current === scanUrl) return;
    handled.current = scanUrl;
    if (state === "verified") {
      message.success(t("settings.realNameDone"));
      void queryClient.invalidateQueries({ queryKey: keys.me });
    } else {
      message.error(t("settings.kycFailed"));
      onClose();
    }
  }, [state, scanUrl, message, queryClient, onClose, t]);

  const expired = state === "expired" || state === "none";
  return (
    <Space orientation="vertical" size={space.md} align="center" style={{ width: "100%" }}>
      <QRCode
        value={scanUrl}
        size={200}
        status={regenerating ? "loading" : expired ? "expired" : state === "face" ? "scanned" : "active"}
        onRefresh={onRegenerate}
      />
      <Typography.Text type="secondary">{t("settings.kycScanHint")}</Typography.Text>
      <Space>
        {state === "face" && (
          <Button type="primary" loading={complete.isPending} onClick={() => complete.mutate()}>
            {t("settings.kycDoneOnPhone")}
          </Button>
        )}
        <Button onClick={onClose}>{t("settings.kycBack")}</Button>
      </Space>
    </Space>
  );
}
