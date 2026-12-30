/** Settings page: one rendered section per navigation entry, what each role sees, the "still missing" line, secrets, the turn-off confirmation and inline policy edits.
 *  react-dom/client + act drive jsdom directly; router, api hooks and the auth store are stubbed. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act, type ComponentType } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import zhCNErrors from "@superdl/ui/locales/zh-CN/errors.json";
import zhCNShared from "@superdl/ui/locales/zh-CN/shared.json";

import type { PlatformConfigItem } from "../../api";
import { SETTINGS_SECTIONS } from "../../lib/links";
import zhCNAdmin from "../../locales/zh-CN/admin.json";
import zhCNOps from "../../locales/zh-CN/ops.json";
import { Route } from "./settings";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface Stubs {
  role: string;
  search: { s?: string };
  config: { items: unknown[]; warnings: unknown[]; deployment: object };
  configEnabled: boolean | undefined;
  updateConfig: ReturnType<typeof vi.fn>;
  updatePolicies: ReturnType<typeof vi.fn>;
}

const stubs = vi.hoisted((): Stubs => {
  return {
    role: "admin",
    search: {},
    config: { items: [], warnings: [], deployment: {} },
    configEnabled: undefined,
    updateConfig: vi.fn(),
    updatePolicies: vi.fn(),
  };
});

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (options: object) => ({ ...options, useSearch: () => stubs.search.s }),
  useNavigate: () => vi.fn(),
}));

vi.mock("../../api", () => {
  const list = () => ({
    data: [],
    queryKey: ["list"],
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  });
  const mutation = () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false });
  return {
    isApiError: (e: unknown) => typeof e === "object" && e !== null && "code" in e && "status" in e,
    useDeployment: () => ({ data: { currency: "USD", billing_timezone: "UTC", compliance_profile: "none" } }),
    usePlatformConfig: (options?: { enabled?: boolean }) => {
      stubs.configEnabled = options?.enabled;
      return { data: stubs.config, queryKey: ["config"], isLoading: false, isError: false, refetch: vi.fn() };
    },
    useUpdatePlatformConfig: () => ({ mutateAsync: stubs.updateConfig, isPending: false }),
    useAdminPolicies: () => ({
      data: {
        effective: { max_instances_per_user: "10", recharge_min: "1.00" },
        overrides: {},
        specs: {
          max_instances_per_user: { kind: "int", min: "1", max: "1000" },
          recharge_min: { kind: "decimal", min: "0.01", max: "1000000" },
        },
      },
      queryKey: ["policies"],
      isLoading: false,
      isError: false,
      refetch: vi.fn(),
    }),
    useUpdatePolicies: () => ({ mutateAsync: stubs.updatePolicies, isPending: false }),
    useAnnouncements: list,
    useLegalDocs: list,
    useLegalDocVersions: list,
    useAdminAccounts: list,
    usePublishAnnouncement: mutation,
    useRevokeAnnouncement: mutation,
    useArchiveLegalDocVersion: mutation,
    useCreateLegalDocVersion: mutation,
    usePublishLegalDocVersion: mutation,
    useUpdateLegalDocVersion: mutation,
    useChangeOwnPassword: mutation,
    useCreateAdminAccount: mutation,
    useRegenerateRecoveryCodes: mutation,
    useResetAdminMfa: mutation,
    useResetAdminPassword: mutation,
    useUpdateAdminAccount: mutation,
    useTestClusterConnection: mutation,
    useTestEmail: mutation,
    useTestMailTemplate: mutation,
    useUpdateMailTemplate: mutation,
    useMailTemplates: list,
    useSiteConfig: () => ({ data: { site_name: null } }),
    useTestRegistry: mutation,
    useTestSms: mutation,
  };
});

vi.mock("../../stores/auth", () => ({
  useAdminRole: () => stubs.role,
  canWriteOps: (role: string) => role === "admin" || role === "ops",
  useAuth: () => ({ admin: { id: 1, username: "root", role: stubs.role }, logout: vi.fn() }),
}));

function item(
  key: string,
  group: PlatformConfigItem["group"],
  kind: PlatformConfigItem["kind"] = "str",
  over: Partial<PlatformConfigItem> = {},
): PlatformConfigItem {
  return {
    key,
    group,
    kind,
    choices: [],
    configured: false,
    hint: "server hint sentence",
    preview: null,
    source: "unset",
    updated_at: null,
    value: kind === "secret" ? null : "",
    ...over,
  };
}

const set = { configured: true, source: "override" } as const;
const ITEMS: PlatformConfigItem[] = [
  item("captcha_enabled", "security", "bool", { ...set, value: "true" }),
  item("admin_mfa_enabled", "security", "bool", { ...set, value: "true" }),
  item("real_name_enabled", "security", "bool", { value: "false" }),
  item("real_name_required_for_recharge", "security", "bool", { value: "false" }),
  item("captcha_scene_id", "captcha", "str", { ...set, value: "scene-1" }),
  item("captcha_prefix", "captcha"),
  item("captcha_access_key_id", "captcha"),
  item("captcha_access_key_secret", "captcha", "secret"),
  item("captcha_provider", "captcha", "choice", { value: "aliyun", choices: ["aliyun", "turnstile"] }),
  item("smtp_password", "email", "secret", { ...set, preview: "****9f3c", updated_at: "2026-01-01T00:00:00Z" }),
];
const CAPTCHA_WARNING = {
  key: "captcha_enabled",
  level: "error",
  message: "CAPTCHA is on but the Aliyun CAPTCHA credentials are incomplete",
  code: "config.captcha_credentials",
  params: {},
};

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { admin: zhCNAdmin, ops: zhCNOps, shared: zhCNShared, errors: zhCNErrors } },
    defaultNS: "admin",
    returnNull: false,
  });
});

let container: HTMLDivElement;
let root: Root;

function text(el: Element | null | undefined): string {
  return (el?.textContent ?? "").replace(/\s/g, "");
}

function findButton(label: string, within: ParentNode = document.body): HTMLButtonElement | undefined {
  return [...within.querySelectorAll("button")].find((b) => text(b) === label);
}

/** A missing value fails the test. */
function must<T>(v: T | null | undefined): T {
  if (v == null) throw new Error("expected element to exist");
  return v;
}

