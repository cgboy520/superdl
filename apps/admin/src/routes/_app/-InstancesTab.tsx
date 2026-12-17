/** Instances tab: status and search in the URL, node and user filters arrive by link; a row opens the instance drawer (?instance=) with overview, events and logs. */

import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, getRouteApi } from "@tanstack/react-router";
import { Button, Drawer, Input, Select, Space, Tabs, Tag, Typography } from "antd";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import {
  controlWidth,
  drawerWidth,
  flattenPages,
  fontSize,
  formatBytes,
  formatDate,
  formatDateTime,
  instanceEventReasonMap,
  instanceStatusMap,
  layout,
  marketLabelKey,
  metaOf,
  publicIpStateMap,
  space,
  useFormat,
  useUrlCommittedInput,
} from "@superdl/ui";
import {
  CursorTable,
  EmptyState,
  EntityHeader,
  FilterBar,
  HexTag,
  KeyValue,
  type KeyValueItem,
  Mono,
  StatusTag,
} from "@superdl/ui/components";

import {
  type AdminInstanceOut,
  type InstanceEvent,
  useAdminInstances,
  useForceStop,
  useInstanceEvents,
  usePreemptInstance,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { TenantLink, tenantColumn } from "../../components/TenantLink";
import { useSkuName } from "../../lib/skuName";
import { canWriteOps, useAdminRole } from "../../stores/auth";
import { InstanceLogs } from "./-InstanceLogs";

const routeApi = getRouteApi("/_app/instances");

const EVENT_ACTORS = ["admin", "system", "user"] as const;
type EventActor = (typeof EVENT_ACTORS)[number];

function isEventActor(v: string): v is EventActor {
  return (EVENT_ACTORS as readonly string[]).includes(v);
}

/** Force stop, plus reclaim on a spot instance; each takes an optional note to the user. */
function InstanceActions({
  row,
  onDone,
  size = "small",
}: {
  row: AdminInstanceOut;
  onDone: () => void;
  size?: "small" | "middle";
}) {
  const { t } = useTranslation();
  const writable = canWriteOps(useAdminRole());
  const forceStop = useForceStop();
  const preempt = usePreemptInstance();
  const target = `${row.name} · ${row.uuid.slice(0, 8)}`;
  const gate = (needsRunning: string) =>
    !writable ? t("common.opsOnly") : row.status === "running" ? undefined : needsRunning;
  return (
    <Space size={space.xs}>
      <ActionButton
        size={size}
        label={t("instances.forceStop")}
        title={t("instances.forceStopTitle")}
        mode="note"
        fieldLabel={t("common.noteToUserLabel")}
        danger
        target={target}
        consequence={t("instances.forceStopConsequence")}
        disabledReason={gate(t("instances.forceStopNeedsRunning"))}
        onSubmit={async (reason) => {
          await forceStop.mutateAsync({ uuid: row.uuid, data: { reason } });
          onDone();
        }}
      />
      {row.market === "spot" && (
        <ActionButton
          size={size}
          label={t("instances.preempt")}
          title={t("instances.preemptTitle")}
          mode="note"
          fieldLabel={t("common.noteToUserLabel")}
          danger
          target={target}
          consequence={t("instances.preemptConsequence")}
          disabledReason={gate(t("instances.preemptNeedsRunning"))}
          onSubmit={async (reason) => {
            await preempt.mutateAsync({ uuid: row.uuid, data: { reason } });
            onDone();
          }}
        />
      )}
    </Space>
  );
}

function NameCell({ row }: { row: AdminInstanceOut }) {
  return (
    <Space orientation="vertical" size={0}>
      <span>{row.name}</span>
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        <Mono truncate={8}>{row.uuid}</Mono>
      </Typography.Text>
    </Space>
  );
}

export function InstancesTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatHourlyPrice } = useFormat();
  const skuName = useSkuName();
  const navigate = useNavigate({ from: "/instances" });
  const qc = useQueryClient();
  const status = routeApi.useSearch({ select: (s) => s.status });
  const q = routeApi.useSearch({ select: (s) => s.q });
  const node = routeApi.useSearch({ select: (s) => s.node });
  const userId = routeApi.useSearch({ select: (s) => s.user_id });
  const openUuid = routeApi.useSearch({ select: (s) => s.instance });
  const setUrl = useCallback(
    (next: { status?: string; q?: string; node?: string; user_id?: number; instance?: string }) =>
      void navigate({ to: "/instances", replace: true, search: (prev) => ({ ...prev, ...next }) }),
    [navigate],
  );
  const { value: input, setValue: setInput } = useUrlCommittedInput(
    q,
    useCallback((next: string | undefined) => setUrl({ q: next }), [setUrl]),
  );
  const instancesQ = useAdminInstances({
    ...(status ? { status } : {}),
    ...(q ? { q } : {}),
    ...(node ? { node_name: node } : {}),
    ...(userId ? { user_id: userId } : {}),
  });
  const rows = flattenPages(instancesQ.data);
  const listed = openUuid ? rows.find((r) => r.uuid === openUuid) : undefined;
  const lookup = useAdminInstances(openUuid ? { q: openUuid } : undefined, {
    enabled: Boolean(openUuid) && !listed && !instancesQ.isLoading,
    limit: 1,
  });
  const opened = listed ?? (openUuid ? flattenPages(lookup.data).find((r) => r.uuid === openUuid) : undefined) ?? null;
  const refresh = () => void qc.invalidateQueries({ queryKey: ["admin", "instances"] });
  const hasFilter = Boolean(status || q || node || userId);
  const clearFilters = () => setUrl({ status: undefined, q: undefined, node: undefined, user_id: undefined });

  return (
    <>
      <FilterBar hasFilter={hasFilter} onClear={clearFilters} count={instancesQ.data?.pages[0]?.total ?? undefined}>
        <Select
          allowClear
          placeholder={t("common.statusFilter")}
          style={{ width: controlWidth.sm }}
          value={status}
          onChange={(v: string | undefined) => setUrl({ status: v })}
          options={Object.entries(instanceStatusMap).map(([v, m]) => ({ value: v, label: t(m.labelKey) }))}
        />
        <Input.Search
          allowClear
          placeholder={t("instances.search")}
          style={{ width: controlWidth.md }}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onSearch={(v) => setUrl({ q: v || undefined })}
        />
        {node && (
          <Tag closable onClose={() => setUrl({ node: undefined })}>
            {t("instances.nodeFilter", { name: node })}
          </Tag>
        )}
        {userId && (
          <Tag closable onClose={() => setUrl({ user_id: undefined })}>
            {t("instances.userFilter", { id: userId })}
          </Tag>
        )}
      </FilterBar>
      <CursorTable<AdminInstanceOut>
        query={instancesQ}
        rows={rows}
        emptyNode={
          <EmptyState
            scene={hasFilter ? "search" : "list"}
            compact
            secondaryAction={
              hasFilter ? (
                <Button size="small" onClick={clearFilters}>
                  {t("filter.clear", { ns: "shared" })}
                </Button>
              ) : undefined
            }
          />
        }
        scroll={{ x: 1100 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="uuid"
        onRow={(r) => ({ style: { cursor: "pointer" }, onClick: () => setUrl({ instance: r.uuid }) })}
        columns={[
          { title: t("instances.colInstance"), fixed: "left", width: 190, render: (_, r) => <NameCell row={r} /> },
          {
            ...tenantColumn<AdminInstanceOut>(t("instances.colUser"), 90),
            render: (v: number) => (
              <span onClick={(e) => e.stopPropagation()}>
                <TenantLink id={v} />
              </span>
            ),
          },
          { title: t("instances.colSpec"), render: (_, r) => skuName(r.spec, r.gpu_count) },
          {
            title: t("instances.colNode"),
            dataIndex: "node_name",
            width: 160,
            render: (v: string | null) => (v ? <Mono>{v}</Mono> : "—"),
          },
          {
            title: t("instances.colStatus"),
            dataIndex: "status",
            width: 110,
            render: (v: string) => <StatusTag map={instanceStatusMap} value={v} variant="badge" />,
          },
          {
            title: t("instances.colPrice"),
            dataIndex: "price_hourly",
            align: "right",
            render: (v: string) => formatHourlyPrice(v),
          },
          { title: t("instances.colCreatedAt"), dataIndex: "created_at", render: formatDateTime },
          {
            title: t("instances.colActions"),
            fixed: "right",
            width: 170,
            render: (_, r) => (
              <span onClick={(e) => e.stopPropagation()}>
                <InstanceActions row={r} onDone={refresh} />
              </span>
            ),
          },
        ]}
      />
      <InstanceDrawer instance={opened} onClose={() => setUrl({ instance: undefined })} onChanged={refresh} />
    </>
  );
}

function InstanceDrawer({
  instance,
  onClose,
  onChanged,
}: {
  instance: AdminInstanceOut | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const canSeeLogs = canWriteOps(useAdminRole());
  return (
    <Drawer
      size={drawerWidth.lg}
      open={instance !== null}
      onClose={onClose}
      title={
        instance && (
          <EntityHeader
            size="drawer"
            name={instance.name}
            subtitle={<Mono>{instance.uuid}</Mono>}
            status={<StatusTag map={instanceStatusMap} value={instance.status} variant="badge" />}
            actions={<InstanceActions row={instance} onDone={onChanged} size="middle" />}
          />
        )
      }
    >
      {instance && (
        <Tabs
          key={instance.uuid}
          items={[
            { key: "overview", label: t("instances.drawer.overview"), children: <OverviewTab instance={instance} /> },
            { key: "events", label: t("instances.drawer.events"), children: <EventsTab uuid={instance.uuid} /> },
            ...(canSeeLogs
              ? [{ key: "logs", label: t("instances.drawer.logs"), children: <InstanceLogs uuid={instance.uuid} /> }]
              : []),
          ]}
        />
      )}
    </Drawer>
  );
}

function OverviewTab({ instance }: { instance: AdminInstanceOut }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatHourlyPrice } = useFormat();
  const skuName = useSkuName();
  const sub = instance.subscription;
  const marketKey = marketLabelKey(instance.market, sub?.period);
  const diskGb = Number(instance.spec.disk_gb);
  const lastNode = instance.node_name ?? instance.last_node_name;
  const items: KeyValueItem[] = [
    { label: t("instances.colUser"), value: <TenantLink id={instance.user_id} /> },
    { label: t("instances.colSpec"), value: skuName(instance.spec, instance.gpu_count) },
    {
      label: instance.node_name || !lastNode ? t("instances.colNode") : t("instances.lastNode"),
      value: lastNode ? (
        <Link to="/nodes" search={{ node: lastNode }}>
          <Mono>{lastNode}</Mono>
        </Link>
      ) : null,
    },
    {
      label: t("instances.market"),
      value: (
        <Space size={space.sm}>
          <span>{marketKey ? t(marketKey) : instance.market}</span>
          {sub && (
            <Typography.Text type="secondary">
              {t("instances.expiresAt", { date: formatDate(sub.expires_at) })}
            </Typography.Text>
          )}
        </Space>
      ),
    },
    { label: t("instances.colPrice"), value: formatHourlyPrice(instance.price_hourly) },
    { label: t("instances.image"), value: instance.image_ref, copy: instance.image_ref, mono: true },
    {
      label: t("instances.mappedPorts"),
      value: Object.entries(instance.node_ports ?? {})
        .map(([port, outside]) => `${port} → ${outside}`)
        .join(", "),
    },
    ...(instance.public_ip
      ? [
          {
            label: t("menu.publicIps"),
            value: (
              <Space size={space.sm}>
                <Link to="/public-ips" search={{ tab: "records", address: instance.public_ip.address }}>
                  <Mono>{instance.public_ip.address}</Mono>
                </Link>
                <StatusTag map={publicIpStateMap} value={instance.public_ip.state} variant="badge" />
              </Space>
            ),
          },
        ]
      : []),
    {
      label: t("instances.systemDisk"),
      value:
        instance.system_disk_bytes_used != null
          ? `${formatBytes(instance.system_disk_bytes_used)}${Number.isFinite(diskGb) ? ` / ${String(diskGb)} GB` : ""}`
          : null,
    },
    ...(instance.service_slug
      ? [
          {
            label: t("instances.service"),
            value: (
              <Link to="/instances" search={{ tab: "services", sq: instance.service_slug }}>
                <Mono>{instance.service_slug}</Mono>
              </Link>
            ),
          },
        ]
      : []),
    ...(instance.frozen_deadline
      ? [{ label: t("instances.keptUntil"), value: formatDateTime(instance.frozen_deadline) }]
      : []),
    { label: t("instances.colCreatedAt"), value: formatDateTime(instance.created_at) },
  ];
  return <KeyValue items={items} labelWidth={112} />;
}

/** State changes of one instance, newest first; the reason is shown by its label and an operator's note follows it. */
function EventsTab({ uuid }: { uuid: string }) {
  const { t } = useTranslation(["admin", "shared"]);
  const events = useInstanceEvents(uuid);
  return (
    <CursorTable<InstanceEvent>
      query={events}
      rows={flattenPages(events.data)}
      compact
      emptyNode={<EmptyState scene="list" compact description={t("instances.events.empty")} />}
      size="small"
      rowKey="id"
      columns={[
        { title: t("instances.events.colTime"), dataIndex: "created_at", width: 190, render: formatDateTime },
        {
          title: t("instances.events.colChange"),
          render: (_, r) => {
            const from = r.from_status ? metaOf(instanceStatusMap, r.from_status) : undefined;
            const to = metaOf(instanceStatusMap, r.to_status);
            return (
              <Space size={space.xs}>
                <span>{from ? t(from.labelKey) : "—"}</span>
                <span>→</span>
                <HexTag color={to?.color}>{to ? t(to.labelKey) : "—"}</HexTag>
              </Space>
            );
          },
        },
        {
          title: t("instances.events.colReason"),
          render: (_, r) => {
            const reason = metaOf(instanceEventReasonMap, r.reason);
            const note = r.event_metadata?.admin_reason;
            return (
              <Space orientation="vertical" size={0}>
                <span>{reason ? t(reason.labelKey) : "—"}</span>
                {typeof note === "string" && note && (
                  <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                    {note}
                  </Typography.Text>
                )}
              </Space>
            );
          },
        },
        {
          title: t("instances.events.colActor"),
          dataIndex: "actor",
          width: 100,
          render: (v: string) => (isEventActor(v) ? t(`instances.actor.${v}`) : "—"),
        },
      ]}
    />
  );
}
