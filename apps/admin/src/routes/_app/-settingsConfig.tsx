/** Platform-configuration sections of the settings page: the draft shared by all sections, one form per section, what is still missing, test and save. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Card, Form, Skeleton, Space, Tag, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { paymentChannelMap, space, useApiErrorText, useFormDraft } from "@superdl/ui";
import { DataErrorAlert, useConfirm } from "@superdl/ui/components";

import { isApiError, type PlatformConfigItem, usePlatformConfig, useUpdatePlatformConfig } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { settingsSectionOfGroup, type SettingsSection } from "../../lib/links";
import { useOps } from "../../lib/ops";
import { ConfigField, useSettingsCopy } from "./-settingsFields";
import { MailCards } from "./-settingsMail";
import {
  brokenPairs,
  cardsOfSection,
  changedEntries,
  type ConfigCard,
  CHANNEL_HELP,
  type ConfigGroup,
  type ConfigWarning,
  effectiveValues,
  fieldVisible,
  keysOfSection,
  pendingOf,
  refusalOf,
  sectionHelp,
  turnedOff,
  warningsOfSection,
} from "./-settingsModel";
import { hasSectionTest, SectionTest } from "./-settingsTests";

const PAYMENT_CHANNEL = {
  payment_stripe: "stripe",
  payment_alipay: "alipay",
  payment_wechat: "wechat",
} as const satisfies Partial<Record<ConfigGroup, keyof typeof paymentChannelMap>>;

type PaymentGroup = keyof typeof PAYMENT_CHANNEL;

function isPaymentGroup(group: ConfigGroup): group is PaymentGroup {
  return group in PAYMENT_CHANNEL;
}

/** Integration sections end with "how to get these credentials", the others with "what these settings mean". */
const CREDENTIAL_SECTIONS: readonly SettingsSection[] = ["captcha", "email", "sms", "real_name", "registry", "storage"];

export interface ConfigState {
  items: PlatformConfigItem[];
  byKey: Map<string, PlatformConfigItem>;
  warnings: ConfigWarning[];
  draft: Record<string, string>;
  /** undefined drops the draft of a field. */
  setField: (key: string, value: string | undefined) => void;
  /** Field → why the last save was refused. */
  refused: Record<string, string>;
  saving: boolean;
  /** Save the pending changes among these fields. */
  save: (keys: string[]) => void;
  isLoading: boolean;
  isError: boolean;
  refetch: () => void;
}

/** Platform configuration and its unsaved edits; plain values survive a reload, secrets never leave memory. */
export function useConfigState(enabled: boolean): ConfigState {
  const { t } = useTranslation();
  const copy = useSettingsCopy();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const confirm = useConfirm();
  const qc = useQueryClient();
  const { data, queryKey, isLoading, isError, refetch } = usePlatformConfig({ enabled });
  const items = useMemo(() => data?.items ?? [], [data]);
  const byKey = useMemo(() => new Map(items.map((i) => [i.key, i])), [items]);
  const stored = useFormDraft<Record<string, string>>("platform-config");
  const [draft, setDraft] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(stored.load() ?? {}).filter((e): e is [string, string] => typeof e[1] === "string"),
    ),
  );
  const [refused, setRefused] = useState<Record<string, string>>({});
  const update = useUpdatePlatformConfig();

  useEffect(() => {
    const plain = Object.fromEntries(Object.entries(draft).filter(([k]) => byKey.get(k)?.kind !== "secret"));
    if (Object.keys(plain).length === 0) stored.clear();
    else stored.save(plain);
  }, [draft, byKey, stored]);

  const without = (source: Record<string, string>, keys: string[]) =>
    Object.fromEntries(Object.entries(source).filter(([k]) => !keys.includes(k)));

  const setField = (key: string, value: string | undefined) => {
    setDraft((prev) => (value === undefined ? without(prev, [key]) : { ...prev, [key]: value }));
    if (refused[key]) setRefused(without(refused, [key]));
  };

  const send = async (changed: [string, string][]) => {
    const keys = changed.map(([k]) => k);
    try {
      await update.mutateAsync({ data: { updates: Object.fromEntries(changed) } });
      setDraft((prev) => without(prev, keys));
      setRefused({});
      message.success(t("settings.saved"));
      void qc.invalidateQueries({ queryKey });
    } catch (e) {
      const refusal = isApiError(e) && !e.message_key ? refusalOf(e.message, keys) : null;
      if (!refusal) {
        message.error(isApiError(e) && e.message_key ? errText(e, t("common.saveFailed")) : t("common.saveFailed"));
        return;
      }
      const text = t(`settings.refused.${refusal.kind}`, { field: copy.field(refusal.key) });
      setRefused({ [refusal.key]: text });
      message.error(text);
    }
  };

  const save = (keys: string[]) => {
    const changed = changedEntries(draft, byKey).filter(([k]) => keys.includes(k));
    if (changed.length === 0) return;
    const pair = brokenPairs(effectiveValues(byKey, draft)).find(
      ([k, needs]) => keys.includes(k) || keys.includes(needs),
    );
    if (pair) {
      const text = t("settings.refused.pair", { label: copy.field(pair[1]) });
      setRefused({ [pair[0]]: text });
      message.error(text);
      return;
    }
    const off = turnedOff(changed, byKey);
    if (off.length === 0) {
      void send(changed);
      return;
    }
    confirm({
      title: t("settings.off.title"),
      consequences: off.map((key) => copy.turnOff(key)),
      okText: t("settings.off.confirm"),
      danger: true,
      onOk: () => send(changed),
    });
  };

  return {
    items,
    byKey,
    warnings: data?.warnings ?? [],
    draft,
    setField,
    refused,
    saving: update.isPending,
    save,
    isLoading,
    isError,
    refetch: () => void refetch(),
  };
}

