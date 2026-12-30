/** Settings page model: sections per role, the platform-configuration cards and fields of a section, unfinished items, pending changes, policy groups. */

import type { PlatformConfigItem } from "../../api";
import { SETTINGS_GROUPS, settingsSectionOfGroup, type SettingsSection } from "../../lib/links";

export type ConfigGroup = PlatformConfigItem["group"];
export type SettingsGroup = (typeof SETTINGS_GROUPS)[number]["group"];

/** A configuration finding of the server; its English `message` is never read. */
export interface ConfigWarning {
  key: string;
  level: "error" | "warning";
  code?: string;
  params?: Record<string, string>;
}

/** What renders each section: its own panel, or the platform-configuration form. */
export const SECTION_KIND = {
  policies: "policies",
  announcements: "announcements",
  legal: "legal",
  captcha: "config",
  email: "config",
  sms: "config",
  real_name: "config",
  payment: "config",
  invoice: "config",
  registry: "config",
  storage: "config",
  cluster: "config",
  observability: "config",
  branding: "config",
  compliance: "config",
  support: "config",
  security: "config",
  admins: "admins",
} as const satisfies Record<SettingsSection, "policies" | "announcements" | "legal" | "admins" | "config">;

/** Help topic opened from the foot of a section. */
export const SECTION_HELP = {
  policies: "settings.policy",
  captcha: "settings.captcha",
  email: "settings.email",
  sms: "settings.sms",
  real_name: "settings.realname",
  invoice: "settings.invoice",
  registry: "settings.registry",
  storage: "settings.storage",
  cluster: "settings.cluster",
  observability: "settings.monitoring",
  branding: "settings.site",
  compliance: "settings.site",
  support: "settings.site",
  security: "settings.security",
  admins: "admins.role",
} as const satisfies Partial<Record<SettingsSection, string>>;

export function sectionHelp(section: SettingsSection): string | undefined {
  return (SECTION_HELP as Partial<Record<SettingsSection, string>>)[section];
}

/** Help topic of a payment channel card. */
export const CHANNEL_HELP = {
  payment_stripe: "settings.stripe",
  payment_alipay: "settings.alipay",
  payment_wechat: "settings.wechat",
} as const satisfies Partial<Record<ConfigGroup, string>>;

export function isConfigSection(section: SettingsSection): boolean {
  return SECTION_KIND[section] === "config";
}

/** Platform configuration is read by the super admin only; the other sections by every role. */
export function canReadSection(section: SettingsSection, role: string): boolean {
  return role === "admin" || !isConfigSection(section);
}

export function groupsForRole(role: string): { group: SettingsGroup; sections: SettingsSection[] }[] {
  return SETTINGS_GROUPS.map((g) => ({
    group: g.group,
    sections: g.sections.filter((s) => canReadSection(s, role)),
  })).filter((g) => g.sections.length > 0);
}

export function sectionsForRole(role: string): SettingsSection[] {
  return groupsForRole(role).flatMap((g) => g.sections);
}

/** The requested section when the role reads it, otherwise the first one it reads. */
export function resolveSection(requested: SettingsSection | undefined, role: string): SettingsSection {
  if (requested && canReadSection(requested, role)) return requested;
  return sectionsForRole(role)[0] ?? "policies";
}

/** Display order of the platform-configuration groups; a section shows its groups in this order. */
const GROUP_ORDER: Record<ConfigGroup, number> = {
  security: 0,
  captcha: 1,
  email: 2,
  sms: 3,
  real_name: 4,
  payment_stripe: 5,
  payment_alipay: 6,
  payment_wechat: 7,
  invoice: 8,
  registry: 9,
  storage: 10,
  cluster: 11,
  observability: 12,
  branding: 13,
  compliance: 14,
  support: 15,
};
export const CONFIG_GROUPS = (Object.keys(GROUP_ORDER) as ConfigGroup[]).sort(
  (a, b) => GROUP_ORDER[a] - GROUP_ORDER[b],
);

export function groupsOfSection(section: SettingsSection): ConfigGroup[] {
  return CONFIG_GROUPS.filter((g) => settingsSectionOfGroup(g) === section);
}

/** Switches of the security group shown again at the top of the section they turn on. */
const SECTION_SWITCHES: Partial<Record<SettingsSection, readonly string[]>> = {
  captcha: ["captcha_enabled"],
  real_name: ["real_name_enabled", "real_name_required_for_recharge"],
};

