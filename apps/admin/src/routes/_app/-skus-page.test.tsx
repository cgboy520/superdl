/** Specs list: what a row shows, list / delist without a dialog, the forced listing offer, and the admin-only gate.
 *  react-dom/client + act drive jsdom directly; router, api hooks and the drawer are stubbed. */

import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act, type ComponentType } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import zhCNErrors from "@superdl/ui/locales/zh-CN/errors.json";
import zhCNShared from "@superdl/ui/locales/zh-CN/shared.json";

import type { SkuAdminOut } from "../../api";
import zhCNAdmin from "../../locales/zh-CN/admin.json";
import { Route } from "./skus";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const stubs = vi.hoisted(() => {
  const search: Record<string, unknown> = {};
  const skus: unknown[] = [];
  return { role: "admin", search, skus, update: vi.fn(), refetch: vi.fn() };
});

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (options: object) => ({ ...options, useSearch: () => stubs.search }),
  useNavigate: () => vi.fn(),
}));

vi.mock("../../api", () => ({
  isApiError: (e: unknown) => typeof e === "object" && e !== null && "code" in e && "status" in e,
  useAdminSkus: () => ({
    data: stubs.skus,
    dataUpdatedAt: 0,
    isLoading: false,
    isError: false,
    isRefetching: false,
    error: null,
    refetch: stubs.refetch,
  }),
  useUpdateSku: () => ({ mutateAsync: stubs.update, isPending: false }),
}));

vi.mock("../../stores/auth", () => ({ useAdminRole: () => stubs.role }));
vi.mock("./-SkuDrawerForm", () => ({ SkuDrawerForm: () => null }));

const SKU: SkuAdminOut = {
  id: 1,
  tier: "dedicated",
  gpu_model: "V100-32G",
  display_model: null,
  mig_profile: null,
  gpu_cores_pct: 100,
  vram_gb: 32,
  oversell_cores: "1.00",
  pool_label: "kata",
  vcpu: 14,
  mem_gb: 20,
  disk_gb: 100,
  price_hourly: "1.0000",
  max_gpus_per_instance: 8,
  cuda_max: null,
  period_enabled: true,
  spot_enabled: false,
  status: "on",
  created_at: "2026-01-01T00:00:00Z",
  sold_units: 2,
  capacity_units: 8,
};
const SHARED: SkuAdminOut = {
  ...SKU,
  id: 2,
  tier: "shared",
  gpu_model: "GA100-64G",
  vram_gb: 16,
  gpu_cores_pct: 25,
  vcpu: 4,
  mem_gb: 16,
  disk_gb: 50,
  price_hourly: "0.6000",
  status: "off",
  sold_units: 0,
  capacity_units: 160,
};
const CPU: SkuAdminOut = { ...SHARED, id: 3, tier: "cpu", gpu_model: "", vram_gb: 0, vcpu: 8, mem_gb: 32 };

const NOT_SELLABLE = {
  code: "SKU_NOT_SELLABLE",
  status: 409,
  message: "no node",
  message_key: "catalog.skuNotSellable",
  params: { model: "GA100-64G", tier: "shared" },
};

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { admin: zhCNAdmin, shared: zhCNShared, errors: zhCNErrors } },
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

async function flush(ms = 30) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });
}

async function click(el: Element | undefined) {
  if (!el) throw new Error("nothing to click");
  act(() => {
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  });
  await flush();
}

function rows(): HTMLTableRowElement[] {
  return [...container.querySelectorAll<HTMLTableRowElement>("tbody tr.ant-table-row")];
}

function cells(row: HTMLTableRowElement | undefined): string[] {
  return [...(row?.querySelectorAll("td") ?? [])].map((td) => text(td));
}

/** Opens the row's "more" menu and clicks the item. */
async function rowAction(row: HTMLTableRowElement | undefined, label: string) {
  await click(row?.querySelector('button[aria-haspopup="menu"]') ?? undefined);
  await click(findButton(label));
}

