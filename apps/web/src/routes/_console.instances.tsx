/** Instance list: URL filters, cursor pagination, transitional polling, attention items and the empty-state onboarding. */

import { SearchOutlined } from "@ant-design/icons";
import { type InstanceMetricsSummaryOut, type InstanceOut } from "@superdl/api-client";
import {
  controlWidth,
  fontSize,
  formatDateTime,
  isSubscriptionExpired,
  layout,
  localToday,
  POLL,
  space,
  useAutoRefresh,
} from "@superdl/ui";
import {
  AttentionBar,
  EmptyState,
  FilterBar,
  LoadMore,
  PageContainer,
  StatusSummaryBar,
  TableErrorEmpty,
} from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Button, Card, Grid, Input, Popover, Skeleton, Space, Table, Typography } from "antd";
import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  useDailySummary,
  useInstancePages,
  useMetricsSummary,
  usePolicies,
  useTransientInstanceRefresh,
} from "../api/queries";
import { useNotificationAttention } from "../components/useNotificationAttention";
import { BillingCell } from "../components/BillingCell";
import { InstanceStatusBadge } from "../components/common";
import { RenewModal } from "../components/RenewModal";
import { GpuSparkline } from "../components/GpuSparkline";
import { InstanceActions } from "../components/InstanceActions";
import { useInstanceAttention } from "../components/InstanceAttention";
import { InstanceNameCellMemo } from "../components/InstanceNameCell";
import { OnboardingSteps } from "../components/OnboardingSteps";
import { requireAuth } from "../lib/guard";
import { useCursorList } from "../lib/useCursorList";
import { listSearchStore } from "../stores/listSearch";
import { useSkuTitle } from "../lib/useSkuTitle";

/** View keys of the status count bar = the ?status= allow-list; running / stopped go straight to the server filter, attention is a client-derived set. */
const SUMMARY_KEYS = ["running", "stopped", "attention"] as const;

/** Needs-attention set: transitional, frozen and failed. */
const ATTENTION_STATUSES = new Set(["creating", "starting", "stopping", "frozen", "failed"]);

/** Attention criterion (as in §3.2): a status above, or a subscription expired / expiring within period_expire_warn_days. */
function needsAttention(i: InstanceOut, warnDays: number | undefined, now: number): boolean {
  if (ATTENTION_STATUSES.has(i.status)) return true;
  const sub = i.subscription;
  if (!sub) return false;
  if (isSubscriptionExpired(i.market, sub, new Date(now))) return true;
  return warnDays !== undefined && new Date(sub.expires_at).getTime() - now <= warnDays * 86_400_000;
}

export const Route = createFileRoute("/_console/instances")({
  beforeLoad: requireAuth,
  validateSearch: (search: Record<string, unknown>): { q?: string; status?: string } => {
    const out: { q?: string; status?: string } = {};
    if (typeof search.q === "string" && search.q.trim()) out.q = search.q;
    if (typeof search.status === "string" && (SUMMARY_KEYS as readonly string[]).includes(search.status)) {
      out.status = search.status;
    }
    return out;
  },
  component: InstancesPage,
});

function UtilCell({ instance, summary }: { instance: InstanceOut; summary: InstanceMetricsSummaryOut | undefined }) {
  const { t } = useTranslation();
  if (instance.status !== "running") {
    return <Typography.Text type="secondary">-</Typography.Text>;
  }
  if (summary && !summary.available) {
    return (
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        {t("copy.metricsUnavailableShort")}
      </Typography.Text>
    );
  }
  const item = summary?.items.find((i) => i.uuid === instance.uuid);
  if (!item || item.points.length === 0) {
    return <Typography.Text type="secondary">-</Typography.Text>;
  }
  return (
    <Space size={space.sm} align="center">
      <GpuSparkline points={item.points} />
      <span style={{ fontSize: fontSize.caption }}>{Math.round(item.last ?? 0)}%</span>
    </Space>
  );
}

/** Spec column: spec title × card count; the popover carries the host configuration, image and creation time (hover / focus / click, reachable by touch). */
function SpecCell({ instance }: { instance: InstanceOut }) {
  const { t } = useTranslation(["web", "shared"]);
  const skuTitle = useSkuTitle();
  const units = Math.max(1, instance.gpu_count);
  return (
    <Popover
      trigger={["hover", "focus", "click"]}
      content={
        <Space orientation="vertical" size={space.xs}>
          <span>
            {t("common.hostSpec", {
              vcpu: (instance.spec.vcpu as number) * units,
              mem: (instance.spec.mem_gb as number) * units,
              disk: instance.spec.disk_gb as number,
            })}
          </span>
          <span style={{ maxWidth: 360, wordBreak: "break-all" }}>
            {t("instances.imageLine", { ref: instance.image_ref })}
          </span>
          <span>{t("instances.createdAtLine", { time: formatDateTime(instance.created_at) })}</span>
        </Space>
      }
    >
      <Typography.Text
        tabIndex={0}
        className="focus-ring"
        style={{ textDecoration: "underline dotted", cursor: "help" }}
      >
        {instance.gpu_count > 0
          ? t("instances.specLine", { model: skuTitle(instance.spec), count: instance.gpu_count })
          : skuTitle(instance.spec)}
      </Typography.Text>
    </Popover>
  );
}