/** A payment channel shows its credentials once its switch is on. */
const CHANNEL_SWITCH: Partial<Record<ConfigGroup, string>> = {
  payment_stripe: "payment_stripe_enabled",
  payment_alipay: "payment_alipay_enabled",
  payment_wechat: "payment_wechat_enabled",
};

const CAPTCHA_ALIYUN = ["captcha_scene_id", "captcha_prefix", "captcha_access_key_id", "captcha_access_key_secret"];
const CAPTCHA_TURNSTILE = ["captcha_turnstile_site_key", "captcha_turnstile_secret_key"];
const EMAIL_ALIYUN = ["email_access_key_id", "email_access_key_secret", "email_template_verify"];
const SMS_TWILIO = ["sms_twilio_account_sid", "sms_twilio_auth_token", "sms_twilio_from"];
const INVOICE_NUONUO = ["invoice_nuonuo_app_key", "invoice_nuonuo_app_secret"];
const INVOICE_BAIWANG_CREDENTIALS = [
  "invoice_baiwang_app_key",
  "invoice_baiwang_app_secret",
  "invoice_baiwang_username",
  "invoice_baiwang_password",
  "invoice_baiwang_user_salt",
];
const INVOICE_BAIWANG = [...INVOICE_BAIWANG_CREDENTIALS, "invoice_baiwang_terminal_code"];

/** Fields that belong to one provider choice: [provider field, its value, fields]. */
const PROVIDER_FIELDS: readonly (readonly [string, string, readonly string[]])[] = [
  ["captcha_provider", "aliyun", CAPTCHA_ALIYUN],
  ["captcha_provider", "turnstile", CAPTCHA_TURNSTILE],
  ["sms_provider", "aliyun", ["sms_access_key_id", "sms_access_key_secret", "sms_sign_name", "sms_template_verify"]],
  ["sms_provider", "twilio", SMS_TWILIO],
  [
    "email_provider",
    "smtp",
    ["smtp_host", "smtp_port", "smtp_security", "smtp_username", "smtp_password", "email_reply_to"],
  ],
  ["email_provider", "aliyun", EMAIL_ALIYUN],
  ["invoice_provider", "nuonuo", INVOICE_NUONUO],
  ["invoice_provider", "baiwang", INVOICE_BAIWANG],
];

export type ValueOf = (key: string) => string;

/** Saved value of a field ("" when unset or a secret). */
export function savedValues(byKey: Map<string, PlatformConfigItem>): ValueOf {
  return (key) => byKey.get(key)?.value ?? "";
}

/** Value a field would have after saving: the draft when there is one. */
export function effectiveValues(byKey: Map<string, PlatformConfigItem>, draft: Record<string, string>): ValueOf {
  return (key) => draft[key] ?? byKey.get(key)?.value ?? "";
}

/** Hidden: fields of another provider, credentials of a channel that is off, a choice with a single option. */
export function fieldVisible(item: PlatformConfigItem, value: ValueOf): boolean {
  if (item.kind === "choice" && item.choices.length < 2) return false;
  const gate = CHANNEL_SWITCH[item.group];
  if (gate && item.key !== gate && value(gate) !== "true") return false;
  const owner = PROVIDER_FIELDS.find(([, , fields]) => fields.includes(item.key));
  if (!owner) return true;
  const chosen = value(owner[0]);
  return chosen === "" || chosen === owner[1];
}

function fieldRank(item: PlatformConfigItem): number {
  if (item.kind === "bool") return 0;
  return item.key.endsWith("_provider") ? 1 : 2;
}

export interface ConfigCard {
  group: ConfigGroup;
  items: PlatformConfigItem[];
}

/** Cards of a section: one per platform-configuration group, switches first, then the provider choice, then the server's order. */
export function cardsOfSection(section: SettingsSection, items: PlatformConfigItem[]): ConfigCard[] {
  const extra = SECTION_SWITCHES[section] ?? [];
  return groupsOfSection(section).map((group, index) => ({
    group,
    items: [
      ...(index === 0 ? items.filter((it) => extra.includes(it.key)) : []),
      ...items.filter((it) => it.group === group),
    ].sort((a, b) => fieldRank(a) - fieldRank(b)),
  }));
}

