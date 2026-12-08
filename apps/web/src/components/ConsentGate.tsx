/** Spot notice shown before a spot order is submitted; other orders submit directly. */

import { fontSize, space } from "@superdl/ui";
import { Button, Modal, Space } from "antd";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { SpotPolicy } from "./spotBilling";

export function SpotNotice({
  open,
  graceSeconds,
  confirmLabel,
  loading,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  graceSeconds: number;
  confirmLabel: string;
  loading?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = useTranslation();
  const lines = [t("consent.spot1"), t("consent.spot2", { seconds: graceSeconds }), t("consent.spot3")];
  return (
    <Modal
      title={t("consent.spotTitle")}
      open={open}
      onCancel={onCancel}
      footer={
        <Space>
          <Button onClick={onCancel}>{t("create.cancel")}</Button>
          <Button type="primary" loading={loading} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </Space>
      }
    >
      <ul style={{ paddingInlineStart: 20, margin: 0 }}>
        {lines.map((line) => (
          <li key={line} style={{ marginBottom: space.xs, fontSize: fontSize.body }}>
            {line}
          </li>
        ))}
      </ul>
    </Modal>
  );
}

/** `submit` proceeds at once for non-spot orders and opens the spot notice otherwise. */
export function useConsentGate({
  spot,
  spotPolicy,
  confirmLabel,
  loading,
  onProceed,
}: {
  spot: boolean;
  spotPolicy: SpotPolicy | undefined;
  confirmLabel: string;
  loading?: boolean;
  /** When a Promise is returned, the dialog closes after it settles. */
  onProceed: () => void | Promise<void>;
}): { submit: () => void; modal: ReactNode } {
  const [open, setOpen] = useState(false);
  const gated = spot && spotPolicy != null;
  const submit = () => {
    if (gated) setOpen(true);
    else void onProceed();
  };
  const modal = gated ? (
    <SpotNotice
      open={open}
      graceSeconds={spotPolicy.graceSeconds}
      confirmLabel={confirmLabel}
      loading={loading}
      onCancel={() => setOpen(false)}
      onConfirm={() => {
        const proceeding = onProceed();
        if (proceeding instanceof Promise) void proceeding.finally(() => setOpen(false));
        else setOpen(false);
      }}
    />
  ) : null;
  return { submit, modal };
}
