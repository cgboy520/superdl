/** Tests of a settings section against the saved configuration: test email / SMS, registry and cluster probes; the result shows inline. */

import { Input, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { fontSize, space, useApiErrorText } from "@superdl/ui";
import { GatedButton } from "@superdl/ui/components";

import { useTestClusterConnection, useTestEmail, useTestRegistry, useTestSms } from "../../api";
import type { SettingsSection } from "../../lib/links";

interface TestResult {
  ok: boolean;
  text: string;
  /** Raw output of the probe, for diagnosis. */
  detail?: string;
}

function ResultLine({ result }: { result: TestResult | null }) {
  if (!result) return null;
  return (
    <Space size={space.sm} wrap>
      <Typography.Text type={result.ok ? "success" : "danger"}>{result.text}</Typography.Text>
      {result.detail && (
        <Typography.Text type="secondary" code style={{ fontSize: fontSize.caption }}>
          {result.detail}
        </Typography.Text>
      )}
    </Space>
  );
}

const RECIPIENT = {
  email: { pattern: /^[^@\s]+@[^@\s]+\.[^@\s]+$/, maxLength: 254, width: 240, example: "you@example.com" },
  sms: { pattern: /^\+[1-9]\d{6,14}$/, maxLength: 16, width: 200, example: "+14155550123" },
} as const;

function SendTest({ kind, blocked }: { kind: "email" | "sms"; blocked?: string }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const [to, setTo] = useState("");
  const [result, setResult] = useState<TestResult | null>(null);
  const email = useTestEmail();
  const sms = useTestSms();
  const rule = RECIPIENT[kind];
  const send = async () => {
    setResult(null);
    try {
      if (kind === "email") await email.mutateAsync({ data: { email: to } });
      else await sms.mutateAsync({ data: { phone: to } });
      setResult({ ok: true, text: t("settings.test.sent") });
    } catch (e) {
      setResult({ ok: false, text: errText(e, t("settings.test.failed")) });
    }
  };
  return (
    <Space size={space.sm} wrap>
      <Space.Compact>
        <Input
          style={{ width: rule.width }}
          aria-label={kind === "email" ? t("settings.test.email") : t("settings.test.phone")}
          placeholder={rule.example}
          maxLength={rule.maxLength}
          value={to}
          onChange={(e) => setTo(e.target.value.trim())}
        />
        <GatedButton
          reason={blocked}
          disabled={!rule.pattern.test(to)}
          loading={email.isPending || sms.isPending}
          onClick={() => void send()}
        >
          {t("settings.test.send")}
        </GatedButton>
      </Space.Compact>
      <ResultLine result={result} />
    </Space>
  );
}

function RegistryTest({ blocked }: { blocked?: string }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const [result, setResult] = useState<TestResult | null>(null);
  const probe = useTestRegistry();
  const run = async () => {
    setResult(null);
    try {
      const r = await probe.mutateAsync();
      if (r.ok) {
        const text =
          r.repositories == null ? t("settings.test.ok") : t("settings.test.registryOk", { repos: r.repositories });
        setResult({ ok: true, text });
      } else {
        setResult({ ok: false, text: t(`settings.test.step.${r.step}`), detail: r.detail });
      }
    } catch (e) {
      setResult({ ok: false, text: errText(e, t("settings.test.failed")) });
    }
  };
  return (
    <Space size={space.sm} wrap>
      <GatedButton reason={blocked} loading={probe.isPending} onClick={() => void run()}>
        {t("settings.test.connect")}
      </GatedButton>
      <ResultLine result={result} />
    </Space>
  );
}

function ClusterTest({ blocked }: { blocked?: string }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const [result, setResult] = useState<TestResult | null>(null);
  const probe = useTestClusterConnection();
  const run = async () => {
    setResult(null);
    try {
      const status = await probe.mutateAsync();
      setResult({ ok: true, text: t("settings.test.ok"), detail: status.k8s_version ?? undefined });
    } catch (e) {
      setResult({ ok: false, text: errText(e, t("settings.test.failed")) });
    }
  };
  return (
    <Space size={space.sm} wrap>
      <GatedButton reason={blocked} loading={probe.isPending} onClick={() => void run()}>
        {t("settings.test.connect")}
      </GatedButton>
      <ResultLine result={result} />
    </Space>
  );
}

/** The test action of a section; blocked = why it cannot run yet (unsaved changes). */
export function SectionTest({ section, blocked }: { section: SettingsSection; blocked?: string }) {
  switch (section) {
    case "email":
      return <SendTest kind="email" blocked={blocked} />;
    case "sms":
      return <SendTest kind="sms" blocked={blocked} />;
    case "registry":
      return <RegistryTest blocked={blocked} />;
    case "cluster":
      return <ClusterTest blocked={blocked} />;
    default:
      return null;
  }
}

export function hasSectionTest(section: SettingsSection): boolean {
  return section === "email" || section === "sms" || section === "registry" || section === "cluster";
}
