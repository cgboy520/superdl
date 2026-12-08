/** Every help topic a page links to exists in both languages: a missing one opens the getting-started page instead. */
import { listSections } from "@superdl/ui";
import { describe, expect, it } from "vitest";

import { helpArticles } from "./articles";

const SOURCES = import.meta.glob<string>(["../../**/*.tsx", "../../**/*.ts", "!../../**/*.test.*"], {
  query: "?raw",
  import: "default",
  eager: true,
});
const TOPIC_RE = /(?:topic=\{?|openHelp\()"([a-z0-9.-]+)"/g;

function linkedTopics(): Map<string, string> {
  const out = new Map<string, string>();
  for (const [file, text] of Object.entries(SOURCES)) {
    for (const match of text.matchAll(TOPIC_RE)) {
      if (match[1]) out.set(match[1], file);
    }
  }
  return out;
}

describe("help links", () => {
  it("every linked topic has an article section in zh-CN and en-US", () => {
    const linked = linkedTopics();
    expect(linked.size).toBeGreaterThan(10);
    for (const lang of ["zh-CN", "en-US"]) {
      const ids = new Set(listSections(helpArticles(lang)).map((entry) => entry.ref));
      for (const [topic, file] of linked) expect(ids.has(topic), `${lang}: ${topic} (${file})`).toBe(true);
    }
  });
});
