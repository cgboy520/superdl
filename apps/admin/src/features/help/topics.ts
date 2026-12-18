/** Admin help: article groups in menu order, and the topics each console page lists in the quick-help panel. A topic id is `group.section`: the article file name and a heading id inside it. */

export const HELP_GROUPS = [
  "help",
  "overview",
  "nodes",
  "types",
  "skus",
  "images",
  "users",
  "instances",
  "netgw",
  "publicip",
  "finance",
  "tickets",
  "status",
  "monitor",
  "alerts",
  "logs",
  "settings",
  "admins",
] as const;

export type HelpGroup = (typeof HELP_GROUPS)[number];

export function isHelpGroup(value: string): value is HelpGroup {
  return (HELP_GROUPS as readonly string[]).includes(value);
}

/** Path of the help centre. */
export const HELP_PATH = "/help";

/** The topic the help centre opens on, and the list shown on pages without topics of their own. */
export const DEFAULT_TOPICS = ["help.start", "help.roles", "help.record"] as const;

/** Console page path → topic ids in display order. */
export const PAGE_TOPICS = {
  "/": ["overview.read", "overview.todo", "overview.usage", "help.start"],
  "/nodes": [
    "nodes.types",
    "nodes.add",
    "nodes.install",
    "nodes.offline",
    "nodes.switch",
    "nodes.cordon",
    "nodes.remove",
    "types.cards",
  ],
  "/skus": ["skus.new", "skus.share", "skus.price", "skus.onoff", "types.auto", "types.cpu"],
  "/images": ["images.add", "images.prewarm", "images.failed", "images.user"],
  "/users": ["users.kyc", "users.reveal", "users.freeze", "users.delete", "users.quota", "users.orgs"],
  "/instances": ["instances.check", "instances.stop", "instances.reclaim", "instances.logs"],
  "/netgw": ["netgw.what", "netgw.delete"],
  "/public-ips": ["publicip.add", "publicip.price", "publicip.release", "publicip.records"],
  "/finance": [
    "finance.orders",
    "finance.adjust",
    "finance.refund",
    "finance.invoice",
    "finance.redflush",
    "finance.anomaly",
    "finance.reversal",
    "finance.gap",
  ],
  "/tickets": ["tickets.reply", "tickets.lookup"],
  "/status": [
    "status.read",
    "status.states",
    "status.journeys",
    "status.components",
    "status.workers",
    "status.failed",
    "status.diag",
  ],
  "/monitoring": ["monitor.read", "monitor.range", "monitor.nodata", "monitor.temp"],
  "/alerts": ["alerts.model", "alerts.level", "alerts.node-down", "alerts.delivery"],
  "/logs": ["logs.audit", "logs.export", "logs.runtime", "logs.reqid", "logs.tenant"],
  "/settings": [
    "settings.secret",
    "settings.test",
    "settings.policy",
    "settings.quota",
    "settings.recharge",
    "settings.captcha",
    "settings.email",
    "settings.sms",
    "settings.realname",
    "settings.alipay",
    "settings.wechat",
    "settings.stripe",
    "settings.invoice",
    "settings.registry",
    "settings.storage",
    "settings.cluster",
    "settings.monitoring",
    "settings.site",
    "settings.security",
    "settings.identity",
    "admins.new",
    "admins.mfa",
    "admins.role",
  ],
} as const satisfies Record<string, readonly string[]>;

export type PageKey = keyof typeof PAGE_TOPICS;

/** Topics every settings section that holds credentials lists after its own. */
const SETTINGS_COMMON = ["settings.secret", "settings.test"] as const;

/** Settings section (the `s` search parameter of /settings) → topic ids in display order. */
export const SETTINGS_SECTION_TOPICS: Record<string, readonly string[]> = {
  policies: ["settings.policy", "settings.quota", "settings.recharge", "settings.invoice"],
  captcha: ["settings.captcha", "settings.security", ...SETTINGS_COMMON],
  email: ["settings.email", ...SETTINGS_COMMON],
  sms: ["settings.sms", ...SETTINGS_COMMON],
  real_name: ["settings.realname", "settings.security", "users.kyc", ...SETTINGS_COMMON],
  payment: ["settings.alipay", "settings.wechat", "settings.stripe", "settings.recharge", ...SETTINGS_COMMON],
  invoice: ["settings.invoice", "finance.invoice", "finance.redflush"],
  registry: ["settings.registry", "images.add", ...SETTINGS_COMMON],
  storage: ["settings.storage", ...SETTINGS_COMMON],
  cluster: ["settings.cluster", "nodes.add", ...SETTINGS_COMMON],
  observability: ["settings.monitoring", "alerts.delivery", "monitor.range"],
  branding: ["settings.site"],
  compliance: ["settings.site", "settings.identity"],
  support: ["settings.site"],
  security: ["settings.security", "admins.mfa"],
  admins: ["admins.new", "admins.role", "admins.mfa", "help.roles"],
};

const PAGE_KEYS = (Object.keys(PAGE_TOPICS) as PageKey[]).sort((a, b) => b.length - a.length);

/** The page a path belongs to: the longest page path that is the path itself or one of its parents. */
export function pageKeyOf(pathname: string): PageKey | undefined {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  return PAGE_KEYS.find((key) => (key === "/" ? path === "/" : path === key || path.startsWith(`${key}/`)));
}

/** Topic ids the quick-help panel lists on a path; `section` is the settings section in view, if any. */
export function topicsForPath(pathname: string, section?: string): readonly string[] {
  const key = pageKeyOf(pathname);
  if (!key) return DEFAULT_TOPICS;
  const ofSection = key === "/settings" && section ? SETTINGS_SECTION_TOPICS[section] : undefined;
  return ofSection ?? PAGE_TOPICS[key];
}

/** URL of the help centre, on one topic when given. */
export function helpHref(topicId?: string | null): string {
  return topicId ? `${HELP_PATH}?topic=${encodeURIComponent(topicId)}` : HELP_PATH;
}
