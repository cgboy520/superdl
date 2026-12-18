/** Overview: is the platform fine, what is waiting for a person, today's numbers, how the cards are used. */

import {
  fontSize,
  healthStateMap,
  POLL,
  severityMap,
  space,
  tierMap,
  tierSeriesColors,
  useAutoRefresh,
  useFormat,
} from "@superdl/ui";
import {
  DataErrorAlert,
  EmptyState,
  KpiGrid,
  PageContainer,
  StatCard,
  StatusTag,
  TriageBar,
  type TriageItem,
} from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { Link, createFileRoute } from "@tanstack/react-router";
import { Card, Col, Progress, Row, Space, Typography } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import {
  type HealthJourney,
  type TierOverview,
  useAlertGroups,
  useAlertSummary,
  useHealth,
  useInvoices,
  useOutboxSummary,
  useOverview,
  useRefunds,
  useRevenueReport,
  useTicketPendingCount,
} from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { PanelChart } from "../../components/PanelChart";
import { type AppLink, links } from "../../lib/links";
import { useOps } from "../../lib/ops";
import { canReadInvoices, canWriteFinance, canWriteOps, useAdminRole } from "../../stores/auth";
import { CheckGo } from "./-StatusChecks";
import { checkAction, journeyHeadline, listedChecks, needsLook, sortByState } from "./-statusModel";

export const Route = createFileRoute("/_app/")({ component: Overview });

/** Alert groups listed on the overview. */
const RECENT_ALERTS = 5;

/** One journey that needs a person: state, name, the headline cause and where to handle it. */
function JourneyLine({ journey }: { journey: HealthJourney }) {
  const { t } = useTranslation();
  const ops = useOps();
  const { cause, more } = journeyHeadline(journey);
  const causeText = cause ? ops.cause(cause) : "";
  const worst = listedChecks(journey.checks ?? [])[0];
  return (
    <div style={{ display: "flex", alignItems: "baseline", gap: space.md, flexWrap: "wrap" }}>
      <span style={{ minWidth: 88 }}>
        <StatusTag map={healthStateMap} value={journey.state} variant="text" icon />
      </span>
      <Typography.Text strong style={{ minWidth: 104 }}>
        {ops.label("journey", journey.key)}
      </Typography.Text>
      <Typography.Text style={{ flex: 1, minWidth: 200 }}>
        {more > 0 ? t("status.headlineMore", { cause: causeText, count: more }) : causeText}
      </Typography.Text>
      <CheckGo action={worst ? checkAction(worst.target) : null} />
    </div>
  );
}

function HealthCard() {
  const { t } = useTranslation();
  const ops = useOps();
  const healthQ = useHealth();
  const health = healthQ.data;
  const journeys = sortByState(health?.journeys ?? []);
  const attention = journeys.filter((j) => needsLook(j.state));
  const rest = journeys.filter((j) => !needsLook(j.state));
  const count = health?.attention ?? 0;
  return (
    <Card
      size="small"
      loading={healthQ.isLoading}
      title={
        <Space size={space.sm}>
          {health && <StatusTag map={healthStateMap} value={health.state} variant="text" icon />}
          <span>{count > 0 ? t("overview.healthAttention", { count }) : t("overview.health")}</span>
        </Space>
      }
      extra={<Link to="/status">{`${t("common.viewAll")} →`}</Link>}
    >
      {healthQ.isError ? (
        <DataErrorAlert onRetry={() => void healthQ.refetch()} />
      ) : (
        <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
          {health?.stale && <Typography.Text type="warning">{t("status.stale")}</Typography.Text>}
          {attention.map((journey) => (
            <JourneyLine key={journey.key} journey={journey} />
          ))}
          <Space size={[space.xl, space.sm]} wrap>
            {rest.map((journey) => (
              <Space key={journey.key} size={space.sm}>
                <StatusTag map={healthStateMap} value={journey.state} variant="text" icon />
                <Typography.Text>{ops.label("journey", journey.key)}</Typography.Text>
              </Space>
            ))}
          </Space>
        </Space>
      )}
    </Card>
  );
}

