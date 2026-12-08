/** Nodes page: status summary and filters, the six-column list, nodes being added, and the ?node= detail drawer. */

import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Alert, Button, Card, Input, Select, Table, theme } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  controlWidth,
  isNodeStatus,
  isTier,
  layout,
  nodeStatusMap,
  POLL,
  space,
  tierMap,
  TIERS,
  useAutoRefresh,
  useUrlCommittedInput,
  useUrlFilters,
  type NodeStatus,
  type Tier,
} from "@superdl/ui";
import {
  EmptyState,
  FilterBar,
  GatedButton,
  Mono,
  PageContainer,
  StatusSummaryBar,
  TableErrorEmpty,
  type StatusSummaryItem,
} from "@superdl/ui/components";

import { adminKeys, type NodeRow, isApiError, useCordonNode, useDecommissionNode, useNodes } from "../../api";
import { canWriteOps, useAdminRole } from "../../stores/auth";
import { AddNodeModal } from "./-AddNodeModal";
import { EnrollmentsCard } from "./-EnrollmentsCard";
import { NodeActions, type NodeActionHandlers, NodeStatusCell } from "./-NodeActions";
import { NodeDrawer, NodeTypeTag } from "./-NodeDrawer";
import { gpuText, rentedOf, tierOf } from "./-nodeFacts";
import { SwitchTypeModal } from "./-SwitchTypeModal";

interface NodesSearch {
  node?: string;
  q?: string;
  tier?: Tier;
  status?: NodeStatus;
}

const FILTER_KEYS = ["q", "tier", "status"] as const;
/** Statuses always shown as summary chips; Missing joins them only when a node is in it. */
const SUMMARY_STATUSES: readonly NodeStatus[] = ["Ready", "NotReady", "Cordoned"];
const ALL = "all";

export const Route = createFileRoute("/_app/nodes")({
  validateSearch: (search: Record<string, unknown>): NodesSearch => ({
    node: typeof search.node === "string" && search.node ? search.node : undefined,
    q: typeof search.q === "string" && search.q.trim() ? search.q : undefined,
    tier: isTier(search.tier) ? search.tier : undefined,
    status: isNodeStatus(search.status) ? search.status : undefined,
  }),
  component: NodesPage,
});

/** Links, buttons and inputs inside a row handle their own clicks; the rest of the row opens the drawer. */
function fromInteractive(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest("a, button, input, label") !== null;
}

function RentedCell({ node }: { node: NodeRow }) {
  const { t } = useTranslation();
  const rented = rentedOf(node);
  if (!rented) return "—";
  return rented.unit === "slice"
    ? t("nodes.rentedSlices", { used: rented.used, total: rented.total })
    : `${rented.used} / ${rented.total}`;
}

