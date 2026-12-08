/** Output of one user instance: fetched only when the operator asks, newest first, with a keyword and a time window; every fetch is recorded server-side. */

import { fontFamilyMono, fontSize, space, useApiErrorText } from "@superdl/ui";
import { EmptyState } from "@superdl/ui/components";
import { Alert, Button, Input, Select, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { type LogEntry, useInstanceLogs } from "../../api";
import { HelpLink } from "../../components/HelpLink";

/** Time windows offered, in minutes; the server caps a query at 24 hours. */
const WINDOWS = { m15: 15, h1: 60, h6: 360, h24: 1440 } as const;
type WindowKey = keyof typeof WINDOWS;
const WINDOW_KEYS = Object.keys(WINDOWS) as WindowKey[];

interface Applied {
  q?: string;
  since: string;
  until: string;
}

/** Local month-day and time to the second. */
function logTime(iso: string): string {
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

export function InstanceLogs({ uuid }: { uuid: string }) {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const [keyword, setKeyword] = useState("");
  const [windowKey, setWindowKey] = useState<WindowKey>("h1");
  const [applied, setApplied] = useState<Applied | null>(null);
  const logs = useInstanceLogs(applied ? uuid : null, applied ?? undefined);
  const pages = logs.data?.pages ?? [];
  const unavailable = pages[0]?.available === false ? (pages[0].reason ?? "unreachable") : null;
  const entries: LogEntry[] = pages.flatMap((p) => p.items ?? []);

  const view = () => {
    const now = Date.now();
    const q = keyword.trim();
    setApplied({
      ...(q ? { q } : {}),
      since: new Date(now - WINDOWS[windowKey] * 60_000).toISOString(),
      until: new Date(now).toISOString(),
    });
  };

  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      <Space wrap size={space.sm}>
        <Input
          allowClear
          placeholder={t("instances.logs.keyword")}
          style={{ width: 220 }}
          maxLength={200}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onPressEnter={view}
        />
        <Select<WindowKey>
          style={{ width: 150 }}
          value={windowKey}
          onChange={setWindowKey}
          options={WINDOW_KEYS.map((k) => ({ value: k, label: t(`instances.logs.window.${k}`) }))}
        />
        <Button type="primary" onClick={view} loading={logs.isFetching && !logs.isFetchingNextPage}>
          {t("instances.logs.view")}
        </Button>
      </Space>
      <Space orientation="vertical" size={0}>
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("instances.logs.recorded")}
        </Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("instances.logs.sensitive")}
        </Typography.Text>
        <HelpLink topic="logs.tenant">{t("instances.logs.help")}</HelpLink>
      </Space>
      {logs.isError ? (
        <Alert type="error" showIcon title={errText(logs.error, t("instances.logs.failed"))} />
      ) : unavailable ? (
        <Alert type="warning" showIcon title={t(`instances.logs.reason.${unavailable}`)} />
      ) : applied && logs.isSuccess && entries.length === 0 ? (
        <EmptyState scene="list" compact description={t("instances.logs.empty")} />
      ) : entries.length > 0 ? (
        <>
          <div
            style={{
              fontFamily: fontFamilyMono,
              fontSize: fontSize.caption,
              lineHeight: 1.6,
              whiteSpace: "pre-wrap",
              wordBreak: "break-all",
              maxHeight: 520,
              overflowY: "auto",
            }}
          >
            {entries.map((e, i) => (
              <div key={`${e.ts_ns}-${String(i)}`}>
                <Typography.Text type="secondary" style={{ fontFamily: fontFamilyMono, fontSize: fontSize.caption }}>
                  {logTime(e.ts)}
                </Typography.Text>{" "}
                {e.line}
              </div>
            ))}
          </div>
          {logs.hasNextPage && (
            <Button size="small" onClick={() => void logs.fetchNextPage()} loading={logs.isFetchingNextPage}>
              {t("common.loadMore", { ns: "shared" })}
            </Button>
          )}
        </>
      ) : null}
    </Space>
  );
}
