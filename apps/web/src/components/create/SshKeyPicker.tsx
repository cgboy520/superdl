/** SSH key selection of the order forms: a single key is selected automatically, several are multi-select, and a key can be generated or added in place. A failed query is retryable, never shown as "no keys". */

import { controlWidth, fontSize, space } from "@superdl/ui";
import { DataErrorAlert } from "@superdl/ui/components";
import { App, Button, Checkbox, Form, Input, Space } from "antd";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAddSshKey } from "../../api/mutations";
import { useSshKeys } from "../../api/queries";
import { HelpLink } from "../../features/help/HelpLink";
import { GenerateKey } from "./GenerateKey";

export function SshKeyPicker({ value, onChange }: { value: number[]; onChange: (ids: number[]) => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const keysQ = useSshKeys();
  const keys = keysQ.data ?? [];
  const [adding, setAdding] = useState(false);
  const [keyForm] = Form.useForm<{ name: string; public_key: string }>();
  const addKey = useAddSshKey({
    onSuccess: (key) => {
      message.success(t("create.keyAdded"));
      keyForm.resetFields();
      setAdding(false);
      if (!value.includes(key.id)) onChange([...value, key.id]);
    },
  });
  const firstKey = keys[0];
  const onlyKeyId = keys.length === 1 && firstKey ? firstKey.id : undefined;
  useEffect(() => {
    if (onlyKeyId !== undefined && value.length === 0) onChange([onlyKeyId]);
  }, [onlyKeyId, value.length, onChange]);

  if (keysQ.isError) {
    return <DataErrorAlert onRetry={() => void keysQ.refetch()} />;
  }
  const showForm = adding || (keysQ.isSuccess && keys.length === 0);
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      {keys.length > 0 && (
        <Space size={space.md} align="center" wrap>
          <Checkbox.Group
            value={value}
            onChange={(v) => onChange(v)}
            options={keys.map((k) => ({ value: k.id, label: k.name }))}
          />
          {!adding && (
            <Button type="link" style={{ paddingInline: 0 }} onClick={() => setAdding(true)}>
              {t("create.addKeyLink")}
            </Button>
          )}
        </Space>
      )}
      <GenerateKey
        offered={showForm}
        onAdded={(key) => {
          setAdding(false);
          onChange([...value, key.id]);
        }}
      />
      {showForm && (
        <Form
          form={keyForm}
          layout="vertical"
          style={{ maxWidth: 640 }}
          onFinish={(v) => addKey.mutate({ name: v.name, public_key: v.public_key.trim() })}
        >
          <Form.Item
            name="name"
            label={t("create.keyNamePlaceholder")}
            rules={[{ required: true, message: t("create.keyNameRequired") }]}
          >
            <Input style={{ width: controlWidth.md }} maxLength={64} />
          </Form.Item>
          <Form.Item
            name="public_key"
            label={t("create.keyContentLabel")}
            rules={[{ required: true, message: t("create.keyContentRequired") }]}
          >
            <Input.TextArea
              placeholder="ssh-ed25519 AAAA… you@example.com"
              autoSize={{ minRows: 2, maxRows: 4 }}
              className="mono"
              style={{ fontSize: fontSize.caption }}
            />
          </Form.Item>
          <Form.Item style={{ marginBottom: 0 }}>
            <Space size={space.md} align="center" wrap>
              <Button type="primary" htmlType="submit" loading={addKey.isPending}>
                {t("create.addKey")}
              </Button>
              {keys.length > 0 && <Button onClick={() => setAdding(false)}>{t("create.cancel")}</Button>}
              <HelpLink topic="connect" anchor="generate-key">
                {t("create.keyHelp")}
              </HelpLink>
            </Space>
          </Form.Item>
        </Form>
      )}
    </Space>
  );
}
