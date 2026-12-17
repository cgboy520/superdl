/** Port mapping of an instance: up to five TCP ports of the instance, each reachable from outside at an address of its own. Renders nothing for a service instance or a released one. */

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import type { InstanceOut } from "@superdl/api-client";
import { space } from "@superdl/ui";
import { CopyField, KeyValue } from "@superdl/ui/components";
import { App, Button, Card, InputNumber, Modal, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useSetInstancePorts } from "../../api/mutations";
import { HelpLink } from "../../features/help/HelpLink";

export const MAX_MAPPED_PORTS = 5;
const SSH_PORT = 22;
const EDITABLE_STATUSES = ["creating", "starting", "running", "stopped", "frozen"];

/** True while a mapped port has no outside port yet. */
export function portsPending(instance: Pick<InstanceOut, "ports" | "node_ports">): boolean {
  return (instance.ports ?? []).some((port) => instance.node_ports?.[String(port)] === undefined);
}

/** The rows as a request body, or null while a port is missing, out of range, reserved or repeated. */
export function mappedPortsOf(rows: (number | null)[]): number[] | null {
  const out: number[] = [];
  for (const port of rows) {
    if (port === null || !Number.isInteger(port) || port < 1 || port > 65535) return null;
    if (port === SSH_PORT || out.includes(port)) return null;
    out.push(port);
  }
  return out;
}

function EditModal({ instance, onClose }: { instance: InstanceOut; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [rows, setRows] = useState<(number | null)[]>(() => {
    const current = instance.ports ?? [];
    return current.length > 0 ? [...current] : [null];
  });
  const save = useSetInstancePorts(instance.uuid, {
    onSuccess: () => {
      message.success(t("ports.saved"));
      onClose();
    },
  });
  const ports = mappedPortsOf(rows);
  return (
    <Modal
      open
      title={t("ports.title")}
      onCancel={onClose}
      okText={t("ports.save")}
      cancelText={t("instances.actions.cancel")}
      okButtonProps={{ disabled: ports === null, loading: save.isPending }}
      onOk={() => ports && save.mutate({ ports })}
    >
      <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
        {rows.map((row, index) => (
          <Space key={index} size={space.sm}>
            <InputNumber
              aria-label={t("ports.port")}
              placeholder={t("ports.port")}
              value={row}
              min={1}
              max={65535}
              precision={0}
              controls={false}
              onChange={(port) => setRows(rows.map((old, i) => (i === index ? port : old)))}
              style={{ width: 160 }}
            />
            <Button
              type="text"
              icon={<DeleteOutlined />}
              aria-label={t("ports.remove")}
              onClick={() => setRows(rows.filter((_, i) => i !== index))}
            />
          </Space>
        ))}
        <Button
          type="dashed"
          icon={<PlusOutlined />}
          disabled={rows.length >= MAX_MAPPED_PORTS}
          onClick={() => setRows([...rows, null])}
        >
          {t("ports.add")}
        </Button>
        {ports === null && <Typography.Text type="secondary">{t("ports.invalid")}</Typography.Text>}
      </Space>
    </Modal>
  );
}

export function PortMappingCard({ instance, host }: { instance: InstanceOut; host: string | null }) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  if (instance.workload_type === "service" || instance.status === "releasing" || instance.status === "released") {
    return null;
  }
  const ports = instance.ports ?? [];
  return (
    <Card size="small" title={t("ports.title")} extra={<HelpLink topic="connect" anchor="ports" />}>
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        {ports.length > 0 ? (
          <KeyValue
            items={ports.map((port) => {
              const outside = instance.node_ports?.[String(port)];
              return {
                label: String(port),
                value:
                  outside === undefined ? (
                    <Typography.Text code>…</Typography.Text>
                  ) : host ? (
                    <CopyField value={`${host}:${outside}`} code />
                  ) : (
                    <Typography.Text code>{outside}</Typography.Text>
                  ),
              };
            })}
          />
        ) : (
          <Typography.Text type="secondary">{t("ports.empty")}</Typography.Text>
        )}
        {EDITABLE_STATUSES.includes(instance.status) && (
          <div>
            <Button onClick={() => setEditing(true)}>{t(ports.length > 0 ? "ports.edit" : "ports.add")}</Button>
          </div>
        )}
      </Space>
      {editing && <EditModal instance={instance} onClose={() => setEditing(false)} />}
    </Card>
  );
}
