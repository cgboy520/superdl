/** GPU price wall: one card per model with a row per spec (type, VRAM, configuration, hourly price) and the rent entry. */

import type { SkuMarketOut } from "@superdl/api-client";
import { compareAmounts, fontSize, fontWeight, layout, POLL, space, useFormat } from "@superdl/ui";
import { Link } from "@tanstack/react-router";
import { Button, Card, Skeleton, theme, Typography } from "antd";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useSkus } from "../../api/queries";
import { GpuTypeTag } from "../../components/common";
import { useSkuConfig } from "../../components/skuTable";
import { LandingSection } from "./LandingSection";

interface ModelCard {
  model: string;
  rows: SkuMarketOut[];
  minPrice: string;
}

const inStock = (s: SkuMarketOut) => (s.available_count ?? 0) > 0;

/** Group GPU specs by model; specs that read the same (type, VRAM, compute share) collapse to the cheapest one in stock. Cards sort by their lowest price. */
function groupByModel(skus: readonly SkuMarketOut[]): ModelCard[] {
  const byModel = new Map<string, Map<string, SkuMarketOut>>();
  for (const sku of skus) {
    if (sku.tier === "cpu") continue;
    const rows = byModel.get(sku.display_model) ?? new Map<string, SkuMarketOut>();
    const key = `${sku.tier}/${String(sku.vram_gb)}/${String(sku.gpu_cores_pct)}`;
    const cur = rows.get(key);
    const better =
      cur === undefined ||
      (inStock(sku) && !inStock(cur)) ||
      (inStock(sku) === inStock(cur) && compareAmounts(sku.price_hourly, cur.price_hourly) < 0);
    if (better) rows.set(key, sku);
    byModel.set(sku.display_model, rows);
  }
  const cards: ModelCard[] = [];
  for (const [model, specs] of byModel) {
    const rows = [...specs.values()].sort((a, b) => compareAmounts(b.price_hourly, a.price_hourly));
    const cheapest = rows[rows.length - 1];
    if (cheapest) cards.push({ model, rows, minPrice: cheapest.price_hourly });
  }
  return cards.sort((a, b) => compareAmounts(a.minPrice, b.minPrice));
}

function SpecRow({ sku }: { sku: SkuMarketOut }) {
  const { t } = useTranslation();
  const { formatHourlyPrice } = useFormat();
  const { token } = theme.useToken();
  const config = useSkuConfig();
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: space.md,
        flexWrap: "wrap",
        padding: `${space.md}px 0`,
        borderTop: `1px solid ${token.colorBorderSecondary}`,
      }}
    >
      <div style={{ flex: "1 1 180px", minWidth: 0, display: "flex", flexDirection: "column", gap: 2 }}>
        <div style={{ display: "flex", alignItems: "center", gap: space.sm, flexWrap: "wrap" }}>
          <Typography.Text strong>{t("sku.vram", { vram: sku.vram_gb })}</Typography.Text>
          <GpuTypeTag tier={sku.tier} />
        </div>
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {config(sku)}
        </Typography.Text>
      </div>
      <div
        style={{
          flex: "0 0 auto",
          fontSize: fontSize.sectionTitle,
          fontWeight: fontWeight.semibold,
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {formatHourlyPrice(sku.price_hourly)}
      </div>
      {inStock(sku) ? (
        <Link
          to="/market/create/$skuId"
          params={{ skuId: String(sku.id) }}
          className="focus-ring"
          style={{ flex: "0 0 auto", borderRadius: 6 }}
        >
          <Button type="primary" tabIndex={-1}>
            {t("market.rent")}
          </Button>
        </Link>
      ) : (
        <Button disabled style={{ flex: "0 0 auto" }}>
          {t("market.soldOut")}
        </Button>
      )}
    </div>
  );
}

export function PricingSection() {
  const { t } = useTranslation();
  const { data: skus, isLoading, isError } = useSkus({ refetchInterval: POLL.publicBoard });
  const cards = useMemo(() => groupByModel(skus ?? []), [skus]);

  return (
    <LandingSection id="pricing" title={t("landing.pricing.title")}>
      {isError ? (
        <div style={{ textAlign: "center", padding: space.xxl }}>
          <Link to="/market">
            <Button type="primary" size="large" tabIndex={-1}>
              {t("landing.pricing.fallbackCta")}
            </Button>
          </Link>
        </div>
      ) : (
        <>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(min(400px, 100%), 1fr))",
              gap: layout.cardGap,
            }}
          >
            {isLoading &&
              [0, 1, 2].map((i) => (
                <Card key={i}>
                  <Skeleton active paragraph={{ rows: 3 }} />
                </Card>
              ))}
            {cards.map((card) => (
              <Card
                key={card.model}
                title={<span style={{ fontSize: fontSize.sectionTitle }}>{card.model}</span>}
                styles={{ body: { paddingBlock: 0 } }}
              >
                {card.rows.map((sku) => (
                  <SpecRow key={sku.id} sku={sku} />
                ))}
              </Card>
            ))}
          </div>
          <div style={{ textAlign: "center", marginTop: space.xl }}>
            <Link to="/market">{t("landing.pricing.moreLink")}</Link>
          </div>
        </>
      )}
    </LandingSection>
  );
}