const UtilCellMemo = memo(
  UtilCell,
  (prev, next) =>
    prev.instance.uuid === next.instance.uuid &&
    prev.instance.status === next.instance.status &&
    prev.summary?.items.find((i) => i.uuid === prev.instance.uuid) ===
      next.summary?.items.find((i) => i.uuid === prev.instance.uuid),
);

/** Whether the utilisation cell has more than a placeholder to show (cards leave it out otherwise). */
function hasUtil(instance: InstanceOut, summary: InstanceMetricsSummaryOut | undefined): boolean {
  if (instance.status !== "running" || !summary) return false;
  return !summary.available || summary.items.some((i) => i.uuid === instance.uuid && i.points.length > 0);
}

/** Mobile instance card (<md replaces the table): shares the name / status / spec / utilisation / billing cells with the table. */
function InstanceCard({
  instance,
  summary,
  todayByInstance,
  dailyReady,
  onShowEvents,
}: {
  instance: InstanceOut;
  summary: InstanceMetricsSummaryOut | undefined;
  todayByInstance: ReadonlyMap<number, string>;
  dailyReady: boolean;
  onShowEvents: () => void;
}) {
  return (
    <Card size="small">
      <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
        <Space style={{ width: "100%", justifyContent: "space-between" }} align="start">
          <InstanceNameCellMemo instance={instance} />
          <InstanceStatusBadge status={instance.status} frozenDeadline={instance.frozen_deadline} />
        </Space>
        <Space style={{ width: "100%", justifyContent: "space-between" }} wrap>
          <SpecCell instance={instance} />
          {hasUtil(instance, summary) && <UtilCellMemo instance={instance} summary={summary} />}
        </Space>
        <BillingCell instance={instance} todayByInstance={todayByInstance} dailyReady={dailyReady} />
        <InstanceActions instance={instance} onShowEvents={onShowEvents} />
      </Space>
    </Card>
  );
}

