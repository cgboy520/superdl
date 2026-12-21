/** Settings page model: who sees which section, what a section renders, what it still lacks, what a save sends. */
import { describe, expect, it } from "vitest";

import type { PlatformConfigItem } from "../../api";
import { SETTINGS_SECTION_TOPICS } from "../../features/help/topics";
import { SETTINGS_SECTIONS, settingsSectionOfGroup } from "../../lib/links";
import {
  brokenPairs,
  cardsOfSection,
  changedEntries,
  CHANNEL_HELP,
  CONFIG_GROUPS,
  type ConfigGroup,
  type ConfigWarning,
  effectiveValues,
  fieldVisible,
  groupsForRole,
  groupsOfSection,
  isConfigSection,
  pendingOf,
  policyGroups,
  policyProblem,
  refusalOf,
  resolveSection,
  SECTION_HELP,
  SECTION_KIND,
  sectionsForRole,
  turnedOff,
  warningsOfSection,
} from "./-settingsModel";

function item(
  key: string,
  group: ConfigGroup,
  kind: PlatformConfigItem["kind"] = "str",
  over: Partial<PlatformConfigItem> = {},
): PlatformConfigItem {
  return {
    key,
    group,
    kind,
    choices: [],
    configured: false,
    hint: "",
    preview: null,
    source: "unset",
    updated_at: null,
    value: kind === "secret" ? null : "",
    ...over,
  };
}

const on = { value: "true", configured: true, source: "override" } as const;

/** The captcha, security and Stripe fields in the server's order. */
const ITEMS: PlatformConfigItem[] = [
  item("captcha_enabled", "security", "bool", on),
  item("admin_mfa_enabled", "security", "bool", on),
  item("real_name_enabled", "security", "bool", { value: "false" }),
  item("real_name_required_for_recharge", "security", "bool", { value: "false" }),
  item("payment_stripe_enabled", "payment_stripe", "bool", { value: "false" }),
  item("stripe_secret_key", "payment_stripe", "secret"),
  item("stripe_webhook_secret", "payment_stripe", "secret"),
  item("payment_alipay_enabled", "payment_alipay", "bool", { value: "false" }),
  item("payment_wechat_enabled", "payment_wechat", "bool", { value: "false" }),
  item("captcha_scene_id", "captcha", "str", { value: "scene-1", configured: true, source: "override" }),
  item("captcha_prefix", "captcha"),
  item("captcha_access_key_id", "captcha"),
  item("captcha_access_key_secret", "captcha", "secret"),
  item("captcha_provider", "captcha", "choice", { value: "aliyun", choices: ["aliyun", "turnstile"] }),
  item("captcha_turnstile_site_key", "captcha"),
  item("captcha_turnstile_secret_key", "captcha", "secret"),
  item("kyc_provider", "real_name", "choice", { value: "aliyun_face", choices: ["aliyun_face"] }),
];
const BY_KEY = new Map(ITEMS.map((it) => [it.key, it]));
const keysOf = (items: PlatformConfigItem[]) => items.map((it) => it.key);

describe("sections a role sees", () => {
  it("the super admin sees every section, each with something to render", () => {
    expect(sectionsForRole("admin")).toEqual(SETTINGS_SECTIONS);
    for (const section of SETTINGS_SECTIONS) {
      expect(SECTION_KIND[section], section).toBeTruthy();
      if (isConfigSection(section)) expect(groupsOfSection(section).length, section).toBeGreaterThan(0);
    }
  });

  it("every platform-configuration group is edited in exactly one section", () => {
    for (const group of CONFIG_GROUPS) {
      const section = settingsSectionOfGroup(group);
      expect(section && isConfigSection(section), group).toBe(true);
    }
    expect(groupsOfSection("payment")).toEqual(["payment_stripe", "payment_alipay", "payment_wechat"]);
  });

  it.each(["ops", "finance", "readonly"])("%s sees no platform configuration", (role) => {
    expect(sectionsForRole(role)).toEqual(["policies", "announcements", "legal", "admins"]);
    expect(groupsForRole(role).map((g) => g.group)).toEqual(["rules", "security"]);
  });

  it("a link to a section the role cannot read opens the first one it can", () => {
    expect(resolveSection("captcha", "ops")).toBe("policies");
    expect(resolveSection("captcha", "admin")).toBe("captcha");
    expect(resolveSection("admins", "readonly")).toBe("admins");
    expect(resolveSection(undefined, "admin")).toBe("policies");
  });

  it("the help link of a section opens a topic the quick help lists for it", () => {
    for (const [section, topic] of Object.entries(SECTION_HELP)) {
      expect(SETTINGS_SECTION_TOPICS[section], section).toContain(topic);
    }
    for (const topic of Object.values(CHANNEL_HELP)) expect(SETTINGS_SECTION_TOPICS.payment).toContain(topic);
  });
});

