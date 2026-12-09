/** Adjustments tab: filters (user id / day, in the URL), the list, and the form that applies an adjustment at once. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Button, DatePicker, Form, Input, InputNumber, Modal, Space, Spin, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  controlWidth,
  flattenPages,
  formatDateTime,
  idemKeyOf,
  layout,
  space,
  useApiErrorText,
  useCsvExport,
  useFormat,
  useUrlFilters,
} from "@superdl/ui";
import { CursorTable, EmptyState, FilterBar, GatedButton } from "@superdl/ui/components";

import {
  type AdjustmentRow,
  exportAdjustmentsCsv,
  useAdjustContext,
  useAdjustments,
  useCreateAdjustment,
} from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { SignedAmount } from "../../components/SignedAmount";
import { tenantColumn } from "../../components/TenantLink";
import { canWriteFinance, useAdminRole } from "../../stores/auth";
import {
  ADJUST_MAX_ABS,
  type AdjustmentFormValues,
  balanceAfter,
  isZeroAmount,
  toAdjustmentCreate,
} from "./-adjustmentForm";
import { useFinanceFilters } from "./-financeFilters";

const REASON_MAX = 256;

/** Adjustment form: user (with the account preview), signed amount, reason; submitting applies it. */
function AdjustModal({ userId, onClose, onDone }: { userId?: number; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { formatMoney, minorUnits } = useFormat();
  const { message } = App.useApp();
  const [form] = Form.useForm<AdjustmentFormValues>();
  const [nonce] = useState(() => crypto.randomUUID());
  const wUserId = Form.useWatch("user_id", form);
  const wAmount = Form.useWatch("amount", form);
  const ctxId = typeof wUserId === "number" && Number.isInteger(wUserId) && wUserId > 0 ? wUserId : null;
  const ctx = useAdjustContext(ctxId);
  const create = useCreateAdjustment();
  const after = ctx.data ? balanceAfter(ctx.data.balance, wAmount) : null;

  const submit = async () => {
    let values: AdjustmentFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    const data = toAdjustmentCreate(values);
    try {
      await create.mutateAsync({
        data,
        idempotencyKey: idemKeyOf("adj", [data.user_id, data.amount, data.reason, nonce]),
      });
      message.success(t("finance.credited"));
      onDone();
      onClose();
    } catch (e) {
      message.error(errText(e, t("common.actionFailed", { action: t("finance.adjust") })));
    }
  };

  return (
    <Modal
      open
      title={t("finance.adjust")}
      okText={t("common.confirmExecute")}
      okButtonProps={{ loading: create.isPending, disabled: !ctx.data }}
      onCancel={onClose}
      onOk={() => void submit()}
      footer={(_, { OkBtn, CancelBtn }) => (
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: space.md }}>
          <HelpLink topic="finance.adjust">{t("finance.adjustHelp")}</HelpLink>
          <Space size={space.sm}>
            <CancelBtn />
            <OkBtn />
          </Space>
        </div>
      )}
    >
      <Form form={form} layout="vertical" initialValues={{ user_id: userId }}>
        <Form.Item name="user_id" label={t("finance.userId")} rules={[{ required: true }]}>
          <InputNumber min={1} precision={0} controls={false} style={{ width: "100%" }} />
        </Form.Item>
        {ctxId !== null && (
          <div style={{ marginTop: -space.md, marginBottom: space.lg }}>
            {ctx.isLoading && <Spin size="small" />}
            {ctx.isError && <Typography.Text type="danger">{t("finance.userNotFound")}</Typography.Text>}
            {ctx.data && (
              <Space size={space.md} wrap>
                <Typography.Text>
                  {ctx.data.email_masked ?? ctx.data.phone_masked ?? `#${ctx.data.user_id}`}
                </Typography.Text>
                {ctx.data.status === "frozen" && <Tag color="orange">{t("finance.userFrozen")}</Tag>}
                <Typography.Text type="secondary">
                  {t("finance.ctxBalance", { amount: formatMoney(ctx.data.balance) })}
                </Typography.Text>
                {after !== null && (
                  <Typography.Text type={after.startsWith("-") ? "danger" : "secondary"}>
                    {t("finance.ctxBalanceAfter", { amount: formatMoney(after) })}
                  </Typography.Text>
                )}
              </Space>
            )}
          </div>
        )}
        <Form.Item
          name="amount"
          label={t("finance.colAmount")}
          rules={[
            { required: true },
            {
              validator: (_, v: string | number | null | undefined) =>
                v == null || v === "" || !isZeroAmount(v)
                  ? Promise.resolve()
                  : Promise.reject(new Error(t("finance.amountNotZero"))),
            },
          ]}
        >
          <InputNumber
            stringMode
            controls={false}
            step={minorUnits === 0 ? "1" : "0.01"}
            precision={minorUnits}
            min={String(-ADJUST_MAX_ABS)}
            max={String(ADJUST_MAX_ABS)}
            style={{ width: "100%" }}
            placeholder={t("finance.amountPlaceholder")}
          />
        </Form.Item>
        <Form.Item
          name="reason"
          label={t("common.reasonLabel")}
          rules={[{ required: true, whitespace: true, min: 2, message: t("common.reasonRule") }]}
        >
          <Input.TextArea rows={3} maxLength={REASON_MAX} showCount />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function AdjustmentsTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const role = useAdminRole();
  const writable = canWriteFinance(role);
  const qc = useQueryClient();
  const { search, setFilters } = useFinanceFilters();
  const day = search.a_day ? dayjs(search.a_day) : null;
  const filters = useUrlFilters({
    search: { a_day: search.a_day, a_uid: search.a_uid },
    keys: ["a_day", "a_uid"],
    commit: setFilters,
  });
  const [uidInput, setUidInput] = useState<number | null>(search.a_uid ?? null);
  const [prevUid, setPrevUid] = useState(search.a_uid);
  if (search.a_uid !== prevUid) {
    setPrevUid(search.a_uid);
    setUidInput(search.a_uid ?? null);
  }
  const commitUid = () => setFilters({ a_uid: uidInput ?? undefined });
  const [creating, setCreating] = useState(false);
  const params = {
    ...(search.a_day ? { day: search.a_day } : {}),
    ...(search.a_uid ? { user_id: search.a_uid } : {}),
  };
  const adjustmentsQ = useAdjustments(params);
  const { data, queryKey } = adjustmentsQ;
  const { doExport, exporting } = useCsvExport((tz, lang) => exportAdjustmentsCsv(params, tz, lang));
  const rows = flattenPages(data);
  const total = data?.pages[0]?.total ?? undefined;

  return (
    <>
      <FilterBar
        hasFilter={filters.hasFilter}
        onClear={filters.clear}
        count={total}
        extra={
          <>
            <Button onClick={() => void doExport()} loading={exporting}>
              {t("common.exportCsv")}
            </Button>
            <GatedButton
              type="primary"
              reason={writable ? undefined : t("finance.financeOnly")}
              onClick={() => setCreating(true)}
            >
              {t("finance.adjust")}
            </GatedButton>
          </>
        }
      >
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
          value={day}
          onChange={(d) => setFilters({ a_day: d ? d.format("YYYY-MM-DD") : undefined })}
          allowClear
        />
      </FilterBar>
      <CursorTable<AdjustmentRow>
        query={adjustmentsQ}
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
        sticky={{ offsetHeader: layout.topBarHeight }}
        rowKey="id"
        columns={[
          { title: t("finance.colTime"), dataIndex: "created_at", width: 170, render: formatDateTime },
          tenantColumn(t("finance.colUser")),
          {
            title: t("finance.colAmount"),
            dataIndex: "amount",
            width: 140,
            align: "right",
            render: (v: string) => <SignedAmount value={v} />,
          },
          { title: t("finance.colReason"), dataIndex: "reason", ellipsis: true },
          {
            title: t("finance.colOperator"),
            dataIndex: "created_by",
            width: 140,
            render: (v: number, r) => r.created_by_name ?? `#${v}`,
          },
        ]}
      />
      {creating && (
        <AdjustModal
          userId={search.a_uid}
          onClose={() => setCreating(false)}
          onDone={() => void qc.invalidateQueries({ queryKey })}
        />
      )}
    </>
  );
}
