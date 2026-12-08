/** Recent changes: state transitions of checks, newest first. */

import { fontSize, formatDateTime, healthStateMap, metaOf, space } from "@superdl/ui";
import { LoadMore } from "@superdl/ui/components";
import { Card, Timeline, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { type HealthTransition, useHealthHistory } from "../../api";
import { useOps } from "../../lib/ops";

type LooseT = (key: string) => string;

export function StatusHistory() {
  const { t } = useTranslation(["admin", "shared"]);
  const ops = useOps();
  const historyQ = useHealthHistory(undefined, { limit: 10 });
  const rows: HealthTransition[] = historyQ.data?.pages.flatMap((p) => p.items) ?? [];
  const stateLabel = (state: string) => {
    const meta = metaOf(healthStateMap, state);
    return meta ? (t as unknown as LooseT)(meta.labelKey) : state;
  };
  return (
    <Card size="small" title={t("status.history")} loading={historyQ.isLoading}>
      {rows.length === 0 ? (
        <Typography.Text type="secondary">{t("status.historyEmpty")}</Typography.Text>
      ) : (
        <Timeline
          style={{ marginTop: space.sm }}
          items={rows.map((row) => ({
            key: row.id,
            color: metaOf(healthStateMap, row.to_state)?.color,
            content: (
              <div style={{ display: "flex", gap: space.md, flexWrap: "wrap", alignItems: "baseline" }}>
                <Typography.Text type="secondary" style={{ fontSize: fontSize.caption, minWidth: 132 }}>
                  {formatDateTime(row.at)}
                </Typography.Text>
                <Typography.Text strong>{ops.check(row.check_key)}</Typography.Text>
                <Typography.Text>
                  {row.from_state
                    ? t("status.transition", { from: stateLabel(row.from_state), to: stateLabel(row.to_state) })
                    : stateLabel(row.to_state)}
                </Typography.Text>
                {row.cause && <Typography.Text type="secondary">{ops.cause(row.cause)}</Typography.Text>}
              </div>
            ),
          }))}
        />
      )}
      <LoadMore
        hasNextPage={historyQ.hasNextPage}
        loading={historyQ.isFetchingNextPage}
        isError={historyQ.isFetchNextPageError}
        onLoadMore={() => void historyQ.fetchNextPage()}
      />
    </Card>
  );
}
