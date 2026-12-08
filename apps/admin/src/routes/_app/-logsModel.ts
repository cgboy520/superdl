/** Logs page in display terms: the URL contract of both tabs, what a record's detail shows, the time window of a
 *  runtime log query. */

import type { AuditFilters } from "../../api";

export const LOG_TABS = ["operations", "runtime"] as const;
export type LogTab = (typeof LOG_TABS)[number];

/** Operation record views: one audit category each, or every category. */
export const RECORD_VIEWS = ["operator", "tenant", "auth", "all"] as const;
export type RecordView = (typeof RECORD_VIEWS)[number];

export const RESULTS = ["ok", "failed"] as const;
export const LOG_SOURCES = ["api", "worker", "gateway", "events"] as const;
export type LogSource = (typeof LOG_SOURCES)[number];
export const LOG_LEVELS = ["error", "warning", "info", "debug"] as const;
export type LogLevel = (typeof LOG_LEVELS)[number];

/** Window choices (seconds); the 7-day one is offered only with a request id. */
export const LOG_WINDOWS = { "15m": 900, "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800 } as const;
export type LogWindow = keyof typeof LOG_WINDOWS;
export const DEFAULT_WINDOW: LogWindow = "1h";

/** Sources whose lines are structured: only these can be filtered by level and by process. */
export const STRUCTURED_SOURCES: readonly LogSource[] = ["api", "worker"];

export interface LogsSearch {
  tab?: LogTab;
  /** Shared by both tabs. */
  q?: string;
  request_id?: string;
  /** Operation records. */
  view?: RecordView;
  actor?: string;
  /** Records of what one user did. */
  user?: number;
  action?: string;
  result?: (typeof RESULTS)[number];
  since?: string;
  until?: string;
  /** Runtime logs. */
  source?: LogSource;
  component?: string;
  level?: LogLevel;
  window?: LogWindow;
}

const text = (v: unknown, max: number): string | undefined => {
  const s = typeof v === "string" ? v.trim().slice(0, max) : typeof v === "number" ? String(v) : "";
  return s || undefined;
};
const oneOf = <T extends string>(all: readonly T[], v: unknown): T | undefined => all.find((x) => x === v);
const iso = (v: unknown): string | undefined =>
  typeof v === "string" && v !== "" && !Number.isNaN(Date.parse(v)) ? v : undefined;

export function logsValidateSearch(search: Record<string, unknown>): LogsSearch {
  const tab = oneOf(LOG_TABS, search.tab);
  const window = oneOf(Object.keys(LOG_WINDOWS) as LogWindow[], search.window);
  const source = oneOf(LOG_SOURCES, search.source);
  return {
    tab: tab === "runtime" ? tab : undefined,
    q: text(search.q, 200),
    request_id: text(search.request_id, 64),
    view: oneOf(RECORD_VIEWS, search.view),
    actor: text(search.actor, 64),
    user: Number.isInteger(Number(search.user)) && Number(search.user) > 0 ? Number(search.user) : undefined,
    action: text(search.action, 96),
    result: oneOf(RESULTS, search.result),
    since: iso(search.since),
    until: iso(search.until),
    source: source === "api" ? undefined : source,
    component: text(search.component, 16),
    level: oneOf(LOG_LEVELS, search.level),
    window: window === DEFAULT_WINDOW ? undefined : window,
  };
}

/** The view a record search opens on: a request id or one user looks in every category, otherwise operator actions. */
export function recordView(search: Pick<LogsSearch, "view" | "request_id" | "user">): RecordView {
  return search.view ?? (search.request_id || search.user ? "all" : "operator");
}

/** The record list and its CSV export ask the server with the same filters. */
export function recordFilters(search: LogsSearch): AuditFilters {
  const view = recordView(search);
  return {
    category: view === "all" ? undefined : [view],
    actor: search.actor,
    ...(search.user ? { actor_type: "user" as const, actor_id: String(search.user) } : {}),
    action_key: search.action,
    result: search.result,
    q: search.q,
    request_id: search.request_id,
    since: search.since,
    until: search.until,
  };
}

/** `user:12` → kind and id; a target without a kind keeps its text as the id. */
export function parseTarget(target: string | null | undefined): { kind: string | null; id: string } | null {
  if (!target) return null;
  const at = target.indexOf(":");
  return at > 0 ? { kind: target.slice(0, at), id: target.slice(at + 1) } : { kind: null, id: target };
}

/** Kinds whose id names what was done (`audit:export`, `cluster:test-connection`): the operation column already says it, the kind stands alone. */
const KIND_ONLY = new Set(["audit", "invoice-identity", "tenant-realname", "cluster"]);

/** Copy key of a legal document, by the document key a `legal:<doc>:<locale>` target carries. */
export const LEGAL_DOC_LABEL_KEY: Record<string, string> = {
  terms: "settings.legal.docTerms",
  privacy: "settings.legal.docPrivacy",
  deletion_notice: "settings.legal.docDeletionNotice",
};

/** Object column text: the kind in words before the id. A target that is only a kind (`policies`), or whose id repeats the operation, shows the kind's label alone; an id that is itself a code (an alert rule, a legal document) is worded by `idLabel`. */
export function targetText(
  target: { kind: string | null; id: string },
  kindLabel: (kind: string) => string | null,
  idLabel: (kind: string, id: string) => string | null = () => null,
): string {
  if (target.kind === null) return kindLabel(target.id) ?? target.id;
  const kind = kindLabel(target.kind) ?? target.kind;
  if (KIND_ONLY.has(target.kind)) return kind;
  return `${kind} ${idLabel(target.kind, target.id) ?? target.id}`;
}

export interface DetailView {
  reason: string | null;
  /** Changed fields with their value before and after. */
  changes: { key: string; before: string; after: string }[];
  /** Everything else the record carries. */
  facts: { key: string; value: string }[];
}

const show = (v: unknown): string => (v == null ? "" : typeof v === "string" ? v : JSON.stringify(v));
const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** Splits a record's detail into the reason, the before / after pairs and the remaining facts. */
export function detailView(detail: Record<string, unknown> | null | undefined): DetailView {
  const out: DetailView = { reason: null, changes: [], facts: [] };
  if (!detail) return out;
  const before = isRecord(detail.before) ? detail.before : {};
  const after = isRecord(detail.after) ? detail.after : {};
  for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
    out.changes.push({ key, before: show(before[key]), after: show(after[key]) });
  }
  for (const [key, value] of Object.entries(detail)) {
    if (key === "reason") out.reason = typeof value === "string" && value ? value : null;
    else if (key !== "before" && key !== "after" && value != null && value !== "") {
      out.facts.push({ key, value: show(value) });
    }
  }
  return out;
}

/** Start of a runtime log query: `window` back from the moment the query was asked. */
export function windowSince(window: LogWindow, asOf: number): string {
  return new Date(asOf - LOG_WINDOWS[window] * 1000).toISOString();
}

/** The window a query uses: the 7-day one needs a request id, otherwise it falls back to 24 hours. */
export function effectiveWindow(window: LogWindow | undefined, requestId: string | undefined): LogWindow {
  const chosen = window ?? DEFAULT_WINDOW;
  return chosen === "7d" && !requestId ? "24h" : chosen;
}
