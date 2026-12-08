/** QuickHelp: the page list, reading a section in place, search across articles, links between sections and the way out to the help centre. */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import i18n from "i18next";
import { useState } from "react";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { beforeAll, describe, expect, it, vi } from "vitest";

import enUS from "../../locales/en-US/shared.json";
import { parseArticle } from "./articles";
import { QuickHelp } from "./QuickHelp";

const ARTICLES = [
  parseArticle(
    "nodes",
    "# Nodes\n\n## Add a node {#add}\n\nRun the install command. Then read [pricing](skus.md#price) or open [the list]({{console}}/nodes).\n\n## Offline nodes {#offline}\n\nCheck the power.",
  ),
  parseArticle("skus", "# Specs\n\n## Pricing {#price}\n\nPrices are hourly."),
];

const title = (topic: string) => ARTICLES.find((a) => a.topic === topic)?.title ?? topic;

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "en-US",
    resources: { "en-US": { shared: { help: enUS.help } } },
    defaultNS: "shared",
    returnNull: false,
  });
});

function Harness({
  pageRefs = ["nodes.add", "nodes.gone", "nodes.offline"],
  start = null,
  onAllHelp,
  onPage,
}: {
  pageRefs?: string[];
  start?: string | null;
  onAllHelp?: (ref: string | null) => void;
  onPage?: (path: string) => void;
}) {
  const [open, setOpen] = useState(start !== null);
  const [current, setCurrent] = useState<string | null>(start);
  return (
    <I18nextProvider i18n={i18n}>
      <QuickHelp
        articles={ARTICLES}
        articleTitle={title}
        pageRefs={pageRefs}
        open={open}
        onOpenChange={setOpen}
        current={current}
        onCurrentChange={setCurrent}
        allHelpHref={(ref) => (ref ? `/help?topic=${ref}` : "/help")}
        onAllHelp={onAllHelp}
        onPage={onPage}
      />
    </I18nextProvider>
  );
}

const panel = () => screen.getByRole("dialog", { name: "Help" });

describe("QuickHelp", () => {
  it("opens from the button and lists the page's sections, skipping refs that do not exist", async () => {
    render(<Harness />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Help" }));
    expect(within(panel()).getByText("This page")).toBeInTheDocument();
    const rows = within(panel())
      .getAllByRole("button")
      .map((b) => b.textContent)
      .filter((text) => text !== "");
    expect(rows).toEqual(["Add a node", "Offline nodes"]);
    expect(within(panel()).getByRole("link", { name: "All help" })).toHaveAttribute("href", "/help");
  });

  it("shows a section in place and goes back to the list", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Help" }));
    await userEvent.click(within(panel()).getByRole("button", { name: /Offline nodes/ }));
    expect(within(panel()).getByRole("heading", { name: "Offline nodes" })).toBeInTheDocument();
    expect(within(panel()).getByText("Check the power.")).toBeInTheDocument();
    expect(within(panel()).getByRole("link", { name: "Open in the help centre" })).toHaveAttribute(
      "href",
      "/help?topic=nodes.offline",
    );
    await userEvent.click(within(panel()).getByRole("button", { name: /Back/ }));
    expect(within(panel()).getByText("This page")).toBeInTheDocument();
  });

  it("search reaches sections of other articles and names the article", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Help" }));
    await userEvent.type(within(panel()).getByRole("searchbox", { name: "Search help" }), "hourly");
    expect(within(panel()).getByText("Search results")).toBeInTheDocument();
    const hit = within(panel()).getByRole("button", { name: /Pricing/ });
    expect(hit).toHaveTextContent("Specs");
    await userEvent.clear(within(panel()).getByRole("searchbox"));
    await userEvent.type(within(panel()).getByRole("searchbox"), "zzz");
    expect(within(panel()).getByText("No matching help")).toBeInTheDocument();
  });

  it("a host-opened section renders at once; article links switch sections and page links go to the host", async () => {
    const onPage = vi.fn();
    render(<Harness start="nodes.add" onPage={onPage} />);
    expect(within(panel()).getByRole("heading", { name: "Add a node" })).toBeInTheDocument();
    await userEvent.click(within(panel()).getByRole("link", { name: "the list" }));
    expect(onPage).toHaveBeenCalledWith("/nodes");
    const link = within(panel()).getByRole("link", { name: "pricing" });
    expect(link).toHaveAttribute("href", "/help?topic=skus.price");
    await userEvent.click(link);
    expect(within(panel()).getByRole("heading", { name: "Pricing" })).toBeInTheDocument();
  });

  it("the way out hands the section being read to the host; close hides the panel", async () => {
    const onAllHelp = vi.fn();
    render(<Harness start="skus.price" onAllHelp={onAllHelp} />);
    await userEvent.click(within(panel()).getByRole("link", { name: "Open in the help centre" }));
    expect(onAllHelp).toHaveBeenCalledWith("skus.price");
    await userEvent.click(within(panel()).getByRole("button", { name: "Close help" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Help" })).toHaveAttribute("aria-expanded", "false");
  });

  it("a page without sections says so", async () => {
    render(<Harness pageRefs={[]} />);
    await userEvent.click(screen.getByRole("button", { name: "Help" }));
    expect(within(panel()).getByText("No help for this page")).toBeInTheDocument();
  });
});
