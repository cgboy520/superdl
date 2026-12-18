/** Purchase orders (prepaid subscription and public IP periods): filters (user / order no / kind / day, in the URL), CSV export, the period in the expanded row. */

import { Button, DatePicker, Input, InputNumber, Select } from "antd";
import dayjs from "dayjs";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  controlWidth,
  flattenPages,
  formatDateTime,
  layout,
  periodMap,
  purchaseKindMap,
  purchaseStatusMap,
  useCsvExport,
  useFormat,
  useUrlCommittedInput,
  useUrlFilters,
} from "@superdl/ui";
import { CursorTable, EmptyState, FilterBar, KeyValue, Mono, StatusTag } from "@superdl/ui/components";

import { type PurchaseRow, exportPurchasesCsv, usePurchases } from "../../api";
import { tenantColumn } from "../../components/TenantLink";
import { useFinanceFilters } from "./-financeFilters";
import { purchaseDetail } from "./-purchaseModel";

export function PurchasesTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const { search, setFilters } = useFinanceFilters();
  const { p_uid: uid, p_no: orderNo, p_kind: kind, p_day: dayParam } = search;
  const filters = useUrlFilters({
    search: { p_uid: uid, p_no: orderNo, p_kind: kind, p_day: dayParam },
    keys: ["p_uid", "p_no", "p_kind", "p_day"],
    commit: setFilters,
  });
  const commitNo = useCallback((next: string | undefined) => setFilters({ p_no: next }), [setFilters]);
  const { value: noInput, setValue: setNoInput } = useUrlCommittedInput(orderNo, commitNo);
  const [uidInput, setUidInput] = useState<number | null>(uid ?? null);
  const [prevUid, setPrevUid] = useState(uid);
  if (uid !== prevUid) {
    setPrevUid(uid);
    setUidInput(uid ?? null);
  }
  const commitUid = () => setFilters({ p_uid: uidInput ?? undefined });
  const params = {
    ...(uid ? { user_id: uid } : {}),
    ...(orderNo ? { order_no: orderNo } : {}),
    ...(kind ? { kind: kind as PurchaseRow["kind"] } : {}),
    ...(dayParam ? { day: dayParam } : {}),
  };
  const q = usePurchases(params);
  const rows = flattenPages(q.data);
  const total = q.data?.pages[0]?.total ?? undefined;
  const { doExport, exporting } = useCsvExport((tz, lang) => exportPurchasesCsv(params, tz, lang));
  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        count={total}
        extra={
          <Button onClick={() => void doExport()} loading={exporting}>
            {t("common.exportCsv")}
          </Button>
        }
      >
        <Select
          allowClear
          placeholder={t("finance.colKind")}
          style={{ width: controlWidth.md }}
          value={kind}
          onChange={(v) => setFilters({ p_kind: v })}
          options={Object.entries(purchaseKindMap).map(([v, m]) => ({ value: v, label: t(m.labelKey) }))}
        />
        <Input.Search
          allowClear
          placeholder={t("finance.colOrderNo")}
          style={{ width: controlWidth.md }}
          value={noInput}
          onChange={(e) => setNoInput(e.target.value)}
          onSearch={(v) => commitNo(v.trim() || undefined)}
        />
        <InputNumber
          min={1}
          precision={0}
          controls={false}
          placeholder={t("finance.userId")}
          style={{ width: controlWidth.sm }}
          value={uidInput}
          onChange={(v) => setUidInput(v ?? null)}
          onBlur={commitUid}
          onPressEnter={commitUid}
        />
        <DatePicker
          value={dayParam ? dayjs(dayParam) : null}
          onChange={(d) => setFilters({ p_day: d ? d.format("YYYY-MM-DD") : undefined })}
          allowClear
        />
      </FilterBar>
      <CursorTable<PurchaseRow>
        query={q}
        rows={rows}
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
        scroll={{ x: 1100 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        expandable={{
          expandedRowRender: (r) => {
            const d = purchaseDetail(r.detail);
            return (
              <KeyValue
                layout="inline"
                columns={{ xs: 1, md: 2, xl: 4 }}
                items={[
                  {
                    label: t("finance.purchasePeriod"),
                    value: d.period
                      ? `${d.period in periodMap ? t(periodMap[d.period as keyof typeof periodMap].labelKey) : d.period} × ${d.periodCount ?? 1}`
                      : null,
                  },
                  { label: t("finance.purchaseUnitPrice"), value: d.unitPrice },
                  { label: t("finance.purchaseExpires"), value: d.expiresAt ? formatDateTime(d.expiresAt) : null },
                  { label: t("finance.purchaseAddress"), value: d.address, mono: true },
                  {
                    label: t("finance.purchaseCovers"),
                    value:
                      d.periodStart && d.periodEnd
                        ? `${formatDateTime(d.periodStart)} – ${formatDateTime(d.periodEnd)}`
                        : null,
                  },
                  {
                    label: t("finance.purchaseRefundedAt"),
                    value: r.refunded_at ? formatDateTime(r.refunded_at) : null,
                  },
                ]}
              />
            );
          },
        }}
        columns={[
          {
            title: t("finance.colOrderNo"),
            dataIndex: "order_no",
            width: 230,
            render: (v: string) => <Mono>{v}</Mono>,
          },
          tenantColumn<PurchaseRow>(t("finance.colUser")),
          {
            title: t("finance.colKind"),
            dataIndex: "kind",
            width: 160,
            render: (v: string) => <StatusTag map={purchaseKindMap} value={v} />,
          },
          {
            title: t("finance.colInstance"),
            dataIndex: "instance_name",
            ellipsis: true,
            render: (v: string | null) => v ?? "-",
          },
          {
            title: t("finance.colAmount"),
            dataIndex: "amount",
            width: 110,
            align: "right",
            render: (v: string) => formatMoney(v),
          },
          {
            title: t("finance.colStatus"),
            dataIndex: "status",
            width: 100,
            render: (v: string) => <StatusTag map={purchaseStatusMap} value={v} />,
          },
          {
            title: t("finance.colRefunded"),
            dataIndex: "refunded_amount",
            width: 110,
            align: "right",
            render: (v: string) => (Number(v) > 0 ? formatMoney(v) : "-"),
          },
          { title: t("finance.colOrderedAt"), dataIndex: "created_at", width: 160, render: formatDateTime },
        ]}
      />
    </>
  );
}
