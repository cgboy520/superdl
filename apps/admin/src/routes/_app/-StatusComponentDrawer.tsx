/** Component drawer: the conclusion and its impact first; criteria, raw facts, objects, commands and the live
 *  probe sit folded under "Diagnostics". */

import {
  drawerWidth,
  fontSize,
  formatDateTime,
  healthStateMap,
  isHealthAttention,
  space,
  useApiErrorText,
  useFormat,
} from "@superdl/ui";
import { CopyField, EmptyValue, KeyValue, Mono, StatusTag } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Collapse, Drawer, Space, Table, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type ClusterComponent,
  type ComponentObject,
  type HealthCheck,
  useClusterStatus,
  useComponentProbe,
} from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { links } from "../../lib/links";
import { useOps } from "../../lib/ops";
import { CheckGo } from "./-StatusChecks";
import { checkAction } from "./-statusModel";

type LooseT = (key: string, options?: Record<string, unknown>) => string;

/** Columns shown per object table, at most. */
const MAX_OBJECT_COLUMNS = 5;

/** Label of a raw key under `status.diag.<group>`; unknown keys are echoed. */
function useDiagLabel() {
  const { t, i18n } = useTranslation();
  return (group: "fact" | "col" | "criterion", key: string): string | null => {
    const full = `status.diag.${group}.${key}`;
    if (i18n.exists(full)) return (t as unknown as LooseT)(full);
    return group === "criterion" ? null : key;
  };
}

function ObjectTable({ rows }: { rows: ComponentObject[] }) {
  const label = useDiagLabel();
  const fields = [...new Set(rows.flatMap((r) => Object.keys(r.fields)))].slice(0, MAX_OBJECT_COLUMNS);
  return (
    <Table<ComponentObject>
      size="small"
      rowKey={(r, i) => `${r.name}-${i ?? 0}`}
      pagination={false}
      dataSource={rows}
      scroll={{ x: true }}
      columns={[
        { title: label("col", "name"), dataIndex: "name", render: (v: string) => <Mono>{v}</Mono> },
        ...fields.map((field) => ({
          title: label("col", field),
          key: field,
          render: (_: unknown, row: ComponentObject) =>
            row.fields[field] ? <Mono>{row.fields[field]}</Mono> : <EmptyValue />,
        })),
      ]}
    />
  );
}

/** Unready objects and their recent warning events, read from the cluster when the panel opens. */
function LiveProbe({ componentKey }: { componentKey: string }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const label = useDiagLabel();
  const probe = useComponentProbe(componentKey);
  if (probe.isLoading) return <Typography.Text type="secondary">{t("status.diag.liveLoading")}</Typography.Text>;
  if (probe.isError) {
    return <Typography.Text type="secondary">{errText(probe.error, t("status.diag.liveUnavailable"))}</Typography.Text>;
  }
  const pods = probe.data?.pods ?? [];
  const events = probe.data?.events ?? [];
  const facts = probe.data?.facts ?? [];
  if (pods.length === 0 && events.length === 0 && facts.length === 0) {
    return <Typography.Text type="secondary">{t("status.diag.liveHealthy")}</Typography.Text>;
  }
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      {facts.length > 0 && (
        <KeyValue
          size="small"
          items={facts.map((f) => ({ label: label("fact", f.key), value: f.value, mono: true }))}
        />
      )}
      {pods.length > 0 && <ObjectTable rows={pods} />}
      {events.length > 0 && <ObjectTable rows={events} />}
    </Space>
  );
}

