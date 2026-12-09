/** A failed node install against the shipped zh-CN catalogues: the cause reads in words and the
 *  machine's raw report stays out of the row. react-dom/client + act render in jsdom. */

import zhCNShared from "@superdl/ui/locales/zh-CN/shared.json";
import i18n from "i18next";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeAll, describe, expect, it } from "vitest";

import zhCNAdmin from "../../locales/zh-CN/admin.json";
import zhCNOps from "../../locales/zh-CN/ops.json";
import { EnrollStatus } from "./-AddNodeModal";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { admin: zhCNAdmin, ops: zhCNOps, shared: zhCNShared } },
    defaultNS: "admin",
    returnNull: false,
  });
});

const DETAILS = zhCNAdmin.nodes.failDetail;
const RAW = "step=driver; log tail: E: Unable to locate package nvidia-driver-580-server";

function textOf(row: Parameters<typeof EnrollStatus>[0]["row"]): string {
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <EnrollStatus row={row} />
      </I18nextProvider>,
    );
  });
  const text = host.textContent;
  act(() => root.unmount());
  return text;
}

describe("EnrollStatus", () => {
  it("names the step and the cause of a failed install and keeps the raw report behind Details", () => {
    const text = textOf({ status: "failed", phase: "driver", error: RAW, error_code: "step_failed" });
    expect(text).toContain(zhCNAdmin.nodes.phase.driver);
    expect(text).toContain(zhCNOps.enroll.step_failed);
    expect(text).toContain(DETAILS);
    expect(text).not.toContain("log tail");
  });

  it("shows no raw report for a failure recorded without a cause", () => {
    const text = textOf({ status: "failed", phase: "driver", error: RAW, error_code: null });
    expect(text).toContain(DETAILS);
    expect(text).not.toContain("log tail");
  });

  it("shows no failure text on a revoked enrollment", () => {
    const text = textOf({ status: "revoked", phase: "joined", error: "node decommissioned", error_code: null });
    expect(text).not.toContain(DETAILS);
    expect(text).not.toContain("decommissioned");
  });
});
