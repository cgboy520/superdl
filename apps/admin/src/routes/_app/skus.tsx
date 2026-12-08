/** Specs and pricing: the spec list with type / status / search filters in the URL, the create / edit drawer, list and delist. */

import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { App, Badge, Button, Card, Input, Select, Table, Typography } from "antd";
import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  controlWidth,
  isTier,
  layout,
  tierMap,
  TIERS,
  type Tier,
  useApiErrorText,
  useFormat,
  useUrlCommittedInput,
  useUrlFilters,
} from "@superdl/ui";
import {
  EmptyState,
  FilterBar,
  GatedButton,
  PageContainer,
  RowActions,
  StatusTag,
  TableErrorEmpty,
  useConfirm,
} from "@superdl/ui/components";

import { type SkuAdminOut, isApiError, useAdminSkus, useUpdateSku } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { useSkuName } from "../../lib/skuName";
import { useAdminRole } from "../../stores/auth";
import { SkuDrawerForm } from "./-SkuDrawerForm";

export type SaleStatus = "on" | "off";

export interface SkusSearch {
  tier?: Tier;
  status?: SaleStatus;
  /** Substring of the spec name or card model, case-insensitive */
  q?: string;
}

/** All filters apply client-side (specs are fetched whole); values outside the allow-list and blanks are stripped. */
export function skusValidateSearch(search: Record<string, unknown>): SkusSearch {
  const out: SkusSearch = {};
  if (isTier(search.tier)) out.tier = search.tier;
  if (search.status === "on" || search.status === "off") out.status = search.status;
  if (typeof search.q === "string" && search.q.trim()) out.q = search.q;
  return out;
}

export const Route = createFileRoute("/_app/skus")({
  validateSearch: skusValidateSearch,
  component: SkusPage,
});

const saleStatus = (spec: SkuAdminOut): SaleStatus => (spec.status === "on" ? "on" : "off");

