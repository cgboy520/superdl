/** Purchase order detail: the loosely typed `detail` object read into known fields. */

export interface PurchaseDetail {
  period: string | null;
  periodCount: number | null;
  unitPrice: string | null;
  expiresAt: string | null;
  address: string | null;
  periodStart: string | null;
  periodEnd: string | null;
}

const str = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);

export function purchaseDetail(detail: Record<string, unknown> | null | undefined): PurchaseDetail {
  const d = detail ?? {};
  const count = d.period_count;
  return {
    period: str(d.period),
    periodCount: typeof count === "number" && Number.isInteger(count) ? count : null,
    unitPrice: str(d.unit_price),
    expiresAt: str(d.expires_at),
    address: str(d.address),
    periodStart: str(d.period_start),
    periodEnd: str(d.period_end),
  };
}
