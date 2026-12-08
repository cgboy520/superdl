/** Labelled rows of the single-card order forms: label column on wide screens, label above the control on narrow ones; rows are separated by a hairline. The label is visual only: each control carries its own accessible name. */

import { fontSize, layout, space } from "@superdl/ui";
import { Grid, theme, Typography } from "antd";
import { Children, type ReactNode } from "react";

const LABEL_WIDTH = 96;

export function FormRows({ children }: { children: ReactNode }) {
  const { token } = theme.useToken();
  return (
    <div style={{ display: "flex", flexDirection: "column" }}>
      {Children.toArray(children).map((child, i) => (
        <div
          key={i}
          style={{
            paddingBlock: space.lg,
            borderTop: i > 0 ? `1px solid ${token.colorBorderSecondary}` : undefined,
          }}
        >
          {child}
        </div>
      ))}
    </div>
  );
}

export function FormRow({
  id,
  label,
  required,
  error,
  children,
}: {
  /** Scroll target of the "still missing" links. */
  id?: string;
  label: string;
  required?: boolean;
  error?: ReactNode;
  children: ReactNode;
}) {
  const wide = Grid.useBreakpoint().sm ?? false;
  return (
    <div
      id={id}
      style={{
        display: "grid",
        gridTemplateColumns: wide ? `${String(LABEL_WIDTH)}px minmax(0, 1fr)` : "minmax(0, 1fr)",
        gap: wide ? `${space.sm}px ${space.lg}px` : space.sm,
        alignItems: "start",
        scrollMarginTop: layout.scrollMarginTop,
      }}
    >
      <Typography.Text type="secondary" style={{ lineHeight: "32px" }}>
        {required && (
          <span aria-hidden style={{ color: "var(--sdl-color-required)", marginInlineEnd: 4 }}>
            *
          </span>
        )}
        {label}
      </Typography.Text>
      <div style={{ minWidth: 0 }}>
        {children}
        {error && (
          <Typography.Text type="danger" style={{ display: "block", marginTop: space.xs, fontSize: fontSize.caption }}>
            {error}
          </Typography.Text>
        )}
      </div>
    </div>
  );
}
