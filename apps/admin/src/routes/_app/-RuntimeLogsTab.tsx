/** Runtime logs: lines of the API, the task processes, the gateway or cluster events, newest first. Nothing
 *  polls; a query runs when the filters change or the operator refreshes. */

import { controlWidth, fontFamilyMono, fontSize, space } from "@superdl/ui";
import { CopyField, EmptyState, FilterBar, KeyValue, LoadMore } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Alert, Button, Input, Segmented, Select, Space, Table, Tag, Typography } from "antd";
import type { TableColumnsType } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { type LogEntry, useRuntimeLogs } from "../../api";
import { links } from "../../lib/links";
import { useOps } from "../../lib/ops";
import {
  effectiveWindow,
  LOG_LEVELS,
  LOG_SOURCES,
  LOG_WINDOWS,
  type LogSource,
  type LogsSearch,
  type LogWindow,
  STRUCTURED_SOURCES,
  windowSince,
} from "./-logsModel";

/** Task processes a worker query can be narrowed to. */
const WORKER_PROCESSES = ["core", "tenant-mgr", "node-mgr", "prewarm", "image-ops"] as const;

const LEVEL_COLOR: Record<string, string | undefined> = {
  critical: "red",
  error: "red",
  warning: "orange",
  info: undefined,
  debug: undefined,
};

function LineDetail({ entry, onRequest }: { entry: LogEntry; onRequest: (id: string) => void }) {
  const { t } = useTranslation();
  const fields = Object.entries(entry.fields ?? {});
  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      {fields.length > 0 && (
        <KeyValue
          size="small"
          items={fields.map(([key, value]) => ({
            label: key,
            value: typeof value === "string" ? value : JSON.stringify(value),
            mono: typeof value === "string",
          }))}
        />
      )}
      <CopyField value={entry.line} code block />
      <Space size={space.md} wrap>
        {entry.pod && <Typography.Text type="secondary">{entry.pod}</Typography.Text>}
        {entry.request_id && (
          <>
            <Button
              type="link"
              size="small"
              style={{ paddingInline: 0 }}
              onClick={() => onRequest(entry.request_id ?? "")}
            >
              {t("logs.sameRequest")}
            </Button>
            <Link {...links.operations({ request_id: entry.request_id })}>{t("logs.relatedRecord")}</Link>
          </>
        )}
      </Space>
    </Space>
  );
}

