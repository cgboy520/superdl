/** Platform status: the verdict first, then business journeys, base components, background tasks and recent changes. */

import { healthStateMap, POLL, space, useAutoRefresh } from "@superdl/ui";
import { DataErrorAlert, PageContainer, StatusTag } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Alert, Space, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { adminKeys, useHealth } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";
import { StatusBackground } from "./-StatusBackground";
import { StatusComponentDrawer } from "./-StatusComponentDrawer";
import { StatusComponents } from "./-StatusComponents";
import { StatusHistory } from "./-StatusHistory";
import { StatusJourneys } from "./-StatusJourneys";

export function statusValidateSearch(search: Record<string, unknown>): { c?: string } {
  const c = typeof search.c === "string" && /^[a-z_]{1,40}$/.test(search.c) ? search.c : undefined;
  return { c };
}

export const Route = createFileRoute("/_app/status")({
  validateSearch: statusValidateSearch,
  component: StatusPage,
});

function StatusPage() {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: "/status" });
  const qc = useQueryClient();
  const role = useAdminRole();
  const writable = canWriteOps(role);
  const canReadOps = writable || role === "readonly";
  const openKey = Route.useSearch({ select: (s) => s.c }) ?? null;
  const autoRefresh = useAutoRefresh(POLL.steady);
  const healthQ = useHealth({ refetchInterval: autoRefresh.refetchInterval });
  const health = healthQ.data;
  const components = health?.components ?? [];
  const attention = health?.attention ?? 0;
  const setOpen = (c: string | undefined) => void navigate({ to: "/status", replace: true, search: { c } });

  return (
    <PageContainer
      title={t("menu.status")}
      tags={
        health && (
          <Space size={space.sm}>
            <StatusTag map={healthStateMap} value={health.state} variant="text" icon />
            {attention > 0 && <Typography.Text strong>{t("status.attention", { count: attention })}</Typography.Text>}
          </Space>
        )
      }
      extra={<HelpLink topic="status.read">{t("status.helpRead")}</HelpLink>}
      freshness={{
        updatedAt: health?.evaluated_at ? Date.parse(health.evaluated_at) : 0,
        intervalMs: autoRefresh.intervalMs,
        paused: autoRefresh.paused,
        onTogglePause: autoRefresh.toggle,
        onRefresh: () => {
          void qc.invalidateQueries({ queryKey: adminKeys.health });
          void qc.invalidateQueries({ queryKey: adminKeys.outbox });
          void qc.invalidateQueries({ queryKey: ["admin", "workers"] });
        },
        refreshing: healthQ.isRefetching,
      }}
    >
      <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
        {healthQ.isError && <DataErrorAlert onRetry={() => void healthQ.refetch()} />}
        {health?.stale && <Alert type="warning" showIcon title={t("status.stale")} />}
        <StatusJourneys journeys={health?.journeys ?? []} loading={healthQ.isLoading} />
        <StatusComponents components={components} loading={healthQ.isLoading} onOpen={setOpen} />
        <StatusBackground
          checks={health?.background ?? []}
          loading={healthQ.isLoading}
          canReadOps={canReadOps}
          writable={writable}
        />
        <StatusHistory />
      </Space>
      <StatusComponentDrawer
        componentKey={openKey}
        check={components.find((check) => check.key === `component.${openKey ?? ""}`)}
        canReadOps={canReadOps}
        onClose={() => setOpen(undefined)}
      />
    </PageContainer>
  );
}
