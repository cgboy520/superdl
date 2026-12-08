/** Online service list: URL filters, cursor pagination and transitional polling; a table from md up, cards below. */

import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import type { ServiceOut } from "@superdl/api-client";
import {
  controlWidth,
  fontSize,
  isServiceStatus,
  layout,
  localToday,
  metaOf,
  POLL,
  SERVICE_FILTER_STATUSES,
  serviceStatusMap,
  space,
} from "@superdl/ui";
import {
  CopyButton,
  EmptyState,
  FilterBar,
  LoadMore,
  Mono,
  PageContainer,
  TableErrorEmpty,
} from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Button, Card, Grid, Input, Select, Skeleton, Space, Table, Typography } from "antd";
import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useDailySummary, useServicePages, useTransientServiceRefresh } from "../api/queries";
import { BillingCell } from "../components/BillingCell";
import { ServiceStatusBadge } from "../components/common";
import { ServiceActions } from "../components/services/ServiceActions";
import { useSpecLine } from "../components/services/useSpecLine";
import { HelpLink } from "../features/help/HelpLink";
import { requireAuth } from "../lib/guard";
import { useCursorList } from "../lib/useCursorList";

export interface ServicesSearch {
  q?: string;
  status?: string;
}

/** List state in the URL; invalid values fall back to defaults (deleted is not a filter option). */
export function servicesValidateSearch(search: Record<string, unknown>): ServicesSearch {
  const out: ServicesSearch = {};
  if (typeof search.q === "string" && search.q.trim()) out.q = search.q;
  if (isServiceStatus(search.status) && search.status !== "released") out.status = search.status;
  return out;
}

export const Route = createFileRoute("/_console/services")({
  beforeLoad: requireAuth,
  validateSearch: servicesValidateSearch,
  component: ServicesPage,
});