export function RuntimeLogsTab({
  search,
  onSearch,
  asOf,
}: {
  search: LogsSearch;
  onSearch: (patch: Partial<LogsSearch>) => void;
  /** Moment the current query was asked (refresh moves it). */
  asOf: number;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const ops = useOps();
  const source: LogSource = search.source ?? "api";
  const structured = STRUCTURED_SOURCES.includes(source);
  const window = effectiveWindow(search.window, search.request_id);
  const [expanded, setExpanded] = useState<string[]>([]);
  const logsQ = useRuntimeLogs({
    source,
    component: source === "worker" ? search.component : undefined,
    level: structured ? search.level : undefined,
    q: search.q,
    request_id: search.request_id,
    since: windowSince(window, asOf),
  });
  const first = logsQ.data?.pages[0];
  const rows: LogEntry[] = logsQ.data?.pages.flatMap((p) => p.items ?? []) ?? [];
  const hasFilter = Boolean(search.component || search.level || search.q || search.request_id);
  const clear = () => onSearch({ component: undefined, level: undefined, q: undefined, request_id: undefined });
  const windows = (Object.keys(LOG_WINDOWS) as LogWindow[]).filter((w) => w !== "7d" || search.request_id);

  const columns: TableColumnsType<LogEntry> = [
    {
      title: t("logs.colTime"),
      width: 170,
      render: (_, e) => <span style={{ fontFamily: fontFamilyMono }}>{dayjs(e.ts).format("MM-DD HH:mm:ss")}</span>,
    },
    {
      title: t("logs.colLevel"),
      width: 90,
      render: (_, e) =>
        e.level ? (
          <Tag color={LEVEL_COLOR[e.level]} style={{ marginInlineEnd: 0 }}>
            {LOG_LEVELS.some((l) => l === e.level) || e.level === "critical"
              ? t(`logs.level.${e.level as "error"}`)
              : e.level}
          </Tag>
        ) : null,
    },
    {
      title: t("logs.colLine"),
      render: (_, e) => (
        <Typography.Text
          ellipsis
          style={{ fontFamily: fontFamilyMono, fontSize: fontSize.caption, maxWidth: "100%", display: "block" }}
        >
          {e.event ?? e.line}
        </Typography.Text>
      ),
    },
  ];

  return (
    <>
      <FilterBar hasFilter={hasFilter} onClear={clear}>
        <Segmented<LogSource>
          value={source}
          options={LOG_SOURCES.map((s) => ({ value: s, label: t(`logs.source.${s}`) }))}
          onChange={(next) => onSearch({ source: next, component: undefined })}
        />
        {source === "worker" && (
          <Select
            allowClear
            placeholder={t("logs.processPlaceholder")}
            style={{ width: controlWidth.sm }}
            value={search.component}
            options={WORKER_PROCESSES.map((p) => ({ value: p, label: ops.label("process", p) }))}
            onChange={(v) => onSearch({ component: v })}
          />
        )}
        {structured && (
          <Select
            allowClear
            placeholder={t("logs.colLevel")}
            style={{ width: controlWidth.xs + 24 }}
            value={search.level}
            options={LOG_LEVELS.map((l) => ({ value: l, label: t(`logs.level.${l}`) }))}
            onChange={(v) => onSearch({ level: v })}
          />
        )}
        <Select<LogWindow>
          style={{ width: controlWidth.sm }}
          value={window}
          options={windows.map((w) => ({ value: w, label: t(`logs.window.${w}`) }))}
          onChange={(v) => onSearch({ window: v })}
        />
        <Input.Search
          key={`q-${search.q ?? ""}`}
          allowClear
          placeholder={t("logs.linePlaceholder")}
          style={{ width: controlWidth.md }}
          defaultValue={search.q}
          onSearch={(v) => onSearch({ q: v.trim() || undefined })}
        />
        <Input.Search
          key={`rid-${search.request_id ?? ""}`}
          allowClear
          placeholder={t("logs.requestPlaceholder")}
          style={{ width: controlWidth.md }}
          defaultValue={search.request_id}
          onSearch={(v) => onSearch({ request_id: v.trim() || undefined })}
        />
      </FilterBar>
      {first && !first.available ? (
        <EmptyState
          scene="list"
          description={t(first.reason === "not_configured" ? "logs.notConfigured" : "logs.unreachable")}
          secondaryAction={
            first.reason === "not_configured" ? (
              <Link {...links.settings("observability")}>{`${t("status.go.settings")} →`}</Link>
            ) : (
              <Button size="small" onClick={() => void logsQ.refetch()}>
                {t("common.refresh")}
              </Button>
            )
          }
        />
      ) : (
        <>
          {logsQ.isError && (
            <Alert
              type="error"
              showIcon
              title={t("logs.queryFailed")}
              action={
                <Button size="small" onClick={() => void logsQ.refetch()}>
                  {t("common.refresh")}
                </Button>
              }
              style={{ marginBottom: space.md }}
            />
          )}
          <Table<LogEntry>
            size="small"
            rowKey="ts_ns"
            tableLayout="fixed"
            dataSource={rows}
            columns={columns}
            loading={logsQ.isLoading}
            pagination={false}
            expandable={{
              expandedRowKeys: expanded,
              onExpandedRowsChange: (keys) => setExpanded(keys.map(String)),
              expandedRowRender: (e) => <LineDetail entry={e} onRequest={(id) => onSearch({ request_id: id })} />,
            }}
            locale={{ emptyText: <EmptyState scene={hasFilter ? "search" : "list"} compact /> }}
          />
          <LoadMore
            hasNextPage={logsQ.hasNextPage}
            loading={logsQ.isFetchingNextPage}
            isError={logsQ.isFetchNextPageError}
            loadedCount={rows.length}
            onLoadMore={() => void logsQ.fetchNextPage()}
          />
        </>
      )}
    </>
  );
}
