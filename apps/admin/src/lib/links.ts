/** Deep links between admin pages: the search contract each target page keeps. */

import type { Tier } from "@superdl/ui";

export interface AppLink {
  to: string;
  search?: Record<string, string | number | undefined>;
}

/** Sections of the settings page (`/settings?s=`), in navigation order by group. */
export const SETTINGS_GROUPS = [
  { group: "rules", sections: ["policies", "announcements", "legal"] },
  { group: "integrations", sections: ["captcha", "email", "sms", "real_name", "payment", "invoice"] },
  { group: "infrastructure", sections: ["registry", "storage", "cluster", "observability"] },
  { group: "site", sections: ["branding", "compliance", "support"] },
  { group: "security", sections: ["security", "admins"] },
] as const;

export type SettingsSection = (typeof SETTINGS_GROUPS)[number]["sections"][number];

export const SETTINGS_SECTIONS: readonly SettingsSection[] = SETTINGS_GROUPS.flatMap((g) => [...g.sections]);

export function isSettingsSection(value: unknown): value is SettingsSection {
  return typeof value === "string" && (SETTINGS_SECTIONS as readonly string[]).includes(value);
}

/** Platform-config group → the settings section that edits it (the three payment groups share one section). */
export function settingsSectionOfGroup(group: string): SettingsSection | undefined {
  if (group.startsWith("payment")) return "payment";
  return isSettingsSection(group) ? group : undefined;
}

export const links = {
  node: (name: string): AppLink => ({ to: "/nodes", search: { node: name } }),
  nodes: (filter?: { tier?: Tier; status?: string }): AppLink => ({ to: "/nodes", search: { ...filter } }),
  skus: (filter?: { tier?: Tier }): AppLink => ({ to: "/skus", search: { ...filter } }),
  user: (id: number): AppLink => ({ to: "/users", search: { q: String(id), tenant: id } }),
  instance: (uuid: string): AppLink => ({ to: "/instances", search: { q: uuid, instance: uuid } }),
  ticket: (id: number | string): AppLink => ({ to: "/tickets", search: { id: Number(id) } }),
  finance: (tab?: string): AppLink => ({ to: "/finance", search: { tab } }),
  invoice: (requestNo: string): AppLink => ({ to: "/finance", search: { tab: "invoices", i_q: requestNo } }),
  settings: (section?: SettingsSection): AppLink => ({ to: "/settings", search: { s: section } }),
  status: (component?: string): AppLink => ({ to: "/status", search: { c: component } }),
  alerts: (rule?: string): AppLink => ({ to: "/alerts", search: { rule } }),
  operations: (filter?: { request_id?: string; actor?: string; user?: number }): AppLink => ({
    to: "/logs",
    search: { ...filter },
  }),
  runtimeLogs: (filter?: { source?: string; request_id?: string }): AppLink => ({
    to: "/logs",
    search: { tab: "runtime", ...filter },
  }),
};

/** Where an object named by the backend (`{kind, id}` of a health check, an alert or a failed task) is handled. */
export function targetLink(kind: string | null | undefined, id: string | null | undefined): AppLink | null {
  switch (kind) {
    case "platform_config":
      return links.settings(id ? settingsSectionOfGroup(id) : undefined);
    case "nodes":
      return links.nodes();
    case "node":
      return id ? links.node(id) : links.nodes();
    case "skus":
      return links.skus();
    case "workers":
    case "queue":
      return { to: "/status", search: { c: undefined } };
    case "cluster_component":
      return links.status(id ?? undefined);
    case "finance":
      return links.finance(id ?? undefined);
    case "alerts":
      return links.alerts(id || undefined);
    case "logs":
      return links.runtimeLogs(id ? { source: id } : undefined);
    case "tenant":
    case "user": {
      const n = Number(id);
      return Number.isInteger(n) && n > 0 ? links.user(n) : null;
    }
    case "instance":
      return id ? links.instance(id) : null;
    case "ticket":
      return id ? links.ticket(id) : null;
    case "invoice":
      return id ? links.invoice(id) : links.finance("invoices");
    case "admin":
      return links.settings("admins");
    default:
      return null;
  }
}
