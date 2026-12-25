/** Deletion request dialog: the code goes to the account's own handle and the request carries it;
 *  nothing is sent without a reason and a code. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import type { ReactNode } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import { DeleteAccountModal } from "./DeleteAccountModal";

const api = vi.hoisted(() => ({ code: vi.fn(), create: vi.fn() }));

vi.mock("@superdl/api-client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  requestDeletionCodeApiV1MeDeletionRequestCodePost: api.code,
  createDeletionRequestApiV1MeDeletionRequestPost: api.create,
}));
vi.mock("@tanstack/react-router", () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
}));

const PHONE = "+8613800000001";
const SUBMIT = { name: "确认申请注销" }; // cjk-ok

beforeEach(() => {
  api.code.mockReset().mockResolvedValue(undefined);
  api.create.mockReset().mockResolvedValue({});
});

it("sends a code to the own handle and submits it with the reason", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <DeleteAccountModal open handle={PHONE} onClose={onClose} />
      </App>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", SUBMIT));
  expect(await screen.findByText("请输入验证码")).toBeInTheDocument(); // cjk-ok
  expect(api.create).not.toHaveBeenCalled();

  await user.click(screen.getByRole("button", { name: "获取验证码" })); // cjk-ok
  await waitFor(() => expect(api.code).toHaveBeenCalledWith({ handle: PHONE }));
  await user.type(screen.getByLabelText("注销原因"), "no longer needed"); // cjk-ok
  await user.type(screen.getByLabelText("验证码"), "123456"); // cjk-ok
  await user.click(screen.getByRole("button", SUBMIT));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(api.create).toHaveBeenCalledWith({ handle: PHONE, code: "123456", reason: "no longer needed" });
});
