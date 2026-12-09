/** Refunds tab: filters (status / payout method / day, in the URL), review, payout registration and cancel per row; order, review and payout facts in the expanded row. */

import { useQueryClient } from "@tanstack/react-query";
import { Button, DatePicker, Form, Input, Select, Typography } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  controlWidth,
  flattenPages,
  formatDateTime,
  layout,
  metaOf,
  payoutChannelMap,
  refundStatusMap,
  useCsvExport,
  useFormat,
  useUrlFilters,
} from "@superdl/ui";
import {
  CursorTable,
  EmptyState,
  FilterBar,
  GatedButton,
  KeyValue,
  Mono,
  RowActions,
  RowMoreMenu,
  StatusTag,
} from "@superdl/ui/components";

import {
  type RefundPayout,
  type RefundRow,
  exportRefundsCsv,
  useCancelRefund,
  usePayoutRefund,
  useRefunds,
  useReviewRefund,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { RowActionModal } from "../../components/RowActionModal";
import { tenantColumn } from "../../components/TenantLink";
import { canWriteFinance, useAdminRole, useAuth } from "../../stores/auth";
import { useFinanceFilters } from "./-financeFilters";

/** Payout registration: method and transaction number; this step deducts the balance. */
function PayoutModal({
  target,
  onClose,
  onDone,
}: {
  target: RefundRow | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const [form] = Form.useForm<RefundPayout>();
  const payout = usePayoutRefund();
  const [idemFor, setIdemFor] = useState<{ id: number; key: string } | null>(null);
  if (target && idemFor?.id !== target.id) {
    setIdemFor({ id: target.id, key: crypto.randomUUID() });
  }
  if (!target) return null;
  const methods = Object.entries(payoutChannelMap)
    .filter(([v]) => v === "offline" || v === target.order_payout_channel)
    .map(([v, m]) => ({ value: v, label: t(m.labelKey) }));
  return (
    <RowActionModal
      title={`${t("finance.payout")} · ${target.refund_no}`}
      okText={t("finance.payout")}
      note={t("finance.payoutNote", { amount: formatMoney(target.amount) })}
      form={form}
      submit={(values) => payout.mutateAsync({ refundId: target.id, data: values, idempotencyKey: idemFor?.key })}
      successText={t("common.actionDone", { action: t("finance.payout") })}
      failText={t("common.actionFailed", { action: t("finance.payout") })}
      onClose={onClose}
      onDone={onDone}
    >
      <Form.Item
        name="channel"
        label={t("finance.payoutMethod")}
        initialValue={methods.length === 1 ? methods[0]?.value : undefined}
        rules={[{ required: true }]}
      >
        <Select options={methods} />
      </Form.Item>
      <Form.Item
        name="ref"
        label={t("finance.payoutRef")}
        rules={[{ required: true, min: 2, message: t("finance.payoutRefRule") }]}
      >
        <Input placeholder={t("finance.payoutRefPlaceholder")} />
      </Form.Item>
    </RowActionModal>
  );
}

export function RefundsTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const role = useAdminRole();
  const { admin } = useAuth();
  const gate = canWriteFinance(role) ? undefined : t("finance.financeOnly");
  const qc = useQueryClient();
  const { search, setFilters } = useFinanceFilters();
  const status = search.r_status;
  const day = search.r_day ? dayjs(search.r_day) : null;
  const channel = search.r_channel;
  const filters = useUrlFilters({
    search: { r_status: status, r_day: search.r_day, r_channel: channel },
    keys: ["r_status", "r_day", "r_channel"],
    commit: setFilters,
  });
  const params = {
    ...(status ? { status } : {}),
    ...(search.r_day ? { day: search.r_day } : {}),
  };
  const refundsQ = useRefunds(params);
  const { data, queryKey, hasNextPage, isFetchNextPageError } = refundsQ;
  const { doExport, exporting } = useCsvExport((tz, lang) => exportRefundsCsv(params, tz, lang));
  const all = flattenPages(data);
  const rows = channel ? all.filter((r) => r.payout_channel === channel) : all;
  const total = channel ? undefined : (data?.pages[0]?.total ?? undefined);
  const [payoutTarget, setPayoutTarget] = useState<RefundRow | null>(null);
  const review = useReviewRefund();
  const cancel = useCancelRefund();
  const refresh = () => void qc.invalidateQueries({ queryKey });
  const payoutMethod = (v: string | null) => {
    const m = v ? metaOf(payoutChannelMap, v) : undefined;
    return m ? t(m.labelKey) : v;
  };
  const joined = (parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ");

  const reviewButton = (r: RefundRow, approve: boolean) => (
    <ActionButton
      label={approve ? t("finance.refundApprove") : t("finance.refundReject")}
      title={approve ? t("finance.refundApproveTitle") : t("finance.refundRejectTitle")}
      mode="reason"
      type={approve ? "primary" : undefined}
      danger={!approve}
      fieldLabel={t("finance.reviewComment")}
      target={`${r.refund_no} · ${formatMoney(r.amount)}`}
      consequence={approve ? t("finance.refundApproveNote") : undefined}
      disabledReason={gate}
      onSubmit={async (comment) => {
        await review.mutateAsync({ refundId: r.id, data: { approve, comment: comment ?? "" } });
        refresh();
      }}
    />
  );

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
          placeholder={t("finance.colStatus")}
          style={{ width: controlWidth.sm }}
          value={status}
          onChange={(v) => setFilters({ r_status: v })}
          options={Object.entries(refundStatusMap).map(([v, m]) => ({ value: v, label: t(m.labelKey) }))}
        />
        <Select
          allowClear
          placeholder={t("finance.payoutMethod")}
          style={{ width: controlWidth.sm }}
          value={channel}
          onChange={(v) => setFilters({ r_channel: v })}
          options={Object.entries(payoutChannelMap).map(([v, m]) => ({ value: v, label: t(m.labelKey) }))}
        />
        <DatePicker
          value={day}
          onChange={(d) => setFilters({ r_day: d ? d.format("YYYY-MM-DD") : undefined })}
          allowClear
        />
      </FilterBar>
      <CursorTable<RefundRow>
        query={refundsQ}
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
        scroll={{ x: 980 }}
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        expandable={{
          expandedRowRender: (r) => (
            <KeyValue
              layout="inline"
              columns={{ xs: 1, md: 3 }}
              items={[
                { label: t("finance.colOrderNo"), value: r.order_no, mono: true, copy: r.order_no },
                {
                  label: t("finance.refundReview"),
                  value: r.review_by
                    ? joined([
                        r.review_by_name ?? `#${r.review_by}`,
                        r.review_comment,
                        r.review_at ? formatDateTime(r.review_at) : null,
                      ])
                    : null,
                },
                {
                  label: t("finance.refundPayout"),
                  value: r.payout_channel
                    ? joined([
                        payoutMethod(r.payout_channel),
                        r.payout_ref,
                        r.payout_by ? (r.payout_by_name ?? `#${r.payout_by}`) : null,
                        r.payout_at ? formatDateTime(r.payout_at) : null,
                      ])
                    : null,
                },
              ]}
            />
          ),
        }}
        columns={[
          {
            title: t("finance.colRefundNo"),
            dataIndex: "refund_no",
            width: 160,
            render: (v: string) => <Mono>{v}</Mono>,
          },
          tenantColumn(t("finance.colUser")),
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
            render: (v: string) => <StatusTag map={refundStatusMap} value={v} />,
          },
          { title: t("finance.colReason"), dataIndex: "reason", ellipsis: true },
          { title: t("finance.colAppliedAt"), dataIndex: "created_at", width: 160, render: formatDateTime },
          {
            title: t("finance.colAction"),
            width: 230,
            fixed: "right",
            render: (_, r) => {
              if (r.status !== "pending" && r.status !== "approved") return null;
              return (
                <RowActions
                  primary={
                    r.status === "pending" ? (
                      reviewButton(r, true)
                    ) : (
                      <GatedButton
                        size="small"
                        type="primary"
                        reason={gate ?? (admin?.id === r.review_by ? t("finance.noSelfPayout") : undefined)}
                        onClick={() => setPayoutTarget(r)}
                      >
                        {t("finance.payout")}
                      </GatedButton>
                    )
                  }
                  secondary={r.status === "pending" ? reviewButton(r, false) : undefined}
                  more={
                    <RowMoreMenu>
                      <ActionButton
                        label={t("finance.refundCancel")}
                        title={t("finance.refundCancel")}
                        mode="reason"
                        type="text"
                        danger
                        target={`${r.refund_no} · ${formatMoney(r.amount)}`}
                        consequence={t("finance.refundCancelNote")}
                        disabledReason={gate}
                        onSubmit={async (reason) => {
                          await cancel.mutateAsync({ refundId: r.id, data: { reason: reason ?? "" } });
                          refresh();
                        }}
                      />
                    </RowMoreMenu>
                  }
                />
              );
            },
          },
        ]}
      />
      {channel && !hasNextPage && !isFetchNextPageError && all.length > 0 && (
        <Typography.Text type="secondary" style={{ display: "block", textAlign: "center", padding: "8px 0" }}>
          {t("finance.loadedFiltered", { loaded: all.length, shown: rows.length })}
        </Typography.Text>
      )}
      <PayoutModal target={payoutTarget} onClose={() => setPayoutTarget(null)} onDone={refresh} />
    </>
  );
}
