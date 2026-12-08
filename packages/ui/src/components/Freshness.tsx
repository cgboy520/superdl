/** Data freshness (shared by both consoles): updated at · auto-refresh every N s · pause / refresh. Page headers use it via PageHeader.freshness, local panels directly.
 *  Inside FreshnessCompact it is one refresh button whose tooltip carries the "updated" text. */

import { PauseCircleOutlined, PlayCircleOutlined, ReloadOutlined } from "@ant-design/icons";
import { Button, Space, Tooltip, Typography } from "antd";
import { createContext, useContext, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { formatDateTime } from "../format";
import { useNow } from "../hooks/useNow";
import { fontSize, space } from "../tokens";

export interface FreshnessProps {
  /** react-query dataUpdatedAt (0 = no data yet) */
  updatedAt: number;
  /** Auto-refresh period (ms); false = the page does not poll, only "updated at" and manual refresh */
  intervalMs: number | false;
  paused?: boolean;
  onTogglePause?: () => void;
  onRefresh?: () => void;
  refreshing?: boolean;
}

const CompactContext = createContext(false);

/** Set at the root of the user console: every Freshness below renders in its compact form. */
export function FreshnessCompact({ children }: { children: ReactNode }) {
  return <CompactContext.Provider value>{children}</CompactContext.Provider>;
}

export function useFreshnessCompact(): boolean {
  return useContext(CompactContext);
}

export function Freshness({ updatedAt, intervalMs, paused, onTogglePause, onRefresh, refreshing }: FreshnessProps) {
  const { t } = useTranslation("shared");
  const compact = useFreshnessCompact();
  const now = useNow(1_000);
  const seconds = updatedAt > 0 ? Math.max(0, Math.round((now - updatedAt) / 1000)) : null;
  const updatedText =
    seconds === null
      ? t("freshness.noData")
      : seconds < 60
        ? t("freshness.updatedSecondsAgo", { count: seconds })
        : t("freshness.updatedAt", { time: formatDateTime(new Date(updatedAt).toISOString()) });
  if (compact) {
    if (!onRefresh) return null;
    return (
      <Tooltip title={updatedText}>
        <Button
          aria-label={t("freshness.refresh")}
          icon={<ReloadOutlined />}
          loading={refreshing}
          onClick={onRefresh}
        />
      </Tooltip>
    );
  }
  return (
    <Space size={space.sm} wrap style={{ fontSize: fontSize.caption }}>
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        {updatedText}
      </Typography.Text>
      {intervalMs !== false && (
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {paused ? t("freshness.paused") : t("freshness.autoRefresh", { seconds: Math.round(intervalMs / 1000) })}
        </Typography.Text>
      )}
      {intervalMs !== false && onTogglePause && (
        <Tooltip title={paused ? t("freshness.resume") : t("freshness.pause")}>
          <Button
            type="text"
            size="small"
            aria-label={paused ? t("freshness.resume") : t("freshness.pause")}
            icon={paused ? <PlayCircleOutlined /> : <PauseCircleOutlined />}
            onClick={onTogglePause}
          />
        </Tooltip>
      )}
      {onRefresh && (
        <Tooltip title={t("freshness.refresh")}>
          <Button
            type="text"
            size="small"
            aria-label={t("freshness.refresh")}
            icon={<ReloadOutlined />}
            loading={refreshing}
            onClick={onRefresh}
          />
        </Tooltip>
      )}
    </Space>
  );
}
