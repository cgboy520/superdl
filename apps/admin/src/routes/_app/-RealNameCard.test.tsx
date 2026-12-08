/** Real-name block: who sees the edit and withdraw buttons and the "show name" link.
 *  react-dom/client + act drive jsdom directly; the api hooks and the signed-in role are stubbed. */

import enUSShared from "@superdl/ui/locales/en-US/shared.json";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TenantRow } from "../../api";
import enUSAdmin from "../../locales/en-US/admin.json";
import { RealNameCard, realNameAccess } from "./-RealNameCard";

const state = vi.hoisted((): { role: string; kycForm: string | null } => ({ role: "ops", kycForm: "cn_id_card" }));

vi.mock("../../stores/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../stores/auth")>()),
  useAdminRole: () => state.role,
}));

vi.mock("../../api", () => ({
  adminKeys: { tenants: ["admin", "tenants"] },
  isApiError: () => false,
  useSiteConfig: () => ({ data: { kyc_form: state.kycForm } }),
  useSetTenantRealName: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useClearTenantRealName: () => ({ mutateAsync: vi.fn() }),
  useTenantFullName: () => ({ isLoading: false, data: "Zhang San" }),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "en-US",
    resources: { "en-US": { admin: enUSAdmin, shared: enUSShared } },
    defaultNS: "admin",
    returnNull: false,
  });
});

const BASE: TenantRow = {
  id: 7,
  email_masked: "li***@example.com",
  phone_masked: null,
  status: "active",
  balance: "0.00",
  total_consumed: "0.00",
  instances: 0,
  disk_gb: 0,
  created_at: "2026-11-28T03:00:00Z",
};
const VERIFIED: TenantRow = {
  ...BASE,
  kyc_status: "verified",
  kyc_name: "Z****",
  kyc_identity_masked: "1101************37",
  kyc_provider: "manual",
  kyc_verified_at: "2026-12-03T07:20:00Z",
};

let container: HTMLDivElement;
let root: Root;

function render(tenant: TenantRow) {
  act(() => {
    root.render(
      <QueryClientProvider client={new QueryClient()}>
        <I18nextProvider i18n={i18n}>
          <ConfigProvider theme={{ token: { motion: false } }}>
            <App>
              <RealNameCard tenant={tenant} />
            </App>
          </ConfigProvider>
        </I18nextProvider>
      </QueryClientProvider>,
    );
  });
}

const HELP_LABELS: string[] = [enUSAdmin.tenants.kyc.rules, enUSAdmin.tenants.kyc.revealRules];
const REVEAL_LABELS = ["Show", "Hide"];

function allButtons(): HTMLButtonElement[] {
  return [...container.querySelectorAll("button")];
}

/** Labels of the action buttons; the help links and the show / hide toggle are buttons too and are left out. */
function buttons(): string[] {
  return allButtons()
    .map((b) => b.textContent.trim())
    .filter((label) => !HELP_LABELS.includes(label) && !REVEAL_LABELS.includes(label));
}

function toggle(label: "Show" | "Hide"): HTMLButtonElement | undefined {
  return allButtons().find((b) => b.textContent.trim() === label);
}

beforeEach(() => {
  state.role = "ops";
  state.kycForm = "cn_id_card";
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.innerHTML = "";
});

describe("realNameAccess", () => {
  it("edit needs ops or super admin and an identity form; every role but readonly may see the full name", () => {
    expect(realNameAccess("ops", "cn_id_card")).toEqual({ edit: true, reveal: true });
    expect(realNameAccess("admin", "cn_id_card")).toEqual({ edit: true, reveal: true });
    expect(realNameAccess("finance", "cn_id_card")).toEqual({ edit: false, reveal: true });
    expect(realNameAccess("readonly", "cn_id_card")).toEqual({ edit: false, reveal: false });
    expect(realNameAccess("admin", null)).toEqual({ edit: false, reveal: true });
    expect(realNameAccess("admin", undefined)).toEqual({ edit: false, reveal: true });
  });
});

describe("RealNameCard", () => {
  it("ops sees edit and withdraw on a verified user, and only 'mark as verified' on an unverified one", () => {
    render(VERIFIED);
    expect(buttons()).toEqual(["Edit identity", "Withdraw verification"]);
    expect(container.textContent).toContain("1101************37");
    expect(container.textContent).toContain("Operator");

    render({ ...BASE, kyc_status: "unverified" });
    expect(buttons()).toEqual(["Mark as verified"]);
  });

  it("a deployment without an identity form offers no edit or withdraw", () => {
    state.kycForm = null;
    render(VERIFIED);
    expect(buttons()).toEqual([]);
    expect(container.textContent).toContain("Z****");
  });

  it("finance and readonly see no edit buttons; readonly cannot ask for the full name", () => {
    state.role = "finance";
    render(VERIFIED);
    expect(buttons()).toEqual([]);
    expect(toggle("Show")).toBeDefined();

    state.role = "readonly";
    render(VERIFIED);
    expect(buttons()).toEqual([]);
    expect(toggle("Show")).toBeUndefined();
  });

  it("the full name appears only after 'Show' and is hidden again by 'Hide'", () => {
    render(VERIFIED);
    expect(container.textContent).not.toContain("Zhang San");
    act(() => toggle("Show")?.click());
    expect(container.textContent).toContain("Zhang San");
    act(() => toggle("Hide")?.click());
    expect(container.textContent).not.toContain("Zhang San");
  });
});
