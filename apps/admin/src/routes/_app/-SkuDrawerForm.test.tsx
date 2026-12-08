/** Spec drawer: what an edit sends, what a refused card does, and the new-spec flow from card to payload.
 *  react-dom/client + act drive jsdom directly; the api hooks are stubbed. */

import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import zhCNShared from "@superdl/ui/locales/zh-CN/shared.json";

import type { SkuAdminOut } from "../../api";
import zhCNAdmin from "../../locales/zh-CN/admin.json";
import { SkuDrawerForm } from "./-SkuDrawerForm";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const api = vi.hoisted(() => {
  const aggregate = (gpu_model: string, tier: string, gpu_total: number, vram_gb: number) => ({
    gpu_model,
    gpu_model_raw: gpu_model,
    gpu_total,
    mem_gb_per_gpu: 0,
    node_count: 1,
    pool_label: tier === "dedicated" ? "kata" : "hami",
    ready_gpu_free: gpu_total,
    ready_gpu_total: gpu_total,
    tier,
    vcpu_per_gpu: 0,
    vram_gb,
  });
  return {
    aggregates: [aggregate("V100-32G", "dedicated", 16, 32), aggregate("GA100-64G", "shared", 64, 64)],
    blocked: null as string | null,
    placements: new Map<string, unknown>(),
    preview: { matching_nodes: 2, ready_gpus: 8, total_gpus: 8, est_instances: 8, warnings: [] },
    create: vi.fn<(v: { data: Record<string, unknown> }) => Promise<unknown>>(),
    update: vi.fn<(v: { skuId: number; data: Record<string, unknown> }) => Promise<unknown>>(),
  };
});

vi.mock("../../api", () => ({
  useGpuModelAggregates: () => ({ data: api.aggregates }),
  useSkuPlacement: (params: { tier: string; gpu_model: string } | null) => {
    if (params === null) return { data: undefined, isError: false, error: null };
    const key = `${params.tier}|${params.gpu_model}|${api.blocked}`;
    if (!api.placements.has(key)) {
      api.placements.set(key, { ...params, pool: "", blocked: api.blocked, mig: null });
    }
    return { data: api.placements.get(key), isError: false, error: null };
  },
  useSkuCapacityPreview: (params: unknown) => ({
    data: params === null ? undefined : api.preview,
    isError: false,
    error: null,
  }),
  useCreateSku: () => ({ mutateAsync: api.create, isPending: false }),
  useUpdateSku: () => ({ mutateAsync: api.update, isPending: false }),
}));

vi.mock("../../lib/useLeaveGuard", () => ({
  useLeaveGuard: () => ({ bypass: () => undefined, modal: null, confirmLeave: (then: () => void) => then() }),
}));

const SKU: SkuAdminOut = {
  id: 7,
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
};
const SHARED: SkuAdminOut = { ...SKU, id: 8, tier: "shared", vram_gb: 8, gpu_cores_pct: 25, pool_label: "hami" };

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { admin: zhCNAdmin, shared: zhCNShared } },
    defaultNS: "admin",
    returnNull: false,
  });
});

let container: HTMLDivElement;
let root: Root;
const onClose = vi.fn();
const onSaved = vi.fn();

function text(el: Element | null | undefined): string {
  return (el?.textContent ?? "").replace(/\s/g, "");
}

function findButton(label: string): HTMLButtonElement | undefined {
  return [...document.body.querySelectorAll("button")].find((b) => text(b) === label);
}

