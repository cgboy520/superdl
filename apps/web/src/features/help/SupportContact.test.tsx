/** SupportContact: shown only when the deployment configured a support channel. */
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SupportContact } from "./SupportContact";

const { site } = vi.hoisted(() => {
  const holder: { current: { support_email?: string; support_wechat?: string } } = { current: {} };
  return { site: holder };
});

vi.mock("../../api/queries", () => ({ useSiteConfig: () => ({ data: site.current }) }));

describe("SupportContact", () => {
  beforeEach(() => {
    site.current = {};
  });

  it("renders nothing when no channel is configured", () => {
    const { container } = render(<SupportContact />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the configured email as a mail link", () => {
    site.current = { support_email: "help@example.com" };
    render(<SupportContact />);
    expect(screen.getByRole("link", { name: "help@example.com" })).toHaveAttribute("href", "mailto:help@example.com");
    expect(screen.getByText("联系客服")).toBeInTheDocument(); // cjk-ok
  });
});