/** Counts waiting for a person, each with the page that handles it; a role sees only what it can read. */
function useTodo(): (TriageItem & { link: AppLink })[] {
  const { t } = useTranslation();
  const role = useAdminRole();
  const canReadOps = canWriteOps(role) || role === "readonly";
  const canReadFinance = canWriteFinance(role) || role === "readonly";
  const summaryQ = useAlertSummary();
  const ticketsQ = useTicketPendingCount();
  const refundsQ = useRefunds({ status: "pending" }, { enabled: canReadFinance });
  const invoicesQ = useInvoices({ status: "pending" }, { enabled: canReadInvoices(role) });
  const outboxQ = useOutboxSummary({ enabled: canReadOps });
  const unacked = summaryQ.data?.unacked;
  const refunds = refundsQ.data?.pages[0];
  const invoices = invoicesQ.data?.pages[0];
  const items: (TriageItem & { link: AppLink; show: boolean })[] = [
    {
      key: "alerts",
      label: t("overview.todo.alerts"),
      count: unacked ? (unacked.critical ?? 0) + (unacked.warning ?? 0) : undefined,
      severity: (unacked?.critical ?? 0) > 0 ? "critical" : "warning",
      link: links.alerts(),
      show: true,
    },
    {
      key: "tickets",
      label: t("overview.todo.tickets"),
      count: ticketsQ.data?.count,
      severity: "info",
      link: { to: "/tickets", search: { status: "pending_staff" } },
      show: true,
    },
    {
      key: "refunds",
      label: t("overview.todo.refunds"),
      count: refunds ? (refunds.total ?? refunds.items.length) : undefined,
      severity: "info",
      link: links.finance("refunds"),
      show: canReadFinance,
    },
    {
      key: "invoices",
      label: t("overview.todo.invoices"),
      count: invoices ? (invoices.total ?? invoices.items.length) : undefined,
      severity: "info",
      link: { to: "/finance", search: { tab: "invoices", i_status: "pending" } },
      show: canReadInvoices(role),
    },
    {
      key: "failed",
      label: t("overview.todo.failedTasks"),
      count: outboxQ.data ? (outboxQ.data.totals.dead ?? 0) : undefined,
      severity: "warning",
      link: links.status(),
      show: canReadOps,
    },
  ];
  return items.filter((item) => item.show);
}

/** Rented out of sellable cards of one type, with what is offline or not for sale. */
function TierUsage({ tier }: { tier: TierOverview }) {
  const { t } = useTranslation();
  const ops = useOps();
  const ready = tier.gpu_ready ?? 0;
  const used = tier.gpu_used ?? 0;
  const away = Math.max(0, (tier.gpu_total ?? 0) - ready);
  const color = tierSeriesColors[tier.tier as keyof typeof tierSeriesColors];
  return (
    <div>
      <div style={{ display: "flex", alignItems: "baseline", gap: space.md, flexWrap: "wrap" }}>
        <span style={{ minWidth: 72 }}>
          <StatusTag map={tierMap} value={tier.tier} variant="text" />
        </span>
        <Typography.Text strong>{t("overview.cards", { used, ready })}</Typography.Text>
        {away > 0 && <Typography.Text type="secondary">{t("overview.cardsAway", { count: away })}</Typography.Text>}
        {tier.blocker && <Typography.Text type="warning">{ops.cause(tier.blocker)}</Typography.Text>}
      </div>
      <Progress
        percent={ready > 0 ? Math.round((used / ready) * 100) : 0}
        showInfo={false}
        size="small"
        strokeColor={color}
        aria-label={t("overview.cards", { used, ready })}
      />
    </div>
  );
}

function RecentAlerts() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatAgo } = useFormat();
  const ops = useOps();
  const groupsQ = useAlertGroups();
  const groups = (groupsQ.data ?? []).slice(0, RECENT_ALERTS);
  const loose = t as unknown as (key: string) => string;
  return (
    <Card
      size="small"
      title={t("overview.recentAlerts")}
      loading={groupsQ.isLoading}
      extra={<Link to="/alerts">{`${t("common.viewAll")} →`}</Link>}
      style={{ height: "100%" }}
    >
      {groupsQ.isError ? (
        <DataErrorAlert onRetry={() => void groupsQ.refetch()} />
      ) : groups.length === 0 ? (
        <EmptyState scene="notification" compact description={t("shell.noAlerts")} />
      ) : (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          {groups.map((group) => (
            <div key={group.rule}>
              <Link {...links.alerts(group.rule)}>
                {ops.alertTitle(group.rule, group.rule)}
                {group.open > 1 ? ` · ${group.open}` : ""}
              </Link>
              <Typography.Text type="secondary" style={{ display: "block", fontSize: fontSize.caption }}>
                {`${loose(severityMap[group.severity as keyof typeof severityMap].labelKey)} · ${t("alerts.since", {
                  ago: formatAgo(group.first_seen_at),
                })}`}
              </Typography.Text>
            </div>
          ))}
        </Space>
      )}
    </Card>
  );
}