function InstancesPage() {
  const { t } = useTranslation(["web", "shared"]);
  const navigate = useNavigate();
  const narrow = !Grid.useBreakpoint().md;
  const [renewTarget, setRenewTarget] = useState<InstanceOut | null>(null);
  const { q, status } = Route.useSearch();
  const { data: policies } = usePolicies();
  const commitQ = useCallback(
    (next: string | undefined) => void navigate({ to: "/instances", search: { q: next, status }, replace: true }),
    [navigate, status],
  );
  const {
    keyword,
    setKeyword,
    rows,
    isLoading,
    isError,
    refetch,
    isRefetching,
    hasNextPage,
    isFetchingNextPage,
    isFetchNextPageError,
    fetchNextPage,
  } = useCursorList({
    urlQ: q,
    commitQ,
    usePages: (name) => useInstancePages({ status: status === "attention" ? undefined : status, name }),
    keyOf: (i: InstanceOut) => i.uuid,
  });
  const auto = useAutoRefresh(POLL.metrics);
  const metricsQ = useMetricsSummary({ refetchInterval: auto.refetchInterval });
  const { data: metrics } = metricsQ;
  const { date, tzOffsetMinutes } = localToday();
  const { data: daily } = useDailySummary(date, tzOffsetMinutes, {
    refetchInterval: auto.paused ? false : POLL.daily,
  });

  const todayByInstance = useMemo(
    () => new Map((daily?.items ?? []).map((it) => [it.instance_id, it.total_amount])),
    [daily],
  );

  useTransientInstanceRefresh(rows);

  const warnDays = policies?.period_expire_warn_days;
  const [mountedAt] = useState(() => Date.now());
  const attentionRows = useMemo(
    () => rows.filter((r) => needsAttention(r, warnDays, mountedAt)),
    [rows, warnDays, mountedAt],
  );
  const visibleRows = status === "attention" ? attentionRows : rows;

  const attention = [...useNotificationAttention(), ...useInstanceAttention(rows, setRenewTarget)];

  const setSearch = (patch: { q?: string; status?: string }) =>
    void navigate({
      to: "/instances",
      search: (prev: { q?: string; status?: string }) => {
        const merged = { ...prev, ...patch };
        return {
          q: merged.q || undefined,
          status: merged.status || undefined,
        };
      },
      replace: true,
    });

  useEffect(() => {
    listSearchStore.getState().remember("/instances", { q, status });
  }, [q, status]);

  const openDetail = (uuid: string, tab?: string) =>
    navigate({
      to: "/instances/$uuid",
      params: { uuid },
      search: tab ? { tab } : undefined,
    });

  const hasFilter = Boolean(status) || keyword.trim() !== "";
  const filtered = hasFilter || Boolean(q);
  const clearFilters = () => {
    setKeyword("");
    setSearch({ status: undefined });
  };
  const trueEmpty = !isLoading && !isError && !filtered && rows.length === 0;
  const count = isLoading || isError || hasNextPage ? undefined : visibleRows.length;
  const countsReady = status === undefined && !isLoading && !isError && !hasNextPage;
  const countOf = (n: number) => (countsReady ? n : undefined);
  const summaryItems = [
    { key: "all", label: t("instances.summaryAll"), count: countOf(rows.length) },
    {
      key: "running",
      label: t("shared:status.instance.running"),
      count: countOf(rows.filter((r) => r.status === "running").length),
    },
    {
      key: "stopped",
      label: t("shared:status.instance.stopped"),
      count: countOf(rows.filter((r) => r.status === "stopped").length),
    },
    {
      key: "attention",
      label: t("instances.summaryAttention"),
      tone: "warning" as const,
      count: countOf(attentionRows.length),
    },
  ];

  const emptyState = isError ? (
    <TableErrorEmpty isError onRetry={() => void refetch()} />
  ) : (
    <EmptyState
      scene="search"
      secondaryAction={
        <Button size="small" onClick={clearFilters}>
          {t("shared:filter.clear")}
        </Button>
      }
    />
  );
  const onboarding = (
    <div style={{ display: "flex", justifyContent: "center", padding: `${space.xl}px 0` }}>
      <OnboardingSteps />
    </div>
  );

  const body = narrow ? (
    isLoading ? (
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        {[0, 1, 2].map((i) => (
          <Card key={i} size="small">
            <Skeleton active title={{ width: "40%" }} paragraph={{ rows: 2 }} />
          </Card>
        ))}
      </Space>
    ) : visibleRows.length === 0 ? (
      trueEmpty ? (
        onboarding
      ) : (
        emptyState
      )
    ) : (
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        {visibleRows.map((r) => (
          <InstanceCard
            key={r.uuid}
            instance={r}
            summary={metrics}
            todayByInstance={todayByInstance}
            dailyReady={daily != null}
            onShowEvents={() => void openDetail(r.uuid, "events")}
          />
        ))}
      </Space>
    )
  ) : trueEmpty ? (
    onboarding
  ) : (
    <Table<InstanceOut>
      rowKey="uuid"
      loading={isLoading}
      dataSource={visibleRows}
      pagination={false}
      scroll={{ x: 1000 }}
      sticky={{ offsetHeader: layout.topBarHeight }}
      locale={{ emptyText: isLoading ? <Skeleton active title={false} paragraph={{ rows: 3 }} /> : emptyState }}
      columns={[
        {
          title: t("instances.colName"),
          width: 220,
          fixed: "left",
          render: (_, r) => <InstanceNameCellMemo instance={r} />,
        },
        {
          title: t("instances.colStatus"),
          width: 140,
          render: (_, r) => <InstanceStatusBadge status={r.status} frozenDeadline={r.frozen_deadline} />,
        },
        {
          title: t("instances.colSpec"),
          render: (_, r) => <SpecCell instance={r} />,
        },
        {
          title: t("instances.colUtil"),
          width: 160,
          render: (_, r) => <UtilCellMemo instance={r} summary={metrics} />,
        },
        {
          title: t("instances.colBilling"),
          render: (_, r) => <BillingCell instance={r} todayByInstance={todayByInstance} dailyReady={daily != null} />,
        },
        {
          title: t("instances.colActions"),
          fixed: "right",
          width: 264,
          render: (_, r) => <InstanceActions instance={r} onShowEvents={() => void openDetail(r.uuid, "events")} />,
        },
      ]}
    />
  );

  return (
    <PageContainer
      title={t("instances.title")}
      extra={
        <Link to="/market">
          <Button type={trueEmpty ? "default" : "primary"}>{t("instances.rentNew")}</Button>
        </Link>
      }
      freshness={{
        updatedAt: metricsQ.dataUpdatedAt,
        intervalMs: auto.intervalMs,
        paused: auto.paused,
        onTogglePause: auto.toggle,
        onRefresh: () => {
          void refetch();
          void metricsQ.refetch();
        },
        refreshing: isRefetching,
      }}
    >
      <AttentionBar items={attention} style={{ marginBottom: space.lg }} />
      {!trueEmpty && (
        <FilterBar hasFilter={hasFilter} onClear={clearFilters} count={count}>
          <StatusSummaryBar
            items={summaryItems}
            value={status ?? "all"}
            onChange={(k) => setSearch({ status: k === "all" ? undefined : k })}
            ariaLabel={t("instances.summaryAria")}
          />
          <Input
            allowClear
            prefix={<SearchOutlined />}
            placeholder={t("instances.searchPlaceholder")}
            aria-label={t("instances.searchPlaceholder")}
            data-search-input
            style={{ width: controlWidth.md }}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
          />
        </FilterBar>
      )}
      {body}
      {!trueEmpty && (
        <LoadMore
          hasNextPage={hasNextPage}
          loading={isFetchingNextPage}
          isError={isFetchNextPageError}
          loadedCount={rows.length}
          onLoadMore={() => void fetchNextPage()}
        />
      )}
      {renewTarget && (
        <RenewModal key={renewTarget.uuid} instance={renewTarget} open onClose={() => setRenewTarget(null)} />
      )}
    </PageContainer>
  );
}
