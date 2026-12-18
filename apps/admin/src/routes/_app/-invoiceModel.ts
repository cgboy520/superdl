/** Invoices tab model: which actions a row offers in its state, file roles and formats, upload limits. */

export type InvoiceAction = "issue" | "send" | "reject" | "reverse" | "complete" | "decline" | "upload";

export interface RowState {
  status: string;
  provider: string | null | undefined;
  provider_pending: boolean;
}

/** Largest file the server accepts (raw bytes). */
export const INVOICE_FILE_MAX_BYTES = 700 * 1024;

export const FILE_FORMATS = ["pdf", "ofd", "xml"] as const;
export type FileFormat = (typeof FILE_FORMATS)[number];
export type FileRole = "blue" | "red";

/** Whether "send to the e-invoice system" is offered: off when the configured provider is known to be manual; a role that cannot read the configuration sees it and the server answers. */
export function canSend(configuredProvider: string | null | undefined): boolean {
  return configuredProvider === undefined || (configuredProvider !== null && configuredProvider !== "manual");
}

/** The primary action and the more-menu actions of a row; nothing while the e-invoice system holds it. */
export function invoiceActions(
  row: RowState,
  configuredProvider: string | null | undefined,
): { primary: InvoiceAction | null; more: InvoiceAction[] } {
  if (row.provider_pending) return { primary: null, more: [] };
  switch (row.status) {
    case "pending":
      return { primary: "issue", more: canSend(configuredProvider) ? ["send", "reject"] : ["reject"] };
    case "issued":
      return { primary: null, more: ["reverse", "upload"] };
    case "reversing":
      return { primary: "complete", more: ["decline", "upload"] };
    case "reversed":
      return { primary: null, more: ["upload"] };
    default:
      return { primary: null, more: [] };
  }
}

/** File roles an upload may take in a state (the first is the default). */
export function fileRolesFor(status: string): FileRole[] {
  if (status === "reversed") return ["red", "blue"];
  if (status === "issued" || status === "reversing") return ["blue"];
  return [];
}

/** Format from a file name's extension, when it is one of ours. */
export function formatOfName(filename: string): FileFormat | undefined {
  const ext = filename.split(".").pop()?.toLowerCase();
  return (FILE_FORMATS as readonly string[]).includes(ext ?? "") ? (ext as FileFormat) : undefined;
}

/** A stored tax rate ("0.0600") as a percentage ("6%"). */
export function taxRatePercent(rate: string | null | undefined): string | null {
  if (rate == null || rate === "") return null;
  const pct = Number(rate) * 100;
  return Number.isFinite(pct) ? `${Number(pct.toFixed(2))}%` : null;
}
