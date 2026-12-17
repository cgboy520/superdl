/** Instance detail: connect (with storage usage), monitoring, logs, events and bills; the default tab follows the instance status. */

import { type InstanceOut } from "@superdl/api-client";
import {
  formatDateTime,
  isTransientInstanceStatus,
  isTransientPublicIpState,
  localToday,
  POLL,
  space,
} from "@superdl/ui";
import { CopyField, DataErrorAlert, EntityHeader, moneyOr, PageContainer, useConfirm } from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Alert, App, Breadcrumb, Button, Card, Skeleton, Space, Tabs, Typography } from "antd";
import { useEffect } from "react";
import { useFormat } from "@superdl/ui";
import { useTranslation } from "react-i18next";

import { useRenameInstance, useResetJupyterToken } from "../api/mutations";
import { useDailySummary, useHourlyBillPages, useInstance, useInstanceAccess } from "../api/queries";
import { GpuTypeTag, InstanceStatusBadge, SpotTag, SubscriptionTag } from "../components/common";
import { HourlyBillsTable } from "../components/HourlyBillsTable";
import { EventsTab } from "../components/instance/EventsTab";
import { LogsTab } from "../components/instance/LogsTab";
import { MetricsPanel } from "../components/instance/MetricsPanel";
import { PortMappingCard, portsPending } from "../components/instance/PortMappingCard";
import { PublicIpCard } from "../components/instance/PublicIpCard";
import { InstanceStorageCard } from "../components/instance/StorageCard";
import { InstanceActions } from "../components/InstanceActions";
import { HelpLink } from "../features/help/HelpLink";
import { requireAuth } from "../lib/guard";
import { useRememberedListSearch } from "../stores/listSearch";
import { useSkuTitle } from "../lib/useSkuTitle";

const DETAIL_TABS = ["access", "metrics", "logs", "events", "bills"] as const;

export const Route = createFileRoute("/_console/instances_/$uuid")({
  beforeLoad: requireAuth,
  validateSearch: (search: Record<string, unknown>): { tab?: string } => {
    const tab = search.tab;
    return typeof tab === "string" && (DETAIL_TABS as readonly string[]).includes(tab) ? { tab } : {};
  },
  component: InstanceDetail,
});

/** Connect: the SSH card follows with_ssh, the Jupyter card only for dev boxes; access fields may be empty, render whatever is present. Port mapping, public IP and storage usage sit below in every status. */
function AccessTab({ instance, running }: { instance: InstanceOut; running: boolean }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const confirm = useConfirm();
  const { data: access, refetch: refetchAccess } = useInstanceAccess(instance.uuid, { enabled: running });
  const reset = useResetJupyterToken();
  const publicIpState = instance.public_ip?.state;
  useEffect(() => {
    if (running && publicIpState) void refetchAccess();
  }, [running, publicIpState, refetchAccess]);
  const isService = instance.workload_type === "service";
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      {!running ? (
        <Alert type="info" showIcon title={t("instances.accessNotRunning")} />
      ) : isService && !instance.with_ssh ? (
        <Alert type="info" showIcon title={t("instances.accessServiceOnly")} />
      ) : (
        <>
          {instance.with_ssh && (
            <Card size="small" title="SSH" extra={<HelpLink topic="connect" anchor="ssh" />}>
              {access?.ssh_command ? (
                <Space orientation="vertical" size={space.sm}>
                  <CopyField value={access.ssh_command} code label={t("instances.copyCommand")} />
                  {access.public_ssh_command && (
                    <CopyField value={access.public_ssh_command} code label={t("publicIp.copyCommand")} />
                  )}
                </Space>
              ) : (
                <Typography.Text code>…</Typography.Text>
              )}
            </Card>
          )}
          {access?.internal_ip && (
            <Card
              size="small"
              title={t("instances.internalAddress")}
              extra={<HelpLink topic="connect" anchor="between" />}
            >
              <CopyField value={access.internal_ip} code />
            </Card>
          )}
          {!isService && (
            <Card size="small" title="JupyterLab">
              <Space wrap>
                <Button
                  type="primary"
                  disabled={!access?.jupyter_url}
                  onClick={() => {
                    if (access?.jupyter_url) {
                      window.open(access.jupyter_url, "_blank", "noopener,noreferrer");
                    }
                  }}
                >
                  {t("instances.openJupyter")}
                </Button>
                <Button
                  onClick={() =>
                    confirm({
                      title: t("instances.resetTokenConfirmTitle"),
                      consequences: [t("instances.resetTokenConfirmBody")],
                      onOk: async () => {
                        await reset.mutateAsync(instance.uuid);
                        message.success(t("instances.tokenReset"));
                      },
                    })
                  }
                >
                  {t("instances.resetToken")}
                </Button>
              </Space>
            </Card>
          )}
        </>
      )}
      <PortMappingCard instance={instance} host={(running && access?.port_host) || null} />
      <PublicIpCard instance={instance} />
      <InstanceStorageCard instance={instance} />
    </Space>
  );
}

function BillsTab({ instanceId }: { instanceId: number }) {
  return <HourlyBillsTable query={useHourlyBillPages({ instance_id: instanceId })} />;
}

