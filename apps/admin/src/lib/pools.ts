/** Mechanism behind a node (backend pool_label) → its diagnostics label. Only the diagnostics tab names it. */
export const MECHANISM_KEY = {
  kata: "nodes.diag.mech.kata",
  hami: "nodes.diag.mech.hami",
  mig: "nodes.diag.mech.mig",
  cpu: "nodes.diag.mech.cpu",
} as const;

export type Mechanism = keyof typeof MECHANISM_KEY;

export function isMechanism(value: unknown): value is Mechanism {
  return typeof value === "string" && value in MECHANISM_KEY;
}
