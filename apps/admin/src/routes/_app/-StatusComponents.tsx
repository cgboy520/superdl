/** Base components: a grid of tiles (name, state, one line); a tile opens the component drawer. */

import { adminColors, fontSize, healthStateMap, isHealthAttention, space } from "@superdl/ui";
import { StatusTag } from "@superdl/ui/components";
import { Card, Typography, theme } from "antd";
import { useTranslation } from "react-i18next";

import type { HealthCheck } from "../../api";
import { useOps } from "../../lib/ops";
import { mainCause, sortByState } from "./-statusModel";

/** `component.storage` → `storage`. */
export const componentKeyOf = (checkKey: string): string => checkKey.replace(/^component\./, "");

export function StatusComponents({
  components,
  loading,
  onOpen,
}: {
  components: readonly HealthCheck[];
  loading: boolean;
  onOpen: (componentKey: string) => void;
}) {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  const ops = useOps();
  return (
    <Card size="small" title={t("status.components")} loading={loading}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: space.md }}>
        {sortByState(components).map((check) => {
          const cause = mainCause(check);
          const attention = isHealthAttention(check.state);
          return (
            <button
              key={check.key}
              type="button"
              onClick={() => onOpen(componentKeyOf(check.key))}
              style={{
                textAlign: "start",
                cursor: "pointer",
                padding: `${space.sm}px ${space.md}px`,
                borderRadius: token.borderRadius,
                background: "transparent",
                color: "inherit",
                border: `1px solid ${attention ? adminColors.alertAccent : token.colorBorderSecondary}`,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", gap: space.sm }}>
                <Typography.Text strong>{ops.check(check.key)}</Typography.Text>
                <StatusTag map={healthStateMap} value={check.state} variant="text" icon />
              </div>
              <Typography.Text
                type="secondary"
                ellipsis
                style={{ display: "block", fontSize: fontSize.caption, minHeight: 20 }}
              >
                {cause && check.state !== "ok" ? ops.cause(cause) : ""}
              </Typography.Text>
            </button>
          );
        })}
      </div>
    </Card>
  );
}
