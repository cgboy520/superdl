/** Monitoring: the fixed chart catalogue in three groups, one time range for the page (in the URL). */

import { space } from "@superdl/ui";
import { EmptyState, PageContainer } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Card, Col, Row, Segmented, Space, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { type PanelRange, useMonitoringPanel } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { PanelChart } from "../../components/PanelChart";
import { links } from "../../lib/links";

const RANGES: readonly PanelRange[] = ["1h", "6h", "24h", "7d"];
const DEFAULT_RANGE: PanelRange = "24h";

/** Chart groups in page order. */
export const PANEL_GROUPS = [
  {
    key: "resources",
    panels: ["gpu_util_by_tier", "gpu_mem_by_tier", "gpu_temp_top", "capacity_by_tier", "nodes_ready"],
  },
  {
    key: "business",
    panels: [
      "instances_by_status",
      "instance_create_outcomes",
      "instance_create_duration_p95",
      "signups",
      "verification_sends",
    ],
  },
  {
    key: "platform",
    panels: [
      "api_request_rate",
      "api_error_ratio",
      "api_latency_p95",
      "queue_backlog",
      "queue_oldest_age",
      "ssh_port_pool",
      "settlement_lag",
    ],
  },
] as const;

/** The page's "updated" time follows this chart. */
const LEAD_PANEL = PANEL_GROUPS[0].panels[0];

export function monitoringValidateSearch(search: Record<string, unknown>): { range?: PanelRange } {
  const range = RANGES.find((r) => r === search.range);
  return { range: range && range !== DEFAULT_RANGE ? range : undefined };
}

export const Route = createFileRoute("/_app/monitoring")({
  validateSearch: monitoringValidateSearch,
  component: MonitoringPage,
});

function MonitoringPage() {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: "/monitoring" });
  const qc = useQueryClient();
  const range = Route.useSearch({ select: (s) => s.range }) ?? DEFAULT_RANGE;
  const lead = useMonitoringPanel(LEAD_PANEL, range);
  return (
    <PageContainer
      width="full"
      title={t("menu.monitoring")}
      extra={
        <Space size={space.md}>
          <HelpLink topic="monitor.read">{t("monitoring.helpRead")}</HelpLink>
          <Segmented
            value={range}
            options={RANGES.map((r) => ({ value: r, label: t(`monitoring.range.${r}`) }))}
            onChange={(next) =>
              void navigate({
                to: "/monitoring",
                replace: true,
                search: { range: next === DEFAULT_RANGE ? undefined : next },
              })
            }
          />
        </Space>
      }
      freshness={{
        updatedAt: lead.dataUpdatedAt,
        intervalMs: false,
        onRefresh: () => void qc.invalidateQueries({ queryKey: ["admin", "monitoring"] }),
        refreshing: lead.isRefetching,
      }}
    >
      {lead.data?.available === false ? (
        <Card>
          <EmptyState
            scene="list"
            description={t("monitoring.unreachable")}
            secondaryAction={<Link {...links.settings("observability")}>{`${t("status.go.settings")} →`}</Link>}
          />
        </Card>
      ) : (
        <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
          {PANEL_GROUPS.map((group) => (
            <section key={group.key}>
              <Typography.Title level={5} style={{ marginTop: 0 }}>
                {t(`monitoring.group.${group.key}`)}
              </Typography.Title>
              <Row gutter={[space.md, space.md]}>
                {group.panels.map((panel) => (
                  <Col key={panel} xs={24} lg={12} xxl={8}>
                    <PanelChart panel={panel} range={range} />
                  </Col>
                ))}
              </Row>
            </section>
          ))}
        </Space>
      )}
    </PageContainer>
  );
}