function InstanceDetail() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const { formatHourlyPrice, formatMoney, formatPeriodPrice } = useFormat();
  const rename = useRenameInstance();
  const { uuid } = Route.useParams();
  const { tab } = Route.useSearch();
  const navigate = useNavigate();
  const skuTitle = useSkuTitle();
  const listSearch = useRememberedListSearch("/instances") as { q?: string; status?: string };
  const {
    data: instance,
    isError: instanceError,
    refetch: refetchInstance,
  } = useInstance(uuid, {
    refetchInterval: (q) => {
      const data = q.state.data;
      const moving =
        data &&
        (isTransientInstanceStatus(data.status) ||
          portsPending(data) ||
          (data.public_ip != null && isTransientPublicIpState(data.public_ip.state)));
      return moving ? POLL.transient : POLL.steady;
    },
  });
  const { date, tzOffsetMinutes } = localToday();
  const { data: daily } = useDailySummary(date, tzOffsetMinutes, { refetchInterval: POLL.daily });
  const todayAmount = (instance && daily?.items.find((it) => it.instance_id === instance.id)?.total_amount) ?? "0.00";

  if (instanceError && !instance) {
    return (
      <PageContainer>
        <DataErrorAlert onRetry={() => void refetchInstance()} />
      </PageContainer>
    );
  }
  if (!instance) {
    return (
      <PageContainer>
        <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
          <Card>
            <Skeleton active title={{ width: 240 }} paragraph={{ rows: 2 }} />
          </Card>
          <Card>
            <Skeleton active paragraph={{ rows: 6 }} />
          </Card>
        </Space>
      </PageContainer>
    );
  }
  const running = instance.status === "running";
  const activeTab = tab ?? (running ? "access" : "events");

  return (
    <PageContainer>
      <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
        <Breadcrumb
          items={[
            {
              title: (
                <Link to="/instances" search={listSearch}>
                  {t("instances.title")}
                </Link>
              ),
            },
            { title: instance.name },
          ]}
        />
        <EntityHeader
          name={instance.name}
          status={<InstanceStatusBadge status={instance.status} frozenDeadline={instance.frozen_deadline} />}
          tags={
            instance.market !== "on_demand" && (
              <>
                <SubscriptionTag market={instance.market} subscription={instance.subscription} />
                <SpotTag market={instance.market} />
              </>
            )
          }
          meta={[
            { label: t("instances.labelId"), value: instance.uuid.slice(0, 12), mono: true, copy: instance.uuid },
            {
              label: t("instances.labelSpec"),
              value: (
                <Space size={space.sm}>
                  {instance.gpu_count > 0
                    ? t("instances.specLine", { model: skuTitle(instance.spec), count: instance.gpu_count })
                    : skuTitle(instance.spec)}
                  <GpuTypeTag tier={instance.spec.tier as string} />
                </Space>
              ),
            },
            {
              label: t("instances.labelBilling"),
              value: instance.subscription
                ? formatPeriodPrice(
                    instance.subscription.amount_paid,
                    instance.subscription.period,
                    instance.subscription.period_count,
                  )
                : instance.gpu_count > 0
                  ? t("instances.pricePerCard", {
                      price: formatHourlyPrice(instance.price_hourly),
                      count: instance.gpu_count,
                    })
                  : formatHourlyPrice(instance.price_hourly),
            },
            instance.subscription
              ? {
                  label: t("instances.labelExpiresAt"),
                  value: formatDateTime(instance.subscription.expires_at),
                }
              : {
                  label: t("instances.labelToday"),
                  value: moneyOr(formatMoney(todayAmount), daily != null),
                },
            { label: t("instances.createdAt"), value: formatDateTime(instance.created_at) },
          ]}
          rename={{
            onSave: async (next) => {
              await rename.mutateAsync({ uuid: instance.uuid, name: next });
              message.success(t("instances.renamed"));
            },
            ariaLabel: t("instances.renameAria", { name: instance.name }),
            maxLength: 64,
          }}
          actions={
            <InstanceActions
              instance={instance}
              size="middle"
              onShowEvents={() =>
                void navigate({ to: "/instances/$uuid", params: { uuid }, search: { tab: "events" } })
              }
              onReleased={() => void navigate({ to: "/instances", search: listSearch })}
            />
          }
        />

        <Tabs
          activeKey={activeTab}
          onChange={(k) =>
            void navigate({ to: "/instances/$uuid", params: { uuid }, search: { tab: k }, replace: true })
          }
          items={[
            {
              key: "access",
              label: t("instances.tabAccess"),
              children: <AccessTab instance={instance} running={running} />,
            },
            {
              key: "metrics",
              label: t("instances.tabMetrics"),
              children: <MetricsPanel uuid={uuid} running={running} />,
            },
            {
              key: "logs",
              label: t("instances.tabLogs"),
              children: (
                <LogsTab
                  subject={{ kind: "instance", uuid }}
                  live={["creating", "starting", "running", "stopping"].includes(instance.status)}
                />
              ),
            },
            {
              key: "events",
              label: t("instances.tabEvents"),
              children: (
                <EventsTab
                  subject={{ kind: "instance", uuid }}
                  status={instance.status}
                  metered={instance.market !== "subscription"}
                />
              ),
            },
            {
              key: "bills",
              label: t("instances.tabBills"),
              children: <BillsTab instanceId={instance.id} />,
            },
          ]}
        />
      </Space>
    </PageContainer>
  );
}