describe("fields of a section", () => {
  it("the captcha section starts with its switch and provider, the security section holds the four switches", () => {
    const [captcha] = cardsOfSection("captcha", ITEMS);
    expect(keysOf(captcha?.items ?? []).slice(0, 3)).toEqual([
      "captcha_enabled",
      "captcha_provider",
      "captcha_scene_id",
    ]);
    expect(keysOf(cardsOfSection("security", ITEMS)[0]?.items ?? [])).toEqual([
      "captcha_enabled",
      "admin_mfa_enabled",
      "real_name_enabled",
      "real_name_required_for_recharge",
    ]);
    expect(cardsOfSection("payment", ITEMS).map((card) => card.group)).toEqual([
      "payment_stripe",
      "payment_alipay",
      "payment_wechat",
    ]);
  });

  it("shows the fields of the chosen provider only, following an unsaved choice", () => {
    const visible = (draft: Record<string, string>) =>
      keysOf(ITEMS.filter((it) => it.group === "captcha" && fieldVisible(it, effectiveValues(BY_KEY, draft))));
    expect(visible({})).toEqual([
      "captcha_scene_id",
      "captcha_prefix",
      "captcha_access_key_id",
      "captcha_access_key_secret",
      "captcha_provider",
    ]);
    expect(visible({ captcha_provider: "turnstile" })).toEqual([
      "captcha_provider",
      "captcha_turnstile_site_key",
      "captcha_turnstile_secret_key",
    ]);
  });

  it("hides the credentials of a payment channel until it is switched on, and a choice with one option", () => {
    const stripe = (draft: Record<string, string>) =>
      keysOf(ITEMS.filter((it) => it.group === "payment_stripe" && fieldVisible(it, effectiveValues(BY_KEY, draft))));
    expect(stripe({})).toEqual(["payment_stripe_enabled"]);
    expect(stripe({ payment_stripe_enabled: "true" })).toHaveLength(3);
    const kyc = BY_KEY.get("kyc_provider");
    expect(kyc && fieldVisible(kyc, effectiveValues(BY_KEY, {}))).toBe(false);
  });
});

describe("e-invoice system fields", () => {
  const invoiceItems = [
    item("invoice_provider", "invoice", "choice", { value: "manual", choices: ["manual", "nuonuo", "baiwang"] }),
    item("invoice_nuonuo_app_key", "invoice"),
    item("invoice_nuonuo_app_secret", "invoice", "secret"),
    item("invoice_baiwang_app_key", "invoice"),
    item("invoice_baiwang_user_salt", "invoice", "secret"),
    item("invoice_baiwang_terminal_code", "invoice"),
    item("invoice_seller_tax_id", "invoice"),
  ];
  const byKey = new Map(invoiceItems.map((it) => [it.key, it]));
  const visible = (draft: Record<string, string>) =>
    keysOf(invoiceItems.filter((it) => fieldVisible(it, effectiveValues(byKey, draft))));

  it("manual issuing shows no credentials; a chosen system shows its own only", () => {
    expect(visible({})).toEqual(["invoice_provider", "invoice_seller_tax_id"]);
    expect(visible({ invoice_provider: "nuonuo" })).toEqual([
      "invoice_provider",
      "invoice_nuonuo_app_key",
      "invoice_nuonuo_app_secret",
      "invoice_seller_tax_id",
    ]);
    expect(visible({ invoice_provider: "baiwang" })).toEqual([
      "invoice_provider",
      "invoice_baiwang_app_key",
      "invoice_baiwang_user_salt",
      "invoice_baiwang_terminal_code",
      "invoice_seller_tax_id",
    ]);
  });

  it("incomplete credentials list the empty sign-in fields of the saved system, not the optional terminal", () => {
    const saved = new Map(
      invoiceItems.map((it) => [it.key, it.key === "invoice_provider" ? { ...it, value: "baiwang" } : it]),
    );
    const warning: ConfigWarning = { key: "invoice_provider", level: "error", code: "config.invoice_credentials" };
    expect(pendingOf([warning], saved, () => true).fields).toEqual([
      "invoice_baiwang_app_key",
      "invoice_baiwang_app_secret",
      "invoice_baiwang_username",
      "invoice_baiwang_password",
      "invoice_baiwang_user_salt",
    ]);
  });
});

