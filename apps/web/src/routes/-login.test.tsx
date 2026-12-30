/** Sign-in page: the account box, the code / password switch, tenant member sign-in, the consent checkbox,
 *  and the brand column. */
import type { SiteConfigOut, SkuMarketOut } from "@superdl/api-client";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import i18n from "i18next";
import { lazy, Suspense, type ComponentType, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Route } from "./login";

const LoginPage = (Route as unknown as { component: ComponentType }).component;

const { skusState, siteState, breakpoints, searchState, loginMutate, sendCode } = vi.hoisted(() => {
  const skusState = {
    current: { data: undefined as SkuMarketOut[] | undefined, isLoading: false, isError: false },
  };
  const siteState: { current: Partial<SiteConfigOut> | undefined } = { current: undefined };
  const breakpoints: { current: Record<string, boolean> } = { current: {} };
  const searchState: { current: Record<string, string> } = { current: {} };
  return { skusState, siteState, breakpoints, searchState, loginMutate: vi.fn(), sendCode: vi.fn() };
});

vi.mock("../api/queries", () => ({
  useSkus: () => skusState.current,
  useSiteConfig: () => ({ data: siteState.current }),
}));

vi.mock("../api/mutations", () => {
  const stub = () => ({ mutate: vi.fn(), isPending: false });
  return {
    useLogin: () => ({ mutate: loginMutate, isPending: false }),
    useResetPassword: stub,
    useSendVerificationCode: stub,
    useRequestHandleCode: stub,
    useRequestDeletionCode: stub,
  };
});

vi.mock("../lib/useVerificationCode", () => ({
  useVerificationCode: () => ({ send: sendCode, countdown: 0, sending: false }),
}));

vi.mock("../components/layout/AppTopBar", () => ({ ThemeToggle: () => null }));

vi.mock("antd", async (importOriginal) => {
  const antd = await importOriginal<typeof import("antd")>();
  return { ...antd, Grid: { ...antd.Grid, useBreakpoint: () => breakpoints.current } };
});

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (opts: object) => ({ ...opts, useSearch: () => searchState.current }),
  lazyRouteComponent: (loader: () => Promise<Record<string, ComponentType>>, name: string) =>
    lazy(async () => ({ default: (await loader())[name] as ComponentType })),
  useNavigate: () => vi.fn(),
  useRouter: () => ({ history: { push: vi.fn() } }),
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
}));

function makeSku(over: Partial<SkuMarketOut>): SkuMarketOut {
  return {
    id: 1,
    gpu_model: "H100 SXM",
    tier: "dedicated",
    price_hourly: "2.5000",
    available_count: 12,
    cuda_max: null,
    disk_gb: 100,
    gpu_cores_pct: 100,
    max_gpus_per_instance: 8,
    mem_gb: 256,
    period_enabled: true,
    spot_enabled: false,
    vcpu: 32,
    vram_gb: 80,
    display_model: over.gpu_model ?? "H100 SXM",
    ...over,
  };
}

const CN_SITE: Partial<SiteConfigOut> = {
  primary_handle: "phone",
  signup_handles: ["phone", "email"],
  phone_dial_codes: ["86"],
};
const GENERIC_SITE: Partial<SiteConfigOut> = {
  primary_handle: "email",
  signup_handles: ["email"],
  phone_dial_codes: [],
};

/** The route component is code-split: wait for the page title before querying. */
async function renderLogin() {
  render(
    <App>
      <Suspense fallback={null}>
        <LoginPage />
      </Suspense>
    </App>,
  );
  await screen.findByRole("heading", { level: 3 }, { timeout: 10_000 });
}

beforeEach(() => {
  breakpoints.current = {};
  searchState.current = {};
  siteState.current = CN_SITE;
  skusState.current = { data: undefined, isLoading: false, isError: false };
  loginMutate.mockClear();
  sendCode.mockClear();
  localStorage.clear();
});

afterEach(async () => {
  await i18n.changeLanguage("zh-CN");
});

