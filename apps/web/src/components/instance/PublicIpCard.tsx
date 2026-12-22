/** Public IP of a dedicated instance: bind (the first month is charged), the open ports, release. Renders nothing where none is offered and nothing is bound. */

import type { InstanceOut } from "@superdl/api-client";
import { compareAmounts, formatDateTime, publicIpStateMap, space, useFormat } from "@superdl/ui";
import { CopyField, GatedButton, KeyValue, StatusTag, useConfirm } from "@superdl/ui/components";
import { App, Button, Card, Modal, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useBindPublicIp, useUnbindPublicIp } from "../../api/mutations";
import { usePublicIpConfig, useWallet } from "../../api/queries";
import { HelpLink } from "../../features/help/HelpLink";
import { useRealName } from "../../lib/useRealName";
import { RealNameNotice, TopUpLink } from "../Detour";

function BindModal({ instance, price, onClose }: { instance: InstanceOut; price: string; onClose: () => void }) {
  const { t } = useTranslation();
  const { formatMoney, formatPeriodPrice } = useFormat();
  const { message } = App.useApp();
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const { data: wallet } = useWallet();
  const { missing: unverified } = useRealName();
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
          {!unverified && balance !== null && !enough ? (
            <TopUpLink>
              <Button type="primary" danger onClick={onClose}>
                {t("create.notEnoughGoRecharge")}
              </Button>
            </TopUpLink>
          ) : (
            <Button
              type="primary"
              disabled={unverified || !enough}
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
        <RealNameNotice />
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
  const [bindOpen, setBindOpen] = useState(false);

  if (!binding && !(eligible && config?.enabled)) return null;
  const price = config?.price_month ?? null;
  const blocked = config?.blocked_ports ?? null;
  const active = binding !== null && binding.state !== "releasing" && binding.state !== "released";
  const hint =
    binding?.state === "restart_required"
      ? t("publicIp.restartHint")
      : binding?.state === "releasing" && instance.status === "running"
        ? t("publicIp.releasingHint")
        : null;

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
                    {hint && <Typography.Text type="secondary">{hint}</Typography.Text>}
                  </Space>
                ),
              },
              {
                label: t("publicIp.ports"),
                value:
                  blocked === null
                    ? null
                    : blocked.length > 0
                      ? t("publicIp.portsExcept", { ports: blocked.join(", ") })
                      : t("publicIp.portsAll"),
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
            onClick={() => setBindOpen(true)}
          >
            {t("publicIp.bind")}
          </GatedButton>
          {price !== null && <Typography.Text type="secondary">{formatPeriodPrice(price, "month", 1)}</Typography.Text>}
        </Space>
      )}
      {bindOpen && price !== null && <BindModal instance={instance} price={price} onClose={() => setBindOpen(false)} />}
    </Card>
  );
}
