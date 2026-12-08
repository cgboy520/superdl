/** Event timeline panel (display only): one plain sentence per event, grouped by local day, cursor pagination. `metered` marks where per-second billing starts and stops.
 *  Invalidation is the caller's job; shared by the instance and service detail pages. */

import type { InstanceEventOut } from "@superdl/api-client";
import { formatDate, space } from "@superdl/ui";
import { DataErrorAlert, LoadMore } from "@superdl/ui/components";
import { Empty, Space, Timeline, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { useEventText } from "./eventText";

const pad2 = (n: number) => String(n).padStart(2, "0");

function timeOfDay(iso: string): string {
  const d = new Date(iso);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/** Consecutive events of one local day, in the given (newest first) order. */
function groupByDay(events: InstanceEventOut[]): { day: string; events: InstanceEventOut[] }[] {
  const groups: { day: string; events: InstanceEventOut[] }[] = [];
  for (const e of events) {
    const day = formatDate(e.created_at);
    const last = groups.at(-1);
    if (last?.day === day) last.events.push(e);
    else groups.push({ day, events: [e] });
  }
  return groups;
}

export function EventsPanel({
  events,
  metered = true,
  isLoading,
  isError,
  onRetry,
  hasNextPage,
  isFetchingNextPage,
  isFetchNextPageError,
  onLoadMore,
}: {
  events: InstanceEventOut[];
  /** false for prepaid (subscription) workloads: no billing notes */
  metered?: boolean;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  isFetchNextPageError: boolean;
  onLoadMore: () => void;
}) {
  const { t } = useTranslation();
  const eventText = useEventText();
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      {isError && <DataErrorAlert onRetry={onRetry} />}
      {!isError && !isLoading && events.length === 0 && (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("instances.eventsEmpty")} />
      )}
      {groupByDay(events).map((g) => (
        <Space key={g.day} orientation="vertical" size={space.md} style={{ width: "100%" }}>
          <Typography.Text type="secondary">{g.day}</Typography.Text>
          <Timeline
            items={g.events.map((e) => ({
              key: e.id,
              color: e.to_status === "running" ? "green" : e.to_status === "failed" ? "red" : "gray",
              content: (
                <Space size={space.md} align="baseline">
                  <Typography.Text type="secondary" style={{ fontVariantNumeric: "tabular-nums" }}>
                    {timeOfDay(e.created_at)}
                  </Typography.Text>
                  <span>{eventText(e, metered)}</span>
                </Space>
              ),
            }))}
          />
        </Space>
      ))}
      <LoadMore
        hasNextPage={hasNextPage}
        loading={isFetchingNextPage}
        isError={isFetchNextPageError}
        loadedCount={events.length}
        onLoadMore={onLoadMore}
      />
    </Space>
  );
}