describe("account sign-in", () => {
  it("a national number signs in as +86 under the Chinese UI, with no country picker on screen", async () => {
    const user = userEvent.setup();
    await renderLogin();
    await user.type(screen.getByLabelText("手机号或邮箱"), "138 0000 0001"); // cjk-ok
    expect(screen.queryByRole("combobox", { name: "国家或地区" })).not.toBeInTheDocument(); // cjk-ok
    await user.type(screen.getByLabelText("验证码"), "123456"); // cjk-ok
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /^登\s*录$/ })); // cjk-ok
    expect(loginMutate).toHaveBeenCalledWith({ handle: "+8613800000001", code: "123456", accept_terms: true });
  });

  it("the label-row link switches to the password, where alone the recovery link shows", async () => {
    const user = userEvent.setup();
    await renderLogin();
    expect(screen.queryByRole("button", { name: "忘记密码?" })).not.toBeInTheDocument(); // cjk-ok
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "密码登录" })); // cjk-ok
    expect(screen.getByRole("button", { name: "忘记密码?" })).toBeInTheDocument(); // cjk-ok
    await user.type(screen.getByLabelText("手机号或邮箱"), "a@b.co"); // cjk-ok
    await user.type(screen.getByLabelText("密码"), "hunter2-hunter2"); // cjk-ok
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /^登\s*录$/ })); // cjk-ok
    expect(loginMutate).toHaveBeenCalledWith({ handle: "a@b.co", password: "hunter2-hunter2", accept_terms: true });
    await user.click(screen.getByRole("button", { name: "验证码登录" })); // cjk-ok
    expect(screen.queryByRole("button", { name: "忘记密码?" })).not.toBeInTheDocument(); // cjk-ok
  });

  it("the English UI shows a country picker once digits are typed, and none for an email", async () => {
    await i18n.changeLanguage("en-US");
    siteState.current = GENERIC_SITE;
    const user = userEvent.setup();
    await renderLogin();
    const picker = { name: "Country or region" };
    expect(screen.queryByRole("combobox", picker)).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Email or phone"), "4155550123");
    expect(screen.getByRole("combobox", picker)).toBeInTheDocument();
    expect(screen.getByLabelText("Email or phone")).toHaveValue("4155550123");
    expect(screen.getByLabelText("Email or phone")).toHaveFocus();
    await user.clear(screen.getByLabelText("Email or phone"));
    await user.type(screen.getByLabelText("Email or phone"), "a@b.co");
    expect(screen.queryByRole("combobox", picker)).not.toBeInTheDocument();
  });
});

describe("country picker", () => {
  it("the picked country's dial code prefixes the national number", async () => {
    await i18n.changeLanguage("en-US");
    siteState.current = GENERIC_SITE;
    const user = userEvent.setup();
    await renderLogin();
    await user.type(screen.getByLabelText("Email or phone"), "81234567");
    const picker = screen.getByRole("combobox", { name: "Country or region" });
    await user.click(picker);
    await user.type(picker, "Singapore");
    await user.click(await screen.findByText("Singapore +65"));
    await user.type(screen.getByLabelText("Verification code"), "123456");
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(loginMutate).toHaveBeenCalledWith({ handle: "+6581234567", code: "123456", accept_terms: true });
  });

  it("is read-only when the deployment allows one dial code", async () => {
    await i18n.changeLanguage("en-US");
    const user = userEvent.setup();
    await renderLogin();
    await user.type(screen.getByLabelText("Phone or email"), "13800000001");
    expect(screen.getByRole("combobox", { name: "Country or region" })).toBeDisabled();
  });
});

describe("tenant member sign-in", () => {
  it("is a separate form that joins tenant code and username into the handle", async () => {
    const user = userEvent.setup();
    await renderLogin();
    await user.click(screen.getByRole("button", { name: "租户成员登录" })); // cjk-ok
    expect(screen.getByRole("heading", { name: "租户成员登录" })).toBeInTheDocument(); // cjk-ok
    await user.type(screen.getByLabelText("租户代码"), "Lab"); // cjk-ok
    await user.type(screen.getByLabelText("用户名"), "alice"); // cjk-ok
    await user.type(screen.getByLabelText("密码"), "hunter2-hunter2"); // cjk-ok
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /^登\s*录$/ })); // cjk-ok
    expect(loginMutate).toHaveBeenCalledWith({
      handle: "lab.alice",
      password: "hunter2-hunter2",
      accept_terms: true,
    });
  });

  it("a sign-in link with ?tenant= opens the member form with the code filled in", async () => {
    searchState.current = { tenant: "lab" };
    await renderLogin();
    expect(screen.getByLabelText("租户代码")).toHaveValue("lab"); // cjk-ok
  });
});

