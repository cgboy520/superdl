/** Private-network gateways of every user and organization in one table, optionally narrowed to a user (?user_id=) or an organization (?org=); the only action is delete, with an optional note. Secrets are never returned by the API. */

import { formatDateTime, netgwStateMap, POLL, space, useAutoRefresh } from "@superdl/ui";
import {
  EmptyState,
  KeyValue,
  type KeyValueItem,
  Mono,
  PageContainer,
  StatusTag,
  TableErrorEmpty,
} from "@superdl/ui/components";
import { createFileRoute, Link } from "@tanstack/react-router";
import { Card, Space, Table, Tag, Typography } from "antd";
import type { TableColumnsType } from "antd";
import { useTranslation } from "react-i18next";

import { type AdminGatewayOut, useAdminDeleteGateway, useAdminGateways } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { TenantLink } from "../../components/TenantLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";

export interface NetgwSearch {
  user_id?: number;
  org?: string;
}

export function netgwValidateSearch(search: Record<string, unknown>): NetgwSearch {
  const out: NetgwSearch = {};
  const uid = Number(search.user_id);
  if (Number.isInteger(uid) && uid > 0) out.user_id = uid;
  if (typeof search.org === "string" && /^[0-9a-f]{32}$/.test(search.org)) out.org = search.org;
  return out;
}

export const Route = createFileRoute("/_app/netgw")({
  validateSearch: netgwValidateSearch,
  component: NetgwPage,
});

function peerOf(g: AdminGatewayOut): string {
  const tn = g.tunnel;
  switch (tn.protocol) {
    case "wireguard":
      return tn.endpoint;
    case "ipsec":
      return tn.peer;
    case "openvpn":
      return tn.remotes.join(", ");
    case "openconnect":
      return tn.server;
  }
}

function NetgwPage() {
  const { t } = useTranslation(["admin", "shared"]);
  const { user_id: userId, org: orgUuid } = Route.useSearch();
  const writable = canWriteOps(useAdminRole());
  const auto = useAutoRefresh(POLL.steady);
  const q = useAdminGateways({ userId, orgUuid }, { refetchInterval: auto.refetchInterval });
  const del = useAdminDeleteGateway();

  const columns: TableColumnsType<AdminGatewayOut> = [
    {
      title: t("netgw.colGateway"),
      width: 200,
      render: (_, g) => (
        <Space orientation="vertical" size={0}>
          <span>{g.name}</span>
          <Typography.Text type="secondary">
            <Mono truncate={8}>{g.uuid}</Mono>
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: t("netgw.colOwner"),
      width: 190,
      render: (_, g) =>
        g.scope === "org" && g.org_uuid ? (
          <Space orientation="vertical" size={0}>
            <Link to="/users" search={{ tab: "orgs", org: g.org_uuid }}>
              {g.org_name}
            </Link>
            <Typography.Text type="secondary">
              {t("netgw.createdBy")} <TenantLink id={g.user_id} />
            </Typography.Text>
          </Space>
        ) : (
          <TenantLink id={g.user_id} />
        ),
    },
    { title: t("netgw.colProtocol"), width: 110, render: (_, g) => t(`netgw.protocol.${g.protocol}`) },
    {
      title: t("netgw.colState"),
      width: 120,
      render: (_, g) => <StatusTag map={netgwStateMap} value={g.state} variant="badge" />,
    },
    { title: t("netgw.colPeer"), render: (_, g) => <Mono>{peerOf(g)}</Mono> },
    { title: t("netgw.colRemote"), render: (_, g) => <Mono>{g.remote_cidrs.join(", ")}</Mono> },
    { title: t("netgw.colCreated"), dataIndex: "created_at", width: 190, render: formatDateTime },
    {
      title: t("netgw.colActions"),
      width: 90,
      render: (_, g) => (
        <ActionButton
          label={t("netgw.delete")}
          title={t("netgw.deleteTitle")}
          mode="note"
          danger
          target={`${g.name} · ${g.uuid.slice(0, 8)}`}
          consequence={t("netgw.deleteConsequence")}
          disabledReason={
            !writable ? t("common.opsOnly") : g.state === "deleting" ? t("netgw.alreadyDeleting") : undefined
          }
          onSubmit={async (reason) => {
            await del.mutateAsync({ uuid: g.uuid, data: { reason } });
            void q.refetch();
          }}
        />
      ),
    },
  ];

  /** Detail row: whole-subnet access, port forwards of a personal gateway, last check time. */
  const details = (g: AdminGatewayOut): KeyValueItem[] => [
    {
      label: t("netgw.l3"),
      value: g.l3 ? (
        <Space size={space.sm}>
          <Mono>{g.l3.cidr}</Mono>
          <Typography.Text type="secondary">
            {t("netgw.l3Summary", { mode: g.l3.nat ? "NAT" : t("netgw.l3Routed"), n: g.l3.attachments.length })}
          </Typography.Text>
        </Space>
      ) : null,
    },
    ...(g.scope === "org" ? [] : [{ label: t("netgw.forwards"), value: g.forwards.length }]),
    { label: t("netgw.checked"), value: g.checked_at ? formatDateTime(g.checked_at) : null },
  ];

  return (
    <PageContainer
      width="full"
      title={t("menu.netgw")}
      tags={
        userId || orgUuid ? (
          <Tag closable={false}>
            <Link to="/netgw" search={{}}>
              {userId
                ? t("netgw.userFilter", { id: userId })
                : t("netgw.orgFilter", { uuid: (orgUuid ?? "").slice(0, 8) })}
            </Link>
          </Tag>
        ) : undefined
      }
      freshness={{
        updatedAt: q.dataUpdatedAt,
        intervalMs: auto.intervalMs,
        paused: auto.paused,
        onTogglePause: auto.toggle,
        onRefresh: () => void q.refetch(),
        refreshing: q.isRefetching,
      }}
    >
      <Card>
        {q.isError ? (
          <TableErrorEmpty isError onRetry={() => void q.refetch()} />
        ) : (q.data ?? []).length === 0 && !q.isLoading ? (
          <EmptyState description={t("netgw.empty")} />
        ) : (
          <Table<AdminGatewayOut>
            rowKey="uuid"
            loading={q.isLoading}
            pagination={false}
            scroll={{ x: 1100 }}
            dataSource={q.data ?? []}
            columns={columns}
            expandable={{ expandedRowRender: (g) => <KeyValue items={details(g)} labelWidth={96} /> }}
          />
        )}
      </Card>
    </PageContainer>
  );
}
