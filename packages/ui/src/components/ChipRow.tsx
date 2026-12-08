/** Single-select chip row with an optional label column; disabled items go through GatedButton (greyed + reason); aggregate items are expressed by the caller with a sentinel value. */

import { useThemeColors } from "../hooks/useThemeColors";
import { fontWeight, space } from "../tokens";
import { GatedButton } from "./GatedButton";
import { Space, theme, Typography } from "antd";
import { useId, type ReactNode } from "react";

export interface ChipOption<T extends string | number> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
  disabledReason?: string;
}

/** Width of the label column on the left of the chip row. */
export const CHIP_LABEL_WIDTH = 84;

export function ChipRow<T extends string | number>({
  label,
  options,
  value,
  onChange,
  extra,
  hideLabel,
}: {
  label: string;
  options: ChipOption<T>[];
  value: T;
  onChange: (v: T) => void;
  extra?: ReactNode;
  /** Chips only: the label names the group for assistive tech and is not rendered. */
  hideLabel?: boolean;
}) {
  const { token } = theme.useToken();
  const labelId = useId();
  const colors = useThemeColors();
  const selectedStyle = {
    borderColor: colors.primary,
    color: colors.primary,
    background: colors.primarySoft,
    fontWeight: fontWeight.medium,
  };
  const chips = options.map((o) => {
    const selected = o.value === value;
    return (
      <GatedButton
        key={String(o.value)}
        size="middle"
        autoInsertSpace={false}
        reason={o.disabled ? o.disabledReason : undefined}
        aria-pressed={selected}
        onClick={() => onChange(o.value)}
        style={selected ? selectedStyle : { borderColor: token.colorBorder }}
      >
        {o.label}
      </GatedButton>
    );
  });
  if (hideLabel) {
    return (
      <Space wrap size={space.sm} role="group" aria-label={label}>
        {chips}
        {extra}
      </Space>
    );
  }
  return (
    <div style={{ display: "flex", alignItems: "flex-start", gap: 12 }}>
      <Typography.Text
        type="secondary"
        id={labelId}
        style={{ flexShrink: 0, width: CHIP_LABEL_WIDTH, lineHeight: "32px", textAlign: "right" }}
      >
        {label}
      </Typography.Text>
      <Space wrap size={space.sm} style={{ flex: 1 }} role="group" aria-labelledby={labelId}>
        {chips}
        {extra}
      </Space>
    </div>
  );
}