async function flush(ms = 30) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });
}

function click(el: Element) {
  act(() => {
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  });
}

function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el) as object, "value")?.set?.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function renderPage(section: string | undefined, role = "admin") {
  stubs.role = role;
  stubs.search.s = section;
  const Page = (Route as unknown as { component: ComponentType }).component;
  act(() => {
    root.render(
      <QueryClientProvider client={new QueryClient()}>
        <I18nextProvider i18n={i18n}>
          <ConfigProvider theme={{ token: { motion: false } }}>
            <App>
              <Page />
            </App>
          </ConfigProvider>
        </I18nextProvider>
      </QueryClientProvider>,
    );
  });
}

const sectionTitle = () => text(document.querySelector(".ant-card-head-title"));
const navEntries = () => [...document.querySelectorAll(".ant-menu-item")].map((el) => text(el));

beforeEach(() => {
  sessionStorage.clear();
  stubs.config = { items: ITEMS, warnings: [], deployment: {} };
  stubs.updateConfig.mockReset().mockResolvedValue({ updated: [] });
  stubs.updatePolicies.mockReset().mockResolvedValue({ updated: [] });
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.innerHTML = "";
});

describe("settings page", () => {
  it.each(SETTINGS_SECTIONS)("the super admin opens %s and gets that section", async (section) => {
    renderPage(section);
    await flush();
    expect(sectionTitle()).toBe(zhCNAdmin.settings.section[section]);
    expect(new Set(navEntries()).size).toBe(SETTINGS_SECTIONS.length);
  });

  it("an ops admin lists four sections, loads no platform configuration and lands on the first one", async () => {
    renderPage("captcha", "ops");
    await flush();
    expect(navEntries()).toEqual(["计费与额度", "公告", "法务文档", "管理员"]); // cjk-ok
    expect(sectionTitle()).toBe("计费与额度"); // cjk-ok
    expect(stubs.configEnabled).toBe(false);
    expect(findButton("修改")).toBeUndefined(); // cjk-ok
  });

  it("a section with a finding is marked and names the empty fields, never the server's sentence", async () => {
    stubs.config = { items: ITEMS, warnings: [CAPTCHA_WARNING], deployment: {} };
    renderPage("captcha");
    await flush();
    const body = text(document.body);
    expect(body).toContain("还缺3项：身份标、AccessKeyID、AccessKeySecret"); // cjk-ok
    expect(text(document.querySelector(".ant-card-extra"))).toBe("未完成"); // cjk-ok
    expect(body).not.toContain("CAPTCHA");
    expect(body).not.toContain("serverhintsentence");
    expect(document.querySelectorAll(".ant-menu-item [role=img]")).toHaveLength(2);
  });

  it("a saved secret is not echoed; a new value is the only thing the save sends, line breaks kept", async () => {
    renderPage("email");
    await flush();
    expect(text(document.body)).toContain("已设置****9f3c"); // cjk-ok
    expect(document.querySelector("textarea")).toBeNull();
    expect(must(findButton("保存")).disabled).toBe(true); // cjk-ok
    click(must(findButton("修改"))); // cjk-ok
    const input = must(document.querySelector<HTMLTextAreaElement>("textarea"));
    expect(input.value).toBe("");
    type(input, "first line\nsecond line");
    click(must([...document.querySelectorAll("button")].find((b) => text(b) === "保存" && !b.disabled))); // cjk-ok
    await flush();
    expect(stubs.updateConfig).toHaveBeenCalledWith({
      data: { updates: { smtp_password: "first line\nsecond line" } },
    });
    expect(sessionStorage.length).toBe(0);
  });

  it("turning a protection off asks once and names the consequence", async () => {
    renderPage("security");
    await flush();
    click(must(document.querySelectorAll("button.ant-switch")[1]));
    click(must(findButton("保存"))); // cjk-ok
    await flush();
    expect(stubs.updateConfig).not.toHaveBeenCalled();
    expect(text(document.querySelector(".ant-modal-confirm"))).toContain("关闭后管理员只凭密码即可登录"); // cjk-ok
    click(must(findButton("关闭并保存"))); // cjk-ok
    await flush();
    expect(stubs.updateConfig).toHaveBeenCalledWith({ data: { updates: { admin_mfa_enabled: "false" } } });
  });

  it("turning a protection on saves at once", async () => {
    renderPage("security");
    await flush();
    click(must(document.querySelectorAll("button.ant-switch")[2]));
    click(must(findButton("保存"))); // cjk-ok
    await flush();
    expect(document.querySelector(".ant-modal-confirm")).toBeNull();
    expect(stubs.updateConfig).toHaveBeenCalledWith({ data: { updates: { real_name_enabled: "true" } } });
  });

  it("a policy value out of range shows the range and sends nothing; a valid one saves that parameter", async () => {
    renderPage("policies");
    await flush();
    const row = must([...document.querySelectorAll("tr")].find((tr) => text(tr).startsWith("每用户实例数上限"))); // cjk-ok
    expect(text(row)).toContain("10台"); // cjk-ok
    click(must(findButton("修改", row))); // cjk-ok
    const input = must(row.querySelector<HTMLInputElement>("input"));
    type(input, "0");
    click(must(findButton("保存", row))); // cjk-ok
    await flush();
    expect(text(row)).toContain("范围1~1000"); // cjk-ok
    expect(stubs.updatePolicies).not.toHaveBeenCalled();
    type(input, "20");
    click(must(findButton("保存", row))); // cjk-ok
    await flush();
    expect(stubs.updatePolicies).toHaveBeenCalledWith({ data: { updates: { max_instances_per_user: "20" } } });
  });
});
