/** Sidebar menu visibility (aligned with the backend require_roles); keys narrowed to MenuKey. The groups (overview / resources / business / operations / settings) are the source of truth shared by the sidebar and the command palette. */

import {
  AlertOutlined,
  ApartmentOutlined,
  AuditOutlined,
  CloudDownloadOutlined,
  CloudServerOutlined,
  ClusterOutlined,
  CustomerServiceOutlined,
  DeploymentUnitOutlined,
  DashboardOutlined,
  GlobalOutlined,
  LineChartOutlined,
  PayCircleOutlined,
  TagsOutlined,
  TeamOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import type { ComponentType } from "react";

export const ALL_ROLES = ["admin", "ops", "finance", "readonly"] as const;

export type Role = (typeof ALL_ROLES)[number];

/** Role → locale key (admin.json roles.*) */
export const ROLE_LABEL_KEY = {
  admin: "roles.admin",
  ops: "roles.ops",
  finance: "roles.finance",
  readonly: "roles.readonly",
} as const satisfies Record<Role, string>;

export const MENU_ROLES = {
  "/": ALL_ROLES,
  "/nodes": ["admin", "ops", "readonly"],
  "/skus": ALL_ROLES,
  "/images": ["admin", "ops", "readonly"],

  "/users": ALL_ROLES,
  "/instances": ALL_ROLES,
  "/netgw": ALL_ROLES,
  "/public-ips": ALL_ROLES,
  "/finance": ["admin", "finance", "readonly"],
  "/tickets": ALL_ROLES,

  "/status": ALL_ROLES,
  "/monitoring": ALL_ROLES,
  "/alerts": ALL_ROLES,
  "/logs": ALL_ROLES,

  "/settings": ALL_ROLES,
} as const satisfies Record<string, readonly Role[]>;

export type MenuKey = keyof typeof MENU_ROLES;

export function canSeeMenu(key: MenuKey, role: string): boolean {
  return (MENU_ROLES[key] as readonly string[]).includes(role);
}

/** Menu groups: the single overview item and the single settings item carry no group title. */
export const MENU_GROUP_LABEL_KEY = {
  overview: "menu.groupOverview",
  resources: "menu.groupResources",
  business: "menu.groupBusiness",
  operations: "menu.groupOperations",
  settings: "menu.groupSettings",
} as const;

export type MenuGroup = keyof typeof MENU_GROUP_LABEL_KEY;

/** Groups rendered without a title in the sidebar. */
export const UNTITLED_GROUPS: readonly MenuGroup[] = ["overview", "settings"];

/** Sidebar menu items: shared by the _app.tsx sidebar and the CommandPalette; icon holds the component reference; group decides the sidebar and command palette grouping. */
export const MENU = [
  { key: "/", icon: DashboardOutlined, labelKey: "menu.overview", group: "overview" },
  { key: "/nodes", icon: ClusterOutlined, labelKey: "menu.nodes", group: "resources" },
  { key: "/skus", icon: TagsOutlined, labelKey: "menu.skus", group: "resources" },
  { key: "/images", icon: CloudDownloadOutlined, labelKey: "menu.images", group: "resources" },
  { key: "/users", icon: TeamOutlined, labelKey: "menu.users", group: "business" },
  { key: "/instances", icon: CloudServerOutlined, labelKey: "menu.instances", group: "business" },
  { key: "/netgw", icon: ApartmentOutlined, labelKey: "menu.netgw", group: "business" },
  { key: "/public-ips", icon: GlobalOutlined, labelKey: "menu.publicIps", group: "business" },
  { key: "/finance", icon: PayCircleOutlined, labelKey: "menu.finance", group: "business" },
  { key: "/tickets", icon: CustomerServiceOutlined, labelKey: "menu.tickets", group: "business" },
  { key: "/status", icon: DeploymentUnitOutlined, labelKey: "menu.status", group: "operations" },
  { key: "/monitoring", icon: LineChartOutlined, labelKey: "menu.monitoring", group: "operations" },
  { key: "/alerts", icon: AlertOutlined, labelKey: "menu.alerts", group: "operations" },
  { key: "/logs", icon: AuditOutlined, labelKey: "menu.logs", group: "operations" },
  { key: "/settings", icon: SettingOutlined, labelKey: "menu.settings", group: "settings" },
] as const satisfies readonly {
  key: MenuKey;
  icon: ComponentType;
  labelKey: string;
  group: MenuGroup;
}[];

export type MenuItem = (typeof MENU)[number];

/** Group order (sidebar rendering order) */
export const MENU_GROUP_ORDER: readonly MenuGroup[] = ["overview", "resources", "business", "operations", "settings"];
