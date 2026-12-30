/** The verification in three steps: name and ID number → face check on a phone → done, after binding
 *  a phone when the deployment requires one and the account has none. A computer
 *  shows the QR code of the phone page and follows the state the tab polls; on a phone the form
 *  opens the phone page itself. A code still valid survives a reload of the page. */

import { MobileOutlined } from "@ant-design/icons";
import type { KycStartRequest, KycStatusOut, UserOut } from "@superdl/api-client";
import { controlWidth, fontSize, space, useNow } from "@superdl/ui";
import { useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Form, Input, QRCode, Space, Steps, Typography } from "antd";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { keys } from "../../api/keys";
import { useCompleteKyc, useConfirmHandle, useStartKyc } from "../../api/mutations";
import { HandleFields, type HandleValues } from "../../components/account/HandleFields";
import { clockText } from "../../lib/clock";
import { isHandheld } from "../../lib/device";
import { requestAutoStart } from "../../lib/faceVerify";
import { ID_NUMBER_RE, isIdNumber, isOldEnough, KYC_MIN_AGE } from "../../lib/idNumber";
import { useLeavePage } from "../../lib/useLeavePage";
import { useVerificationCode } from "../../lib/useVerificationCode";
import { HelpLink } from "../help/HelpLink";
import { forgetQrAttempt, readQrAttempt, saveQrAttempt, type QrAttempt } from "./qrAttempt";

const QR_SIZE = 200;

type View = "phone" | "form" | "qr" | "expired" | "face";

/** A newer attempt (another tab) voids the code on screen; its expiry then differs from the server's. */
function isCurrent(qr: QrAttempt | null, status: KycStatusOut): boolean {
  return qr !== null && status.expires_at != null && Date.parse(qr.expiresAt) === Date.parse(status.expires_at);
}

function viewOf(status: KycStatusOut, qr: QrAttempt | null, canRegenerate: boolean): View {
  if (status.state === "face") return "face";
  if (status.state === "scan" && isCurrent(qr, status)) return "qr";
  if (status.state === "expired" && canRegenerate) return "expired";
  return "form";
}

