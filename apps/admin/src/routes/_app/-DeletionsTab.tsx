/** Deletion requests tab: status filter in the URL (?dstatus=), cooling-off end and what still blocks completion; the only action is reject. */

import { useQueryClient } from "@tanstack/react-query";
import { useNavigate, getRouteApi } from "@tanstack/react-router";
import { Button, Select, Space, Table, Typography } from "antd";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { controlWidth, deletionStatusMap, formatDateTime, layout, space, useFormat, useUrlFilters } from "@superdl/ui";
import { EmptyState, FilterBar, KeyValue, type KeyValueItem, StatusTag, TableErrorEmpty } from "@superdl/ui/components";

import { type DeletionRow, isApiError, useDeletionRequests, useRejectDeletion } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { LIST_CAPS, ListCapNote } from "../../components/ListCapNote";
import { TenantLink } from "../../components/TenantLink";
import { useAdminRole } from "../../stores/auth";

const routeApi = getRouteApi("/_app/users");

/** A count that blocks completion stands out; zero reads as plain text. */
function Blocker({ blocked, children }: { blocked: boolean; children: string | number }) {
  return <Typography.Text type={blocked ? "warning" : undefined}>{children}</Typography.Text>;
}

export function DeletionsTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const isAdmin = useAdminRole() === "admin";
  const navigate = useNavigate({ from: "/users" });
  const status = routeApi.useSearch({ select: (s) => s.dstatus });
  const commitFilters = useCallback(
    (patch: { dstatus?: string }) =>
      void navigate({ to: "/users", replace: true, search: (prev) => ({ ...prev, ...patch }) }),
    [navigate],
  );
  const filters = useUrlFilters({ search: { dstatus: status }, keys: ["dstatus"], commit: commitFilters });
  const qc = useQueryClient();
  const { data, queryKey, isLoading, isError, error, refetch } = useDeletionRequests(status ? { status } : undefined);
  const rows: DeletionRow[] = data ?? [];
  const reject = useRejectDeletion();

  const details = (r: DeletionRow): KeyValueItem[] => [
    ...(r.reason ? [{ label: t("tenants.deletion.reason"), value: r.reason }] : []),
    ...(r.note ? [{ label: t("tenants.deletion.note"), value: r.note }] : []),
    ...(r.processed_at ? [{ label: t("tenants.deletion.processedAt"), value: formatDateTime(r.processed_at) }] : []),
  ];

  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        extra={
          <Space size={space.sm}>
            <Typography.Text type="secondary">{t("tenants.deletion.autoNote")}</Typography.Text>
            <HelpLink topic="users.delete">{t("tenants.deletion.help")}</HelpLink>
          </Space>
        }
      >
        <Select
          allowClear
          placeholder={t("common.statusFilter")}
          style={{ width: controlWidth.sm }}
          value={status}
          onChange={(v: string | undefined) => commitFilters({ dstatus: v })}
          options={Object.entries(deletionStatusMap).map(([v, m]) => ({ value: v, label: t(m.labelKey) }))}
        />
      </FilterBar>
      <Table<DeletionRow>
        scroll={{ x: 960 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        loading={isLoading}
        pagination={false}
        expandable={{
          rowExpandable: (r) => details(r).length > 0,
          expandedRowRender: (r) => <KeyValue items={details(r)} labelWidth={96} />,
        }}
        locale={{
          emptyText: isError ? (
            <TableErrorEmpty
              isError
              isForbidden={isApiError(error) && error.status === 403}
              onRetry={() => void refetch()}
            />
          ) : (
            <EmptyState
              scene={filters.hasFilter ? "search" : "list"}
              compact
              secondaryAction={
                filters.hasFilter ? (
                  <Button size="small" onClick={filters.clear}>
                    {t("filter.clear", { ns: "shared" })}
                  </Button>
                ) : undefined
              }
            />
          ),
        }}
        dataSource={rows}
        columns={[
          {
            title: t("tenants.deletion.colUser"),
            width: 220,
            render: (_, r) => (
              <Space size={space.sm}>
                <TenantLink id={r.user_id} />
                <span>{r.email_masked ?? r.phone_masked ?? "-"}</span>
              </Space>
            ),
          },
          {
            title: t("tenants.deletion.colStatus"),
            dataIndex: "status",
            width: 110,
            render: (v: string) => <StatusTag map={deletionStatusMap} value={v} variant="badge" />,
          },
          { title: t("tenants.deletion.colRequestedAt"), dataIndex: "requested_at", render: formatDateTime },
          { title: t("tenants.deletion.colCooldownEnd"), dataIndex: "cooldown_ends_at", render: formatDateTime },
          {
            title: t("tenants.deletion.colInstances"),
            dataIndex: "instances_active",
            align: "right",
            render: (v: number) => <Blocker blocked={v > 0}>{v}</Blocker>,
          },
          {
            title: t("tenants.deletion.colDisks"),
            dataIndex: "disks_active",
            align: "right",
            render: (v: number) => <Blocker blocked={v > 0}>{v}</Blocker>,
          },
          {
            title: t("tenants.deletion.colBalance"),
            dataIndex: "balance",
            align: "right",
            render: (v: string) => <Blocker blocked={Number(v) !== 0}>{formatMoney(v)}</Blocker>,
          },
          {
            title: t("tenants.colActions"),
            width: 100,
            render: (_, r) =>
              r.status === "pending" ? (
                <ActionButton
                  label={t("tenants.deletion.reject")}
                  title={t("tenants.deletion.rejectTitle")}
                  mode="reason"
                  fieldLabel={t("tenants.deletion.rejectField")}
                  target={`#${r.user_id} · ${r.email_masked ?? r.phone_masked ?? "-"}`}
                  disabledReason={isAdmin ? undefined : t("common.adminOnly")}
                  onSubmit={async (note) => {
                    await reject.mutateAsync({ requestId: r.id, data: { note: note ?? "" } });
                    void qc.invalidateQueries({ queryKey });
                  }}
                />
              ) : null,
          },
        ]}
      />
      <ListCapNote rows={rows.length} cap={LIST_CAPS.deletions} />
    </>
  );
}
