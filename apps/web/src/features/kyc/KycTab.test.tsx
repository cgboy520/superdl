/** Identity tab: what each server state shows, and that the QR code on screen survives a reload
 *  only while it is still the current one. */
import type { KycStatusOut, UserOut } from "@superdl/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { keys } from "../../api/keys";
import { KycTab } from "./KycTab";
import { readQrAttempt, saveQrAttempt } from "./qrAttempt";

const api = vi.hoisted(() => ({
  status: undefined as unknown as KycStatusOut,
  start: vi.fn(),
}));

vi.mock("@superdl/api-client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getKycStatusApiV1MeKycGet: () => Promise.resolve(api.status),
  startKycApiV1MeKycPost: api.start,
}));
vi.mock("../help/HelpLink", () => ({ HelpLink: () => null }));

const HOLDER = "张三丰"; // cjk-ok
const NAME = "姓名"; // cjk-ok
const NUMBER = "身份证号"; // cjk-ok
const GET_CODE = "生成认证二维码"; // cjk-ok
const SCAN = "请用手机扫码,在手机上完成刷脸"; // cjk-ok
const CONTINUE = "请在手机上继续"; // cjk-ok
const BAD_NUMBER = "身份证号有误,请核对"; // cjk-ok
const FAILED = "人脸认证未通过"; // cjk-ok
const TIME_LEFT = /^剩余 \d+:\d\d$/; // cjk-ok

const ME = { id: 7, kyc_status: "unverified" } as UserOut;
const inMinutes = (n: number) => new Date(Date.now() + n * 60_000).toISOString();

function show(status: KycStatusOut, me: UserOut = ME) {
  api.status = status;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <App>
        <KycTab me={me} enabled loading={false} error={false} onRetry={() => undefined} />
      </App>
    </QueryClientProvider>,
  );
  return { client, ...view };
}

beforeEach(() => {
  sessionStorage.clear();
  api.start.mockReset();
});

describe("KycTab", () => {
  it("shows the holder's name, masked number and time once verified, not the form", async () => {
    show(
      {
        state: "verified",
        full_name: HOLDER,
        identity_masked: "110***********1237",
        verified_at: "2026-12-01T04:00:00Z",
      },
      { ...ME, kyc_status: "verified" },
    );
    expect(await screen.findByText(HOLDER)).toBeInTheDocument();
    expect(screen.getByText("110***********1237")).toBeInTheDocument();
    expect(screen.getByText(/2026-12-01/)).toBeInTheDocument();
    expect(screen.queryByLabelText(NUMBER)).toBeNull();
  });

  it("refuses a wrong check digit without calling the API", async () => {
    show({ state: "none" });
    fireEvent.change(await screen.findByLabelText(NAME), { target: { value: HOLDER } });
    fireEvent.change(screen.getByLabelText(NUMBER), { target: { value: "110101199001011238" } });
    fireEvent.click(screen.getByRole("button", { name: GET_CODE }));
    expect(await screen.findByText(BAD_NUMBER)).toBeInTheDocument();
    expect(api.start).not.toHaveBeenCalled();
  });

  it("a submitted form becomes the QR code with its remaining time, kept for a reload", async () => {
    const expiresAt = inMinutes(10);
    show({ state: "none" });
    fireEvent.change(await screen.findByLabelText(NAME), { target: { value: ` ${HOLDER} ` } });
    fireEvent.change(screen.getByLabelText(NUMBER), { target: { value: "11010519491231002x" } });
    api.start.mockImplementation(() => {
      api.status = { state: "scan", expires_at: expiresAt };
      return Promise.resolve({ scan_url: "https://x.test/kyc/scan#t", expires_at: expiresAt });
    });
    fireEvent.click(screen.getByRole("button", { name: GET_CODE }));
    expect(await screen.findByText(TIME_LEFT)).toBeInTheDocument();
    expect(api.start).toHaveBeenCalledWith({ full_name: HOLDER, identity_number: "11010519491231002X" });
    expect(readQrAttempt(ME.id)?.scanUrl).toBe("https://x.test/kyc/scan#t");
  });

  it("restores the code after a reload, but not one another attempt has replaced or another account's", async () => {
    const expiresAt = inMinutes(8);
    const attempt = { userId: ME.id, scanUrl: "https://x.test/kyc/scan#t", expiresAt };
    saveQrAttempt(attempt);
    const first = show({ state: "scan", expires_at: expiresAt });
    expect(await screen.findByText(TIME_LEFT)).toBeInTheDocument();
    first.unmount();

    const second = show({ state: "scan", expires_at: inMinutes(9) });
    expect(await screen.findByLabelText(NUMBER)).toBeInTheDocument();
    second.unmount();

    saveQrAttempt({ ...attempt, userId: 8 });
    show({ state: "scan", expires_at: expiresAt });
    expect(await screen.findByLabelText(NUMBER)).toBeInTheDocument();
  });

  it("a scanned code tells the user to continue on the phone; a failure stays on the page", async () => {
    saveQrAttempt({ userId: ME.id, scanUrl: "https://x.test/kyc/scan#t", expiresAt: inMinutes(5) });
    const { client } = show({ state: "face", expires_at: inMinutes(30) });
    expect(await screen.findByText(CONTINUE)).toBeInTheDocument();
    expect(screen.queryByText(SCAN)).toBeNull();
    act(() => {
      client.setQueryData<KycStatusOut>(keys.kyc, { state: "failed" });
    });
    expect(await screen.findByRole("alert")).toHaveTextContent(FAILED);
    expect(screen.getByLabelText(NUMBER)).toBeInTheDocument();
    await waitFor(() => expect(readQrAttempt(ME.id)).toBeNull());
  });
});
