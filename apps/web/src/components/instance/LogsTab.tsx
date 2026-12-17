/** Logs tab (shared by instance / service details): subject picks the endpoint; live says whether the workload can still print, which is when the view refreshes on its own. One more read follows the moment it stops, for the lines printed after the last one. */

import { POLL } from "@superdl/ui";
import { useEffect, useMemo, useRef, useState } from "react";

import { useWorkloadLogs, type WorkloadSubject } from "../../api/queries";
import { LogsPanel } from "./LogsPanel";

export function LogsTab({ subject, live }: { subject: WorkloadSubject; live: boolean }) {
  const [tail, setTail] = useState(200);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const { data, error, refetch } = useWorkloadLogs(
    subject,
    { tail_lines: tail },
    { refetchInterval: live && autoRefresh ? POLL.logs : false, retry: 0 },
  );
  const lines = useMemo(() => data?.lines ?? [], [data]);
  const wasLive = useRef(live);
  useEffect(() => {
    const stopped = wasLive.current && !live;
    wasLive.current = live;
    if (!stopped) return;
    const timer = setTimeout(() => void refetch(), POLL.logs);
    return () => clearTimeout(timer);
  }, [live, refetch]);
  return (
    <LogsPanel
      live={live}
      lines={lines}
      truncated={data?.truncated}
      error={error}
      onRetry={() => void refetch()}
      tail={tail}
      onTail={setTail}
      autoRefresh={autoRefresh}
      onAutoRefresh={setAutoRefresh}
      downloadName={subject.kind === "instance" ? subject.uuid : subject.slug}
    />
  );
}
