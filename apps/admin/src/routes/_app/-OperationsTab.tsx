/** Operation records: who did what to which object and how it ended; the raw request sits under "Diagnostics". */

import { controlWidth, fontSize, formatDateTime, space, useCsvExport } from "@superdl/ui";
import {
  CopyField,
  EmptyState,
  EmptyValue,
  FilterBar,
  KeyValue,
  LoadMore,
  Mono,
  TableErrorEmpty,
} from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Button, Collapse, DatePicker, Input, Segmented, Select, Space, Table, Tag, Typography } from "antd";
import type { TableColumnsType } from "antd";
import dayjs from "dayjs";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { type AuditRow, exportAuditCsv, isApiError, useAuditLog } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { links, targetLink } from "../../lib/links";
import { useOps } from "../../lib/ops";
import {
  detailView,
  type LogsSearch,
  LEGAL_DOC_LABEL_KEY,
  parseTarget,
  RECORD_VIEWS,
  recordFilters,
  type RecordView,
  recordView,
  RESULTS,
  targetText,
} from "./-logsModel";

type LooseT = (key: string, options?: Record<string, unknown>) => string;

/** Target kinds that have a page of their own. */
const LINKED_KINDS = new Set(["user", "node", "ticket"]);

function RecordDetail({ row }: { row: AuditRow }) {
  const { t } = useTranslation();
  const view = detailView(row.detail);
  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      {view.reason && <Typography.Text>{t("logs.reason", { reason: view.reason })}</Typography.Text>}
      {view.changes.length > 0 && (
        <Table
          size="small"
          rowKey="key"
          pagination={false}
          dataSource={view.changes}
          columns={[
            { title: t("logs.colField"), dataIndex: "key", width: 220, render: (v: string) => <Mono>{v}</Mono> },
            { title: t("logs.colBefore"), dataIndex: "before", render: (v: string) => v || <EmptyValue /> },
            { title: t("logs.colAfter"), dataIndex: "after", render: (v: string) => v || <EmptyValue /> },
          ]}
        />
      )}
      {view.facts.length > 0 && (
        <KeyValue size="small" items={view.facts.map((f) => ({ label: <Mono>{f.key}</Mono>, value: f.value }))} />
      )}
      <Space size={space.md} wrap>
        {row.request_id && (
          <Link {...links.runtimeLogs({ request_id: row.request_id })}>{t("logs.relatedRuntime")}</Link>
        )}
        <HelpLink topic="logs.reqid">{t("logs.helpReqid")}</HelpLink>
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
                  { label: t("logs.diag.request"), value: row.action, mono: true },
                  { label: t("logs.diag.status"), value: String(row.result), mono: true },
                  { label: t("logs.diag.requestId"), value: row.request_id, copy: row.request_id ?? undefined },
                  { label: t("logs.diag.target"), value: row.target, mono: true },
                  {
                    label: t("logs.diag.detail"),
                    value: row.detail ? <CopyField value={JSON.stringify(row.detail, null, 2)} code block /> : null,
                  },
                ]}
              />
            ),
          },
        ]}
      />
    </Space>
  );
}

/** Tab-bar actions of the record list: what is recorded, and the CSV of the current filters. */
export function OperationsActions({ search }: { search: LogsSearch }) {
  const { t } = useTranslation();
  const { doExport, exporting } = useCsvExport((tz, lang) => exportAuditCsv(recordFilters(search), tz, lang));
  return (
    <Space size={space.md}>
      <HelpLink topic="logs.audit">{t("logs.helpRecords")}</HelpLink>
      <Button onClick={() => void doExport()} loading={exporting}>
        {t("common.exportCsv")}
      </Button>
    </Space>
  );
}

