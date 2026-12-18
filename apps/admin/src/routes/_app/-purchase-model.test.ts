/** Purchase order detail: known fields read from the loose detail object, anything else ignored. */
import { describe, expect, it } from "vitest";

import { purchaseDetail } from "./-purchaseModel";

describe("purchaseDetail", () => {
  it("reads a plan and a public IP period", () => {
    expect(
      purchaseDetail({
        period: "month",
        period_count: 2,
        unit_price: "2.5000",
        expires_at: "2027-01-01T00:00:00+00:00",
      }),
    ).toMatchObject({ period: "month", periodCount: 2, unitPrice: "2.5000", address: null });
    expect(
      purchaseDetail({
        address: "203.0.113.5",
        period_start: "2026-12-01T00:00:00Z",
        period_end: "2026-12-31T00:00:00Z",
      }),
    ).toMatchObject({ address: "203.0.113.5", period: null, periodCount: null });
  });

  it("drops values of the wrong type", () => {
    expect(purchaseDetail({ period: 3, period_count: "2", unit_price: "" })).toMatchObject({
      period: null,
      periodCount: null,
      unitPrice: null,
    });
    expect(purchaseDetail(null).period).toBeNull();
  });
});
