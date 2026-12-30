/** The screen an admin with a given password gets instead of the console: what it sends, and that it ends the session.
 *  react-dom/client + act drive jsdom directly; the api hook, the session and the router are stubbed. */

import { App, ConfigProvider } from "antd";
import i18n from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import enUSAdmin from "../locales/en-US/admin.json";
import { SetPassword } from "./SetPassword";

const stubs = vi.hoisted(() => ({ change: vi.fn(), logout: vi.fn(), navigate: vi.fn() }));

vi.mock("@tanstack/react-router", () => ({ useNavigate: () => stubs.navigate }));
vi.mock("../api", () => ({ useChangeOwnPassword: () => ({ mutateAsync: stubs.change, isPending: false }) }));
vi.mock("../stores/auth", () => ({ useAuth: () => ({ logout: stubs.logout }) }));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "en-US",
    resources: { "en-US": { admin: enUSAdmin } },
    defaultNS: "admin",
    returnNull: false,
  });
});

beforeEach(() => {
  stubs.change.mockReset().mockResolvedValue(undefined);
  stubs.logout.mockReset().mockResolvedValue(true);
  stubs.navigate.mockReset();
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <ConfigProvider theme={{ token: { motion: false } }}>
          <App>
            <SetPassword />
          </App>
        </ConfigProvider>
      </I18nextProvider>,
    );
  });
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.innerHTML = "";
});

function type(id: string, value: string) {
  const input = document.getElementById(id) as HTMLInputElement;
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function submit(given: string, chosen: string, confirm: string) {
  type("current_password", given);
  type("new_password", chosen);
  type("confirm", confirm);
  await act(async () => {
    container.querySelector("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await Promise.resolve();
  });
}

/** Form validation and its messages arrive after a few timers; each round renders what came in. */
const settled = (check: () => void) =>
  vi.waitFor(async () => {
    await act(() => new Promise<void>((resolve) => setTimeout(resolve, 10)));
    check();
  });

it("changes the given password and goes back to the sign-in page", async () => {
  await submit("short-one", "my-0wn-passw0rd", "my-0wn-passw0rd");
  await settled(() => expect(stubs.change).toHaveBeenCalled());
  expect(stubs.change).toHaveBeenCalledWith({
    data: { current_password: "short-one", new_password: "my-0wn-passw0rd" },
  });
  await settled(() => expect(stubs.logout).toHaveBeenCalledOnce());
  expect(stubs.navigate).toHaveBeenCalledWith({ to: "/login" });
});

it("sends nothing while the new password is too short or typed differently twice", async () => {
  await submit("short-one", "too-short", "different");
  await settled(() => expect(container.textContent).toContain("At least 12 characters"));
  expect(container.textContent).toContain("The two passwords differ");
  expect(stubs.change).not.toHaveBeenCalled();
});
