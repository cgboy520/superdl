/** "Send code" button: busy from the click through the CAPTCHA and the request, so repeated clicks
 *  open one challenge and send one code; usable again when the CAPTCHA is closed or either step fails. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App, Form } from "antd";
import { beforeEach, expect, it, vi } from "vitest";

import { CaptchaDismissedError } from "../lib/captcha";
import { useVerificationCode } from "../lib/useVerificationCode";
import type { CodePurpose } from "../lib/useVerificationCode";
import { CodeField } from "./CodeField";

const mocks = vi.hoisted(() => ({ captcha: vi.fn(), post: vi.fn(), bind: vi.fn() }));

vi.mock("../lib/captcha", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  requestCaptchaToken: mocks.captcha,
}));
vi.mock("@superdl/api-client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  sendVerificationCodeApiV1AuthVerificationCodePost: mocks.post,
  requestHandleCodeApiV1MeHandlesCodePost: mocks.bind,
}));

function Harness({ purpose }: { purpose: CodePurpose }) {
  const code = useVerificationCode(purpose, "sent");
  return (
    <Form>
      <CodeField
        code={code}
        label="code"
        requiredMessage="required"
        getCodeLabel="Get code"
        // Two sends per click: the second one lands before the button re-renders.
        onSend={() => {
          code.send("a@example.com");
          code.send("a@example.com");
        }}
      />
    </Form>
  );
}

function show(purpose: CodePurpose = "login") {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <Harness purpose={purpose} />
      </App>
    </QueryClientProvider>,
  );
  return screen.getByRole("button");
}

/** A promise the test resolves by hand. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function expectBusy(button: HTMLElement) {
  expect(button).toBeDisabled();
  expect(button).toHaveClass("ant-btn-loading");
}

async function expectUsable(button: HTMLElement) {
  await waitFor(() => {
    expect(button).toBeEnabled();
    expect(button).not.toHaveClass("ant-btn-loading");
  });
  expect(button).toHaveTextContent("Get code");
}

beforeEach(() => {
  mocks.captcha.mockReset();
  mocks.post.mockReset();
  mocks.bind.mockReset();
});

it("stays busy through the CAPTCHA and the request, sends once, then counts down", async () => {
  const captcha = deferred<string>();
  const post = deferred<undefined>();
  mocks.captcha.mockReturnValue(captcha.promise);
  mocks.post.mockReturnValue(post.promise);
  const button = show();
  fireEvent.click(button);
  expectBusy(button);
  fireEvent.click(button);
  expect(mocks.captcha).toHaveBeenCalledTimes(1);
  expect(mocks.post).not.toHaveBeenCalled();

  act(() => captcha.resolve("token-1"));
  await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
  expect(mocks.post).toHaveBeenCalledWith({ handle: "a@example.com", purpose: "login", captcha_token: "token-1" });
  expectBusy(button);

  act(() => post.resolve(undefined));
  await waitFor(() => expect(button).toHaveTextContent("60s"));
  await waitFor(() => expect(button).not.toHaveClass("ant-btn-loading"));
  expect(button).toBeDisabled();
});

it.each([
  ["closed by the user", new CaptchaDismissedError()],
  ["unavailable", new Error("captcha init failed")],
])("is usable again when the CAPTCHA is %s", async (_, err) => {
  mocks.captcha.mockRejectedValue(err);
  const button = show();
  fireEvent.click(button);
  expectBusy(button);
  await expectUsable(button);
  expect(mocks.post).not.toHaveBeenCalled();
});

it("is usable again when the request fails", async () => {
  mocks.captcha.mockResolvedValue(undefined);
  mocks.post.mockRejectedValue(new Error("refused"));
  const button = show();
  fireEvent.click(button);
  await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
  await expectUsable(button);
});

it("binding a handle sends once without a CAPTCHA", async () => {
  mocks.bind.mockResolvedValue(undefined);
  const button = show("bind_handle");
  fireEvent.click(button);
  expectBusy(button);
  await waitFor(() => expect(button).toHaveTextContent("60s"));
  expect(mocks.bind).toHaveBeenCalledTimes(1);
  expect(mocks.captcha).not.toHaveBeenCalled();
});
