/** Logs: operation records (who did what) and runtime logs (what the platform's processes wrote). */

import { PageContainer } from "@superdl/ui/components";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Card, Tabs } from "antd";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import { HelpLink } from "../../components/HelpLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";
import { type LogsSearch, type LogTab, logsValidateSearch } from "./-logsModel";
import { OperationsActions, OperationsTab } from "./-OperationsTab";
import { RuntimeLogsTab } from "./-RuntimeLogsTab";

export const Route = createFileRoute("/_app/logs")({
  validateSearch: logsValidateSearch,
  component: LogsPage,
});

function LogsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: "/logs" });
  const search = Route.useSearch();
  const role = useAdminRole();
  const canReadRuntime = canWriteOps(role) || role === "readonly";
  const tab: LogTab = search.tab === "runtime" && canReadRuntime ? "runtime" : "operations";
  const [asOf, setAsOf] = useState(() => Date.now());
  const onSearch = useCallback(
    (patch: Partial<LogsSearch>) => {
      setAsOf(Date.now());
      void navigate({ to: "/logs", replace: true, search: (prev) => ({ ...prev, ...patch }) });
    },
    [navigate],
  );
  const items = [
    {
      key: "operations",
      label: t("logs.tabOperations"),
      children: <OperationsTab search={search} onSearch={onSearch} />,
    },
    ...(canReadRuntime
      ? [
          {
            key: "runtime",
            label: t("logs.tabRuntime"),
            children: <RuntimeLogsTab search={search} onSearch={onSearch} asOf={asOf} />,
          },
        ]
      : []),
  ];
  return (
    <PageContainer
      title={t("menu.logs")}
      freshness={
        tab === "runtime" ? { updatedAt: asOf, intervalMs: false, onRefresh: () => setAsOf(Date.now()) } : undefined
      }
    >
      <Card>
        <Tabs
          activeKey={tab}
          destroyOnHidden
          items={items}
          tabBarExtraContent={
            tab === "runtime" ? (
              <HelpLink topic="logs.runtime">{t("logs.helpRuntime")}</HelpLink>
            ) : (
              <OperationsActions search={search} />
            )
          }
          onChange={(key) =>
            void navigate({
              to: "/logs",
              replace: true,
              search: { tab: key === "runtime" ? "runtime" : undefined },
            })
          }
        />
      </Card>
    </PageContainer>
  );
}