export function keysOfSection(section: SettingsSection, items: PlatformConfigItem[]): string[] {
  return cardsOfSection(section, items).flatMap((card) => card.items.map((it) => it.key));
}

/** Findings shown in a section: the ones about a field the section renders. */
export function warningsOfSection(
  section: SettingsSection,
  items: PlatformConfigItem[],
  warnings: ConfigWarning[],
): ConfigWarning[] {
  const keys = new Set(keysOfSection(section, items));
  return warnings.filter((w) => keys.has(w.key));
}

/** Fields an "incomplete credentials" finding asks for; the saved provider picks the set. */
export function requiredFields(code: string, saved: ValueOf): readonly string[] {
  switch (code) {
    case "config.captcha_credentials":
      return saved("captcha_provider") === "turnstile" ? CAPTCHA_TURNSTILE : CAPTCHA_ALIYUN;
    case "config.real_name_credentials":
      return ["real_name_access_key_id", "real_name_access_key_secret"];
    case "config.sms_credentials":
      return SMS_TWILIO;
    case "config.email_settings":
      return saved("email_provider") === "aliyun" ? [...EMAIL_ALIYUN, "email_from"] : ["smtp_host", "email_from"];
    case "config.registry_secret":
      return ["registry_robot_secret"];
    case "config.stripe_credentials":
      return ["stripe_secret_key", "stripe_webhook_secret"];
    case "config.invoice_credentials":
      return saved("invoice_provider") === "baiwang" ? INVOICE_BAIWANG_CREDENTIALS : INVOICE_NUONUO;
    case "config.invoice_seller_incomplete":
      return ["invoice_seller_tax_id", "invoice_item_name", "invoice_tax_code", "invoice_tax_rate", "company_name"];
    default:
      return [];
  }
}

export interface Pending {
  /** Keys of the fields still to fill in. */
  fields: string[];
  /** Findings that are not about an empty field, named by their cause. */
  causes: ConfigWarning[];
}

/** What a section still lacks: the empty fields a finding asks for, else its cause; a finding without cause copy names its own field. */
export function pendingOf(
  warnings: ConfigWarning[],
  byKey: Map<string, PlatformConfigItem>,
  knownCause: (code: string) => boolean,
): Pending {
  const fields: string[] = [];
  const causes: ConfigWarning[] = [];
  const saved = savedValues(byKey);
  for (const w of warnings) {
    const missing = requiredFields(w.code ?? "", saved).filter((k) => !byKey.get(k)?.configured);
    if (missing.length > 0) fields.push(...missing.filter((k) => !fields.includes(k)));
    else if (w.code && knownCause(w.code)) causes.push(w);
    else if (!fields.includes(w.key)) fields.push(w.key);
  }
  return { fields, causes };
}

/** Draft entries that differ from what is saved; an empty draft clears a value set here, a secret is sent only when typed. */
export function changedEntries(
  draft: Record<string, string>,
  byKey: Map<string, PlatformConfigItem>,
): [string, string][] {
  return Object.entries(draft).filter(([key, value]) => {
    const item = byKey.get(key);
    if (!item) return false;
    if (item.kind === "secret") return value !== "";
    if (value === "") return item.source === "override";
    return value !== (item.value ?? "");
  });
}

/** Protections (switches of the security group) a change turns off. */
export function turnedOff(changed: [string, string][], byKey: Map<string, PlatformConfigItem>): string[] {
  return changed
    .filter(([key, value]) => {
      const item = byKey.get(key);
      return item?.group === "security" && item.kind === "bool" && value === "false" && item.value === "true";
    })
    .map(([key]) => key);
}

/** A switch that only works with another one on. */
const SWITCH_REQUIRES: Record<string, string> = { real_name_required_for_recharge: "real_name_enabled" };

/** [switch, the switch it needs] for every pair a change would leave on / off. */
export function brokenPairs(value: ValueOf): [string, string][] {
  return Object.entries(SWITCH_REQUIRES).filter(([key, needs]) => value(key) === "true" && value(needs) !== "true");
}

export type RefusalKind = "format" | "production";

/** The field a refused save names: the server's validation sentence starts with the setting key. */
export function refusalOf(
  message: string | undefined,
  keys: readonly string[],
): { key: string; kind: RefusalKind } | null {
  if (!message) return null;
  const key = [...keys].sort((a, b) => b.length - a.length).find((k) => message.startsWith(`${k} `));
  if (!key) return null;
  return { key, kind: message.includes("forbidden in production") ? "production" : "format" };
}

