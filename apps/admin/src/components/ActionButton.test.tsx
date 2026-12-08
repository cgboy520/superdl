/** ActionButton modes: which ask before running, which take a note, which insist on a reason; nothing closes while the submit is in flight.
 *  react-dom/client + act drive jsdom directly. */

import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeAll, beforeEach, afterEach, describe, expect, it, vi } from "vitest";

import zhCNAdmin from "../locales/zh-CN/admin.json";
import { ActionButton, type ActionMode } from "./ActionButton";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh-CN",
    resources: { "zh-CN": { admin: zhCNAdmin } },
    defaultNS: "admin",
    returnNull: false,
  });
});

let container: HTMLDivElement;
let root: Root;

function text(el: Element | null | undefined): string {
  return (el?.textContent ?? "").replace(/\s/g, "");
}

function findButton(label: string): HTMLButtonElement | undefined {
  return [...document.body.querySelectorAll("button")].find((b) => text(b) === label);
}

function click(el: Element) {
  act(() => {
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  });
}

async function flush() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });
}

/** Poll until the terminal state */
async function waitFor(cond: () => boolean, timeoutMs = 3000): Promise<void> {
  const start = Date.now();
  for (;;) {
    await flush();
    if (cond()) return;
    if (Date.now() - start > timeoutMs) {
      throw new Error("waitFor timed out: condition not met");
    }
  }
}

function renderAction(onSubmit: (reason: string | undefined) => Promise<void>, mode?: ActionMode) {
  act(() => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <ConfigProvider theme={{ token: { motion: false } }}>
          <App>
            <ActionButton
              label="Freeze"
              title="Freeze user"
              consequence="Running instances stop within a minute"
              danger
              mode={mode}
              onSubmit={onSubmit}
            />
          </App>
        </ConfigProvider>
      </I18nextProvider>,
    );
  });
}

function setTextareaValue(el: HTMLTextAreaElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

/** A missing value fails the test. */
function must<T>(v: T | null | undefined): T {
  if (v == null) throw new Error("expected element to exist");
  return v;
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.innerHTML = "";
});

const OK = "确认"; // cjk-ok

describe("ActionButton", () => {
  it("without a mode the action runs on the click, no dialog", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    renderAction(onSubmit);
    click(must(findButton("Freeze")));
    await waitFor(() => onSubmit.mock.calls.length > 0);
    expect(onSubmit).toHaveBeenCalledWith(undefined);
    expect(document.body.querySelector(".ant-modal")).toBeNull();
  });

  it("confirm mode asks once and shows no text field", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    renderAction(onSubmit, "confirm");
    click(must(findButton("Freeze")));
    await flush();
    expect(onSubmit).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("Running instances stop within a minute");
    expect(document.body.querySelector("textarea")).toBeNull();
    click(must(findButton(OK)));
    await waitFor(() => onSubmit.mock.calls.length > 0);
    expect(onSubmit).toHaveBeenCalledWith(undefined);
  });

  it("note mode submits with the note left empty", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    renderAction(onSubmit, "note");
    click(must(findButton("Freeze")));
    await flush();
    expect(document.body.querySelector("textarea")).not.toBeNull();
    click(must(findButton(OK)));
    await waitFor(() => onSubmit.mock.calls.length > 0);
    expect(onSubmit).toHaveBeenCalledWith(undefined);
  });

  it("reason mode refuses an empty reason and passes the trimmed text", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    renderAction(onSubmit, "reason");
    click(must(findButton("Freeze")));
    await flush();
    click(must(findButton(OK)));
    await flush();
    expect(onSubmit).not.toHaveBeenCalled();
    setTextareaValue(must(document.body.querySelector("textarea")), "  chargeback dispute  ");
    click(must(findButton(OK)));
    await waitFor(() => onSubmit.mock.calls.length > 0);
    expect(onSubmit).toHaveBeenCalledWith("chargeback dispute");
  });

  it("clicking the mask while the submit is in flight does not close; closes when done", async () => {
    let resolveSubmit: (() => void) | null = null;
    const onSubmit = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveSubmit = resolve;
        }),
    );
    renderAction(onSubmit, "confirm");
    click(must(findButton("Freeze")));
    await flush();
    click(must(findButton(OK)));
    await flush();
    expect(onSubmit).toHaveBeenCalledTimes(1);
    click(must(document.body.querySelector<HTMLElement>(".ant-modal-wrap")));
    await flush();
    expect(document.body.textContent).toContain("Running instances stop within a minute");
    await act(async () => {
      must(resolveSubmit)();
      await new Promise((r) => setTimeout(r, 30));
    });
    await waitFor(() => {
      const wrap = document.body.querySelector<HTMLElement>(".ant-modal-wrap");
      return !wrap || wrap.style.display === "none";
    });
  });
});
