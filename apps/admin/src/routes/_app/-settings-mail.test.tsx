/** Email section: each card saves its own fields and tests its own channel; the template switch and the editor (preview, unknown variable, restore, save).
 *  react-dom/client + act drive jsdom directly; the api hooks are stubbed. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import enUSErrors from "@superdl/ui/locales/en-US/errors.json";
import enUSShared from "@superdl/ui/locales/en-US/shared.json";

import type { MailTemplateOut, PlatformConfigItem } from "../../api";
import enUSAdmin from "../../locales/en-US/admin.json";
import type { ConfigState } from "./-settingsConfig";
import { MailCards } from "./-settingsMail";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const stubs = vi.hoisted(() => ({
  templates: [] as unknown[],
  updateTemplate: vi.fn(),
  testTemplate: vi.fn(),
  testEmail: vi.fn(),
}));

vi.mock("../../api", () => ({
  isApiError: () => false,
  useSiteConfig: () => ({ data: { site_name: "Acme" } }),
  useMailTemplates: () => ({
    data: stubs.templates,
    queryKey: ["mail"],
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useUpdateMailTemplate: () => ({ mutateAsync: stubs.updateTemplate, isPending: false }),
  useTestMailTemplate: () => ({ mutateAsync: stubs.testTemplate, isPending: false }),
  useTestEmail: () => ({ mutateAsync: stubs.testEmail, isPending: false }),
}));

const copy = (locale: "en-US" | "zh-CN", subject: string) => ({
  locale,
  subject,
  body: "You have {balance}",
  default_subject: "Built-in {site}",
  default_body: "Built-in body",
  button: "Top up",
  samples: { site: "Acme", balance: "12.50 USD" },
});
const TEMPLATE: MailTemplateOut = {
  kind: "low_balance",
  enabled: true,
  variables: ["site", "balance"],
  copies: [copy("en-US", "{site} balance"), copy("zh-CN", "other language")],
  updated_at: null,
};

function item(key: string, over: Partial<PlatformConfigItem> = {}): PlatformConfigItem {
  return {
    key,
    group: "email",
    kind: "str",
    choices: [],
    configured: false,
    hint: "",
    preview: null,
    source: "unset",
    updated_at: null,
    value: "",
    ...over,
  };
}

const ITEMS = [
  item("email_provider", { kind: "choice", choices: ["mock", "smtp", "aliyun"], value: "aliyun" }),
  item("email_notify_enabled", { kind: "bool", value: "false" }),
  ...["smtp_host", "smtp_port", "smtp_security", "smtp_username", "email_reply_to"].map((k) => item(k)),
  item("smtp_password", { kind: "secret", value: null }),
  item("email_access_key_id"),
  item("email_access_key_secret", { kind: "secret", value: null }),
  item("email_template_verify", { value: "1" }),
  item("email_from", { value: "no-reply@example.com" }),
];

function state(over: Partial<ConfigState> = {}): ConfigState {
  return {
    items: ITEMS,
    byKey: new Map(ITEMS.map((i) => [i.key, i])),
    warnings: [],
    draft: {},
    setField: vi.fn(),
    refused: {},
    saving: false,
    save: vi.fn(),
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
    ...over,
  };
}

let container: HTMLDivElement;
let root: Root;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "en-US",
    resources: { "en-US": { admin: enUSAdmin, shared: enUSShared, errors: enUSErrors } },
    defaultNS: "admin",
    returnNull: false,
  });
});

beforeEach(() => {
  stubs.templates = [TEMPLATE];
  for (const fn of [stubs.updateTemplate, stubs.testTemplate, stubs.testEmail])
    fn.mockReset().mockResolvedValue(TEMPLATE);
  container = document.body.appendChild(document.createElement("div"));
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

function render(config: ConfigState) {
  act(() => {
    root.render(
      <QueryClientProvider client={new QueryClient()}>
        <I18nextProvider i18n={i18n}>
          <ConfigProvider theme={{ token: { motion: false } }}>
            <App>
              <MailCards config={config} />
            </App>
          </ConfigProvider>
        </I18nextProvider>
      </QueryClientProvider>,
    );
  });
}

function must<T>(v: T | null | undefined): T {
  if (v == null) throw new Error("expected element to exist");
  return v;
}

function card(title: string): Element {
  const head = [...document.querySelectorAll(".ant-card-head-title")].find((el) => el.textContent === title);
  return must(head?.closest(".ant-card"));
}

function button(label: string, within: ParentNode): HTMLButtonElement {
  return must([...within.querySelectorAll("button")].find((b) => b.textContent === label));
}

async function click(el: Element) {
  await act(async () => {
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    await Promise.resolve();
  });
}

function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el) as object, "value")?.set?.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

const field = (label: string, within: ParentNode) =>
  must(within.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[aria-label="${label}"]`));

describe("mail cards", () => {
  it("save only their own fields (else saving the sender also sends a half-typed SMTP server)", async () => {
    const config = state({ draft: { email_from: "a@example.com", smtp_host: "smtp.example.com" } });
    render(config);
    await click(button("Save", card("Notification mail (SMTP)")));
    expect(config.save).toHaveBeenCalledWith(expect.arrayContaining(["smtp_host", "email_notify_enabled"]));
    expect(vi.mocked(config.save).mock.calls[0]?.[0]).not.toContain("email_from");
  });

  it("show the SMTP server whatever sends the codes, and the name recipients see", () => {
    render(state());
    expect(field("Server", card("Notification mail (SMTP)"))).toBeTruthy();
    expect(card("Sender").textContent).toContain("Recipients see the name Acme");
  });

  it("test their own channel (else the SMTP test passes while it was the code channel that sent)", async () => {
    render(state());
    for (const [title, channel] of [
      ["Verification mail", "code"],
      ["Notification mail (SMTP)", "notify"],
    ] as const) {
      const within = card(title);
      type(field("Recipient email", within), "me@example.com");
      await click(button("Send test", within));
      expect(stubs.testEmail).toHaveBeenLastCalledWith({ data: { email: "me@example.com", channel } });
    }
  });
});

describe("mail templates", () => {
  async function openEditor(): Promise<Element> {
    render(state());
    await click(button("Edit", card("Mail templates")));
    return must(document.querySelector(".ant-modal"));
  }

  it("switch a mail off at once", async () => {
    render(state());
    await click(must(card("Mail templates").querySelector("button[role=switch]")));
    expect(stubs.updateTemplate).toHaveBeenCalledWith({ kind: "low_balance", data: { enabled: false } });
  });

  it("preview what is typed and save only the edited language with stored variable names", async () => {
    const editor = await openEditor();
    expect(field("Subject", editor).value).toBe("{site name} balance");
    type(field("Subject", editor), "Low: {balance}");
    expect(editor.querySelector(".ant-card")?.textContent).toContain("Low: 12.50 USD");
    await click(button("Save", editor));
    expect(stubs.updateTemplate).toHaveBeenCalledWith({
      kind: "low_balance",
      data: { copies: [{ locale: "en-US", subject: "Low: {balance}", body: "You have {balance}" }] },
    });
  });

  it("block a variable the mail does not have (else users receive the raw placeholder)", async () => {
    const editor = await openEditor();
    type(field("Body", editor), "{order number}");
    expect(editor.textContent).toContain("There is no variable order number");
    expect(button("Save", editor).disabled).toBe(true);
  });

  it("insert a variable and bring the built-in text back", async () => {
    const editor = await openEditor();
    await click(button("site name", editor));
    expect(field("Body", editor).value).toBe("You have {balance}{site name}");
    await click(button("Restore default", editor));
    expect(field("Subject", editor).value).toBe("Built-in {site name}");
  });

  it("send the text on screen as a test (else the test shows the saved version)", async () => {
    const editor = await openEditor();
    type(field("Subject", editor), "Draft");
    type(field("Recipient email", editor), "me@example.com");
    await click(button("Send test", editor));
    expect(stubs.testTemplate).toHaveBeenCalledWith({
      kind: "low_balance",
      data: { email: "me@example.com", locale: "en-US", subject: "Draft", body: "You have {balance}" },
    });
  });
});
