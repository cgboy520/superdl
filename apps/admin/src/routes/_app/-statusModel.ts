/** Platform status in display terms: which checks get a line, a journey's headline, where a check is handled,
 *  and the health state a process, job or queue reads as. */

import { HEALTH_STATE_ORDER, type HealthState, isTier } from "@superdl/ui";

import type { HealthCause, HealthCheck, HealthJourney, OutboxType, ScheduledJob, WorkerComponent } from "../../api";
import { type AppLink, links, targetLink } from "../../lib/links";

const rank = (state: string): number => {
  const i = HEALTH_STATE_ORDER.indexOf(state as HealthState);
  return i === -1 ? HEALTH_STATE_ORDER.length : i;
};

/** States that get a line of their own: a person is needed, or the check cannot be judged. */
export function needsLook(state: string): boolean {
  return state === "down" || state === "degraded" || state === "unknown";
}

/** The cause that explains a check: the first one that is not a side note. */
export function mainCause(check: Pick<HealthCheck, "causes">): HealthCause | null {
  const causes = check.causes ?? [];
  return causes.find((c) => c.level !== "info") ?? causes[0] ?? null;
}

/** Checks worth a line, worst first. */
export function listedChecks(checks: readonly HealthCheck[]): HealthCheck[] {
  return checks.filter((c) => needsLook(c.state)).sort((a, b) => rank(a.state) - rank(b.state));
}

/** Worst first; equal states keep the order the API sent. */
export function sortByState<T extends { state: string }>(rows: readonly T[]): T[] {
  return [...rows].sort((a, b) => rank(a.state) - rank(b.state));
}

/** Headline of a journey: the main cause of its worst check, and how many more checks have a line. */
export function journeyHeadline(journey: Pick<HealthJourney, "checks">): { cause: HealthCause | null; more: number } {
  const listed = listedChecks(journey.checks ?? []);
  const first = listed[0];
  return { cause: first ? mainCause(first) : null, more: Math.max(0, listed.length - 1) };
}

/** Where the page scrolls for checks handled on the status page itself. */
export const BACKGROUND_ANCHOR = "status-background";

export type CheckAction =
  { kind: "link"; label: string; link: AppLink } | { kind: "anchor"; label: string; anchor: string } | null;

const LINK_LABEL: Record<string, string> = {
  platform_config: "settings",
  logs: "logs",
  finance: "finance",
  alerts: "alerts",
};

/** Link label suffix (`status.go.<suffix>`) and destination of the object a check points at. */
export function checkAction(target: HealthCheck["target"]): CheckAction {
  const kind = target?.kind;
  if (!kind) return null;
  const id = target.id || undefined;
  switch (kind) {
    case "workers":
    case "queue":
      return { kind: "anchor", label: "background", anchor: BACKGROUND_ANCHOR };
    case "nodes":
      return { kind: "link", label: "nodes", link: links.nodes(isTier(id) ? { tier: id } : undefined) };
    case "skus":
      return { kind: "link", label: "skus", link: links.skus(isTier(id) ? { tier: id } : undefined) };
    default: {
      const link = targetLink(kind, id);
      return link ? { kind: "link", label: LINK_LABEL[kind] ?? "open", link } : null;
    }
  }
}

/** Processes reporting out of all processes, read from the background checks. */
export function processCounts(background: readonly HealthCheck[]): { alive: number; total: number } {
  const workers = background.filter((c) => c.key.startsWith("worker."));
  return { alive: workers.filter((c) => c.state === "ok").length, total: workers.length };
}

const WORKER_STATE: Record<WorkerComponent["state"], HealthState> = { ok: "ok", down: "down", never_seen: "unknown" };
const JOB_STATE: Record<ScheduledJob["state"], HealthState> = {
  ok: "ok",
  failing: "down",
  overdue: "degraded",
  never_ran: "unknown",
};
const QUEUE_STATE: Record<OutboxType["state"], HealthState> = { ok: "ok", stuck: "degraded", dead: "down" };

export const workerHealth = (state: WorkerComponent["state"]): HealthState => WORKER_STATE[state];
export const jobHealth = (state: ScheduledJob["state"]): HealthState => JOB_STATE[state];
export const queueHealth = (state: OutboxType["state"]): HealthState => QUEUE_STATE[state];

/** Queue level of one process: tasks waiting and the longest wait among its task types. */
export function processQueue(component: string, types: readonly OutboxType[]): { pending: number; oldest: number } {
  const own = types.filter((t) => t.component === component);
  return {
    pending: own.reduce((sum, t) => sum + t.pending, 0),
    oldest: own.reduce((max, t) => Math.max(max, t.oldest_pending_age_seconds), 0),
  };
}

/** Task types with anything in the queue, worst first. */
export function busyTypes(types: readonly OutboxType[]): OutboxType[] {
  return types
    .filter((t) => t.pending + t.running + t.retrying + t.dead > 0)
    .sort((a, b) => rank(queueHealth(a.state)) - rank(queueHealth(b.state)));
}
