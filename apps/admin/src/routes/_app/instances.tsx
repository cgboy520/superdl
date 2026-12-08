/** Instances: tabs for instances (-InstancesTab, drawer on ?instance=) and online services (-AdminServicesTable); filters and search live in the URL. */

import { controlWidth, instanceStatusMap, useUrlCommittedInput } from "@superdl/ui";
import { FilterBar, PageContainer } from "@superdl/ui/components";
import { useIsFetching, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Card, Checkbox, Input, Tabs, Tag } from "antd";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { adminKeys } from "../../api";
import { AdminServicesTable } from "./-AdminServicesTable";
import { InstancesTab } from "./-InstancesTab";

export interface InstancesSearch {
  tab?: "services";
  /** Instance search: name or uuid prefix */
  q?: string;
  status?: string;
  /** Exact node name */
  node?: string;
  user_id?: number;
  /** Instance uuid whose drawer is open */
  instance?: string;
  /** Service search: name or slug prefix */
  sq?: string;
  /** Services of one user */
  suser?: number;
  /** released=1: deleted services are listed too */
  released?: "1";
}

export function instancesValidateSearch(search: Record<string, unknown>): InstancesSearch {
  const str = (v: unknown) => (typeof v === "string" && v.trim() ? v : undefined);
  const id = (v: unknown) => (Number.isInteger(Number(v)) && Number(v) > 0 ? Number(v) : undefined);
  return {
    tab: search.tab === "services" ? "services" : undefined,
    q: str(search.q),
    status: typeof search.status === "string" && search.status in instanceStatusMap ? search.status : undefined,
    node: str(search.node),
    user_id: id(search.user_id),
    instance:
      typeof search.instance === "string" && /^[0-9a-f]{32}$/.test(search.instance) ? search.instance : undefined,
    sq: str(search.sq),
    suser: id(search.suser),
    released: search.released === "1" || search.released === 1 || search.released === true ? "1" : undefined,
  };
}

export const Route = createFileRoute("/_app/instances")({
  validateSearch: instancesValidateSearch,
  component: InstancesPage,
});

const INSTANCES_KEY = ["admin", "instances"];

/** Latest data time and fetch state of the two lists, and a refresh of both. */
function usePageFreshness() {
  const qc = useQueryClient();
  const fetching = useIsFetching({ queryKey: INSTANCES_KEY }) + useIsFetching({ queryKey: adminKeys.services });
  const updatedAt = Math.max(
    0,
    ...[INSTANCES_KEY, adminKeys.services].flatMap((queryKey) =>
      qc
        .getQueryCache()
        .findAll({ queryKey, type: "active" })
        .map((query) => query.state.dataUpdatedAt),
    ),
  );
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: INSTANCES_KEY });
    void qc.invalidateQueries({ queryKey: adminKeys.services });
  };
  return { updatedAt, refreshing: fetching > 0, refresh };
}

function InstancesPage() {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: "/instances" });
  const tab = Route.useSearch({ select: (s) => s.tab });
  const fresh = usePageFreshness();
  return (
    <PageContainer
      width="full"
      title={t("menu.instances")}
      freshness={{
        updatedAt: fresh.updatedAt,
        intervalMs: false,
        onRefresh: fresh.refresh,
        refreshing: fresh.refreshing,
      }}
    >
      <Card>
        <Tabs
          activeKey={tab ?? "instances"}
          onChange={(key) =>
            void navigate({
              to: "/instances",
              replace: true,
              search: (prev) => ({ ...prev, tab: key === "services" ? ("services" as const) : undefined }),
            })
          }
          items={[
            { key: "instances", label: t("instances.tabInstances"), children: <InstancesTab /> },
            { key: "services", label: t("instances.tabServices"), children: <ServicesTab /> },
          ]}
        />
      </Card>
    </PageContainer>
  );
}

/** Online services of every user: search and "include deleted" in the URL; a user filter arrives by link. */
function ServicesTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const navigate = useNavigate({ from: "/instances" });
  const sq = Route.useSearch({ select: (s) => s.sq });
  const suser = Route.useSearch({ select: (s) => s.suser });
  const released = Route.useSearch({ select: (s) => s.released });
  const setUrl = useCallback(
    (next: Pick<InstancesSearch, "sq" | "suser" | "released">) =>
      void navigate({ to: "/instances", replace: true, search: (prev) => ({ ...prev, ...next }) }),
    [navigate],
  );
  const { value: input, setValue: setInput } = useUrlCommittedInput(
    sq,
    useCallback((next: string | undefined) => setUrl({ sq: next }), [setUrl]),
  );
  const hasFilter = Boolean(sq || suser || released);
  const clearFilters = () => setUrl({ sq: undefined, suser: undefined, released: undefined });

  return (
    <>
      <FilterBar hasFilter={hasFilter} onClear={clearFilters}>
        <Input.Search
          allowClear
          placeholder={t("services.search")}
          style={{ width: controlWidth.md }}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onSearch={(v) => setUrl({ sq: v || undefined })}
        />
        <Checkbox checked={released === "1"} onChange={(e) => setUrl({ released: e.target.checked ? "1" : undefined })}>
          {t("services.includeReleased")}
        </Checkbox>
        {suser && (
          <Tag closable onClose={() => setUrl({ suser: undefined })}>
            {t("instances.userFilter", { id: suser })}
          </Tag>
        )}
      </FilterBar>
      <AdminServicesTable
        userId={suser}
        q={sq}
        includeReleased={released === "1"}
        hasFilter={hasFilter}
        onClearFilters={clearFilters}
      />
    </>
  );
}
