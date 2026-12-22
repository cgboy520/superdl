/** Onboarding: the one button must lead to the first step still open; pointing an unverified account
 *  at the top-up form is a dead end. */
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { OnboardingSteps } from "./OnboardingSteps";

const state = vi.hoisted(() => ({
  managed: false,
  kycStatus: "unverified",
  kycForm: "cn_id_card",
  siteFailed: false,
  policy: true,
  balance: "0.00",
}));

vi.mock("../api/queries", () => ({
  useMe: () => ({ data: { managed: state.managed, kyc_status: state.kycStatus }, isPending: false }),
  usePolicies: () => ({ data: { real_name_required_for_recharge: state.policy }, isPending: false }),
  useSiteConfig: () => ({
    data: state.siteFailed ? undefined : { kyc_form: state.kycForm },
    isPending: false,
    isError: state.siteFailed,
  }),
  useWallet: () => ({ data: { balance: state.balance }, isPending: false }),
}));

vi.mock("@tanstack/react-router", () => ({
  Link: ({ to, search, children }: { to: string; search?: Record<string, string>; children: ReactNode }) => (
    <a href={`${to}${search ? `?${new URLSearchParams(search).toString()}` : ""}`}>{children}</a>
  ),
}));

const VERIFY = "实名认证"; // cjk-ok
const TOP_UP = "充值"; // cjk-ok
const CREATE = "选规格开机"; // cjk-ok

beforeEach(() => {
  Object.assign(state, {
    managed: false,
    kycStatus: "unverified",
    kycForm: "cn_id_card",
    siteFailed: false,
    policy: true,
    balance: "0.00",
  });
});

const target = () => screen.getByRole("link").getAttribute("href");

it("unverified: verify first, then on to the top-up form and the market", () => {
  render(<OnboardingSteps />);
  expect(screen.getByText(VERIFY)).toBeInTheDocument();
  const url = new URL(target() ?? "", window.location.origin);
  expect(url.pathname + (url.searchParams.get("tab") ?? "")).toBe("/settingsrealname");
  expect(url.searchParams.get("next")).toBe("/billing?next=%2Fmarket");
});

it("verified without money: top up, then the market", () => {
  state.kycStatus = "verified";
  render(<OnboardingSteps />);
  expect(target()).toBe("/billing?next=%2Fmarket");
});

it("a balance counts as topped up, wherever it came from", () => {
  Object.assign(state, { kycStatus: "verified", balance: "0.01" });
  render(<OnboardingSteps />);
  expect(target()).toBe("/market");
});

it.each([
  ["no KYC form in this deployment", { kycForm: "" }],
  ["verification not required", { policy: false }],
  ["an account its tenant created", { managed: true }],
])("no verification step: %s", (_, patch) => {
  Object.assign(state, patch);
  render(<OnboardingSteps />);
  expect(screen.queryByText(VERIFY)).toBeNull();
  expect(screen.getByText(TOP_UP)).toBeInTheDocument();
  expect(screen.getByText(CREATE)).toBeInTheDocument();
  expect(target()).toBe("/billing?next=%2Fmarket");
});

it("a failed /site-config keeps the verification step, as the API keeps its check", () => {
  state.siteFailed = true;
  render(<OnboardingSteps />);
  expect(screen.getByText(VERIFY)).toBeInTheDocument();
});
