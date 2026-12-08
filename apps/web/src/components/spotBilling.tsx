/** Spot shared pieces: policy reading, discounted hourly price, discount label; used by the order forms. Discount and grace window are always read from `/policies`. */

import { spotHourlyPrice } from "@superdl/ui";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { usePolicies } from "../api/queries";
import { useFormat } from "@superdl/ui";

export interface SpotPolicy {
  /** Spot price as a percentage of the on-demand price (40 = 60 % off) */
  discountPct: number;
  /** Grace window (seconds) from the preemption notice to the real Pod deletion */
  graceSeconds: number;
}

/** Spot policy; undefined while policies are pending, the caller greys the spot tier. */
export function useSpotPolicy(): SpotPolicy | undefined {
  const { data: policies } = usePolicies();
  return useMemo(
    () =>
      policies ? { discountPct: policies.spot_discount_pct, graceSeconds: policies.spot_grace_seconds } : undefined,
    [policies],
  );
}

/** Spot hourly price (one unit); undefined while the policy is pending. */
export function spotPriceOf(baseHourly: string, policy: SpotPolicy | undefined): string | undefined {
  return policy ? spotHourlyPrice(baseHourly, policy.discountPct) : undefined;
}

/** Short spot discount for a chip: the tenths wording in zh, "-60%" elsewhere. */
export function SpotOffLabel({ policy }: { policy: SpotPolicy | undefined }) {
  const { t, i18n } = useTranslation();
  const { formatSpotDiscount } = useFormat();
  if (!policy) return null;
  return (
    <>
      {i18n.language.startsWith("zh")
        ? formatSpotDiscount(policy.discountPct)
        : t("period.offPct", { off: 100 - policy.discountPct })}
    </>
  );
}
