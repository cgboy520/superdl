/** Access keys card: name / key prefix / last used / created / revoke + create (one-off display); a card list below md. */

import type { ApiKeyOut } from "@superdl/api-client";
import { formatDateTime, space } from "@superdl/ui";
import { TableErrorEmpty, useConfirm } from "@superdl/ui/components";
import { App, Button, Card, Grid, Space, Table, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useRevokeServiceApiKey } from "../../api/mutations";
import { useServiceApiKeys } from "../../api/queries";
import { HelpLink } from "../../features/help/HelpLink";
import { ApiKeyModal } from "./ApiKeyModal";

export function ApiKeysCard({
  slug,
  released,
}: {
  slug: string;
  /** Deleted services cannot create keys (backend 409), the button is greyed */
  released: boolean;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const confirm = useConfirm();
  const screens = Grid.useBreakpoint();
  const [newKeyOpen, setNewKeyOpen] = useState(false);
  const keysQ = useServiceApiKeys(slug);
  const revoke = useRevokeServiceApiKey(slug, {
    onSuccess: () => {
      message.success(t("services.keys.revokedMsg"));
    },
  });
  const keys = keysQ.data ?? [];
  const lastUsedOf = (k: ApiKeyOut) => (k.last_used_at ? formatDateTime(k.last_used_at) : t("services.keys.neverUsed"));
  const actionOf = (k: ApiKeyOut) =>
    k.revoked_at ? (
      <Typography.Text type="secondary">{t("services.keys.revoked")}</Typography.Text>
    ) : (
      <Button
        size="small"
        danger
        onClick={() =>
          confirm({
            title: t("services.keys.revokeConfirmTitle"),
            consequences: [t("services.keys.revokeConfirmBody")],
            danger: true,
            onOk: async () => {
              await revoke.mutateAsync(k.id);
            },
          })
        }
      >
        {t("services.keys.revoke")}
      </Button>
    );
  const emptyText = keysQ.isError ? (
    <TableErrorEmpty isError onRetry={() => void keysQ.refetch()} />
  ) : (
    t("services.keys.empty")
  );
  return (
    <Card
      size="small"
      title={t("services.keys.card")}
      extra={
        <Space size={space.md}>
          <HelpLink topic="services" anchor="auth" />
          <Button type="primary" size="small" disabled={released} onClick={() => setNewKeyOpen(true)}>
            {t("services.keys.new")}
          </Button>
        </Space>
      }
    >
      {screens.md ? (
        <Table<ApiKeyOut>
          rowKey="id"
          size="small"
          pagination={false}
          loading={keysQ.isLoading}
          dataSource={keys}
          locale={{ emptyText }}
          columns={[
            { title: t("services.keys.colName"), render: (_, r) => r.name },
            {
              title: t("services.keys.colKey"),
              render: (_, r) => <Typography.Text code>{r.key_prefix}…</Typography.Text>,
            },
            { title: t("services.keys.colLastUsed"), render: (_, r) => lastUsedOf(r) },
            { title: t("services.keys.colCreated"), render: (_, r) => formatDateTime(r.created_at) },
            { title: t("services.keys.colActions"), render: (_, r) => actionOf(r) },
          ]}
        />
      ) : keys.length === 0 ? (
        <Typography.Text type="secondary">{keysQ.isLoading ? "…" : emptyText}</Typography.Text>
      ) : (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          {keys.map((k) => (
            <div
              key={k.id}
              data-row-key={k.id}
              style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: space.sm }}
            >
              <Space orientation="vertical" size={0} style={{ minWidth: 0 }}>
                <Space size={space.sm} wrap>
                  <Typography.Text strong>{k.name}</Typography.Text>
                  <Typography.Text code>{k.key_prefix}…</Typography.Text>
                </Space>
                <Typography.Text type="secondary">
                  {t("services.keys.colLastUsed")}: {lastUsedOf(k)}
                </Typography.Text>
              </Space>
              {actionOf(k)}
            </div>
          ))}
        </Space>
      )}
      <ApiKeyModal slug={slug} open={newKeyOpen} onClose={() => setNewKeyOpen(false)} />
    </Card>
  );
}
