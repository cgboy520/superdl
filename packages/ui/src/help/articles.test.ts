/** Help article parsing, token filling, search and section refs. */
import { describe, expect, it } from "vitest";

import { fillTokens, findSection, listSections, parseArticle, searchHelp, sectionRef, usesTokens } from "./articles";

const article = parseArticle(
  "billing",
  "## Spot {#spot}\n\nCosts {{spotPct}}% of **on-demand**.\n\n## Disks {#disk}\n\nBilled per day.",
);

describe("help article parsing", () => {
  it("splits sections on `## Title {#id}` lines", () => {
    expect(article).toEqual({
      topic: "billing",
      sections: [
        { id: "spot", title: "Spot", body: "Costs {{spotPct}}% of **on-demand**." },
        { id: "disk", title: "Disks", body: "Billed per day." },
      ],
    });
  });

  it("reads a leading `# Title` as the article title and keeps it out of the sections", () => {
    const titled = parseArticle("nodes", "# Nodes\n\n## Add a node {#add}\n\nRun the command.\n\n# not a title");
    expect(titled.title).toBe("Nodes");
    expect(titled.sections).toEqual([{ id: "add", title: "Add a node", body: "Run the command.\n\n# not a title" }]);
  });

  it("drops the console token from links so they become console paths", () => {
    const linked = parseArticle("start", "## Pay {#pay}\n\nSee [billing]({{console}}/billing).");
    expect(linked.sections[0]?.body).toBe("See [billing](/billing).");
  });

  it("fills a token with its value and an unknown one with the fallback", () => {
    expect(usesTokens(article)).toBe(true);
    expect(fillTokens("{{spotPct}}% / {{nope}}", { spotPct: 40 })).toBe("40% / —");
  });
});

describe("help search", () => {
  it("matches section text case-insensitively and returns a readable snippet", () => {
    const hits = searchHelp([article], () => "Billing", "ON-DEMAND");
    expect(hits).toEqual([
      { topic: "billing", sectionId: "spot", sectionTitle: "Spot", snippet: "Costs {{spotPct}}% of on-demand." },
    ]);
  });

  it("a topic-title match returns all of its sections; a blank query returns none", () => {
    expect(searchHelp([article], () => "Billing", "billing").map((h) => h.sectionId)).toEqual(["spot", "disk"]);
    expect(searchHelp([article], () => "Billing", "  ")).toEqual([]);
  });
});

describe("section refs", () => {
  it("lists every section under `topic.section` and finds one by its ref", () => {
    expect(listSections([article]).map((e) => e.ref)).toEqual(["billing.spot", "billing.disk"]);
    expect(findSection([article], sectionRef("billing", "disk"))?.section.title).toBe("Disks");
    expect(findSection([article], "billing.nope")).toBeUndefined();
    expect(findSection([article], null)).toBeUndefined();
  });
});