describe("consent", () => {
  const AGREE = { name: "同意并继续" }; // cjk-ok
  const DECLINE = { name: "不同意" }; // cjk-ok
  const box = () => screen.getByRole("checkbox");
  const submit = () => screen.getByRole("button", { name: /^登\s*录$/ }); // cjk-ok

  it("starts unticked; asking for a code opens the dialog, declining sends nothing, agreeing ticks the box and sends", async () => {
    const user = userEvent.setup();
    await renderLogin();
    expect(box()).not.toBeChecked();
    await user.type(screen.getByLabelText("手机号或邮箱"), "13800000001"); // cjk-ok
    const getCode = screen.getByRole("button", { name: "获取验证码" }); // cjk-ok
    await user.dblClick(getCode);
    expect(await screen.findAllByRole("dialog")).toHaveLength(1);
    await user.click(screen.getByRole("button", DECLINE));
    expect(sendCode).not.toHaveBeenCalled();
    expect(box()).not.toBeChecked();

    await user.click(getCode);
    await user.click(await screen.findByRole("button", AGREE));
    expect(sendCode).toHaveBeenCalledTimes(1);
    expect(sendCode).toHaveBeenCalledWith("+8613800000001");
    expect(box()).toBeChecked();
    await user.type(screen.getByLabelText("验证码"), "123456"); // cjk-ok
    await user.click(submit());
    await waitFor(() => expect(loginMutate).toHaveBeenCalledTimes(1));
  });

  it("is asked for by the password and the tenant member sign-in too, and agreeing signs in", async () => {
    const user = userEvent.setup();
    await renderLogin();
    await user.click(screen.getByRole("button", { name: "密码登录" })); // cjk-ok
    await user.type(screen.getByLabelText("手机号或邮箱"), "a@b.co"); // cjk-ok
    await user.type(screen.getByLabelText("密码"), "hunter2-hunter2"); // cjk-ok
    await user.click(submit());
    await user.click(await screen.findByRole("button", DECLINE));
    expect(loginMutate).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "租户成员登录" })); // cjk-ok
    await user.type(screen.getByLabelText("租户代码"), "lab"); // cjk-ok
    await user.type(screen.getByLabelText("用户名"), "alice"); // cjk-ok
    await user.type(screen.getByLabelText("密码"), "hunter2-hunter2"); // cjk-ok
    await user.click(submit());
    await user.click(await screen.findByRole("button", AGREE));
    expect(loginMutate).toHaveBeenCalledTimes(1);
    expect(loginMutate).toHaveBeenCalledWith({
      handle: "lab.alice",
      password: "hunter2-hunter2",
      accept_terms: true,
    });
  });

  it("names the handle that signs up, in the code sign-in only", async () => {
    const user = userEvent.setup();
    await renderLogin();
    const label = () => box().closest("label");
    expect(label()).toHaveTextContent("我已阅读并同意《用户协议》《隐私政策》,并授权为未注册账号自动注册"); // cjk-ok
    expect(screen.queryByRole("button", { name: /注册/ })).not.toBeInTheDocument(); // cjk-ok
    await user.click(screen.getByRole("button", { name: "密码登录" })); // cjk-ok
    expect(label()).toHaveTextContent(/《隐私政策》$/); // cjk-ok
  });
});

describe("brand column", () => {
  beforeEach(() => {
    breakpoints.current = { lg: true };
  });

  it("shows one live line: the lowest GPU hourly price and the stock (CPU specs do not compete)", async () => {
    skusState.current = {
      data: [
        makeSku({ id: 1, price_hourly: "2.5000", available_count: 12 }),
        makeSku({ id: 2, gpu_model: "RTX 4090", tier: "shared", price_hourly: "0.9900", available_count: 8 }),
        makeSku({ id: 3, gpu_model: "", price_hourly: "0.1000", available_count: 99 }),
      ],
      isLoading: false,
      isError: false,
    };
    await renderLogin();
    expect(screen.getByText("GPU 低至 ¥0.99/时 · 当前可租 20 台")).toBeInTheDocument(); // cjk-ok
  });

  it("keeps only the slogan when /skus fails", async () => {
    skusState.current = { data: undefined, isLoading: false, isError: true };
    await renderLogin();
    expect(screen.getByText("开机计费,关机停表")).toBeInTheDocument(); // cjk-ok
    expect(screen.queryByText(/GPU 低至/)).not.toBeInTheDocument(); // cjk-ok
  });

  it("the admin-set name titles the form and the slogan replaces the built-in one", async () => {
    siteState.current = { ...CN_SITE, site_name: "YesGPU", site_slogan: "算力随开随用" }; // cjk-ok
    await renderLogin();
    expect(screen.getByRole("heading", { name: "登录 YesGPU" })).toBeInTheDocument(); // cjk-ok
    expect(screen.getByText("算力随开随用")).toBeInTheDocument(); // cjk-ok
    expect(screen.queryByText("开机计费,关机停表")).not.toBeInTheDocument(); // cjk-ok
  });
});
