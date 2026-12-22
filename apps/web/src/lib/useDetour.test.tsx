/** Order-form detours: a form left to top up comes back as it was, and only through the return address. */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { useDetour } from "./useDetour";

const navigate = vi.hoisted(() => vi.fn());

vi.mock("@tanstack/react-router", () => ({
  useNavigate: () => navigate,
  useLocation: () => "/market/create/3?gpus=2",
}));

interface Form {
  name: string;
}
const open = (restore: boolean) => renderHook(() => useDetour<Form>("test-form", restore)).result;

beforeEach(() => {
  sessionStorage.clear();
  navigate.mockReset();
});

it("saves the form, leaves with a return address that asks for it, and restores it there only", () => {
  const form = open(false);
  act(() => form.current.leaveFor("topUp", { name: "dev-1" }));
  expect(navigate).toHaveBeenCalledWith({
    to: "/billing",
    search: { next: "/market/create/3?gpus=2&draft=true" },
  });
  expect(open(true).current.restored).toEqual({ name: "dev-1" });
  expect(open(false).current.restored).toEqual({});
});

it("a submitted form is not restored again", () => {
  const form = open(false);
  act(() => form.current.leaveFor("verify", { name: "dev-1" }));
  expect(navigate).toHaveBeenCalledWith({
    to: "/settings",
    search: { tab: "realname", next: "/market/create/3?gpus=2&draft=true" },
  });
  form.current.clear();
  expect(open(true).current.restored).toEqual({});
});