export function KycFlow({
  userId,
  needsPhone,
  status,
  next,
}: {
  userId: number;
  /** No phone bound where one is required: binding it is the first step */
  needsPhone: boolean;
  status: KycStatusOut;
  /** Where the page that asked for the verification waits */
  next: string | undefined;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [form] = Form.useForm<KycStartRequest>();
  const [qr, setQr] = useState<QrAttempt | null>(() => readQrAttempt(userId));
  const [submitted, setSubmitted] = useState<KycStartRequest | null>(null);
  const [editing, setEditing] = useState(false);
  const [onPhone] = useState(() => isHandheld());
  const [withPhoneStep] = useState(needsPhone);
  const { leaving, leave } = useLeavePage();
  const start = useStartKyc();
  const complete = useCompleteKyc();
  const attempt = editing ? "form" : viewOf(status, qr, submitted !== null);
  const view = attempt === "form" && needsPhone ? "phone" : attempt;

  const submit = (body: KycStartRequest) =>
    start.mutate(body, {
      onSuccess: (out) => {
        if (onPhone) {
          requestAutoStart(next);
          leave(out.scan_url);
          return;
        }
        const issued = { userId, scanUrl: out.scan_url, expiresAt: out.expires_at };
        saveQrAttempt(issued);
        setQr(issued);
        setSubmitted(body);
        setEditing(false);
        queryClient.setQueryData<KycStatusOut>(keys.kyc, { state: "scan", expires_at: out.expires_at });
      },
    });
  const back = () => {
    forgetQrAttempt();
    setQr(null);
    setEditing(true);
  };

  let body: ReactNode;
  if (view === "phone") {
    body = <PhoneForm onPhone={onPhone} />;
  } else if (view === "form") {
    const failed = !editing && status.state === "failed";
    const expired = !editing && status.state === "expired";
    body = (
      <>
        {failed && <Alert type="error" showIcon title={t("settings.kycFailed")} />}
        {expired && <Alert type="warning" showIcon title={t("settings.kycExpired")} />}
        <KycForm form={form} onPhone={onPhone} pending={start.isPending || leaving} onSubmit={submit} />
      </>
    );
  } else if (view === "face") {
    body = (
      <Centered>
        <MobileOutlined aria-hidden style={{ fontSize: fontSize.kpi }} />
        <Typography.Text strong style={{ fontSize: fontSize.sectionTitle }}>
          {onPhone ? t("settings.kycUnfinished") : t("settings.kycContinueOnPhone")}
        </Typography.Text>
        <Space wrap style={{ justifyContent: "center" }}>
          <Button type="primary" loading={complete.isPending} onClick={() => complete.mutate()}>
            {t("settings.kycDoneOnPhone")}
          </Button>
          <Button onClick={back}>{t("settings.kycBack")}</Button>
        </Space>
      </Centered>
    );
  } else {
    body = (
      <Centered>
        <QRCode
          value={qr?.scanUrl ?? "-"}
          size={QR_SIZE}
          status={start.isPending ? "loading" : view === "expired" ? "expired" : "active"}
          onRefresh={() => {
            if (submitted) submit(submitted);
          }}
        />
        <Typography.Text>{t("settings.kycScanHint")}</Typography.Text>
        {view === "qr" && qr && <TimeLeft expiresAt={qr.expiresAt} />}
        <Button onClick={back}>{t("settings.kycBack")}</Button>
      </Centered>
    );
  }

  return (
    <Space orientation="vertical" size={space.xl} style={{ width: "100%" }}>
      <Steps
        size="small"
        responsive={false}
        titlePlacement="vertical"
        current={(withPhoneStep ? 1 : 0) + (view === "phone" ? -1 : view === "form" ? 0 : 1)}
        items={[
          ...(withPhoneStep ? [{ title: t("settings.addPhone") }] : []),
          { title: t("settings.kycStepForm") },
          { title: t("settings.kycStepFace") },
          { title: t("settings.kycStepDone") },
        ]}
      />
      {body}
    </Space>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <Space orientation="vertical" size={space.md} align="center" style={{ width: "100%" }}>
      {children}
    </Space>
  );
}

function TimeLeft({ expiresAt }: { expiresAt: string }) {
  const { t } = useTranslation();
  const left = Date.parse(expiresAt) - useNow(1_000);
  return (
    <Typography.Text type="secondary" style={{ fontVariantNumeric: "tabular-nums" }}>
      {t("settings.kycTimeLeft", { time: clockText(left) })}
    </Typography.Text>
  );
}

/** Bind a phone with an SMS code; the account it returns moves the flow on to the next step. */
function PhoneForm({ onPhone }: { onPhone: boolean }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [form] = Form.useForm<HandleValues>();
  const codes = useVerificationCode("bind_handle", t("settings.codeSent"));
  const bind = useConfirmHandle({
    onSuccess: (me) => {
      queryClient.setQueryData<UserOut>(keys.me, me);
    },
  });
  return (
    <Form
      form={form}
      layout="vertical"
      requiredMark={false}
      validateTrigger="onBlur"
      style={{ maxWidth: controlWidth.lg }}
      onFinish={(v) => bind.mutate({ handle: v.handle, code: v.code })}
    >
      <HandleFields form={form} kind="phone" codes={codes} />
      <Button type="primary" htmlType="submit" block={onPhone} loading={bind.isPending}>
        {t("settings.kycBindPhone")}
      </Button>
    </Form>
  );
}

function KycForm({
  form,
  onPhone,
  pending,
  onSubmit,
}: {
  form: ReturnType<typeof Form.useForm<KycStartRequest>>[0];
  onPhone: boolean;
  pending: boolean;
  onSubmit: (body: KycStartRequest) => void;
}) {
  const { t } = useTranslation();
  return (
    <Form
      form={form}
      layout="vertical"
      requiredMark={false}
      validateTrigger="onBlur"
      style={{ maxWidth: controlWidth.lg }}
      onFinish={(v) =>
        onSubmit({ full_name: v.full_name.trim(), identity_number: v.identity_number.trim().toUpperCase() })
      }
    >
      <Form.Item
        name="full_name"
        label={t("settings.kycNameLabel")}
        rules={[{ required: true, whitespace: true, min: 2, message: t("settings.realNameNameRule") }]}
      >
        <Input autoComplete="name" maxLength={128} placeholder={t("settings.kycNamePlaceholder")} />
      </Form.Item>
      <Form.Item
        name="identity_number"
        label={t("settings.kycNumberLabel")}
        rules={[
          {
            validator: (_, value: string | undefined) => {
              const id = (value ?? "").trim();
              if (!ID_NUMBER_RE.test(id)) return Promise.reject(new Error(t("settings.idNumberRule")));
              if (!isIdNumber(id)) return Promise.reject(new Error(t("settings.idNumberChecksum")));
              return isOldEnough(id)
                ? Promise.resolve()
                : Promise.reject(new Error(t("settings.idNumberUnderAge", { age: KYC_MIN_AGE })));
            },
          },
        ]}
      >
        <Input autoComplete="off" maxLength={18} placeholder={t("settings.kycNumberPlaceholder")} />
      </Form.Item>
      <Button type="primary" htmlType="submit" block={onPhone} loading={pending}>
        {onPhone ? t("settings.kycStartOnPhone") : t("settings.submitVerify")}
      </Button>
      <Typography.Paragraph type="secondary" style={{ marginTop: space.md, marginBottom: 0 }}>
        {t("settings.realNameNote")}
        {" · "}
        <HelpLink topic="account" anchor="real-name" />
      </Typography.Paragraph>
    </Form>
  );
}
