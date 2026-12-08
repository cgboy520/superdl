/** The admin host routes /api/admin only: a user-API fetcher called from the console is answered with the page itself in production. */
import { describe, expect, it } from "vitest";

const SOURCES = import.meta.glob<string>(["./**/*.tsx", "./**/*.ts", "!./**/*.test.*", "!./**/*.d.ts"], {
  query: "?raw",
  import: "default",
  eager: true,
});
/** A generated fetcher: <operation>Api<scope>V1<path><Method>; admin ones carry ApiAdminV1. */
const FETCHER_RE = /\b[a-z][A-Za-z0-9]*Api[A-Za-z]*V1[A-Za-z0-9]*(?:Get|Post|Put|Patch|Delete)\b/g;

describe("admin API scope", () => {
  it("the console calls admin endpoints only", () => {
    const seen = new Set<string>();
    const outside: string[] = [];
    for (const [file, text] of Object.entries(SOURCES)) {
      for (const [name] of text.matchAll(FETCHER_RE)) {
        seen.add(name);
        if (!name.includes("ApiAdminV1")) outside.push(`${name} (${file})`);
      }
    }
    expect(seen.size).toBeGreaterThan(50);
    expect(outside).toEqual([]);
  });
});
