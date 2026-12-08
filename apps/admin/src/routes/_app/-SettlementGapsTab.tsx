/** Missed billing periods: filters (kind / unhandled only, in the URL ?g_kind= / ?g_open=), settle again (one or the selection) and mark handled with a note. */

import { controlWidth, flattenPages, formatDateTime, layout, space, useUrlFilters } from "@superdl/ui";
import { CursorTable, EmptyState, FilterBar, RowActions } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Select, Space, Switch, Tag, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { AdminSettlementGapOut } from "@superdl/api-client";

import { useReplaySettlementGap, useResolveSettlementGap, useSettlementGaps } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { BulkBar, runBulk } from "../../components/BulkBar";
import { HelpLink } from "../../components/HelpLink";
import { canWriteFinance, useAdminRole } from "../../stores/auth";
import { GAP_KINDS, type GapKind, useFinanceFilters } from "./-financeFilters";

const REASON_LABEL_KEY = {
  catchup_truncated: "finance.gapReasonCatchupTruncated",
  dead_letter: "finance.gapReasonDeadLetter",
  watermark_missing: "finance.gapReasonWatermarkMissing",
  grace_overlap: "finance.gapReasonGraceOverlap",
} as const;
type GapReason = keyof typeof REASON_LABEL_KEY;

const KIND_LABEL_KEY = {
  hourly: "finance.gapKindHourly",
  daily_disk: "finance.gapKindDailyDisk",
} as const satisfies Record<GapKind, string>;

/** Reasons the API refuses to settle again. */
const NO_REPLAY: readonly string[] = ["grace_overlap"];

export function SettlementGapsTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const kindText = (v: string): string => (v in KIND_LABEL_KEY ? t(KIND_LABEL_KEY[v as GapKind]) : v);
  const reasonText = (v: string): string => (v in REASON_LABEL_KEY ? t(REASON_LABEL_KEY[v as GapReason]) : v);
  const { message } = App.useApp();
  const qc = useQueryClient();
  const role = useAdminRole();
  const writable = canWriteFinance(role);
  const gate = writable ? undefined : t("finance.financeOnly");

  const { search, setFilters } = useFinanceFilters();
  const kind = search.g_kind;
  const openOnly = search.g_open !== "0";
  const filters = useUrlFilters({
    search: { g_kind: kind, g_open: search.g_open },
    keys: ["g_kind", "g_open"],
    commit: setFilters,
  });
  const gapsQ = useSettlementGaps({ ...(kind ? { kind } : {}), unresolved: openOnly });
  const { data, queryKey } = gapsQ;
  const refresh = () => void qc.invalidateQueries({ queryKey });

  const replay = useReplaySettlementGap();
  const resolve = useResolveSettlementGap();

  const items = flattenPages(data);
  const total = data?.pages[0]?.total ?? undefined;
  const [selected, setSelected] = useState<number[]>([]);
  const [bulkPending, setBulkPending] = useState(false);
  const replaySelected = async () => {
    setBulkPending(true);
    try {
      const { ok, failed } = await runBulk(selected, (id) => replay.mutateAsync({ gapId: id }));
      setSelected([]);
      refresh();
      if (failed > 0) message.warning(t("bulk.partial", { ok, failed }));
      else message.success(t("bulk.done", { count: ok }));
    } finally {
      setBulkPending(false);
    }
  };

  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        count={total}
        extra={<HelpLink topic="finance.gap">{t("finance.gapHelp")}</HelpLink>}
      >
        <Select
          allowClear
          placeholder={t("finance.colKind")}
          style={{ width: controlWidth.sm }}
          value={kind}
          onChange={(v: GapKind | undefined) => setFilters({ g_kind: v })}
          options={GAP_KINDS.map((k) => ({ value: k, label: t(KIND_LABEL_KEY[k]) }))}
        />
        <Space size={space.sm}>
          <Switch checked={openOnly} onChange={(on) => setFilters({ g_open: on ? undefined : "0" })} />
          <Typography.Text type="secondary">{t("finance.gapOpenOnly")}</Typography.Text>
        </Space>
      </FilterBar>
      <BulkBar count={selected.length} onClear={() => setSelected([])}>
        <Button type="primary" size="small" loading={bulkPending} onClick={() => void replaySelected()}>
          {t("finance.gapReplaySelected", { count: selected.length })}
        </Button>
      </BulkBar>
      <CursorTable<AdminSettlementGapOut>
        query={gapsQ}
        rows={items}
        emptyNode={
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
        }
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        rowSelection={
          writable
            ? {
                selectedRowKeys: selected,
                onChange: (keys) => setSelected(keys.map(Number)),
                getCheckboxProps: (row) => ({
                  disabled: row.resolved_at != null || NO_REPLAY.includes(row.reason),
                }),
              }
            : undefined
        }
        columns={[
          { title: t("finance.colPeriod"), dataIndex: "window_start", render: formatDateTime },
          { title: t("finance.colKind"), dataIndex: "kind", render: kindText },
          {
            title: t("finance.gapObject"),
            dataIndex: "object_id",
            width: 120,
            render: (v: number) => (v === 0 ? <Tag>{t("finance.gapWhole")}</Tag> : `#${v}`),
          },
          { title: t("finance.colReason"), dataIndex: "reason", render: reasonText },
          { title: t("finance.colFoundAt"), dataIndex: "created_at", render: formatDateTime },
          {
            title: t("finance.gapHandledAt"),
            dataIndex: "resolved_at",
            render: (v: string | null) => (v ? formatDateTime(v) : "-"),
          },
          {
            title: t("finance.colAction"),
            key: "actions",
            width: 210,
            render: (_, row) =>
              row.resolved_at ? null : (
                <RowActions
                  primary={
                    <ActionButton
                      label={t("finance.gapReplay")}
                      title={t("finance.gapReplay")}
                      disabledReason={gate ?? (NO_REPLAY.includes(row.reason) ? t("finance.gapNoReplay") : undefined)}
                      onSubmit={async () => {
                        await replay.mutateAsync({ gapId: row.id });
                        refresh();
                      }}
                    />
                  }
                  secondary={
                    <ActionButton
                      label={t("finance.gapResolve")}
                      title={t("finance.gapResolve")}
                      mode="reason"
                      fieldLabel={t("finance.gapNote")}
                      target={`${formatDateTime(row.window_start)} · ${kindText(row.kind)}`}
                      disabledReason={gate}
                      onSubmit={async (note) => {
                        await resolve.mutateAsync({ gapId: row.id, data: { note: note ?? "" } });
                        refresh();
                        return t("finance.gapResolved");
                      }}
                    />
                  }
                />
              ),
          },
        ]}
      />
    </>
  );
}
