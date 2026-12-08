/** Alerts: one row per problem under three views (open, recovered, all); a row expands to what to do about it. */

import {
  controlWidth,
  fontSize,
  formatDateTime,
  layout,
  POLL,
  severityMap,
  space,
  useAutoRefresh,
  useFormat,
  useUrlFilters,
} from "@superdl/ui";
import {
  CopyField,
  CursorTable,
  EmptyState,
  EmptyValue,
  FilterBar,
  GatedButton,
  KeyValue,
  PageContainer,
  StatusTag,
} from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Button, Card, Collapse, Segmented, Select, Space, Tag, Tooltip, Typography } from "antd";
import type { TableColumnsType } from "antd";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import { adminKeys, type AlertRow, useAlertPages, useAlertSummary } from "../../api";
import { BulkBar } from "../../components/BulkBar";
import { HelpLink } from "../../components/HelpLink";
import { alertLink, useAckAlertWithFeedback, useAckAlertsWithFeedback, useAlertText } from "../../lib/alertLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";

const VIEWS = ["open", "resolved", "all"] as const;
type AlertView = (typeof VIEWS)[number];
const SEVERITIES = ["critical", "warning"] as const;
type Severity = (typeof SEVERITIES)[number];

export interface AlertsSearch {
  view?: AlertView;
  severity?: Severity;
  rule?: string;
}

export function alertsValidateSearch(search: Record<string, unknown>): AlertsSearch {
  const view = VIEWS.find((v) => v === search.view);
  const rule = typeof search.rule === "string" ? search.rule.trim().slice(0, 128) : "";
  return {
    view: view && view !== "open" ? view : undefined,
    severity: SEVERITIES.find((s) => s === search.severity),
    rule: rule || undefined,
  };
}

export const Route = createFileRoute("/_app/alerts")({
  validateSearch: alertsValidateSearch,
  component: AlertsPage,
});

/** Seconds a recovered problem lasted. */
export function alertDurationSeconds(a: Pick<AlertRow, "last_fired_at" | "resolved_at">): number | null {
  if (!a.resolved_at) return null;
  const seconds = (Date.parse(a.resolved_at) - Date.parse(a.last_fired_at)) / 1000;
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
}

/** Expanded row: what happened (a platform notice carries it in the platform's words), what to do, where to do it,
 *  and the source's own text folded away. */
function AlertGuide({ alert }: { alert: AlertRow }) {
  const { t } = useTranslation();
  const text = useAlertText();
  const action = text.action(alert.rule);
  const link = alertLink(alert);
  const labels = Object.entries(alert.labels ?? {}).filter(([, v]) => typeof v === "string" && v !== "");
  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      {alert.kind === "notice" && alert.summary && <Typography.Text>{alert.summary}</Typography.Text>}
      {action && <Typography.Text>{action}</Typography.Text>}
      <Space size={space.md} wrap>
        {link && (
          <Link to={link.to} search={link.search}>
            {t("alerts.goHandle")}
          </Link>
        )}
        {alert.runbook_url && (
          <a href={alert.runbook_url} target="_blank" rel="noreferrer">
            {t("alerts.runbook")}
          </a>
        )}
        <HelpLink topic="alerts.model">{t("alerts.helpModel")}</HelpLink>
      </Space>
      <Collapse
        ghost
        size="small"
        items={[
          {
            key: "diag",
            label: t("common.diagnostics"),
            children: (
              <KeyValue
                size="small"
                items={[
                  { label: t("alerts.diag.rule"), value: <CopyField value={alert.rule} code /> },
                  {
                    label: t("alerts.diag.sourceText"),
                    value: [alert.title, alert.summary].filter(Boolean).join(" — ") || <EmptyValue />,
                  },
                  {
                    label: t("alerts.diag.labels"),
                    value:
                      labels.length > 0 ? (
                        <Space size={[space.xs, space.xs]} wrap>
                          {labels.map(([k, v]) => (
                            <Tag key={k} style={{ marginInlineEnd: 0 }}>{`${k}=${v}`}</Tag>
                          ))}
                        </Space>
                      ) : (
                        <EmptyValue />
                      ),
                  },
                  { label: t("alerts.diag.firstSeen"), value: formatDateTime(alert.first_seen_at) },
                  { label: t("alerts.diag.lastSeen"), value: formatDateTime(alert.last_seen_at) },
                ]}
              />
            ),
          },
        ]}
      />
    </Space>
  );
}

