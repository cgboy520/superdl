/** Users tab: search and status filter in the URL, registration sort, user drawer (?tenant=). */

import { useQueryClient } from "@tanstack/react-query";
import { useNavigate, getRouteApi } from "@tanstack/react-router";
import { Button, Input, Select, Space, Tag, Typography } from "antd";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import {
  adminColors,
  controlWidth,
  flattenPages,
  fontSize,
  formatDateTime,
  layout,
  useFormat,
  useUrlCommittedInput,
  useUrlFilters,
} from "@superdl/ui";
import { CursorTable, EmptyState, FilterBar } from "@superdl/ui/components";

import { type TenantRow, useSiteConfig, useTenants } from "../../api";
import { type DrawerTab, TenantDrawer, tenantHandle } from "./-TenantDrawer";

const routeApi = getRouteApi("/_app/users");

export function TenantsTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const navigate = useNavigate({ from: "/users" });
  const qc = useQueryClient();
  const kycOn = useSiteConfig().data?.kyc_form != null;
  const urlQ = routeApi.useSearch({ select: (s) => s.q });
  const statusFilter = routeApi.useSearch({ select: (s) => s.tstatus });
  const order = routeApi.useSearch({ select: (s) => s.order });
  const urlTenant = routeApi.useSearch({ select: (s) => s.tenant });
  const dtab = routeApi.useSearch({ select: (s) => s.dtab });
  const commitFilters = useCallback(
    (patch: { q?: string; tstatus?: "active" | "frozen" }) =>
      void navigate({ to: "/users", replace: true, search: (prev) => ({ ...prev, ...patch }) }),
    [navigate],
  );
  const commitQ = useCallback((next: string | undefined) => commitFilters({ q: next }), [commitFilters]);
  const { value: input, setValue: setInput } = useUrlCommittedInput(urlQ, commitQ);
  const filters = useUrlFilters({
    search: { q: urlQ, tstatus: statusFilter },
    keys: ["q", "tstatus"],
    commit: commitFilters,
  });
  const openDrawer = (row: TenantRow | null) =>
    void navigate({
      to: "/users",
      replace: true,
      search: (prev) => ({ ...prev, tenant: row?.id, dtab: row ? prev.dtab : undefined }),
    });
  const onDrawerTabChange = (key: DrawerTab) =>
    void navigate({
      to: "/users",
      replace: true,
      search: (prev) => ({ ...prev, dtab: key === "profile" ? undefined : key }),
    });
  const tenantsQ = useTenants({
    ...(urlQ ? { q: urlQ } : {}),
    ...(statusFilter ? { status: statusFilter } : {}),
    ...(order ? { order } : {}),
  });
  const tenants = flattenPages(tenantsQ.data);
  const opened = urlTenant != null ? (tenants.find((r) => r.id === urlTenant) ?? null) : null;
  const refresh = () => void qc.invalidateQueries({ queryKey: tenantsQ.queryKey });

  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        count={tenantsQ.data?.pages[0]?.total ?? undefined}
      >
        <Input.Search
          allowClear
          placeholder={t("tenants.search")}
          style={{ width: controlWidth.lg }}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onSearch={(v) => {
            setInput(v);
            commitFilters({ q: v || undefined });
          }}
        />
        <Select
          allowClear
          placeholder={t("common.statusFilter")}
          style={{ width: controlWidth.sm }}
          value={statusFilter}
          onChange={(v: "active" | "frozen" | undefined) => commitFilters({ tstatus: v })}
          options={[
            { value: "active", label: t("tenants.active") },
            { value: "frozen", label: t("tenants.frozen") },
          ]}
        />
      </FilterBar>
      <CursorTable<TenantRow>
        query={tenantsQ}
        rows={tenants}
        emptyNode={
          <EmptyState
            scene={filters.hasFilter ? "search" : "list"}
            compact
            description={filters.hasFilter ? undefined : t("tenants.empty")}
            secondaryAction={
              filters.hasFilter ? (
                <Button size="small" onClick={filters.clear}>
                  {t("filter.clear", { ns: "shared" })}
                </Button>
              ) : undefined
            }
          />
        }
        scroll={{ x: 960 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        onRow={(r) => ({ style: { cursor: "pointer" }, onClick: () => openDrawer(r) })}
        onChange={(_p, _f, sorter) => {
          const s = Array.isArray(sorter) ? sorter[0] : sorter;
          if (s?.columnKey !== "created_at") return;
          void navigate({
            to: "/users",
            replace: true,
            search: (prev) => ({ ...prev, order: s.order === "ascend" ? ("asc" as const) : undefined }),
          });
        }}
        columns={[
          {
            title: t("tenants.colUser"),
            fixed: "left",
            width: 200,
            render: (_, r) => (
              <Space orientation="vertical" size={0}>
                <span>{tenantHandle(r)}</span>
                <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                  #{r.id}
                </Typography.Text>
              </Space>
            ),
          },
          {
            title: t("tenants.colStatus"),
            dataIndex: "status",
            width: 100,
            render: (v: string) =>
              v === "active" ? (
                <Tag color="green">{t("tenants.active")}</Tag>
              ) : (
                <Tag color="red">{t("tenants.frozen")}</Tag>
              ),
          },
          ...(kycOn
            ? [
                {
                  title: t("tenants.colKyc"),
                  render: (_: unknown, r: TenantRow) =>
                    r.kyc_status === "verified" ? (
                      t("tenants.kyc.listVerified", {
                        method:
                          r.kyc_provider === "manual" ? t("tenants.kyc.methodManual") : t("tenants.kyc.methodProvider"),
                      })
                    ) : (
                      <Typography.Text type="secondary">{t("tenants.kyc.unverified")}</Typography.Text>
                    ),
                },
              ]
            : []),
          {
            title: t("tenants.colBalance"),
            dataIndex: "balance",
            align: "right",
            render: (v: string) => (
              <span style={{ color: Number(v) < 0 ? adminColors.negative : undefined }}>{formatMoney(v)}</span>
            ),
          },
          {
            title: t("tenants.colTotalConsumed"),
            dataIndex: "total_consumed",
            align: "right",
            render: (v: string) => formatMoney(v),
          },
          { title: t("tenants.colInstances"), dataIndex: "instances", width: 80, align: "right" },
          {
            title: t("tenants.colCreatedAt"),
            dataIndex: "created_at",
            key: "created_at",
            sorter: true,
            sortOrder: order === "asc" ? "ascend" : "descend",
            render: formatDateTime,
          },
          {
            title: t("tenants.colActions"),
            fixed: "right",
            width: 90,
            render: (_, r) => (
              <Button
                size="small"
                onClick={(e) => {
                  e.stopPropagation();
                  openDrawer(r);
                }}
              >
                {t("common.details")}
              </Button>
            ),
          },
        ]}
      />
      <TenantDrawer
        tenant={opened}
        dtab={dtab}
        onTabChange={onDrawerTabChange}
        onClose={() => openDrawer(null)}
        onChanged={refresh}
      />
    </>
  );
}