/** The worst level among the findings of a section, for its navigation dot. */
export function sectionLevel(section: SettingsSection, config: ConfigState): "error" | "warning" | null {
  const found = warningsOfSection(section, config.items, config.warnings);
  if (found.length === 0) return null;
  return found.some((w) => w.level === "error") ? "error" : "warning";
}

export function sectionDirty(section: SettingsSection, config: ConfigState): boolean {
  const keys = keysOfSection(section, config.items);
  return changedEntries(config.draft, config.byKey).some(([k]) => keys.includes(k));
}

/** "N still missing: …" plus one line per finding that is not about an empty field. */
function PendingLines({
  section,
  config,
  onGo,
}: {
  section: SettingsSection;
  config: ConfigState;
  onGo: (section: SettingsSection) => void;
}) {
  const { t } = useTranslation();
  const copy = useSettingsCopy();
  const ops = useOps();
  const found = warningsOfSection(section, config.items, config.warnings);
  if (found.length === 0) return null;
  const pending = pendingOf(found, config.byKey, (code) => ops.cause({ code }) !== code);
  const elsewhere = pending.fields
    .map((key) => settingsSectionOfGroup(config.byKey.get(key)?.group ?? ""))
    .find((s) => s !== undefined && s !== section);
  return (
    <Space orientation="vertical" size={space.xs} style={{ marginBottom: space.lg }}>
      {pending.fields.length > 0 && (
        <Space size={space.sm} wrap>
          <Typography.Text type="warning">
            {t("settings.pending", {
              n: pending.fields.length,
              items: pending.fields.map((key) => copy.field(key)).join(t("settings.listSep")),
            })}
          </Typography.Text>
          {elsewhere && (
            <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => onGo(elsewhere)}>
              {t("settings.goFill")}
            </Button>
          )}
        </Space>
      )}
      {pending.causes.map((w) => (
        <Typography.Text key={`${w.code}:${w.key}`} type={w.level === "error" ? "danger" : "warning"}>
          {ops.cause({ code: w.code ?? "", params: w.params })}
        </Typography.Text>
      ))}
    </Space>
  );
}

export function ConfigSection({
  section,
  config,
  onGo,
}: {
  section: SettingsSection;
  config: ConfigState;
  onGo: (section: SettingsSection) => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const title = t(`settings.section.${section}`);
  if (config.isError) {
    return (
      <Card title={title}>
        <DataErrorAlert title={t("common.loadFailed", { ns: "shared" })} description={null} onRetry={config.refetch} />
      </Card>
    );
  }
  if (config.isLoading) {
    return (
      <Card title={title}>
        <Skeleton active />
      </Card>
    );
  }
  const cards = cardsOfSection(section, config.items);
  const incomplete = sectionLevel(section, config) !== null;
  const help = sectionHelp(section);
  return (
    <Card title={title} extra={incomplete ? <Tag color="warning">{t("settings.incomplete")}</Tag> : null}>
      <PendingLines section={section} config={config} onGo={onGo} />
      {section === "email" ? (
        <MailCards config={config} />
      ) : (
        <SectionForm section={section} cards={cards} config={config} />
      )}
      {help && (
        <div>
          <HelpLink topic={help}>
            {CREDENTIAL_SECTIONS.includes(section) ? t("settings.help.credentials") : t("settings.help.meaning")}
          </HelpLink>
        </div>
      )}
    </Card>
  );
}

/** Fields of a section with one save for all of them, plus its test. */
function SectionForm({
  section,
  cards,
  config,
}: {
  section: SettingsSection;
  cards: ConfigCard[];
  config: ConfigState;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const value = effectiveValues(config.byKey, config.draft);
  const keys = cards.flatMap((card) => card.items.map((it) => it.key));
  const dirty = changedEntries(config.draft, config.byKey).some(([k]) => keys.includes(k));
  return (
    <>
      {cards.map((card) => {
        const fields = (
          <Form layout="vertical">
            {card.items
              .filter((item) => fieldVisible(item, value))
              .map((item) => (
                <ConfigField
                  key={item.key}
                  item={item}
                  draft={config.draft[item.key]}
                  error={config.refused[item.key]}
                  onChange={(v) => config.setField(item.key, v)}
                  onDrop={() => config.setField(item.key, undefined)}
                />
              ))}
          </Form>
        );
        if (!isPaymentGroup(card.group)) return <div key={card.group}>{fields}</div>;
        return (
          <Card
            key={card.group}
            type="inner"
            size="small"
            title={t(paymentChannelMap[PAYMENT_CHANNEL[card.group]].labelKey)}
            style={{ marginBottom: space.lg }}
          >
            {fields}
            <HelpLink topic={CHANNEL_HELP[card.group]}>{t("settings.help.credentials")}</HelpLink>
          </Card>
        );
      })}
      <Space size={space.md} wrap style={{ marginBottom: space.lg }}>
        <Button type="primary" disabled={!dirty} loading={config.saving} onClick={() => config.save(keys)}>
          {t("settings.save")}
        </Button>
        {hasSectionTest(section) && (
          <SectionTest section={section} blocked={dirty ? t("settings.test.saveFirst") : undefined} />
        )}
      </Space>
    </>
  );
}