async function renderPage() {
  const Page = (Route as unknown as { component: ComponentType }).component;
  act(() => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <ConfigProvider theme={{ token: { motion: false } }}>
          <App>
            <Page />
          </App>
        </ConfigProvider>
      </I18nextProvider>,
    );
  });
  await flush();
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  stubs.role = "admin";
  stubs.search = {};
  stubs.skus = [SKU, SHARED, CPU];
  stubs.update.mockReset().mockResolvedValue(SKU);
  stubs.refetch.mockReset();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.replaceChildren();
});

describe("specs list", () => {
  it("a row reads model, type, configuration, rented, price and status in seven columns", async () => {
    await renderPage();
    expect(container.querySelectorAll("thead th")).toHaveLength(7);
    expect(cells(rows()[0]).slice(0, 6)).toEqual([
      "V100-32G",
      "专用型", // cjk-ok
      "14核·20G·100G盘", // cjk-ok
      "2/8",
      "¥1.00/时", // cjk-ok
      "在售", // cjk-ok
    ]);
    expect(cells(rows()[1]).slice(0, 3)).toEqual(["GA100-64G", "共享型", "每份16G·4核·16G·50G盘"]); // cjk-ok
    expect(cells(rows()[2])[0]).toBe("CPU");
  });

  it("the URL filters narrow the rows: type, sale status, and search over the generated name", async () => {
    stubs.search = { tier: "shared" };
    await renderPage();
    expect(rows().map((r) => cells(r)[0])).toEqual(["GA100-64G"]);
    act(() => root.unmount());
    root = createRoot(container);
    stubs.search = { status: "off", q: "cpu 8" };
    await renderPage();
    expect(rows().map((r) => cells(r)[0])).toEqual(["CPU"]);
  });

  it("delisting runs at once, with no dialog and no reason", async () => {
    await renderPage();
    await rowAction(rows()[0], "下架"); // cjk-ok
    expect(stubs.update).toHaveBeenCalledWith({ skuId: 1, data: { status: "off" }, force: false });
    expect(document.body.querySelector(".ant-modal")).toBeNull();
    expect(stubs.refetch).toHaveBeenCalled();
  });

  it("a listing refused for lack of an online node shows the reason and repeats with force on confirm", async () => {
    stubs.update.mockRejectedValueOnce(NOT_SELLABLE);
    await renderPage();
    await rowAction(rows()[1], "上架"); // cjk-ok
    expect(stubs.update).toHaveBeenCalledTimes(1);
    const dialog = document.body.querySelector(".ant-modal");
    expect(text(dialog)).toContain("没有在线的同类型节点带GA100-64G"); // cjk-ok
    await click(findButton("继续上架", dialog ?? undefined)); // cjk-ok
    expect(stubs.update).toHaveBeenLastCalledWith({ skuId: 2, data: { status: "on" }, force: true });
  });

  it("an unrecognised model is refused outright: force would not help, so none is offered", async () => {
    stubs.update.mockRejectedValueOnce({ ...NOT_SELLABLE, message_key: "catalog.modelUnrecognized" });
    await renderPage();
    await rowAction(rows()[1], "上架"); // cjk-ok
    expect(document.body.querySelector(".ant-modal")).toBeNull();
    expect(text(document.body)).toContain("不是已识别的显卡型号"); // cjk-ok
    expect(stubs.update).toHaveBeenCalledTimes(1);
  });

  it("only a super admin can create, edit or list: other roles get gated buttons that do nothing", async () => {
    stubs.role = "ops";
    await renderPage();
    const create = findButton("新建规格"); // cjk-ok
    expect(create?.getAttribute("aria-disabled")).toBe("true");
    await rowAction(rows()[0], "下架"); // cjk-ok
    expect(stubs.update).not.toHaveBeenCalled();
  });
});