function field(id: string): HTMLInputElement {
  const el = document.body.querySelector<HTMLInputElement>(`#${id}`);
  if (!el) throw new Error(`no field #${id}`);
  return el;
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

async function type(id: string, value: string) {
  const el = field(id);
  act(() => {
    Reflect.set(HTMLInputElement.prototype, "value", value, el);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await flush();
}

/** Opens the card select and picks the option whose label starts with the model. */
async function pickCard(model: string) {
  const selector = field("card").closest(".ant-select");
  act(() => {
    selector?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
  });
  await flush();
  const option = [...document.body.querySelectorAll(".ant-select-item-option")].find((o) => text(o).startsWith(model));
  await click(option);
}

async function open(editing: SkuAdminOut | "new") {
  act(() => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <ConfigProvider theme={{ token: { motion: false } }}>
          <App>
            <SkuDrawerForm editing={editing} onClose={onClose} onSaved={onSaved} />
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
  api.blocked = null;
  api.create.mockReset().mockImplementation((v) => Promise.resolve({ ...SKU, id: 9, ...v.data }));
  api.update.mockReset().mockImplementation((v) => Promise.resolve({ ...SKU, ...v.data }));
  onClose.mockReset();
  onSaved.mockReset();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.replaceChildren();
});

describe("editing a spec", () => {
  it("card and type are fixed, and a save without changes sends nothing", async () => {
    await open(SKU);
    expect(field("card").disabled).toBe(true);
    const radios = [...document.body.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
    expect(radios.map((r) => r.disabled)).toEqual([true, true]);
    expect(document.body.querySelector("#share_vram_gb")).toBeNull();
    await click(findButton("保存")); // cjk-ok
    expect(api.update).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a new price is the only field sent", async () => {
    await open(SKU);
    await type("price_hourly", "1.20");
    await click(findButton("保存")); // cjk-ok
    expect(api.update).toHaveBeenCalledWith({ skuId: 7, data: { price_hourly: "1.2" } });
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 7 }), false);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a shared spec opens on its share and a new share count sends the derived pair", async () => {
    await open(SHARED);
    expect(field("share_vram_gb").value).toBe("8");
    expect(field("shares_per_gpu").value).toBe("4");
    await type("shares_per_gpu", "2");
    await click(findButton("保存")); // cjk-ok
    expect(api.update).toHaveBeenCalledWith({ skuId: 8, data: { gpu_cores_pct: 50, oversell_cores: "1.00" } });
  });

  it("shares that outgrow the card are refused before anything is sent", async () => {
    await open(SHARED);
    await type("shares_per_gpu", "5");
    await click(findButton("保存")); // cjk-ok
    await flush(200);
    expect(api.update).not.toHaveBeenCalled();
    expect(text(document.body)).toContain("每份显存×份数不能超过32G"); // cjk-ok
  });

  it("a card the type cannot be sold on says so and cannot be saved", async () => {
    api.blocked = "passthrough_unsupported";
    await open(SKU);
    expect(text(document.body)).toContain("此显卡不支持专用型"); // cjk-ok
    expect(findButton("保存")?.disabled).toBe(true); // cjk-ok
  });
});

describe("creating a spec", () => {
  it("nothing can be saved before a card is chosen", async () => {
    await open("new");
    expect(findButton("仅保存")?.disabled).toBe(true); // cjk-ok
    expect(findButton("保存并上架")?.disabled).toBe(true); // cjk-ok
  });

  it("a card only shared nodes carry switches the type, and the share turns into the payload", async () => {
    await open("new");
    await pickCard("GA100-64G");
    const sharedRadio = [...document.body.querySelectorAll<HTMLInputElement>('input[type="radio"]')][1];
    expect(sharedRadio?.checked).toBe(true);
    await type("share_vram_gb", "16");
    await type("shares_per_gpu", "4");
    await type("price_hourly", "0.60");
    await click(findButton("仅保存")); // cjk-ok
    expect(api.create).toHaveBeenCalledWith({
      data: {
        tier: "shared",
        gpu_model: "GA100-64G",
        display_model: null,
        mig_profile: null,
        vram_gb: 16,
        gpu_cores_pct: 25,
        oversell_cores: "1.00",
        max_gpus_per_instance: 1,
        vcpu: 8,
        mem_gb: 32,
        disk_gb: 100,
        price_hourly: "0.6",
        period_enabled: true,
        spot_enabled: false,
      },
    });
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 9 }), false);
  });

  it("save and list hands the new spec back to be listed", async () => {
    await open("new");
    await pickCard("V100-32G");
    await type("price_hourly", "1.00");
    await click(findButton("保存并上架")); // cjk-ok
    expect(api.create.mock.calls[0]?.[0].data).toMatchObject({
      tier: "dedicated",
      gpu_model: "V100-32G",
      vram_gb: 32,
      gpu_cores_pct: 100,
    });
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: 9 }), true);
  });

  it("a CPU spec has no type, share or card count and sends the CPU shape", async () => {
    await open("new");
    await pickCard("CPU");
    expect(document.body.querySelectorAll('input[type="radio"]')).toHaveLength(0);
    expect(document.body.querySelector("#max_gpus_per_instance")).toBeNull();
    await type("price_hourly", "0.20");
    await click(findButton("仅保存")); // cjk-ok
    expect(api.create.mock.calls[0]?.[0].data).toMatchObject({
      tier: "cpu",
      gpu_model: "",
      vram_gb: 0,
      gpu_cores_pct: 0,
      max_gpus_per_instance: 0,
    });
  });
});
