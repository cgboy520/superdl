/** Platform-configuration fields: label with its source on hover, one control per kind, secrets never echoed. */

import { Button, Flex, Form, Input, Popover, Select, Space, Switch, Tag, Typography } from "antd";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { fontSize, formatDateTime, space } from "@superdl/ui";

import { type PlatformConfigItem } from "../../api";
import { FIELD_EXAMPLES } from "./-settingsModel";

type LooseT = (key: string, options?: Record<string, unknown>) => string;

/** Copy keyed by a setting key or a choice value; a key without copy shows as is. */
export function useSettingsCopy() {
  const { t, i18n } = useTranslation();
  return useMemo(() => {
    const loose = t as unknown as LooseT;
    const lookup = (key: string, fallback: string, options?: Record<string, unknown>) =>
      i18n.exists(key) ? loose(key, options) : fallback;
    return {
      field: (key: string) => lookup(`settings.field.${key}`, key),
      option: (value: string) => lookup(`settings.option.${value}`, value),
      profile: (name: string) => lookup(`settings.profile.${name}`, name),
      /** What turning a protection off leads to. */
      turnOff: (key: string) => lookup(`settings.off.${key}`, key),
      policy: (key: string) => lookup(`settings.policy.${key}.label`, key),
      policyUnit: (key: string, currency: string) => lookup(`settings.policy.${key}.unit`, "", { currency }),
    };
  }, [t, i18n]);
}

const CONTROL_WIDTH = 480;

function FieldLabel({ item, label, onReset }: { item: PlatformConfigItem; label: string; onReset?: () => void }) {
  const { t } = useTranslation();
  return (
    <Popover
      placement="topLeft"
      content={
        <Space orientation="vertical" size={space.xs} style={{ fontSize: fontSize.caption }}>
          <span>{t("settings.sourceLine", { source: t(`settings.source.${item.source}`) })}</span>
          {item.updated_at && <span>{t("settings.updatedAt", { time: formatDateTime(item.updated_at) })}</span>}
          {onReset && (
            <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={onReset}>
              {t("settings.resetDefault")}
            </Button>
          )}
        </Space>
      }
    >
      <span style={{ cursor: "help" }}>{label}</span>
    </Popover>
  );
}

const MULTILINE_STYLE = { maxWidth: 640, fontFamily: "monospace", fontSize: fontSize.caption };

/** A saved secret shows only that it is set; typing a new value replaces it. Multi-line, so a pasted key keeps its line breaks. */
function SecretControl({
  item,
  label,
  draft,
  onChange,
  onCancel,
}: {
  item: PlatformConfigItem;
  label: string;
  draft: string | undefined;
  onChange: (value: string) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const [open, setOpen] = useState(false);
  if (item.configured && !open && draft === undefined) {
    return (
      <Space size={space.sm}>
        <Typography.Text type="secondary">
          {t("settings.secretSet")}
          {item.preview ? ` ${item.preview}` : ""}
        </Typography.Text>
        <Button size="small" onClick={() => setOpen(true)}>
          {t("settings.change")}
        </Button>
      </Space>
    );
  }
  const input = (
    <Input.TextArea
      aria-label={label}
      autoFocus={open}
      style={MULTILINE_STYLE}
      autoSize={{ minRows: 1, maxRows: 6 }}
      value={draft ?? ""}
      placeholder={item.configured ? undefined : t("settings.secretUnset")}
      autoComplete="off"
      spellCheck={false}
      onChange={(e) => onChange(e.target.value)}
    />
  );
  if (!item.configured) return input;
  return (
    <Flex gap={space.sm} align="flex-start">
      {input}
      <Button
        onClick={() => {
          setOpen(false);
          onCancel();
        }}
      >
        {t("common.cancel", { ns: "shared" })}
      </Button>
    </Flex>
  );
}

function FieldControl({
  item,
  label,
  draft,
  onChange,
  onDrop,
}: {
  item: PlatformConfigItem;
  label: string;
  draft: string | undefined;
  onChange: (value: string) => void;
  onDrop: () => void;
}) {
  const copy = useSettingsCopy();
  const placeholder = FIELD_EXAMPLES[item.key];
  switch (item.kind) {
    case "bool":
      return (
        <Switch
          aria-label={label}
          checked={(draft || item.value || "false") === "true"}
          onChange={(checked) => onChange(checked ? "true" : "false")}
        />
      );
    case "choice":
      return (
        <Select
          aria-label={label}
          style={{ width: 260 }}
          value={draft || item.value || undefined}
          options={item.choices.map((c) => ({ value: c, label: copy.option(c) }))}
          onChange={(v: string) => onChange(v)}
        />
      );
    case "secret":
      return (
        <SecretControl
          key={item.updated_at ?? "unset"}
          item={item}
          label={label}
          draft={draft}
          onChange={onChange}
          onCancel={onDrop}
        />
      );
    case "text":
      return (
        <Input.TextArea
          aria-label={label}
          style={MULTILINE_STYLE}
          rows={4}
          placeholder={placeholder}
          value={draft ?? item.value ?? ""}
          onChange={(e) => onChange(e.target.value)}
        />
      );
    default:
      return (
        <Input
          aria-label={label}
          style={{ maxWidth: CONTROL_WIDTH }}
          placeholder={placeholder}
          value={draft ?? item.value ?? ""}
          onChange={(e) => onChange(e.target.value)}
        />
      );
  }
}

/** One setting: label, control, and the refusal of the last save when it named this field. */
export function ConfigField({
  item,
  draft,
  error,
  onChange,
  onDrop,
}: {
  item: PlatformConfigItem;
  draft: string | undefined;
  error?: string;
  /** "" restores the deployment default of a value set here. */
  onChange: (value: string) => void;
  onDrop: () => void;
}) {
  const { t } = useTranslation();
  const copy = useSettingsCopy();
  const resettable = item.kind !== "secret" && item.source === "override";
  const resetting = resettable && draft === "";
  return (
    <Form.Item
      label={
        <Space size={space.sm}>
          <FieldLabel
            item={item}
            label={copy.field(item.key)}
            onReset={resettable && !resetting ? () => onChange("") : undefined}
          />
          {resetting && (
            <Tag closable onClose={onDrop}>
              {t("settings.willReset")}
            </Tag>
          )}
        </Space>
      }
      validateStatus={error ? "error" : undefined}
      help={error}
    >
      <FieldControl item={item} label={copy.field(item.key)} draft={draft} onChange={onChange} onDrop={onDrop} />
    </Form.Item>
  );
}
