/** Recharge order actions shared by the order list and the payment issue list: check against the channel (result dialog) and backfill with a reason. */

import { adminColors, idemKeyOf, metaOf, orderStatusMap, space, useApiErrorText, useFormat } from "@superdl/ui";
import { KeyValue, StatusTag } from "@superdl/ui/components";
import { App, Space, Tag, Typography } from "antd";
import type { ButtonProps } from "antd";
import { useTranslation } from "react-i18next";

import { useBackfillOrder, useVerifyOrder } from "../api";
import { canWriteFinance, useAdminRole } from "../stores/auth";
import { ActionButton } from "./ActionButton";

export interface OrderActions {
  /** Asks the channel about the order and shows both sides in a dialog. */
  verify: (orderNo: string) => void;
  verifying: boolean;
  /** Tooltip of the gated buttons; undefined when the role may write. */
  gate: string | undefined;
  /** Runs after a backfill. */
  onDone: () => void;
}

export function useOrderActions(onDone: () => void): OrderActions {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { formatMoney } = useFormat();
  const { message, modal } = App.useApp();
  const role = useAdminRole();
  const verify = useVerifyOrder();

  const doVerify = async (orderNo: string) => {
    try {
      const r = await verify.mutateAsync({ orderNo });
      const verdict = !r.matches
        ? t("finance.verifyMismatch")
        : r.order_status === "paid"
          ? t("finance.verifySettled")
          : t("finance.verifyMatch");
      modal.info({
        title: t("finance.verifyTitle", { no: orderNo }),
        okText: t("common.close"),
        content: (
          <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
            <Typography.Text strong style={{ color: r.matches ? adminColors.positive : adminColors.negative }}>
              {verdict}
            </Typography.Text>
            <KeyValue
              items={[
                {
                  label: t("finance.verifyOrder"),
                  value: (
                    <Space size={space.xs}>
                      <StatusTag map={orderStatusMap} value={r.order_status} />
                      {formatMoney(r.order_amount)}
                    </Space>
                  ),
                },
                {
                  label: t("finance.verifyChannel"),
                  value: (
                    <Space size={space.xs}>
                      {metaOf(orderStatusMap, r.channel_status) ? (
                        <StatusTag map={orderStatusMap} value={r.channel_status} />
                      ) : (
                        <Tag>{t("finance.verifyChannelUnknown")}</Tag>
                      )}
                      {r.channel_amount ? formatMoney(r.channel_amount) : null}
                    </Space>
                  ),
                },
                { label: t("finance.verifyTxn"), value: r.channel_txn_id, mono: true },
              ]}
            />
          </Space>
        ),
      });
    } catch (e) {
      message.error(errText(e, t("common.actionFailed", { action: t("finance.verify") })));
    }
  };

  return {
    verify: (orderNo: string) => void doVerify(orderNo),
    verifying: verify.isPending,
    gate: canWriteFinance(role) ? undefined : t("finance.financeOnly"),
    onDone,
  };
}

/** Backfill of one order: a required reason, credited once the channel confirms the payment. */
export function BackfillButton({
  orderNo,
  amount,
  actions,
  type,
}: {
  orderNo: string;
  amount: string;
  actions: OrderActions;
  type?: ButtonProps["type"];
}) {
  const { t } = useTranslation();
  const { formatMoney } = useFormat();
  const backfill = useBackfillOrder();
  return (
    <ActionButton
      label={t("finance.backfill")}
      title={t("finance.backfill")}
      mode="reason"
      type={type}
      target={`${orderNo} · ${formatMoney(amount)}`}
      consequence={t("finance.backfillNote")}
      disabledReason={actions.gate}
      onSubmit={async (reason) => {
        await backfill.mutateAsync({
          orderNo,
          data: { reason: reason ?? "" },
          idempotencyKey: idemKeyOf("backfill", [orderNo, reason]),
        });
        actions.onDone();
        return t("finance.credited");
      }}
    />
  );
}