function Overview() {
  const { t } = useTranslation();
  const { formatMoney } = useFormat();
  const qc = useQueryClient();
  const autoRefresh = useAutoRefresh(POLL.steady);
  const overviewQ = useOverview({ refetchInterval: autoRefresh.refetchInterval });
  const revenueQ = useRevenueReport();
  const todo = useTodo();
  const overview = overviewQ.data;
  const revenue = revenueQ.data;
  const tiers = (overview?.tiers ?? []).filter((tier) => (tier.gpu_total ?? 0) > 0);
  const revenueError = revenueQ.isError ? <DataErrorAlert onRetry={() => void revenueQ.refetch()} /> : undefined;
  const overviewError = overviewQ.isError ? <DataErrorAlert onRetry={() => void overviewQ.refetch()} /> : undefined;
  const todoLink = (item: TriageItem, children: ReactNode) => {
    const link = todo.find((x) => x.key === item.key)?.link ?? links.alerts();
    return (
      <Link key={item.key} {...link} style={{ color: "inherit", textDecoration: "none" }}>
        {children}
      </Link>
    );
  };

  return (
    <PageContainer
      title={t("menu.overview")}
      extra={<HelpLink topic="overview.read">{t("overview.helpRead")}</HelpLink>}
      freshness={{
        updatedAt: overviewQ.dataUpdatedAt,
        intervalMs: autoRefresh.intervalMs,
        paused: autoRefresh.paused,
        onTogglePause: autoRefresh.toggle,
        onRefresh: () => void qc.invalidateQueries({ queryKey: ["admin"] }),
        refreshing: overviewQ.isRefetching,
      }}
    >
      <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
        <HealthCard />
        <TriageBar items={todo} renderLink={todoLink} ariaLabel={t("overview.todo.title")} />
        <KpiGrid
          items={[
            <StatCard
              key="today"
              title={t("overview.todayRevenue")}
              value={revenue ? formatMoney(revenue.today_revenue) : undefined}
              footer={revenue && t("overview.yesterday", { amount: formatMoney(revenue.yesterday_revenue) })}
              error={revenueError}
            />,
            <StatCard
              key="month"
              title={t("overview.monthRevenue")}
              value={revenue ? formatMoney(revenue.month_revenue) : undefined}
              error={revenueError}
            />,
            <StatCard
              key="signups"
              title={t("overview.todaySignups")}
              value={revenue?.today_signups}
              footer={revenue && t("overview.yesterdayCount", { count: revenue.yesterday_signups })}
              error={revenueError}
            />,
            <StatCard
              key="running"
              title={t("overview.runningInstances")}
              value={overview ? (overview.instances_by_status.running ?? 0) : undefined}
              link={(children) => (
                <Link
                  to="/instances"
                  style={{ display: "block", height: "100%", color: "inherit", textDecoration: "none" }}
                >
                  {children}
                </Link>
              )}
              error={overviewError}
            />,
          ]}
        />
        <Row gutter={[space.md, space.md]}>
          <Col xs={24} xl={16}>
            <Card
              size="small"
              title={t("overview.usage")}
              loading={overviewQ.isLoading}
              extra={<HelpLink topic="overview.usage">{t("overview.helpUsage")}</HelpLink>}
            >
              <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
                {overviewError}
                {tiers.map((tier) => (
                  <TierUsage key={tier.tier} tier={tier} />
                ))}
                <div>
                  <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                    {t("overview.util24h")}
                  </Typography.Text>
                  <PanelChart panel="gpu_util_by_tier" range="24h" height={200} bare />
                </div>
              </Space>
            </Card>
          </Col>
          <Col xs={24} xl={8}>
            <RecentAlerts />
          </Col>
        </Row>
      </Space>
    </PageContainer>
  );
}