function AlertsPage() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatAgo, formatDuration } = useFormat();
  const navigate = useNavigate({ from: "/alerts" });
  const qc = useQueryClient();
  const writable = canWriteOps(useAdminRole());
  const search = Route.useSearch();
  const view = search.view ?? "open";
  const { severity, rule } = search;
  const autoRefresh = useAutoRefresh(POLL.steady);
  const alertsQ = useAlertPages({ state: view, severity, rule }, { refetchInterval: autoRefresh.refetchInterval });
  const summaryQ = useAlertSummary({ refetchInterval: autoRefresh.refetchInterval });
  const rows = alertsQ.data?.pages.flatMap((p) => p.items) ?? [];
  const text = useAlertText();
  const ack = useAckAlertWithFeedback();
  const ackMany = useAckAlertsWithFeedback();
  const [selected, setSelected] = useState<number[]>([]);
  const [expanded, setExpanded] = useState<number[]>([]);
  const openCount = summaryQ.data ? (summaryQ.data.open.critical ?? 0) + (summaryQ.data.open.warning ?? 0) : undefined;

  const setSearch = useCallback(
    (next: Partial<AlertsSearch>) =>
      void navigate({ to: "/alerts", replace: true, search: (prev) => ({ ...prev, ...next }) }),
    [navigate],
  );
  const filters = useUrlFilters({ search: { severity, rule }, keys: ["severity", "rule"], commit: setSearch });
  const toggle = (id: number) => setExpanded((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [id]));

  const columns: TableColumnsType<AlertRow> = [
    {
      title: t("alerts.colSeverity"),
      dataIndex: "severity",
      width: 96,
      render: (v: string) => <StatusTag map={severityMap} value={v} variant="text" icon />,
    },
    {
      title: t("alerts.colAlert"),
      render: (_, a) => (
        <Space size={space.xs} wrap>
          <Typography.Text strong>{text.title(a)}</Typography.Text>
          {!a.known && <Tag style={{ marginInlineEnd: 0 }}>{t("alerts.sourceText")}</Tag>}
        </Space>
      ),
    },
    {
      title: t("alerts.colObject"),
      width: 280,
      render: (_, a) => {
        const object = text.object(a);
        const link = alertLink(a);
        if (!object) return <EmptyValue />;
        return link ? (
          <Link to={link.to} search={link.search}>
            {object}
          </Link>
        ) : (
          object
        );
      },
    },
    {
      title: t("alerts.colTime"),
      width: 220,
      render: (_, a) => {
        const lasted = alertDurationSeconds(a);
        const main =
          a.state === "firing"
            ? t("alerts.since", { ago: formatAgo(a.last_fired_at) })
            : `${formatDateTime(a.last_fired_at)} – ${formatDateTime(a.resolved_at).slice(-5)}`;
        const sub = [
          a.state === "firing" ? formatDateTime(a.last_fired_at) : null,
          lasted !== null ? t("alerts.lasted", { duration: formatDuration(lasted) }) : null,
          a.occurrences > 1 ? t("alerts.occurrences", { count: a.occurrences }) : null,
        ].filter(Boolean);
        return (
          <Space orientation="vertical" size={0}>
            <span>{main}</span>
            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
              {sub.join(" · ")}
            </Typography.Text>
          </Space>
        );
      },
    },
    {
      title: t("alerts.colActions"),
      width: 200,
      render: (_, a) => (
        <Space size={space.sm}>
          <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => toggle(a.id)}>
            {t("alerts.howTo")}
          </Button>
          {a.state === "resolved" ? (
            <Typography.Text type="secondary">{t("alerts.resolved")}</Typography.Text>
          ) : a.acked_at != null ? (
            <Tooltip
              title={t("alerts.ackedBy", {
                name: a.acked_by_username ?? `#${a.acked_by ?? "-"}`,
                time: formatDateTime(a.acked_at),
              })}
            >
              <Typography.Text type="secondary">{t("alerts.acked")}</Typography.Text>
            </Tooltip>
          ) : (
            <GatedButton
              size="small"
              reason={writable ? undefined : t("common.opsOnly")}
              loading={ack.isPending && ack.variables.alertId === a.id}
              onClick={() => ack.mutate({ alertId: a.id })}
            >
              {t("alerts.ack")}
            </GatedButton>
          )}
        </Space>
      ),
    },
  ];

  return (
    <PageContainer
      title={t("menu.alerts")}
      freshness={{
        updatedAt: alertsQ.dataUpdatedAt,
        intervalMs: autoRefresh.intervalMs,
        paused: autoRefresh.paused,
        onTogglePause: autoRefresh.toggle,
        onRefresh: () => void qc.invalidateQueries({ queryKey: adminKeys.alerts }),
        refreshing: alertsQ.isRefetching,
      }}
    >
      <Card>
        <FilterBar hasFilter={filters.hasFilter} onClear={filters.clear}>
          <Segmented
            value={view}
            options={VIEWS.map((v) => ({
              value: v,
              label:
                v === "open" && openCount !== undefined
                  ? t("alerts.view.openCount", { count: openCount })
                  : t(`alerts.view.${v}`),
            }))}
            onChange={(next) => {
              setSelected([]);
              setSearch({ view: next === "open" ? undefined : next });
            }}
          />
          <Select
            allowClear
            placeholder={t("alerts.colSeverity")}
            style={{ width: controlWidth.sm }}
            value={severity}
            onChange={(v) => setSearch({ severity: v })}
            options={SEVERITIES.map((s) => ({ value: s, label: t(severityMap[s].labelKey) }))}
          />
          {rule && (
            <Tag closable onClose={() => setSearch({ rule: undefined })}>
              {text.groupTitle(rule)}
            </Tag>
          )}
        </FilterBar>
        <BulkBar count={selected.length} onClear={() => setSelected([])}>
          <Button
            type="primary"
            size="small"
            loading={ackMany.isPending}
            onClick={() => ackMany.mutate({ data: { ids: selected } }, { onSuccess: () => setSelected([]) })}
          >
            {t("bulk.ackSelected", { count: selected.length })}
          </Button>
        </BulkBar>
        <CursorTable<AlertRow>
          query={alertsQ}
          rows={rows}
          rowKey="id"
          columns={columns}
          sticky={{ offsetHeader: layout.topBarHeight }}
          expandable={{
            expandedRowKeys: expanded,
            showExpandColumn: false,
            expandedRowRender: (a) => <AlertGuide alert={a} />,
          }}
          rowSelection={
            writable && view !== "resolved"
              ? {
                  selectedRowKeys: selected,
                  onChange: (keys) => setSelected(keys.map(Number)),
                  getCheckboxProps: (a) => ({
                    disabled: a.state !== "firing" || a.acked_at != null,
                    name: text.title(a),
                  }),
                }
              : undefined
          }
          emptyNode={
            filters.hasFilter ? (
              <EmptyState
                scene="search"
                compact
                description={t("alerts.empty")}
                secondaryAction={
                  <Button size="small" onClick={filters.clear}>
                    {t("filter.clear", { ns: "shared" })}
                  </Button>
                }
              />
            ) : (
              <EmptyState scene="notification" compact description={t("shell.noAlerts")} />
            )
          }
        />
      </Card>
    </PageContainer>
  );
}
