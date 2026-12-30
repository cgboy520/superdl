/** Editor of one notification mail: subject and body per language on the left, a live preview on the right, test and restore below. */

import { App, Button, Card, Col, Flex, Form, Input, Modal, Row, Segmented, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { space, useApiErrorText } from "@superdl/ui";

import { type MailCopyOut, type MailTemplateOut, useTestMailTemplate, useUpdateMailTemplate } from "../../api";
import { filled, unknownVariable, withLabels, withNames } from "./-mailTemplateModel";
import { SendTest } from "./-settingsTests";

const LANGUAGE = { "zh-CN": "lang.zh", "en-US": "lang.en" } as const;
const SUBJECT_MAX = 120;
const BODY_MAX = 4000;

type Field = "subject" | "body";
type Draft = Record<Field, string>;
type MailLocale = MailCopyOut["locale"];

export function MailTemplateEditor({
  template,
  senderName,
  onSaved,
  onClose,
}: {
  template: MailTemplateOut;
  /** Name recipients see. */
  senderName: string;
  onSaved: (saved: MailTemplateOut) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const save = useUpdateMailTemplate();
  const test = useTestMailTemplate();
  const { variables, copies } = template;
  const label = (name: string) => t(`settings.mail.variable.${name}` as "settings.mail.variable.site");
  const shown = (subject: string, body: string): Draft => ({
    subject: withLabels(subject, variables, label),
    body: withLabels(body, variables, label),
  });
  const [locale, setLocale] = useState<MailLocale>(copies[0]?.locale ?? "en-US");
  const [drafts, setDrafts] = useState<Partial<Record<MailLocale, Draft>>>(() =>
    Object.fromEntries(copies.map((c) => [c.locale, shown(c.subject, c.body)])),
  );
  const [caret, setCaret] = useState<{ field: Field; start: number; end: number } | null>(null);

  const stored = (loc: MailLocale): Draft => {
    const draft = drafts[loc] ?? { subject: "", body: "" };
    return {
      subject: withNames(draft.subject, variables, label).trim(),
      body: withNames(draft.body, variables, label).trim(),
    };
  };
  const problem = (text: string): string | undefined => {
    if (!text) return t("settings.mail.required");
    const unknown = unknownVariable(text, variables);
    return unknown === null ? undefined : t("settings.mail.unknownVariable", { name: unknown });
  };
  const copy = copies.find((c) => c.locale === locale);
  if (!copy) return null;
  const draft = drafts[locale] ?? { subject: "", body: "" };
  const now = stored(locale);
  const errors = { subject: problem(now.subject), body: problem(now.body) };
  const changed = copies.filter((c) => {
    const next = stored(c.locale);
    return next.subject !== c.subject || next.body !== c.body;
  });
  const invalid = changed.some((c) => {
    const next = stored(c.locale);
    return Boolean(problem(next.subject) ?? problem(next.body));
  });

  const edit = (field: Field, text: string) =>
    setDrafts((prev) => ({ ...prev, [locale]: { ...draft, [field]: text } }));
  const insert = (name: string) => {
    const at = caret ?? { field: "body" as const, start: draft.body.length, end: draft.body.length };
    const text = draft[at.field];
    const token = `{${label(name)}}`;
    edit(at.field, text.slice(0, at.start) + token + text.slice(at.end));
    setCaret({ field: at.field, start: at.start + token.length, end: at.start + token.length });
  };
  const track = (field: Field) => ({
    onSelect: (e: { currentTarget: { selectionStart: number | null; selectionEnd: number | null } }) =>
      setCaret({ field, start: e.currentTarget.selectionStart ?? 0, end: e.currentTarget.selectionEnd ?? 0 }),
  });
  const submit = async () => {
    try {
      const saved = await save.mutateAsync({
        kind: template.kind,
        data: { copies: changed.map((c) => ({ locale: c.locale, ...stored(c.locale) })) },
      });
      onSaved(saved);
      message.success(t("settings.saved"));
      onClose();
    } catch (e) {
      message.error(errText(e, t("common.saveFailed")));
    }
  };

  return (
    <Modal
      open
      title={t("settings.mail.editTitle", { name: t(`settings.mail.kind.${template.kind}.name`) })}
      width="min(960px, 100vw)"
      mask={{ closable: false }}
      onCancel={onClose}
      footer={
        <Flex justify="space-between" gap={space.md} wrap>
          <Button
            onClick={() => setDrafts((prev) => ({ ...prev, [locale]: shown(copy.default_subject, copy.default_body) }))}
          >
            {t("settings.resetDefault")}
          </Button>
          <Space size={space.sm}>
            <Button onClick={onClose}>{t("common.cancel", { ns: "shared" })}</Button>
            <Button
              type="primary"
              disabled={changed.length === 0 || invalid}
              loading={save.isPending}
              onClick={() => void submit()}
            >
              {t("settings.save")}
            </Button>
          </Space>
        </Flex>
      }
    >
      <Segmented<MailLocale>
        value={locale}
        options={copies.map((c) => ({ value: c.locale, label: t(LANGUAGE[c.locale], { ns: "shared" }) }))}
        onChange={(next) => {
          setLocale(next);
          setCaret(null);
        }}
        style={{ marginBottom: space.md }}
      />
      <Row gutter={space.lg}>
        <Col xs={24} md={12}>
          <Form layout="vertical">
            <Form.Item
              label={t("settings.mail.subject")}
              validateStatus={errors.subject ? "error" : undefined}
              help={errors.subject}
            >
              <Input
                aria-label={t("settings.mail.subject")}
                maxLength={SUBJECT_MAX}
                value={draft.subject}
                onChange={(e) => edit("subject", e.target.value)}
                {...track("subject")}
              />
            </Form.Item>
            <Form.Item
              label={t("settings.mail.body")}
              validateStatus={errors.body ? "error" : undefined}
              help={errors.body}
            >
              <Input.TextArea
                aria-label={t("settings.mail.body")}
                autoSize={{ minRows: 8, maxRows: 16 }}
                maxLength={BODY_MAX}
                value={draft.body}
                onChange={(e) => edit("body", e.target.value)}
                {...track("body")}
              />
            </Form.Item>
            <Form.Item label={t("settings.mail.insert")}>
              <Space size={space.sm} wrap>
                {variables.map((name) => (
                  <Button key={name} size="small" onClick={() => insert(name)}>
                    {label(name)}
                  </Button>
                ))}
              </Space>
            </Form.Item>
          </Form>
        </Col>
        <Col xs={24} md={12}>
          <Typography.Paragraph>{t("settings.mail.preview")}</Typography.Paragraph>
          <Card
            size="small"
            title={
              <Space orientation="vertical" size={0} style={{ whiteSpace: "normal" }}>
                <Typography.Text type="secondary">
                  {t("settings.mail.from")} {senderName}
                </Typography.Text>
                <span>{filled(now.subject, copy.samples)}</span>
              </Space>
            }
          >
            <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>
              {filled(now.body, copy.samples)}
            </Typography.Paragraph>
            <Button type="primary" tabIndex={-1} style={{ pointerEvents: "none" }}>
              {copy.button}
            </Button>
          </Card>
        </Col>
      </Row>
      <div style={{ marginTop: space.md }}>
        <SendTest
          kind="email"
          blocked={errors.subject ?? errors.body}
          send={(email) => test.mutateAsync({ kind: template.kind, data: { email, locale, ...now } })}
        />
      </div>
    </Modal>
  );
}