function hostOf(url: string): string {
  return url.replace(/^https?:\/\//, "");
}

function ServiceName({ service }: { service: ServiceOut }) {
  const { t } = useTranslation();
  return (
    <Space orientation="vertical" size={0}>
      <Link to="/services/$slug" params={{ slug: service.slug }}>
        {service.name}
      </Link>
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        <Mono>{service.slug}</Mono> · {t("services.revisionTag", { no: service.revision })}
      </Typography.Text>
    </Space>
  );
}

function ServiceEndpoint({ service }: { service: ServiceOut }) {
  const { t } = useTranslation();
  return (
    <Space orientation="vertical" size={0} style={{ minWidth: 0 }}>
      <Space size={space.sm} style={{ minWidth: 0 }}>
        <Typography.Text code style={{ overflowWrap: "anywhere" }}>
          {hostOf(service.url)}
        </Typography.Text>
        <CopyButton text={service.url} ariaLabel={t("services.copyEndpoint")} />
      </Space>
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        {service.require_api_key ? t("services.authRequired") : t("services.authPublic")}
      </Typography.Text>
    </Space>
  );
}

function ServicesPage() {
  const { t } = useTranslation(["web", "shared"]);
  const navigate = useNavigate();
  const screens = Grid.useBreakpoint();
  const specLine = useSpecLine();
  const { q, status } = Route.useSearch();
  const commitQ = useCallback(
    (next: string | undefined) => void navigate({ to: "/services", search: { q: next, status }, replace: true }),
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
    usePages: (name) => useServicePages({ status, name }),
    keyOf: (s: ServiceOut) => s.slug,
  });
  const { date, tzOffsetMinutes } = localToday();
  const { data: daily } = useDailySummary(date, tzOffsetMinutes, { refetchInterval: POLL.daily });
  const todayByInstance = useMemo(
    () => new Map((daily?.items ?? []).map((it) => [it.instance_id, it.total_amount])),
    [daily],
  );
  useTransientServiceRefresh(rows);

  const setSearch = (patch: ServicesSearch) =>
    void navigate({
      to: "/services",
      search: (prev: ServicesSearch) => {
        const merged = { ...prev, ...patch };
        return { q: merged.q || undefined, status: merged.status || undefined };
      },
      replace: true,
    });

  const hasFilter = Boolean(status) || keyword.trim() !== "";
  const filtered = hasFilter || Boolean(q);
  const clearFilters = () => {
    setKeyword("");
    setSearch({ status: undefined });
  };
  const count = isLoading || isError || hasNextPage ? undefined : rows.length;
  const instanceOf = (r: ServiceOut) => r.current_instance ?? r.rollout_instance;
  const specOf = (r: ServiceOut) => {
    const inst = instanceOf(r);
    return inst ? specLine(inst) : "—";
  };
  const statusOf = (r: ServiceOut) => (
    <ServiceStatusBadge status={r.status} frozenDeadline={r.current_instance?.frozen_deadline} />
  );
  const billingOf = (r: ServiceOut) => (
    <BillingCell instance={instanceOf(r)} todayByInstance={todayByInstance} dailyReady={daily != null} />
  );

  const emptyText = isError ? (
    <TableErrorEmpty isError onRetry={() => void refetch()} />
  ) : isLoading ? (
    <Skeleton active title={false} paragraph={{ rows: 3 }} />
  ) : filtered ? (
    <EmptyState
      scene="search"
      secondaryAction={
        <Button size="small" onClick={clearFilters}>
          {t("shared:filter.clear")}
        </Button>
      }
    />
  ) : (
    <EmptyState
      scene="list"
      description={t("services.emptyTitle")}
      action={
        <Link to="/services/new">
          <Button type="primary">{t("services.deploy")}</Button>
        </Link>
      }
    />
  );

  return (
    <PageContainer
      title={t("services.title")}
      extra={
        <>
          <Button
            icon={<ReloadOutlined />}
            aria-label={t("instances.refreshList")}
            loading={isRefetching}
            onClick={() => void refetch()}
          />
          <HelpLink topic="services">{t("services.help")}</HelpLink>
          <Link to="/services/new">
            <Button type="primary">{t("services.deploy")}</Button>
          </Link>
        </>
      }
    >
      <FilterBar hasFilter={hasFilter} onClear={clearFilters} count={count}>
        <Select
          allowClear
          style={{ width: controlWidth.sm }}
          placeholder={t("services.statusFilter")}
          aria-label={t("services.statusFilter")}
          value={status ?? null}
          onChange={(v: string | null) => setSearch({ status: v ?? undefined })}
          options={SERVICE_FILTER_STATUSES.map((s) => {
            const meta = metaOf(serviceStatusMap, s);
            return { value: s, label: meta ? t(meta.labelKey) : s };
          })}
        />
        <Input
          allowClear
          prefix={<SearchOutlined />}
          placeholder={t("services.searchPlaceholder")}
          aria-label={t("services.searchPlaceholder")}
          data-search-input
          style={{ width: controlWidth.md }}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
      </FilterBar>
      {screens.md ? (
        <Table<ServiceOut>
          rowKey="slug"
          loading={isLoading}
          dataSource={rows}
          pagination={false}
          scroll={{ x: "max-content" }}
          sticky={{ offsetHeader: layout.topBarHeight }}
          locale={{ emptyText }}
          columns={[
            { title: t("services.colName"), fixed: "left", render: (_, r) => <ServiceName service={r} /> },
            { title: t("services.colStatus"), render: (_, r) => statusOf(r) },
            { title: t("services.colEndpoint"), render: (_, r) => <ServiceEndpoint service={r} /> },
            { title: t("services.colSpec"), render: (_, r) => specOf(r) },
            { title: t("services.colBilling"), render: (_, r) => billingOf(r) },
            { title: t("services.colActions"), fixed: "right", render: (_, r) => <ServiceActions service={r} /> },
          ]}
        />
      ) : rows.length === 0 ? (
        <Card>{emptyText}</Card>
      ) : (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          {rows.map((r) => (
            <Card key={r.slug} size="small" data-row-key={r.slug}>
              <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: space.sm, flexWrap: "wrap" }}>
                  <ServiceName service={r} />
                  {statusOf(r)}
                </div>
                <ServiceEndpoint service={r} />
                <div style={{ display: "flex", justifyContent: "space-between", gap: space.sm, flexWrap: "wrap" }}>
                  <span>{specOf(r)}</span>
                  {billingOf(r)}
                </div>
                <ServiceActions service={r} />
              </Space>
            </Card>
          ))}
        </Space>
      )}
      <LoadMore
        hasNextPage={hasNextPage}
        loading={isFetchingNextPage}
        isError={isFetchNextPageError}
        loadedCount={rows.length}
        onLoadMore={() => void fetchNextPage()}
      />
    </PageContainer>
  );
}
