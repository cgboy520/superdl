/** Market: the price list of rentable specs; the kind / type / model filters live in the URL. */

import { gpuTypeOf, POLL, space, useAutoRefresh, type GpuType } from "@superdl/ui";
import { PageContainer } from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Button } from "antd";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { useSkus } from "../api/queries";
import {
  matchesSkuFilters,
  normalizeSkuFilters,
  SkuFilterBar,
  SkuList,
  sortSkus,
  type SkuFilters,
} from "../components/skuTable";
import { HelpLink } from "../features/help/HelpLink";
import { listSearchStore } from "../stores/listSearch";

/** Market URL state; defaults (GPU, no type, no model) stay out of the URL. */
export interface MarketSearch {
  kind?: "cpu";
  type?: GpuType;
  model?: string;
}

/** Parse the market URL state, dropping invalid values and defaults. */
export function marketValidateSearch(search: Record<string, unknown>): MarketSearch {
  const out: MarketSearch = {};
  if (search.kind === "cpu") out.kind = "cpu";
  const type = typeof search.type === "string" ? gpuTypeOf(search.type) : null;
  if (type) out.type = type;
  if (typeof search.model === "string" && search.model !== "") out.model = search.model;
  return out;
}

export const Route = createFileRoute("/_console/market")({
  validateSearch: marketValidateSearch,
  component: MarketPage,
});

function searchOf(f: SkuFilters): MarketSearch {
  return {
    ...(f.kind === "cpu" ? { kind: "cpu" as const } : {}),
    ...(f.type ? { type: f.type } : {}),
    ...(f.model ? { model: f.model } : {}),
  };
}

function MarketPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const search = Route.useSearch();

  useEffect(() => {
    listSearchStore.getState().remember("/market", search);
  }, [search]);

  const auto = useAutoRefresh(POLL.steady);
  const { data, isLoading, isError, refetch, isRefetching, dataUpdatedAt } = useSkus({
    refetchInterval: auto.refetchInterval,
  });
  const skus = data ?? [];
  const filters = normalizeSkuFilters(skus, {
    kind: search.kind ?? "gpu",
    type: search.type ?? null,
    model: search.model ?? null,
  });
  const update = (f: SkuFilters) => void navigate({ to: "/market", search: searchOf(f), replace: true });
  const filtered = filters.type !== null || filters.model !== null;

  return (
    <PageContainer
      title={t("market.title")}
      extra={<HelpLink topic="billing">{t("market.billingHelp")}</HelpLink>}
      freshness={{
        updatedAt: dataUpdatedAt,
        intervalMs: auto.intervalMs,
        paused: auto.paused,
        onTogglePause: auto.toggle,
        onRefresh: () => void refetch(),
        refreshing: isRefetching,
      }}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: space.lg, width: "100%" }}>
        <SkuFilterBar skus={skus} value={filters} onChange={update} />
        <SkuList
          skus={sortSkus(skus.filter((s) => matchesSkuFilters(s, filters)))}
          kind={filters.kind}
          isLoading={isLoading}
          isError={isError}
          onRetry={() => void refetch()}
          {...(filtered ? { onClearFilters: () => update({ kind: filters.kind, type: null, model: null }) } : {})}
          action={(s) =>
            (s.available_count ?? 0) > 0 ? (
              <Link
                to="/market/create/$skuId"
                params={{ skuId: String(s.id) }}
                className="focus-ring"
                style={{ display: "inline-block", borderRadius: 6 }}
              >
                <Button type="primary" tabIndex={-1}>
                  {t("market.rent")}
                </Button>
              </Link>
            ) : (
              <Button disabled>{t("market.soldOut")}</Button>
            )
          }
        />
      </div>
    </PageContainer>
  );
}
