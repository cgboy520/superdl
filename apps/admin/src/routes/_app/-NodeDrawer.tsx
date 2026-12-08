/** Node drawer: overview (per-card grid and curves), the instances on the node, and diagnostics. */

import { Link } from "@tanstack/react-router";
import { Alert, Button, Card, Drawer, Segmented, Space, Tabs, Tag, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  drawerWidth,
  flattenPages,
  fontSize,
  fontWeight,
  formatDateTime,
  instanceStatusMap,
  space,
  tierMap,
  useFormat,
} from "@superdl/ui";
import { CopyField, CursorTable, EntityHeader, KeyValue, StatusTag, type KeyValueItem } from "@superdl/ui/components";

import { type AdminInstanceOut, type NodeMetricsOut, type NodeRow, useAdminInstances, useNodeMetrics } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { TenantLink } from "../../components/TenantLink";
import { links } from "../../lib/links";
import { isMechanism, MECHANISM_KEY } from "../../lib/pools";
import { useSkuName } from "../../lib/skuName";
import { GpuGrid } from "./-GpuGrid";
import { NodeActions, type NodeActionHandlers, NodeStatusCell } from "./-NodeActions";
import { gpuText, isOffline, isSwitching, mechanismDrift, tierOf } from "./-nodeFacts";
import { NodeMetricsPanel } from "./-NodeMetricsPanel";

type DrawerTab = "overview" | "instances" | "diag";

/** State of the node's split layout (backend code) → diagnostics label. */
const MIG_STATE_KEY = {
  disabled: "nodes.diag.mig.disabled",
  pending: "nodes.diag.mig.pending",
  applied: "nodes.diag.mig.applied",
  failed: "nodes.diag.mig.failed",
  mismatch: "nodes.diag.mig.mismatch",
} as const;

/** Commands an operator runs on the cluster to look into one node. */
function troubleshootingCommands(name: string): string[] {
  return [
    `kubectl describe node ${name}`,
    `kubectl get pods -A -o wide --field-selector spec.nodeName=${name}`,
    `kubectl get events -A --field-selector involvedObject.name=${name}`,
  ];
}

/** Type tag; a node whose type was never set says so. */
export function NodeTypeTag({ node }: { node: NodeRow }) {
  const { t } = useTranslation();
  const tier = tierOf(node);
  return tier ? <StatusTag map={tierMap} value={tier} /> : <Tag>{t("nodes.typeUnset")}</Tag>;
}

function NodeHeader({ node, writable, ...handlers }: NodeActionHandlers & { node: NodeRow; writable: boolean }) {
  return (
    <div style={{ fontWeight: fontWeight.regular, fontSize: fontSize.body }}>
      <EntityHeader
        size="drawer"
        name={node.name}
        status={<NodeStatusCell node={node} />}
        subtitle={gpuText(node) ?? undefined}
        tags={<NodeTypeTag node={node} />}
        actions={<NodeActions node={node} writable={writable} size="middle" {...handlers} />}
      />
    </div>
  );
}

