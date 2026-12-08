/** Order summary of the create / deploy forms: a sticky panel beside the form on wide screens, a bottom bar with the price and the primary button on narrow ones. */

import { fontSize, fontWeight, layout, shadow, space, useFormat, useThemeColors, zIndex } from "@superdl/ui";
import { moneyOr } from "@superdl/ui/components";
import { Button, Card, Grid, theme, Typography } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

const PANEL_WIDTH = 320;

/** Side panel from the xl breakpoint, bottom bar below it. */
function useSidePanel(): boolean {
  return Grid.useBreakpoint().xl ?? false;
}

export interface OrderRow {
  label: string;
  value: ReactNode;
}

export function OrderSummary({
  title,
  mode,
  price,
  priceNote,
  rows = [],
  balance,
  balanceReady = true,
  notices = [],
  action,
  footer,
}: {
  /** What is ordered ("RTX4090 · 24G × 2"). */
  title: ReactNode;
  /** Billing mode and term. */
  mode: ReactNode;
  /** The amount in large type: hourly price, or the amount due for a period. */
  price: ReactNode;
  /** One line under the amount. */
  priceNote?: ReactNode;
  rows?: OrderRow[];
  /** Omitted when signed out; null while loading. */
  balance?: string | null;
  /** false renders "—" instead of a made-up amount. */
  balanceReady?: boolean;
  /** Failure alerts and the list of missing fields; falsy entries are skipped. */
  notices?: ReactNode[];
  /** Primary button; `block` asks for a full-width one. */
  action: (block: boolean) => ReactNode;
  footer?: ReactNode;
}) {
  const { token } = theme.useToken();
  const { t } = useTranslation();
  const { formatMoney } = useFormat();
  const colors = useThemeColors();
  const side = useSidePanel();
  const priceNode = (
    <div
      style={{
        fontSize: side ? fontSize.kpi : fontSize.pageTitle,
        fontWeight: fontWeight.semibold,
        color: colors.primary,
        fontVariantNumeric: "tabular-nums",
        lineHeight: 1.25,
      }}
    >
      {price}
    </div>
  );

  const shown = notices.filter(Boolean);
  const noticeBlock =
    shown.length > 0 ? <div style={{ display: "flex", flexDirection: "column", gap: space.sm }}>{shown}</div> : null;

  if (!side) {
    return (
      <div
        role="region"
        aria-label={t("create.orderSummary")}
        style={{
          position: "sticky",
          bottom: 0,
          zIndex: zIndex.stickyBar,
          background: token.colorBgContainer,
          borderTop: `1px solid ${token.colorBorderSecondary}`,
          boxShadow: colors.mode === "dark" ? shadow.dark.upMd : shadow.light.upMd,
          borderRadius: `${token.borderRadiusLG}px ${token.borderRadiusLG}px 0 0`,
          padding: `${space.md}px ${space.lg}px`,
          display: "flex",
          flexDirection: "column",
          gap: space.sm,
        }}
      >
        {noticeBlock}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: space.md }}>
          <div style={{ minWidth: 0 }}>
            {priceNode}
            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
              {title} · {mode}
            </Typography.Text>
          </div>
          <div style={{ flexShrink: 0 }}>{action(false)}</div>
        </div>
      </div>
    );
  }

  return (
    <Card
      role="region"
      aria-label={t("create.orderSummary")}
      styles={{ body: { display: "flex", flexDirection: "column", gap: space.md } }}
    >
      <div>
        <Typography.Text strong style={{ fontSize: fontSize.sectionTitle, display: "block" }}>
          {title}
        </Typography.Text>
        <Typography.Text type="secondary">{mode}</Typography.Text>
      </div>
      <div>
        {priceNode}
        {priceNote && (
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {priceNote}
          </Typography.Text>
        )}
      </div>
      {rows.map((r) => (
        <SummaryRow key={r.label} label={r.label} value={r.value} />
      ))}
      {balance !== undefined && (
        <div style={{ borderTop: `1px solid ${token.colorBorderSecondary}`, paddingTop: space.md }}>
          <SummaryRow
            label={t("common.balance")}
            value={moneyOr(formatMoney(balance ?? "0.00"), balanceReady && balance !== null)}
          />
        </div>
      )}
      {noticeBlock}
      {action(true)}
      {footer && <div style={{ textAlign: "center" }}>{footer}</div>}
    </Card>
  );
}

function SummaryRow({ label, value }: OrderRow) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: space.md }}>
      <Typography.Text type="secondary">{label}</Typography.Text>
      <span style={{ fontVariantNumeric: "tabular-nums", textAlign: "right" }}>{value}</span>
    </div>
  );
}

/** What still blocks the order, each entry scrolling to its row. */
export function MissingList({ items }: { items: { key: string; label: ReactNode; onClick: () => void }[] }) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  return (
    <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: `0 ${space.sm}px` }}>
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        {t("create.missing")}
      </Typography.Text>
      {items.map((i) => (
        <Button
          key={i.key}
          type="link"
          size="small"
          onClick={i.onClick}
          style={{
            paddingInline: 0,
            height: "auto",
            fontSize: fontSize.caption,
            whiteSpace: "normal",
            textAlign: "start",
          }}
        >
          {i.label}
        </Button>
      ))}
    </div>
  );
}

/** Form on the left and the summary panel on the right from xl; stacked below it, the summary bar last. */
export function OrderLayout({ form, summary }: { form: ReactNode; summary: ReactNode }) {
  const side = useSidePanel();
  if (!side) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: space.lg, width: "100%" }}>
        {form}
        {summary}
      </div>
    );
  }
  return (
    <div style={{ display: "flex", alignItems: "flex-start", gap: space.xl, width: "100%" }}>
      <div style={{ flex: "1 1 0", minWidth: 0 }}>{form}</div>
      <aside
        style={{
          flex: `0 0 ${PANEL_WIDTH}px`,
          width: PANEL_WIDTH,
          minWidth: 0,
          position: "sticky",
          top: layout.scrollMarginTop,
        }}
      >
        {summary}
      </aside>
    </div>
  );
}
