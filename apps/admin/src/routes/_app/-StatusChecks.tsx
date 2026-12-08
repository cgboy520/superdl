/** Shared rows of the platform status page: one line per check (name, cause, where to handle it). */

import { fontSize, healthStateMap, space } from "@superdl/ui";
import { StatusTag } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Button, Typography } from "antd";
import { useTranslation } from "react-i18next";

import type { HealthCheck } from "../../api";
import { useOps } from "../../lib/ops";
import { type CheckAction, checkAction, mainCause } from "./-statusModel";

type LooseT = (key: string, options?: Record<string, unknown>) => string;

/** "Go to settings →" for the object a check points at. */
export function CheckGo({ action }: { action: CheckAction }) {
  const { t } = useTranslation();
  if (!action) return null;
  const label = `${(t as unknown as LooseT)(`status.go.${action.label}`)} →`;
  if (action.kind === "anchor") {
    return (
      <Button
        type="link"
        size="small"
        style={{ paddingInline: 0 }}
        onClick={() => document.getElementById(action.anchor)?.scrollIntoView({ behavior: "smooth", block: "start" })}
      >
        {label}
      </Button>
    );
  }
  return (
    <Link to={action.link.to} search={action.link.search}>
      {label}
    </Link>
  );
}

/** One check: state, name, its main cause in words and the link to where it is handled. */
export function CheckLine({ check }: { check: HealthCheck }) {
  const ops = useOps();
  const cause = mainCause(check);
  return (
    <div style={{ display: "flex", alignItems: "baseline", gap: space.md, flexWrap: "wrap" }}>
      <span style={{ minWidth: 88 }}>
        <StatusTag map={healthStateMap} value={check.state} variant="text" icon />
      </span>
      <Typography.Text style={{ minWidth: 120 }}>{ops.check(check.key)}</Typography.Text>
      <Typography.Text type="secondary" style={{ flex: 1, minWidth: 200, fontSize: fontSize.body }}>
        {cause ? ops.cause(cause) : null}
      </Typography.Text>
      <CheckGo action={checkAction(check.target)} />
    </div>
  );
}