function NodeOverview({
  node,
  metrics,
  range,
  onRange,
}: {
  node: NodeRow;
  metrics: NodeMetricsOut | undefined;
  range: string;
  onRange: (range: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      {isOffline(node) && (
        <Alert
          type="warning"
          showIcon
          title={t("nodes.offlineNoData")}
          action={<HelpLink topic="nodes.offline">{t("nodes.offlineHelp")}</HelpLink>}
        />
      )}
      {node.gpu_total > 0 ? (
        <>
          <Card size="small" title={t("nodes.gpuGridTitle")}>
            <GpuGrid node={node} metrics={metrics} />
          </Card>
          <Segmented
            value={range}
            onChange={onRange}
            options={[
              { value: "1h", label: t("nodes.range1h") },
              { value: "6h", label: t("nodes.range6h") },
              { value: "24h", label: t("nodes.range24h") },
            ]}
          />
          <NodeMetricsPanel metrics={metrics} />
        </>
      ) : (
        <Typography.Text type="secondary">{t("nodes.noGpu")}</Typography.Text>
      )}
    </Space>
  );
}

function NodeInstances({ nodeName }: { nodeName: string }) {
  const { t } = useTranslation(["admin", "shared"]);
  const skuName = useSkuName();
  const query = useAdminInstances({ node_name: nodeName });
  return (
    <CursorTable<AdminInstanceOut>
      size="small"
      compact
      rowKey="uuid"
      query={query}
      rows={flattenPages(query.data)}
      empty={t("nodes.noInstances")}
      columns={[
        {
          title: t("nodes.colInstance"),
          render: (_, r) => {
            const link = links.instance(r.uuid);
            return (
              <Link to={link.to} search={link.search}>
                {r.name}
              </Link>
            );
          },
        },
        { title: t("nodes.colSpec"), render: (_, r) => skuName(r.spec, r.gpu_count) },
        {
          title: t("nodes.colStatus"),
          dataIndex: "status",
          width: 120,
          render: (v: string) => <StatusTag map={instanceStatusMap} value={v} variant="badge" />,
        },
        { title: t("nodes.colUser"), width: 100, render: (_, r) => <TenantLink id={r.user_id} /> },
      ]}
    />
  );
}

/** The only place that names the mechanism, the driver and the split layout, with the commands to dig further. */
function NodeDiagnostics({ node, metrics }: { node: NodeRow; metrics: NodeMetricsOut | undefined }) {
  const { t } = useTranslation();
  const { formatAgo } = useFormat();
  const mechanism = (pool: string | undefined) =>
    isMechanism(pool) ? t(MECHANISM_KEY[pool]) : t("nodes.diag.mech.unset");
  const mig = node.mig;
  const modelKnown = !!node.gpu_model && node.gpu_model !== "GPU";
  const grafanaUrl = metrics?.grafana_url;
  const items: KeyValueItem[] = [
    {
      label: t("nodes.diag.mechanism"),
      value: isSwitching(node)
        ? `${mechanism(node.pool_label)} → ${mechanism(node.desired_pool)}`
        : mechanism(node.pool_label),
    },
    { label: t("nodes.diag.driver"), value: node.driver_version || null, mono: true },
    { label: "CUDA", value: node.cuda_version || null, mono: true },
    { label: t("nodes.diag.reportedModel"), value: node.gpu_model_raw || null, mono: true },
    { label: t("nodes.diag.vram"), value: node.vram_gb ? `${node.vram_gb} G` : null },
    {
      label: t("nodes.diag.hardware"),
      value: t("nodes.diag.hardwareValue", { vcpu: node.vcpu, mem: node.mem_gb, disk: node.disk_gb }),
    },
    {
      label: t("nodes.diag.heartbeat"),
      value: node.last_seen ? `${formatDateTime(node.last_seen)} · ${formatAgo(node.last_seen)}` : null,
    },
    {
      label: t("nodes.diag.migLayout"),
      value: mig
        ? t("nodes.diag.migValue", {
            now: mig.profile ?? "—",
            want: mig.wanted_profile ?? "—",
            state: t(MIG_STATE_KEY[mig.state]),
          })
        : t("nodes.diag.notApplicable"),
    },
    {
      label: t("nodes.diag.labelSync"),
      value: !modelKnown
        ? t("nodes.diag.notApplicable")
        : node.label_synced === false
          ? t("nodes.diag.labelPending")
          : t("nodes.diag.labelSynced"),
    },
    { label: t("nodes.diag.xid"), value: metrics ? String(metrics.xid_count_24h) : null },
  ];
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      {mechanismDrift(node) && <Alert type="info" showIcon title={t("nodes.diag.drift")} />}
      <KeyValue items={items} labelWidth={120} />
      <Space orientation="vertical" size={space.xs} style={{ width: "100%" }}>
        <Typography.Text type="secondary">{t("nodes.diag.commands")}</Typography.Text>
        {troubleshootingCommands(node.name).map((command) => (
          <CopyField key={command} value={command} code block />
        ))}
      </Space>
      {grafanaUrl && (
        <Button size="small" onClick={() => window.open(grafanaUrl, "_blank", "noopener,noreferrer")}>
          {t("nodes.diag.openGrafana")}
        </Button>
      )}
    </Space>
  );
}

/** Drawer body: the range feeds the grid (last sample) and the curves; tab and range reset when the drawer closes. */
function NodeDrawerBody({ node }: { node: NodeRow }) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<DrawerTab>("overview");
  const [range, setRange] = useState("6h");
  const { data: metrics } = useNodeMetrics(node.name, range);
  return (
    <Tabs
      activeKey={tab}
      onChange={(key) => setTab(key as DrawerTab)}
      items={[
        {
          key: "overview",
          label: t("nodes.tabOverview"),
          children: <NodeOverview node={node} metrics={metrics} range={range} onRange={setRange} />,
        },
        {
          key: "instances",
          label: t("nodes.tabInstances"),
          children: <NodeInstances nodeName={node.name} />,
        },
        {
          key: "diag",
          label: t("common.diagnostics"),
          children: <NodeDiagnostics node={node} metrics={metrics} />,
        },
      ]}
    />
  );
}

export function NodeDrawer({
  node,
  onClose,
  writable,
  ...handlers
}: NodeActionHandlers & {
  /** undefined = closed */
  node: NodeRow | undefined;
  onClose: () => void;
  writable: boolean;
}) {
  return (
    <Drawer
      open={node !== undefined}
      onClose={onClose}
      placement="right"
      size={drawerWidth.lg}
      mask={{ closable: true }}
      destroyOnHidden
      title={node && <NodeHeader node={node} writable={writable} {...handlers} />}
    >
      {node && <NodeDrawerBody key={node.name} node={node} />}
    </Drawer>
  );
}