/** Format examples shown as placeholders (not translated). */
export const FIELD_EXAMPLES: Record<string, string> = {
  smtp_host: "smtp.example.com",
  smtp_port: "587",
  email_from: "no-reply@example.com",
  email_template_verify: "123456",
  email_reply_to: "support@example.com",
  sms_template_verify: "SMS_123456789",
  sms_twilio_account_sid: "AC…",
  sms_twilio_from: "+14155550123",
  wechat_appid: "wx…",
  wechat_public_key_id: "PUB_KEY_ID_…",
  alipay_seller_id: "2088…",
  stripe_secret_key: "sk_live_…",
  stripe_webhook_secret: "whsec_…",
  company_phone: "400-800-1234",
  invoice_seller_tax_id: "91310000MA1K0000X0",
  invoice_tax_code: "3040201000000000000",
  invoice_tax_rate: "6",
  business_license_url: "https://",
  support_email: "support@example.com",
  cluster_server_url: "https://10.0.0.1:6443",
  cluster_agent_version: "v1.36.7+k3s1",
  node_driver_version: "580",
  registry_host: "harbor.example.com",
  registry_robot_name: "robot$superdl",
  registry_push_robot_name: "robot$superdl-push",
  registry_proxy_projects: "docker.io=dockerhub",
  image_allowed_registries: "docker.io/",
  grafana_url: "https://grafana.example.com",
};

export type PolicyGroup = "quota" | "pricing" | "arrears" | "prewarm" | "other";

/** Policy parameters by group, in display order; a key the page does not know lands in "other". */
const POLICY_LAYOUT: readonly (readonly [PolicyGroup, readonly string[]])[] = [
  [
    "quota",
    [
      "max_instances_per_user",
      "max_gpus_per_user",
      "max_vcpus_per_user",
      "gpu_node_cpu_instance_vcpu_cap",
      "max_public_ips_per_user",
      "max_disks_per_user",
      "max_disk_gb_per_user",
      "disk_min_gb",
      "disk_max_gb",
      "max_custom_images_per_user",
      "max_custom_image_gb_per_user",
      "custom_image_max_upload_gb",
    ],
  ],
  [
    "pricing",
    [
      "recharge_min",
      "recharge_max",
      "recharge_presets",
      "invoice_min_amount",
      "disk_price_gb_month",
      "public_ip_price_month",
      "period_discount_day",
      "period_discount_week",
      "period_discount_month",
      "period_discount_year",
      "spot_discount_pct",
    ],
  ],
  [
    "arrears",
    [
      "afford_cover_hours",
      "freeze_grace_hours",
      "disk_grace_days",
      "disk_frozen_days",
      "period_expire_warn_days",
      "spot_grace_seconds",
    ],
  ],
  ["prewarm", ["prewarm_min_coverage_pct", "prewarm_recheck_hours"]],
];

/** The server's policy keys laid out by group; empty groups are left out. */
export function policyGroups(keys: readonly string[]): { group: PolicyGroup; keys: string[] }[] {
  const known = new Set(POLICY_LAYOUT.flatMap(([, list]) => list));
  const out: { group: PolicyGroup; keys: string[] }[] = POLICY_LAYOUT.map(([group, list]) => ({
    group,
    keys: list.filter((k) => keys.includes(k)),
  }));
  out.push({ group: "other", keys: keys.filter((k) => !known.has(k)) });
  return out.filter((g) => g.keys.length > 0);
}

export interface PolicySpec {
  kind: string;
  min: string | null;
  max: string | null;
}

export type PolicyProblem = "empty" | "number" | "integer" | "range";

/** Client-side check of a policy value against the server's kind and range. */
export function policyProblem(value: string, spec: PolicySpec | undefined): PolicyProblem | null {
  const v = value.trim();
  if (v === "") return "empty";
  if (!spec || spec.kind === "str") return null;
  if (!/^\d+(\.\d+)?$/.test(v)) return "number";
  if (spec.kind === "int" && !/^\d+$/.test(v)) return "integer";
  const n = Number(v);
  if (spec.min != null && n < Number(spec.min)) return "range";
  if (spec.max != null && n > Number(spec.max)) return "range";
  return null;
}
