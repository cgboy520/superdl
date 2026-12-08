/** Operator copy against the shipped zh-CN catalogues: codes of health checks and causes come out in words.
 *  react-dom/client + act run the hook in jsdom. */

import zhCNShared from "@superdl/ui/locales/zh-CN/shared.json";
import i18n from "i18next";
import { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeAll, describe, expect, it } from "vitest";

import zhCNAdmin from "../locales/zh-CN/admin.json";
import zhCNOps from "../locales/zh-CN/ops.json";
import { useOps } from "./ops";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Ops = ReturnType<typeof useOps>;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { admin: zhCNAdmin, ops: zhCNOps, shared: zhCNShared } },
    defaultNS: "admin",
    returnNull: false,
  });
});

function Probe({ onOps }: { onOps: (ops: Ops) => void }) {
  const ops = useOps();
  useEffect(() => {
    onOps(ops);
  }, [ops, onOps]);
  return null;
}

function readOps(): Ops {
  const seen: Ops[] = [];
  const root = createRoot(document.createElement("div"));
  act(() => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <Probe onOps={(ops) => seen.push(ops)} />
      </I18nextProvider>,
    );
  });
  act(() => {
    root.unmount();
  });
  const ops = seen.at(-1);
  if (!ops) throw new Error("useOps did not render");
  return ops;
}

/** Worker processes the backend names in `worker.<process>` and `queue.<process>`. */
const PROCESSES = ["core", "tenant-mgr", "node-mgr", "prewarm", "image-ops"] as const;

describe("check names", () => {
  it("a queue check shows its process in words, told apart from the worker check of the same process", () => {
    const ops = readOps();
    for (const process of PROCESSES) {
      const name = zhCNOps.process[process];
      const queue = ops.check(`queue.${process}`);
      expect(ops.check(`worker.${process}`)).toBe(name);
      expect(queue).toBe(`${zhCNAdmin.status.bg.sectionQueue} · ${name}`);
      expect(queue).not.toContain(process);
    }
  });

  it("catalogue and component checks keep their own names", () => {
    const ops = readOps();
    expect(ops.check("billing.settlement")).toBe(zhCNOps.check.billing_settlement);
    expect(ops.check("component.storage")).toBe(zhCNOps.component.storage);
  });
});

describe("cause parameters", () => {
  it("a settlement that is behind names its kind as the finance page does, not by the backend code", () => {
    const ops = readOps();
    const kinds = { hourly: zhCNAdmin.finance.gapKindHourly, daily_disk: zhCNAdmin.finance.gapKindDailyDisk };
    for (const [kind, words] of Object.entries(kinds)) {
      const text = ops.cause({ code: "billing.settlement_behind", params: { kind } });
      expect(text).toContain(words);
      expect(text).not.toContain(kind);
    }
  });
});
