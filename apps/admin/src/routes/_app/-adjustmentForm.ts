/** Balance adjustment form: values → request body, and the checks the form runs before submitting. */

import type { AdjustmentCreate } from "@superdl/api-client";
import { addAmounts } from "@superdl/ui";

export interface AdjustmentFormValues {
  user_id: number;
  amount: string | number;
  reason: string;
}

/** Largest absolute amount one adjustment accepts. */
export const ADJUST_MAX_ABS = 100000;

/** Signed decimal string as the API takes it: no plus sign, no surrounding spaces. */
export function normalizeAmount(amount: string | number): string {
  return String(amount).trim().replace(/^\+/, "");
}

export function isZeroAmount(amount: string | number): boolean {
  return /^-?0*(\.0*)?$/.test(normalizeAmount(amount));
}

/** Balance once the adjustment is applied; null while the amount is empty, incomplete or zero. */
export function balanceAfter(balance: string, amount: string | number | null | undefined): string | null {
  if (amount == null) return null;
  const value = normalizeAmount(amount);
  if (!/^-?\d+(\.\d+)?$/.test(value) || isZeroAmount(value)) return null;
  return addAmounts(balance, value);
}

export function toAdjustmentCreate(values: AdjustmentFormValues): AdjustmentCreate {
  return {
    user_id: values.user_id,
    amount: normalizeAmount(values.amount),
    reason: values.reason.trim(),
  };
}
