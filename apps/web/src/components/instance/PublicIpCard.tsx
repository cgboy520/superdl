/** Public IP of a dedicated instance: bind (the first month is charged), open ports, release. Renders nothing where none is offered and nothing is bound. */

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import type { InstanceOut, PublicIpOut, PublicIpPort } from "@superdl/api-client";
import { compareAmounts, formatDateTime, publicIpStateMap, space, useFormat } from "@superdl/ui";
import { CopyField, GatedButton, KeyValue, StatusTag, useConfirm } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { App, Button, Card, InputNumber, Modal, Select, Space, Tag, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useBindPublicIp, useUnbindPublicIp, useUpdatePublicIpPorts } from "../../api/mutations";
import { usePublicIpConfig, useWallet } from "../../api/queries";
import { HelpLink } from "../../features/help/HelpLink";

const PROTOCOLS = ["TCP", "UDP"] as const;
const DEFAULT_MAX_PORTS = 32;

type Protocol = (typeof PROTOCOLS)[number];

interface PortRow {
  protocol: Protocol;
  port: number | null;
}

/** The rows as a request body, or null while a port is missing, out of range or repeated. */
export function portsOf(rows: PortRow[]): PublicIpPort[] | null {
  const seen = new Set<string>();
  const out: PublicIpPort[] = [];
  for (const row of rows) {
    const { protocol, port } = row;
    if (port === null || !Number.isInteger(port) || port < 1 || port > 65535) return null;
    const key = `${protocol}/${port}`;
    if (seen.has(key)) return null;
    seen.add(key);
    out.push({ protocol, port });
  }
  return out.length > 0 ? out : null;
}

function BindModal({ instance, price, onClose }: { instance: InstanceOut; price: string; onClose: () => void }) {
  const { t } = useTranslation();
  const { formatMoney, formatPeriodPrice } = useFormat();
  const { message } = App.useApp();
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const { data: wallet } = useWallet();
  const bind = useBindPublicIp(instance.uuid, {
    onSuccess: (bound) => {
      message.success(t("publicIp.bound", { address: bound.address }));
      onClose();
    },
  });
  const balance = wallet?.balance ?? null;
  const enough = balance !== null && compareAmounts(balance, price) >= 0;
  return (
    <Modal
      open
      title={t("publicIp.bindTitle", { name: instance.name })}
      onCancel={onClose}
      footer={
        <Space>
          <Button onClick={onClose}>{t("instances.actions.cancel")}</Button>
          {balance !== null && !enough ? (
            <Link to="/billing">
              <Button type="primary" danger onClick={onClose}>
                {t("create.notEnoughGoRecharge")}
              </Button>
            </Link>
          ) : (
            <Button
              type="primary"
              disabled={!enough}
              loading={bind.isPending}
              onClick={() => bind.mutate({ idempotencyKey })}
            >
              {t("publicIp.bindConfirm")}
            </Button>
          )}
        </Space>
      }
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        <KeyValue
          items={[
            { label: t("publicIp.price"), value: formatPeriodPrice(price, "month", 1) },
            { label: t("common.balance"), value: balance !== null ? formatMoney(balance) : null },
          ]}
        />
        <Typography.Text type="secondary">
          {t("publicIp.bindNote")} <HelpLink topic="connect" anchor="public-ip" />
        </Typography.Text>
      </Space>
    </Modal>
  );
}

