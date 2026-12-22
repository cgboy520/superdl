/** Top-up form: the way back to the page that asked for it, and paying from a phone. */
import type { RechargeOut } from "@superdl/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { App } from "antd";
import { beforeEach, expect, it, vi } from "vitest";

import { PENDING_ORDER_KEY, RechargeModal } from "./-RechargeModal";

const state = vi.hoisted(() => ({
  push: vi.fn(),
  handheld: false,
  order: undefined as unknown as RechargeOut,
  polled: undefined as RechargeOut | undefined,
}));

vi.mock("../lib/device", () => ({ isHandheld: () => state.handheld }));

vi.mock("@tanstack/react-router", () => ({
  Link: () => null,
  useLocation: () => "/billing",
  useRouter: () => ({ history: { push: state.push } }),
}));

vi.mock("../api/queries", () => ({
  useMe: () => ({ data: undefined, isPending: false }),
  usePolicies: () => ({
    data: { recharge_presets: ["50", "100"], recharge_min: "1", recharge_max: "1000" },
    isPending: false,
  }),
  useSiteConfig: () => ({
    data: { payment_channels: [{ name: "wechat", presentation: "qr" }] },
    isPending: false,
    isError: false,
    isSuccess: true,
  }),
  useWallet: () => ({ data: { balance: "0.00" } }),
  useRecharge: () => ({ data: state.polled, isError: false }),
}));

vi.mock("../api/mutations", () => ({
  useCreateRecharge: (opts: { onSuccess: (o: RechargeOut) => void }) => ({
    mutate: () => opts.onSuccess(state.order),
    isPending: false,
  }),
  useMockPay: () => ({ mutate: vi.fn(), isPending: false }),
}));

const GET_CODE = /二维码/; // cjk-ok
const CONTINUE = "继续创建"; // cjk-ok
const OTHER_DEVICE = /另一台设备/; // cjk-ok
const NEXT = "/market/create/3?draft=true";

const order = (status: string) =>
  ({
    order_no: "R1",
    status,
    amount: "100.00",
    channel: "wechat",
    presentation: "qr",
    payment_url: "weixin://pay",
    expires_at: new Date(Date.now() + 600_000).toISOString(),
  }) as RechargeOut;

const show = (next?: string) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <RechargeModal open onClose={() => undefined} next={next} />
      </App>
    </QueryClientProvider>,
  );

beforeEach(() => {
  sessionStorage.clear();
  state.push.mockReset();
  Object.assign(state, { handheld: false, order: order("pending"), polled: undefined });
});

it("a paid order leads back to the page that asked for it, also after the provider's page dropped the address", async () => {
  const first = show(NEXT);
  fireEvent.click(await screen.findByRole("button", { name: GET_CODE }));
  expect(sessionStorage.getItem(PENDING_ORDER_KEY)).toBe("R1");
  first.unmount();

  state.polled = order("paid");
  show();
  fireEvent.click(await screen.findByRole("button", { name: CONTINUE }));
  expect(state.push).toHaveBeenCalledWith(NEXT);
});

it("another order does not inherit the address", async () => {
  sessionStorage.setItem("superdl.web.pendingRechargeNext", `R0 ${NEXT}`);
  sessionStorage.setItem(PENDING_ORDER_KEY, "R1");
  state.polled = order("paid");
  show();
  await screen.findByRole("heading");
  expect(screen.queryByRole("button", { name: CONTINUE })).toBeNull();
});

it("on a phone the code asks for another device: a phone cannot scan its own screen", async () => {
  state.handheld = true;
  show();
  fireEvent.click(await screen.findByRole("button", { name: GET_CODE }));
  expect(await screen.findByText(OTHER_DEVICE)).toBeInTheDocument();
});
