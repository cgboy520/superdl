/** Node facts the list, the drawer and the type switch share: type, switch state, shown card model, rented units. */

import { isTier, type Tier } from "@superdl/ui";

import type { NodeRow } from "../../api";

export function tierOf(node: Pick<NodeRow, "tier">): Tier | undefined {
  return isTier(node.tier) ? node.tier : undefined;
}

/** A type switch is under way: the mechanism pinned for the node is not the one it reports yet. */
export function isSwitching(node: Pick<NodeRow, "desired_pool" | "pool_label">): boolean {
  return !!node.desired_pool && node.desired_pool !== node.pool_label;
}

/** Instances that hold a place on the node (stopped ones do not). */
export function activeInstances(node: Pick<NodeRow, "active_instances">): number {
  return node.active_instances ?? 0;
}

export function isOffline(node: Pick<NodeRow, "status">): boolean {
  return node.status === "NotReady" || node.status === "Missing";
}

/** Card model × count; an unidentified model shows the text the node reported. Null without cards. */
export function gpuText(node: Pick<NodeRow, "gpu_model" | "gpu_model_raw" | "gpu_total">): string | null {
  if (node.gpu_total <= 0) return null;
  const model = node.gpu_model && node.gpu_model !== "GPU" ? node.gpu_model : node.gpu_model_raw || "GPU";
  return `${model} × ${node.gpu_total}`;
}

export interface Rented {
  used: number;
  total: number;
  unit: "card" | "slice";
}

/** Rented units: slices once the node's split layout is applied, whole cards otherwise. Null without cards. */
export function rentedOf(node: Pick<NodeRow, "gpu_total" | "gpu_used" | "mig">): Rented | null {
  const mig = node.mig;
  if (mig?.state === "applied" && mig.slices_total > 0) {
    return { used: mig.slices_used, total: mig.slices_total, unit: "slice" };
  }
  if (node.gpu_total <= 0) return null;
  return { used: node.gpu_used, total: node.gpu_total, unit: "card" };
}

/** last_seen is refreshed while the node object exists, so only a stale value says how long a node has been gone. */
const STALE_MS = 5 * 60_000;

/** When an offline node was last seen, if that is long enough ago to be worth showing. */
export function offlineSince(
  node: Pick<NodeRow, "status" | "last_seen">,
  now: number = Date.now(),
): string | undefined {
  if (!isOffline(node) || !node.last_seen) return undefined;
  const at = Date.parse(node.last_seen);
  return Number.isFinite(at) && now - at > STALE_MS ? node.last_seen : undefined;
}

/** The mechanism the node's type resolves to today differs from the pinned one; re-applying the type adopts it. */
export function mechanismDrift(node: Pick<NodeRow, "expected_pool" | "desired_pool" | "pool_label">): boolean {
  const pinned = node.desired_pool || node.pool_label;
  return !!node.expected_pool && !!pinned && node.expected_pool !== pinned;
}