function NodesPage() {
  const { t } = useTranslation(["admin", "shared"]);
  const { token } = theme.useToken();
  const writable = canWriteOps(useAdminRole());
  const qc = useQueryClient();
  const navigate = useNavigate({ from: "/nodes" });
  const autoRefresh = useAutoRefresh(POLL.steady);
  const { data, dataUpdatedAt, isLoading, isError, isRefetching, error, refetch } = useNodes({
    refetchInterval: autoRefresh.refetchInterval,
  });
  const nodes: NodeRow[] = useMemo(() => data ?? [], [data]);
  const { node: nodeParam, q: urlQ, tier, status } = Route.useSearch();
  const [addOpen, setAddOpen] = useState(false);
  const [switching, setSwitching] = useState<NodeRow | undefined>();

  const setUrl = useCallback(
    (patch: Partial<NodesSearch>) =>
      void navigate({ to: "/nodes", replace: true, search: (prev) => ({ ...prev, ...patch }) }),
    [navigate],
  );
  const commitQ = useCallback((next: string | undefined) => setUrl({ q: next }), [setUrl]);
  const { value: kwInput, setValue: setKwInput } = useUrlCommittedInput(urlQ, commitQ);
  const filters = useUrlFilters({ search: { q: urlQ, tier, status }, keys: FILTER_KEYS, commit: setUrl });

  const kw = urlQ?.trim().toLowerCase();
  const filteredNodes = useMemo(
    () =>
      nodes.filter(
        (n) =>
          (!kw || n.name.toLowerCase().includes(kw)) &&
          (!tier || tierOf(n) === tier) &&
          (!status || n.status === status),
      ),
    [nodes, kw, tier, status],
  );
  const summary = useMemo((): StatusSummaryItem[] => {
    const count = (s: NodeStatus) => nodes.filter((n) => n.status === s).length;
    const shown =
      count("Missing") > 0 || status === "Missing" ? [...SUMMARY_STATUSES, "Missing" as const] : SUMMARY_STATUSES;
    return [
      { key: ALL, label: t("nodes.all"), count: nodes.length },
      ...shown.map((s) => ({
        key: s,
        label: t(nodeStatusMap[s].labelKey),
        count: count(s),
        tone: s === "NotReady" && count(s) > 0 ? ("error" as const) : undefined,
      })),
    ];
  }, [nodes, status, t]);
  const tierOptions = useMemo(() => {
    const present = TIERS.filter((x) => nodes.some((n) => tierOf(n) === x));
    return present.map((x) => ({ value: x, label: t(tierMap[x].labelKey) }));
  }, [nodes, t]);

  const node = nodeParam === undefined ? undefined : nodes.find((n) => n.name === nodeParam);
  const deepLinkMissing = nodeParam !== undefined && data !== undefined && node === undefined;
  const openNode = useCallback((name: string) => setUrl({ node: name }), [setUrl]);
  const closeNode = useCallback(() => setUrl({ node: undefined }), [setUrl]);
  useEffect(() => {
    if (!nodeParam || nodes.length === 0) return;
    document.querySelector(`[data-row-key="${CSS.escape(nodeParam)}"]`)?.scrollIntoView({ block: "center" });
  }, [nodeParam, nodes.length]);

  // node changes are applied a few seconds after they are accepted: reload now and once more shortly after
  const lateRefresh = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (lateRefresh.current) clearTimeout(lateRefresh.current);
    },
    [],
  );
  const refreshNodes = useCallback(() => {
    void qc.invalidateQueries({ queryKey: adminKeys.nodes });
    void qc.invalidateQueries({ queryKey: adminKeys.enrollments });
    if (lateRefresh.current) clearTimeout(lateRefresh.current);
    lateRefresh.current = setTimeout(() => void qc.invalidateQueries({ queryKey: adminKeys.nodes }), 3_000);
  }, [qc]);
  const cordon = useCordonNode();
  const remove = useDecommissionNode();
  const handlers: NodeActionHandlers = {
    onCordon: async (n, on) => {
      await cordon.mutateAsync({ nodeName: n.name, on });
      refreshNodes();
    },
    onSwitchType: setSwitching,
    onRemove: async (n, force) => {
      await remove.mutateAsync({ nodeName: n.name, force });
      if (n.name === nodeParam) closeNode();
      refreshNodes();
    },
  };

  return (
    <PageContainer
      width="full"
      title={t("menu.nodes")}
      freshness={{
        updatedAt: dataUpdatedAt,
        intervalMs: autoRefresh.intervalMs,
        paused: autoRefresh.paused,
        onTogglePause: autoRefresh.toggle,
        onRefresh: () => void refetch(),
        refreshing: isRefetching,
      }}
      extra={
        <GatedButton
          type="primary"
          reason={writable ? undefined : t("common.opsOnly")}
          onClick={() => setAddOpen(true)}
        >
          {t("nodes.addNode")}
        </GatedButton>
      }
    >
      {deepLinkMissing && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: space.lg }}
          title={t("nodes.deepLinkMissing", { name: nodeParam })}
        />
      )}
      <EnrollmentsCard writable={writable} />
      <Card>
        <FilterBar hasFilter={filters.hasFilter} onClear={filters.clear}>
          <StatusSummaryBar
            ariaLabel={t("nodes.colStatus")}
            items={summary}
            value={status ?? ALL}
            onChange={(key) => setUrl({ status: isNodeStatus(key) ? key : undefined })}
          />
          <Input.Search
            allowClear
            placeholder={t("nodes.searchPlaceholder")}
            style={{ width: controlWidth.md }}
            value={kwInput}
            onChange={(e) => setKwInput(e.target.value)}
            onSearch={(v) => commitQ(v.trim() || undefined)}
          />
          {(tierOptions.length > 1 || tier) && (
            <Select
              allowClear
              placeholder={t("nodes.allTypes")}
              style={{ width: controlWidth.sm }}
              value={tier}
              onChange={(v: Tier | undefined) => setUrl({ tier: v })}
              options={tierOptions}
            />
          )}
        </FilterBar>
        <Table<NodeRow>
          sticky={{ offsetHeader: layout.topBarHeight }}
          rowKey="name"
          loading={isLoading}
          locale={{
            emptyText: isError ? (
              <TableErrorEmpty
                isError
                isForbidden={isApiError(error) && error.status === 403}
                onRetry={() => void refetch()}
              />
            ) : filters.hasFilter ? (
              <EmptyState
                scene="search"
                compact
                description={t("nodes.noMatch")}
                secondaryAction={
                  <Button size="small" onClick={filters.clear}>
                    {t("filter.clear", { ns: "shared" })}
                  </Button>
                }
              />
            ) : (
              <EmptyState scene="list" compact />
            ),
          }}
          dataSource={filteredNodes}
          pagination={
            filteredNodes.length > 200 ? { pageSize: 100, showSizeChanger: false, hideOnSinglePage: true } : false
          }
          onRow={(r) => ({
            onClick: (e) => {
              if (!fromInteractive(e.target)) openNode(r.name);
            },
            tabIndex: 0,
            onKeyDown: (e) => {
              if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) {
                e.preventDefault();
                openNode(r.name);
              }
            },
            style: {
              cursor: "pointer",
              ...(r.name === nodeParam
                ? { background: token.colorPrimaryBg, boxShadow: `inset 0 0 0 1px ${token.colorPrimary}` }
                : {}),
            },
          })}
          columns={[
            {
              title: t("nodes.colNode"),
              dataIndex: "name",
              sorter: (a, b) => a.name.localeCompare(b.name),
              render: (v: string) => <Mono>{v}</Mono>,
            },
            { title: t("nodes.colStatus"), width: 200, render: (_, r) => <NodeStatusCell node={r} /> },
            { title: t("nodes.colType"), width: 110, render: (_, r) => <NodeTypeTag node={r} /> },
            { title: t("nodes.colGpu"), render: (_, r) => gpuText(r) ?? "—" },
            {
              title: t("nodes.colRented"),
              width: 130,
              sorter: (a, b) => (rentedOf(a)?.used ?? -1) - (rentedOf(b)?.used ?? -1),
              render: (_, r) => <RentedCell node={r} />,
            },
            {
              title: t("nodes.colActions"),
              width: 220,
              render: (_, r) => <NodeActions node={r} writable={writable} {...handlers} />,
            },
          ]}
        />
      </Card>
      <AddNodeModal open={addOpen} onClose={() => setAddOpen(false)} />
      <SwitchTypeModal node={switching} onClose={() => setSwitching(undefined)} onDone={refreshNodes} />
      <NodeDrawer node={node} onClose={closeNode} writable={writable} {...handlers} />
    </PageContainer>
  );
}
