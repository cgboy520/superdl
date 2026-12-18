/** Shared by the finance page: tab allow-list, URL filter parsing and reading (each tab takes its filters other than ?tab= from here). */

import { useNavigate, getRouteApi } from "@tanstack/react-router";

const routeApi = getRouteApi("/_app/finance");

export const FINANCE_TABS = ["orders", "refunds", "invoices", "adjustments", "gaps", "anomalies"] as const;
export type FinanceTab = (typeof FINANCE_TABS)[number];

export const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
export const INVOICE_KINDS = ["ordinary", "special"] as const;
export type InvoiceKindFilter = (typeof INVOICE_KINDS)[number];
export const GAP_KINDS = ["hourly", "daily_disk"] as const;
export type GapKind = (typeof GAP_KINDS)[number];

export interface FinanceSearch {
  tab?: FinanceTab;
  day?: string;
  o_status?: string;
  o_no?: string;
  o_day?: string;
  r_status?: string;
  r_day?: string;
  r_channel?: string;
  o_view?: "purchases";
  p_uid?: number;
  p_no?: string;
  p_kind?: string;
  p_day?: string;
  i_status?: string;
  i_kind?: InvoiceKindFilter;
  i_q?: string;
  i_uid?: number;
  a_day?: string;
  a_uid?: number;
  g_kind?: GapKind;
  g_open?: "0";
}

/** A positive integer id from the URL (number or digit string), else undefined. */
export function idParam(value: unknown): number | undefined {
  if (typeof value === "number") return Number.isInteger(value) && value > 0 ? value : undefined;
  return typeof value === "string" && /^[1-9]\d{0,9}$/.test(value) ? Number(value) : undefined;
}

/** A trimmed search string of at most 64 characters from the URL, else undefined. */
export function textParam(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const v = value.trim();
  return v && v.length <= 64 ? v : undefined;
}

/** URL filter read/write shared by the tabs (replace, other keys kept). */
export function useFinanceFilters() {
  const navigate = useNavigate({ from: "/finance" });
  const search = routeApi.useSearch();
  const setFilters = (next: Partial<FinanceSearch>) =>
    void navigate({
      to: "/finance",
      replace: true,
      search: (prev) => ({ ...prev, ...next }),
    });
  return { search, setFilters };
}