function SkusPage() {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const { formatHourlyPrice } = useFormat();
  const { message } = App.useApp();
  const confirm = useConfirm();
  const skuName = useSkuName();
  /** Spec create / update (repricing and listing included) is admin only on the backend. */
  const gate = useAdminRole() === "admin" ? undefined : t("common.adminOnly");
  const { data: skus, dataUpdatedAt, isLoading, isError, isRefetching, error, refetch } = useAdminSkus();
  const [editing, setEditing] = useState<SkuAdminOut | "new" | null>(null);
  const navigate = useNavigate({ from: "/skus" });
  const { tier, status, q } = Route.useSearch();
  const setUrl = useCallback(
    (patch: Partial<SkusSearch>) =>
      void navigate({ to: "/skus", replace: true, search: (prev) => ({ ...prev, ...patch }) }),
    [navigate],
  );
  const commitQ = useCallback((next: string | undefined) => setUrl({ q: next }), [setUrl]);
  const { value: qInput, setValue: setQInput } = useUrlCommittedInput(q, commitQ);
  const filters = useUrlFilters({ search: { tier, status, q }, keys: ["tier", "status", "q"], commit: setUrl });

  const tierOptions = useMemo(() => TIERS.filter((v) => (skus ?? []).some((s) => s.tier === v)), [skus]);
  const statusOptions = useMemo(
    () => (["on", "off"] as const).filter((v) => (skus ?? []).some((s) => saleStatus(s) === v)),
    [skus],
  );
  const rows = useMemo(() => {
    const needle = q?.trim().toLowerCase();
    return (skus ?? []).filter((r) => {
      if (tier && r.tier !== tier) return false;
      if (status && saleStatus(r) !== status) return false;
      if (needle && !`${skuName(r)} ${r.gpu_model}`.toLowerCase().includes(needle)) return false;
      return true;
    });
  }, [skus, tier, status, q, skuName]);

  const update = useUpdateSku();
  /** Lists or delists; a listing the backend refuses for lack of an online node can be repeated with force. */
  const setSale = async (spec: SkuAdminOut, on: boolean, force = false): Promise<void> => {
    const action = on ? t("skus.list") : t("skus.delist");
    try {
      await update.mutateAsync({ skuId: spec.id, data: { status: on ? "on" : "off" }, force });
      message.success(t("common.actionDone", { action }));
      void refetch();
    } catch (e) {
      const forceable =
        on && !force && isApiError(e) && e.code === "SKU_NOT_SELLABLE" && e.message_key !== "catalog.modelUnrecognized";
      if (!forceable) {
        message.error(errText(e, t("common.actionFailed", { action })));
        return;
      }
      confirm({
        title: t("skus.listAnywayTitle", { name: skuName(spec) }),
        consequences: [errText(e, t("common.actionFailed", { action }))],
        okText: t("skus.listAnyway"),
        onOk: () => setSale(spec, true, true),
      });
    }
  };

  const statusLabel = (v: SaleStatus) => (v === "on" ? t("skus.onSale") : t("skus.offSale"));

  return (
    <PageContainer
      width="full"
      title={t("menu.skus")}
      freshness={{
        updatedAt: dataUpdatedAt,
        intervalMs: false,
        onRefresh: () => void refetch(),
        refreshing: isRefetching,
      }}
      extra={
        <GatedButton type="primary" reason={gate} onClick={() => setEditing("new")}>
          {t("skus.new")}
        </GatedButton>
      }
    >
      <Card>
        <FilterBar
          hasFilter={filters.hasFilter}
          onClear={filters.clear}
          count={rows.length}
          extra={<HelpLink topic="skus.share">{t("skus.helpShare")}</HelpLink>}
        >
          {(tierOptions.length > 1 || tier) && (
            <Select
              allowClear
              placeholder={t("skus.type")}
              style={{ width: controlWidth.sm }}
              value={tier}
              onChange={(v: Tier | undefined) => setUrl({ tier: v })}
              options={tierOptions.map((v) => ({ value: v, label: t(tierMap[v].labelKey) }))}
            />
          )}
          {(statusOptions.length > 1 || status) && (
            <Select
              allowClear
              placeholder={t("skus.colStatus")}
              style={{ width: controlWidth.sm }}
              value={status}
              onChange={(v: SaleStatus | undefined) => setUrl({ status: v })}
              options={statusOptions.map((v) => ({ value: v, label: statusLabel(v) }))}
            />
          )}
          <Input.Search
            allowClear
            placeholder={t("skus.search")}
            style={{ width: controlWidth.md }}
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
            onSearch={(v) => commitQ(v.trim() || undefined)}
          />
        </FilterBar>
        <Table<SkuAdminOut>
          scroll={{ x: 880 }}
          sticky={{ offsetHeader: layout.topBarHeight }}
          rowKey="id"
          loading={isLoading}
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
          pagination={false}
          columns={[
            {
              title: t("skus.colSpec"),
              render: (_, r) => (r.tier === "cpu" ? t(tierMap.cpu.labelKey) : r.display_model || r.gpu_model),
            },
            { title: t("skus.type"), width: 110, render: (_, r) => <StatusTag map={tierMap} value={r.tier} /> },
            {
              title: t("skus.config"),
              render: (_, r) => {
                const shape = t("skus.cfg", { vcpu: r.vcpu, mem: r.mem_gb, disk: r.disk_gb });
                return r.tier === "shared" ? `${t("skus.cfgShare", { vram: r.vram_gb })} · ${shape}` : shape;
              },
            },
            {
              title: t("skus.colRented"),
              width: 110,
              render: (_, r) => {
                const text = `${r.sold_units ?? 0} / ${r.capacity_units ?? 0}`;
                return r.status === "on" && !r.capacity_units ? (
                  <Typography.Text type="danger">{text}</Typography.Text>
                ) : (
                  text
                );
              },
            },
            {
              title: t("skus.price"),
              dataIndex: "price_hourly",
              width: 130,
              render: (v: string) => formatHourlyPrice(v),
            },
            {
              title: t("skus.colStatus"),
              width: 110,
              render: (_, r) => (
                <Badge status={r.status === "on" ? "success" : "default"} text={statusLabel(saleStatus(r))} />
              ),
            },
            {
              title: t("skus.colActions"),
              fixed: "right",
              width: 130,
              render: (_, r) => (
                <RowActions
                  primary={
                    <GatedButton size="small" reason={gate} onClick={() => setEditing(r)}>
                      {t("skus.edit")}
                    </GatedButton>
                  }
                  more={[
                    r.status === "on"
                      ? { key: "delist", label: t("skus.delist"), reason: gate, onClick: () => void setSale(r, false) }
                      : { key: "list", label: t("skus.list"), reason: gate, onClick: () => void setSale(r, true) },
                  ]}
                />
              ),
            },
          ]}
        />
        <SkuDrawerForm
          editing={editing}
          onClose={() => setEditing(null)}
          onSaved={(sku, list) => {
            void refetch();
            if (list) void setSale(sku, true);
          }}
        />
      </Card>
    </PageContainer>
  );
}