describe("what a section still lacks", () => {
  const captcha: ConfigWarning = { key: "captcha_enabled", level: "error", code: "config.captcha_credentials" };
  const known = (code: string) => code !== "config.new_rule";

  it("a finding shows in every section that renders its field", () => {
    expect(warningsOfSection("captcha", ITEMS, [captcha])).toEqual([captcha]);
    expect(warningsOfSection("security", ITEMS, [captcha])).toEqual([captcha]);
    expect(warningsOfSection("payment", ITEMS, [captcha])).toEqual([]);
  });

  it("incomplete credentials list the empty fields of the saved provider", () => {
    expect(pendingOf([captcha], BY_KEY, known)).toEqual({
      fields: ["captcha_prefix", "captcha_access_key_id", "captcha_access_key_secret"],
      causes: [],
    });
    const turnstile = new Map(BY_KEY).set(
      "captcha_provider",
      item("captcha_provider", "captcha", "choice", { value: "turnstile" }),
    );
    expect(pendingOf([captcha], turnstile, known).fields).toEqual([
      "captcha_turnstile_site_key",
      "captcha_turnstile_secret_key",
    ]);
  });

  it("a finding that is not about an empty field keeps its cause; one without copy names its field", () => {
    const testKey: ConfigWarning = { key: "stripe_secret_key", level: "warning", code: "config.stripe_test_key" };
    const unknown: ConfigWarning = { key: "admin_mfa_enabled", level: "warning", code: "config.new_rule" };
    const stripe: ConfigWarning = { key: "payment_stripe_enabled", level: "error", code: "config.stripe_credentials" };
    expect(pendingOf([testKey, unknown, stripe, stripe], BY_KEY, known)).toEqual({
      fields: ["admin_mfa_enabled", "stripe_secret_key", "stripe_webhook_secret"],
      causes: [testKey],
    });
  });
});

describe("what a save sends", () => {
  it("sends only real changes: a typed secret, a cleared value that was set here, a different value", () => {
    const draft = {
      captcha_scene_id: "",
      captcha_prefix: "",
      captcha_access_key_secret: "",
      captcha_turnstile_secret_key: "s3cret",
      captcha_provider: "aliyun",
      admin_mfa_enabled: "false",
      gone_key: "x",
    };
    expect(changedEntries(draft, BY_KEY)).toEqual([
      ["captcha_scene_id", ""],
      ["captcha_turnstile_secret_key", "s3cret"],
      ["admin_mfa_enabled", "false"],
    ]);
  });

  it("asks before a protection goes from on to off, not for other switches", () => {
    const changed: [string, string][] = [
      ["admin_mfa_enabled", "false"],
      ["real_name_enabled", "false"],
      ["captcha_enabled", "true"],
      ["payment_stripe_enabled", "false"],
    ];
    expect(turnedOff(changed, BY_KEY)).toEqual(["admin_mfa_enabled"]);
  });

  it("refuses verification before top-up while identity verification stays off", () => {
    expect(brokenPairs(effectiveValues(BY_KEY, { real_name_required_for_recharge: "true" }))).toEqual([
      ["real_name_required_for_recharge", "real_name_enabled"],
    ]);
    expect(
      brokenPairs(effectiveValues(BY_KEY, { real_name_required_for_recharge: "true", real_name_enabled: "true" })),
    ).toEqual([]);
  });

  it("finds the field a refused save names", () => {
    const keys = ["smtp_host", "smtp_host_backup", "captcha_enabled"];
    expect(refusalOf("smtp_host_backup is malformed(hint)", keys)).toEqual({ key: "smtp_host_backup", kind: "format" });
    expect(refusalOf("captcha_enabled value false is forbidden in production", keys)).toEqual({
      key: "captcha_enabled",
      kind: "production",
    });
    expect(refusalOf("unknown setting key: x", keys)).toBeNull();
    expect(refusalOf(undefined, keys)).toBeNull();
  });
});

describe("policy parameters", () => {
  it("lays the server's keys out by group and keeps an unknown key visible", () => {
    const groups = policyGroups(["spot_grace_seconds", "new_policy", "max_gpus_per_user", "recharge_min"]);
    expect(groups).toEqual([
      { group: "quota", keys: ["max_gpus_per_user"] },
      { group: "pricing", keys: ["recharge_min"] },
      { group: "arrears", keys: ["spot_grace_seconds"] },
      { group: "other", keys: ["new_policy"] },
    ]);
  });

  it("checks a value against the kind and range before saving", () => {
    const int = { kind: "int", min: "1", max: "1000" };
    const decimal = { kind: "decimal", min: "0.0010", max: "1.0000" };
    expect(policyProblem("10", int)).toBeNull();
    expect(policyProblem(" 1000 ", int)).toBeNull();
    expect(policyProblem("", int)).toBe("empty");
    expect(policyProblem("abc", int)).toBe("number");
    expect(policyProblem("-1", int)).toBe("number");
    expect(policyProblem("1.5", int)).toBe("integer");
    expect(policyProblem("0", int)).toBe("range");
    expect(policyProblem("1001", int)).toBe("range");
    expect(policyProblem("0.05", decimal)).toBeNull();
    expect(policyProblem("1.0001", decimal)).toBe("range");
    expect(policyProblem("10,50,100", { kind: "str", min: null, max: null })).toBeNull();
  });
});
