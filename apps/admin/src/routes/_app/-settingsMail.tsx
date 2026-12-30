/** Email section: sender, verification mail, SMTP server of the notification mails (each with its own save) and the mail templates. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Card, Flex, Form, Switch, Table, Typography } from "antd";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { space, useApiErrorText } from "@superdl/ui";
import { TableErrorEmpty } from "@superdl/ui/components";

import { type MailKind, type MailTemplateOut, useMailTemplates, useTestEmail, useUpdateMailTemplate } from "../../api";
import { useSiteName } from "../../lib/brand";
import { MailTemplateEditor } from "./-MailTemplateEditor";
import type { ConfigState } from "./-settingsConfig";
import { ConfigField } from "./-settingsFields";
import { changedEntries, effectiveValues, fieldVisible } from "./-settingsModel";
import { SendTest } from "./-settingsTests";

const SENDER = ["email_from"];
const CODE = ["email_provider", "email_access_key_id", "email_access_key_secret", "email_template_verify"];
/** An inner list is one row. */
const NOTIFY: readonly (string | readonly string[])[] = [
  "email_notify_enabled",
  "smtp_host",
  ["smtp_port", "smtp_security"],
  "smtp_username",
  "smtp_password",
  "email_reply_to",
];

function FieldsCard({
  title,
  rows,
  config,
  note,
  test,
}: {
  title: string;
  rows: readonly (string | readonly string[])[];
  config: ConfigState;
  note?: ReactNode;
  test?: ReactNode;
}) {
  const { t } = useTranslation();
  const value = effectiveValues(config.byKey, config.draft);
  const keys = rows.flat();
  const dirty = changedEntries(config.draft, config.byKey).some(([k]) => keys.includes(k));
  const field = (key: string) => {
    const item = config.byKey.get(key);
    if (!item || !fieldVisible(item, value)) return null;
    return (
      <ConfigField
        key={key}
        item={item}
        draft={config.draft[key]}
        error={config.refused[key]}
        onChange={(v) => config.setField(key, v)}
        onDrop={() => config.setField(key, undefined)}
      />
    );
  };
  return (
    <Card type="inner" size="small" title={title} style={{ marginBottom: space.lg }}>
      <Form layout="vertical">
        {rows.map((row) =>
          typeof row === "string" ? (
            field(row)
          ) : (
            <Flex key={row.join()} gap={space.lg} wrap>
              {row.map(field)}
            </Flex>
          ),
        )}
      </Form>
      {note}
      <Flex justify="space-between" align="flex-start" gap={space.md} wrap>
        {test ?? <span />}
        <Button type="primary" disabled={!dirty} loading={config.saving} onClick={() => config.save(keys)}>
          {t("settings.save")}
        </Button>
      </Flex>
    </Card>
  );
}

function TemplatesCard({ senderName }: { senderName: string }) {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const qc = useQueryClient();
  const { data, queryKey, isLoading, isError, refetch } = useMailTemplates();
  const update = useUpdateMailTemplate();
  const [editing, setEditing] = useState<MailKind | null>(null);
  const store = (saved: MailTemplateOut) =>
    qc.setQueryData<MailTemplateOut[]>(queryKey, (rows) => rows?.map((r) => (r.kind === saved.kind ? saved : r)));
  const toggle = async (kind: MailKind, enabled: boolean) => {
    try {
      store(await update.mutateAsync({ kind, data: { enabled } }));
    } catch (e) {
      message.error(errText(e, t("common.saveFailed")));
    }
  };
  const open = data?.find((r) => r.kind === editing);
  return (
    <Card type="inner" size="small" title={t("settings.mail.templates")} style={{ marginBottom: space.lg }}>
      <Table
        rowKey="kind"
        size="small"
        pagination={false}
        loading={isLoading}
        dataSource={data ?? []}
        scroll={{ x: "max-content" }}
        locale={{ emptyText: <TableErrorEmpty isError={isError} onRetry={() => void refetch()} /> }}
        columns={[
          { title: t("settings.mail.colMail"), render: (_, r) => t(`settings.mail.kind.${r.kind}.name`) },
          { title: t("settings.mail.colWhen"), render: (_, r) => t(`settings.mail.kind.${r.kind}.when`) },
          {
            title: t("settings.mail.colStatus"),
            render: (_, r) => (
              <Switch
                size="small"
                aria-label={t(`settings.mail.kind.${r.kind}.name`)}
                checked={r.enabled}
                loading={update.isPending && update.variables.kind === r.kind}
                onChange={(on) => void toggle(r.kind, on)}
              />
            ),
          },
          {
            title: t("settings.colActions"),
            render: (_, r) => (
              <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setEditing(r.kind)}>
                {t("settings.mail.edit")}
              </Button>
            ),
          },
        ]}
      />
      {open && (
        <MailTemplateEditor template={open} senderName={senderName} onSaved={store} onClose={() => setEditing(null)} />
      )}
    </Card>
  );
}

export function MailCards({ config }: { config: ConfigState }) {
  const { t } = useTranslation();
  const siteName = useSiteName();
  const test = useTestEmail();
  const value = effectiveValues(config.byKey, config.draft);
  const keys = [...SENDER, ...CODE, ...NOTIFY.flat()];
  const dirty = changedEntries(config.draft, config.byKey).some(([k]) => keys.includes(k));
  const blocked = dirty ? t("settings.test.saveFirst") : undefined;
  const senderName = /^\s*([^<]*\S)\s*</.exec(value("email_from"))?.[1] ?? siteName;
  return (
    <>
      <FieldsCard
        title={t("settings.mail.sender")}
        rows={SENDER}
        config={config}
        note={
          <Typography.Paragraph type="secondary">
            {t("settings.mail.senderName", { name: senderName })}
          </Typography.Paragraph>
        }
      />
      <FieldsCard
        title={t("settings.mail.code")}
        rows={CODE}
        config={config}
        note={
          value("email_provider") === "smtp" ? (
            <Typography.Paragraph type="secondary">{t("settings.mail.viaSmtp")}</Typography.Paragraph>
          ) : undefined
        }
        test={
          <SendTest
            kind="email"
            blocked={blocked}
            send={(email) => test.mutateAsync({ data: { email, channel: "code" } })}
          />
        }
      />
      <FieldsCard
        title={t("settings.mail.notify")}
        rows={NOTIFY}
        config={config}
        test={
          <SendTest
            kind="email"
            blocked={blocked}
            send={(email) => test.mutateAsync({ data: { email, channel: "notify" } })}
          />
        }
      />
      <TemplatesCard senderName={senderName} />
    </>
  );
}