function PortsModal({
  instance,
  binding,
  maxPorts,
  onClose,
}: {
  instance: InstanceOut;
  binding: PublicIpOut;
  maxPorts: number;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [rows, setRows] = useState<PortRow[]>(() =>
    binding.ports.map((p) => ({ protocol: p.protocol ?? "TCP", port: p.port })),
  );
  const save = useUpdatePublicIpPorts(instance.uuid, {
    onSuccess: () => {
      message.success(t("publicIp.portsSaved"));
      onClose();
    },
  });
  const ports = portsOf(rows);
  const patch = (index: number, next: Partial<PortRow>) =>
    setRows(rows.map((row, i) => (i === index ? { ...row, ...next } : row)));
  return (
    <Modal
      open
      title={t("publicIp.ports")}
      onCancel={onClose}
      okText={t("publicIp.save")}
      cancelText={t("instances.actions.cancel")}
      okButtonProps={{ disabled: ports === null, loading: save.isPending }}
      onOk={() => ports && save.mutate({ ports })}
    >
      <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
        {rows.map((row, index) => (
          <Space key={index} size={space.sm}>
            <Select
              aria-label={t("publicIp.protocol")}
              value={row.protocol}
              options={PROTOCOLS.map((p) => ({ value: p, label: p }))}
              onChange={(protocol) => patch(index, { protocol })}
              style={{ width: 96 }}
            />
            <InputNumber
              aria-label={t("publicIp.port")}
              value={row.port}
              min={1}
              max={65535}
              precision={0}
              controls={false}
              onChange={(port) => patch(index, { port })}
              style={{ width: 120 }}
            />
            <Button
              type="text"
              icon={<DeleteOutlined />}
              aria-label={t("publicIp.removePort")}
              disabled={rows.length === 1}
              onClick={() => setRows(rows.filter((_, i) => i !== index))}
            />
          </Space>
        ))}
        <Button
          type="dashed"
          icon={<PlusOutlined />}
          disabled={rows.length >= maxPorts}
          onClick={() => setRows([...rows, { protocol: "TCP", port: null }])}
        >
          {t("publicIp.addPort")}
        </Button>
        {ports === null && <Typography.Text type="secondary">{t("publicIp.portsInvalid")}</Typography.Text>}
      </Space>
    </Modal>
  );
}

export function PublicIpCard({ instance }: { instance: InstanceOut }) {
  const { t } = useTranslation();
  const { formatPeriodPrice } = useFormat();
  const { message } = App.useApp();
  const confirm = useConfirm();
  const binding = instance.public_ip ?? null;
  const eligible =
    instance.spec.tier === "dedicated" &&
    instance.workload_type !== "service" &&
    instance.status !== "releasing" &&
    instance.status !== "released";
  const { data: config } = usePublicIpConfig({ enabled: eligible });
  const unbind = useUnbindPublicIp(instance.uuid);
  const [dialog, setDialog] = useState<"bind" | "ports" | null>(null);

  if (!binding && !(eligible && config?.enabled)) return null;
  const price = config?.price_month ?? null;
  const active = binding !== null && binding.state !== "releasing" && binding.state !== "released";

  return (
    <Card size="small" title={t("publicIp.title")} extra={<HelpLink topic="connect" anchor="public-ip" />}>
      {binding ? (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          <KeyValue
            items={[
              {
                label: t("publicIp.address"),
                value: (
                  <Space size={space.sm} wrap>
                    <CopyField value={binding.address} code />
                    <StatusTag map={publicIpStateMap} value={binding.state} variant="badge" />
                  </Space>
                ),
              },
              {
                label: t("publicIp.ports"),
                value: (
                  <Space size={space.xs} wrap>
                    {binding.ports.map((p) => {
                      const label = `${p.protocol ?? "TCP"} ${p.port}`;
                      return <Tag key={label}>{label}</Tag>;
                    })}
                  </Space>
                ),
              },
              {
                label: t("publicIp.renewsAt"),
                value: active
                  ? price !== null
                    ? `${formatDateTime(binding.paid_through)} · ${formatPeriodPrice(price, "month", 1)}`
                    : formatDateTime(binding.paid_through)
                  : null,
              },
            ]}
          />
          {active && (
            <Space size={space.sm}>
              <Button onClick={() => setDialog("ports")}>{t("publicIp.editPorts")}</Button>
              <Button
                danger
                onClick={() =>
                  confirm({
                    title: t("publicIp.unbindTitle", { address: binding.address }),
                    consequences: [t("publicIp.unbindBody")],
                    danger: true,
                    onOk: async () => {
                      await unbind.mutateAsync();
                      message.success(t("publicIp.unbound"));
                    },
                  })
                }
              >
                {t("publicIp.unbind")}
              </Button>
            </Space>
          )}
        </Space>
      ) : (
        <Space size={space.md} wrap>
          <GatedButton
            type="primary"
            reason={config?.available === 0 ? t("publicIp.none") : undefined}
            onClick={() => setDialog("bind")}
          >
            {t("publicIp.bind")}
          </GatedButton>
          {price !== null && <Typography.Text type="secondary">{formatPeriodPrice(price, "month", 1)}</Typography.Text>}
        </Space>
      )}
      {dialog === "bind" && price !== null && (
        <BindModal instance={instance} price={price} onClose={() => setDialog(null)} />
      )}
      {dialog === "ports" && binding && (
        <PortsModal
          instance={instance}
          binding={binding}
          maxPorts={config?.max_ports ?? DEFAULT_MAX_PORTS}
          onClose={() => setDialog(null)}
        />
      )}
    </Card>
  );
}
