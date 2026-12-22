/** In-site return addresses: where a detour (sign-in, verification, top-up) leads back to. */

/** Path, query and fragment of an address on this site; undefined for anything else. */
export function inSitePath(raw: unknown): string | undefined {
  if (typeof raw !== "string" || raw === "") return undefined;
  try {
    const u = new URL(raw, window.location.origin);
    if (u.origin !== window.location.origin || u.pathname.startsWith("//")) return undefined;
    return `${u.pathname}${u.search}${u.hash}`;
  } catch {
    return undefined;
  }
}

/** The address of an order page that restores the form saved before the detour. */
export function withDraft(href: string): string {
  const u = new URL(href, window.location.origin);
  u.searchParams.set("draft", "true");
  return `${u.pathname}${u.search}`;
}

/** What going back means there. */
export function continueLabelKey(path: string) {
  if (path.startsWith("/billing")) return "detour.toTopUp";
  if (path.startsWith("/market/create/")) return "detour.toCreate";
  if (path.startsWith("/services/new")) return "detour.toDeploy";
  if (path.startsWith("/market")) return "detour.toMarket";
  return "detour.back";
}
