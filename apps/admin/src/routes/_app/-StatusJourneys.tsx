/** Business journeys: the ones that need a person each with a headline and one line per failing check; healthy ones as a single row. */

import { fontSize, formatDateTime, healthStateMap, space } from "@superdl/ui";
import { StatusTag } from "@superdl/ui/components";
import { Card, Divider, Space, Typography } from "antd";
import { useTranslation } from "react-i18next";

import type { HealthJourney } from "../../api";
import { useOps } from "../../lib/ops";
import { CheckLine } from "./-StatusChecks";
import { journeyHeadline, listedChecks, needsLook, sortByState } from "./-statusModel";

function JourneyBlock({ journey }: { journey: HealthJourney }) {
  const { t } = useTranslation();
  const ops = useOps();
  const { cause, more } = journeyHeadline(journey);
  const causeText = cause ? ops.cause(cause) : "";
  return (
    <div>
      <div style={{ display: "flex", alignItems: "baseline", gap: space.md, flexWrap: "wrap" }}>
        <span style={{ minWidth: 88 }}>
          <StatusTag map={healthStateMap} value={journey.state} variant="text" icon />
        </span>
        <Typography.Text strong style={{ minWidth: 120 }}>
          {ops.label("journey", journey.key)}
        </Typography.Text>
        <Typography.Text style={{ flex: 1, minWidth: 200 }}>
          {more > 0 ? t("status.headlineMore", { cause: causeText, count: more }) : causeText}
        </Typography.Text>
        {journey.since && (
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {t("status.since", { time: formatDateTime(journey.since) })}
          </Typography.Text>
        )}
      </div>
      <Space
        orientation="vertical"
        size={space.xs}
        style={{ width: "100%", paddingInlineStart: space.xl, marginTop: space.sm }}
      >
        {listedChecks(journey.checks ?? []).map((check) => (
          <CheckLine key={check.key} check={check} />
        ))}
      </Space>
    </div>
  );
}

export function StatusJourneys({ journeys, loading }: { journeys: readonly HealthJourney[]; loading: boolean }) {
  const { t } = useTranslation();
  const ops = useOps();
  const sorted = sortByState(journeys);
  const attention = sorted.filter((j) => needsLook(j.state));
  const rest = sorted.filter((j) => !needsLook(j.state));
  return (
    <Card size="small" title={t("status.journeys")} loading={loading}>
      <Space
        orientation="vertical"
        size={space.md}
        style={{ width: "100%" }}
        separator={<Divider style={{ margin: 0 }} />}
      >
        {attention.map((journey) => (
          <JourneyBlock key={journey.key} journey={journey} />
        ))}
        {rest.length > 0 && (
          <Space size={[space.xl, space.sm]} wrap>
            {rest.map((journey) => (
              <Space key={journey.key} size={space.sm}>
                <StatusTag map={healthStateMap} value={journey.state} variant="text" icon />
                <Typography.Text>{ops.label("journey", journey.key)}</Typography.Text>
              </Space>
            ))}
          </Space>
        )}
      </Space>
    </Card>
  );
}