function Diagnostics({
  componentKey,
  check,
  detail,
}: {
  componentKey: string;
  check: HealthCheck;
  detail: ClusterComponent | undefined;
}) {
  const { t } = useTranslation();
  const label = useDiagLabel();
  const facts = [...(detail?.headline ? [detail.headline] : []), ...(detail?.facts ?? [])];
  const objects = detail?.objects ?? [];
  const criterion = label("criterion", componentKey);
  const section = (title: string) => (
    <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
      {title}
    </Typography.Text>
  );
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      {criterion && (
        <div>
          {section(t("status.diag.what"))}
          <div>{criterion}</div>
        </div>
      )}
      <div>
        {section(t("status.diag.checkedAt"))}
        <div>{formatDateTime(check.observed_at)}</div>
      </div>
      {facts.length > 0 && (
        <div>
          {section(t("status.diag.result"))}
          <KeyValue
            size="small"
            items={facts.map((f) => ({ label: label("fact", f.key), value: f.value, mono: true }))}
          />
        </div>
      )}
      {objects.length > 0 && (
        <div>
          {section(t("status.diag.objects"))}
          <ObjectTable rows={objects} />
        </div>
      )}
      {detail?.diag_hint && (
        <div>
          {section(t("status.diag.commands"))}
          <CopyField value={detail.diag_hint} code block />
        </div>
      )}
      {detail?.fix_hint && (
        <div>
          {section(t("status.diag.fix"))}
          <CopyField value={detail.fix_hint} code block />
        </div>
      )}
      {detail && (
        <div>
          {section(t("status.diag.live"))}
          <LiveProbe componentKey={componentKey} />
        </div>
      )}
      <HelpLink topic="status.diag">{t("status.diag.help")}</HelpLink>
    </Space>
  );
}

export function StatusComponentDrawer({
  componentKey,
  check,
  canReadOps,
  onClose,
}: {
  /** null = closed. */
  componentKey: string | null;
  check: HealthCheck | undefined;
  canReadOps: boolean;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation(["admin", "shared"]);
  const { formatAgo } = useFormat();
  const ops = useOps();
  const [diagOpen, setDiagOpen] = useState(false);
  const clusterQ = useClusterStatus({ enabled: canReadOps && componentKey !== null && diagOpen });
  const detail = clusterQ.data?.components.find((c) => c.key === componentKey);
  const impactKey = `status.impact.${componentKey ?? ""}`;
  const causes = check?.causes ?? [];
  const action = check ? checkAction(check.target) : null;
  return (
    <Drawer
      open={componentKey !== null}
      onClose={() => {
        setDiagOpen(false);
        onClose();
      }}
      size={drawerWidth.lg}
      title={
        check && (
          <Space size={space.md}>
            {ops.check(check.key)}
            <StatusTag map={healthStateMap} value={check.state} variant="text" icon />
          </Space>
        )
      }
    >
      {check && componentKey !== null && (
        <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
          <div>
            {causes.length > 0 ? (
              causes.map((cause) => <Typography.Paragraph key={cause.code}>{ops.cause(cause)}</Typography.Paragraph>)
            ) : (
              <Typography.Paragraph>{t("status.componentHealthy")}</Typography.Paragraph>
            )}
            {isHealthAttention(check.state) && i18n.exists(impactKey) && (
              <Typography.Paragraph>{(t as unknown as LooseT)(impactKey)}</Typography.Paragraph>
            )}
            <Space size={space.md} wrap>
              {check.state !== "ok" && (
                <Typography.Text type="secondary">{t("alerts.since", { ago: formatAgo(check.since) })}</Typography.Text>
              )}
              {componentKey === "nodes" ? (
                <Link {...links.nodes()}>{`${t("status.go.nodes")} →`}</Link>
              ) : (
                <CheckGo action={action?.kind === "link" && action.link.to === "/status" ? null : action} />
              )}
            </Space>
          </div>
          {canReadOps && (
            <Collapse
              ghost
              size="small"
              activeKey={diagOpen ? ["diag"] : []}
              onChange={(keys) => setDiagOpen(keys.includes("diag"))}
              items={[
                {
                  key: "diag",
                  label: t("common.diagnostics"),
                  children: diagOpen && <Diagnostics componentKey={componentKey} check={check} detail={detail} />,
                },
              ]}
            />
          )}
        </Space>
      )}
    </Drawer>
  );
}