export function OperationsTab({
  search,
  onSearch,
}: {
  search: LogsSearch;
  onSearch: (patch: Partial<LogsSearch>) => void;
}) {
  const { t, i18n } = useTranslation(["admin", "shared"]);
  const loose = t as unknown as LooseT;
  const ops = useOps();
  const view = recordView(search);
  const audit = useAuditLog(recordFilters(search));
  const rows: AuditRow[] = audit.data?.pages.flat() ?? [];
  const hasFilter = Boolean(
    search.actor ||
    search.user ||
    search.action ||
    search.result ||
    search.q ||
    search.request_id ||
    search.since ||
    search.until,
  );
  const clear = () =>
    onSearch({
      actor: undefined,
      user: undefined,
      action: undefined,
      result: undefined,
      q: undefined,
      request_id: undefined,
      since: undefined,
      until: undefined,
    });
  const actionOptions = useMemo(() => {
    const bundle = i18n.getResourceBundle(i18n.resolvedLanguage ?? "zh-CN", "ops") as
      { audit?: Record<string, string> } | undefined;
    return Object.entries(bundle?.audit ?? {})
      .map(([value, label]) => ({ value, label }))
      .sort((a, b) => a.label.localeCompare(b.label, i18n.resolvedLanguage));
  }, [i18n]);

  const actor = (row: AuditRow) => {
    if (row.actor_type === "anonymous") return t("logs.actorAnonymous");
    const name = row.actor_label ?? `#${row.actor_id ?? "-"}`;
    if (row.actor_type === "user") {
      const link = targetLink("user", row.actor_id);
      const label = t("logs.actorUser", { name });
      return link ? <Link {...link}>{label}</Link> : label;
    }
    return name;
  };
  const target = (row: AuditRow) => {
    const parsed = parseTarget(row.target);
    if (!parsed) return <EmptyValue />;
    const label = targetText(
      parsed,
      (kind) => {
        const key = `logs.target.${kind}`;
        return i18n.exists(key) ? loose(key) : null;
      },
      (kind, id) => {
        if (kind === "alert_rule") return ops.alertTitle(id, id);
        if (kind !== "legal") return null;
        const [doc = "", locale] = id.split(":");
        const key = LEGAL_DOC_LABEL_KEY[doc];
        return key ? [loose(key), locale].filter(Boolean).join(" · ") : null;
      },
    );
    const link = parsed.kind && LINKED_KINDS.has(parsed.kind) ? targetLink(parsed.kind, parsed.id) : null;
    return link ? <Link {...link}>{label}</Link> : label;
  };
  const columns: TableColumnsType<AuditRow> = [
    { title: t("logs.colTime"), dataIndex: "created_at", width: 200, render: formatDateTime },
    { title: t("logs.colActor"), width: 200, render: (_, row) => actor(row) },
    {
      title: t("logs.colAction"),
      render: (_, row) =>
        row.action_key ? (
          ops.label("audit", row.action_key, row.action)
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {row.action}
          </Typography.Text>
        ),
    },
    { title: t("logs.colTarget"), width: 240, render: (_, row) => target(row) },
    {
      title: t("logs.colResult"),
      width: 110,
      render: (_, row) =>
        row.result < 400 ? (
          <Typography.Text type="success">{t("logs.resultOk")}</Typography.Text>
        ) : (
          <Typography.Text type="danger">{t("logs.resultFailed", { code: row.result })}</Typography.Text>
        ),
    },
    { title: "IP", dataIndex: "ip", width: 150, render: (v: string | null) => v ?? <EmptyValue /> },
  ];

  return (
    <>
      <FilterBar hasFilter={hasFilter} onClear={clear}>
        <Segmented<RecordView>
          value={view}
          options={RECORD_VIEWS.map((v) => ({
            value: v,
            label: v === "all" ? t("logs.viewAll") : ops.label("category", v),
          }))}
          onChange={(next) => onSearch({ view: next })}
        />
        <Input.Search
          key={`actor-${search.actor ?? ""}`}
          allowClear
          placeholder={t("logs.actorPlaceholder")}
          style={{ width: controlWidth.sm }}
          defaultValue={search.actor}
          onSearch={(v) => onSearch({ actor: v.trim() || undefined })}
        />
        <Select
          allowClear
          showSearch={{ optionFilterProp: "label" }}
          placeholder={t("logs.actionPlaceholder")}
          style={{ width: controlWidth.sm + 40 }}
          value={search.action}
          options={actionOptions}
          onChange={(v) => onSearch({ action: v })}
        />
        <Select
          allowClear
          placeholder={t("logs.colResult")}
          style={{ width: controlWidth.xs + 24 }}
          value={search.result}
          options={RESULTS.map((r) => ({ value: r, label: t(`logs.result.${r}`) }))}
          onChange={(v) => onSearch({ result: v })}
        />
        <DatePicker.RangePicker
          showTime={{ format: "HH:mm" }}
          value={
            search.since || search.until
              ? [search.since ? dayjs(search.since) : null, search.until ? dayjs(search.until) : null]
              : null
          }
          onChange={(v) => onSearch({ since: v?.[0]?.toISOString(), until: v?.[1]?.toISOString() })}
        />
        <Input.Search
          key={`q-${search.q ?? ""}`}
          allowClear
          placeholder={t("logs.keywordPlaceholder")}
          style={{ width: controlWidth.sm }}
          defaultValue={search.q}
          onSearch={(v) => onSearch({ q: v.trim() || undefined })}
        />
        {search.user && (
          <Tag closable onClose={() => onSearch({ user: undefined })}>
            {t("logs.actorUser", { name: `#${search.user}` })}
          </Tag>
        )}
        {search.request_id && (
          <Tag closable onClose={() => onSearch({ request_id: undefined })}>
            {t("logs.requestTag", { id: search.request_id })}
          </Tag>
        )}
      </FilterBar>
      <Table<AuditRow>
        rowKey="id"
        dataSource={rows}
        columns={columns}
        loading={audit.isLoading}
        pagination={false}
        expandable={{ expandedRowRender: (row) => <RecordDetail row={row} /> }}
        locale={{
          emptyText: audit.isError ? (
            <TableErrorEmpty
              isError
              isForbidden={isApiError(audit.error) && audit.error.status === 403}
              onRetry={() => void audit.refetch()}
            />
          ) : (
            <EmptyState
              scene={hasFilter ? "search" : "list"}
              compact
              secondaryAction={
                hasFilter ? (
                  <Button size="small" onClick={clear}>
                    {t("filter.clear", { ns: "shared" })}
                  </Button>
                ) : undefined
              }
            />
          ),
        }}
      />
      <LoadMore
        hasNextPage={audit.hasNextPage}
        loading={audit.isFetchingNextPage}
        isError={audit.isFetchNextPageError}
        loadedCount={rows.length}
        onLoadMore={() => void audit.fetchNextPage()}
      />
    </>
  );
}
