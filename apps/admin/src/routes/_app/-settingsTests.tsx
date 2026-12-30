/** Tests of a settings section against the saved configuration: test SMS, registry and cluster probes; the result shows inline. */

import { Flex, Input, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { fontSize, space, useApiErrorText } from "@superdl/ui";
import { GatedButton } from "@superdl/ui/components";

import { useTestClusterConnection, useTestRegistry, useTestSms } from "../../api";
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

/** Recipient and "Send test"; send = the call that delivers to it. */
export function SendTest({
  kind,
  blocked,
  send,
}: {
  kind: "email" | "sms";
  blocked?: string;
  send: (to: string) => Promise<unknown>;
}) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const [to, setTo] = useState("");
  const [result, setResult] = useState<TestResult | null>(null);
  const [sending, setSending] = useState(false);
  const rule = RECIPIENT[kind];
  const run = async () => {
    setResult(null);
    setSending(true);
    try {
      await send(to);
      setResult({ ok: true, text: t("settings.test.sent") });
    } catch (e) {
      setResult({ ok: false, text: errText(e, t("settings.test.failed")) });
    } finally {
      setSending(false);
    }
  };
  return (
    <Flex gap={space.sm} align="center" wrap style={{ minWidth: 0, maxWidth: "100%" }}>
      <Space.Compact style={{ maxWidth: "100%" }}>
        <Input
          style={{ width: rule.width, flexShrink: 1, minWidth: 0 }}
          aria-label={kind === "email" ? t("settings.test.email") : t("settings.test.phone")}
          placeholder={rule.example}
          maxLength={rule.maxLength}
          value={to}
          onChange={(e) => setTo(e.target.value.trim())}
        />
        <GatedButton reason={blocked} disabled={!rule.pattern.test(to)} loading={sending} onClick={() => void run()}>
          {t("settings.test.send")}
        </GatedButton>
      </Space.Compact>
      <ResultLine result={result} />
    </Flex>
  );
}

function SmsTest({ blocked }: { blocked?: string }) {
  const sms = useTestSms();
  return <SendTest kind="sms" blocked={blocked} send={(phone) => sms.mutateAsync({ data: { phone } })} />;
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
    case "sms":
      return <SmsTest blocked={blocked} />;
    case "registry":
      return <RegistryTest blocked={blocked} />;
    case "cluster":
      return <ClusterTest blocked={blocked} />;
    default:
      return null;
  }
}

export function hasSectionTest(section: SettingsSection): boolean {
  return section === "sms" || section === "registry" || section === "cluster";
}
