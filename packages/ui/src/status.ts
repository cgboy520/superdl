/** Status enum → badge colour / copy key tables. Enum values match the backend exactly; labelKey carries the "shared:" prefix, the key set is guarded by locales.test. */

import { colorPrimary, statusColors } from "./tokens";

export type InstanceStatus =
  "creating" | "running" | "stopping" | "stopped" | "starting" | "frozen" | "releasing" | "released" | "failed";

/** The three shapes of a status entry: copy only / with colour / with badge semantics (optional icon). */
export interface LabelMeta {
  labelKey: string;
  /** Tooltip explanation copy key */
  hintKey?: string;
}
export interface ColorMeta extends LabelMeta {
  color: string;
}
/** Icon key (mapped to the icon library by StatusTag; this table has no icon dependency) */
export type StatusIcon = "check" | "sync" | "pause" | "warning" | "close" | "clock" | "minus";
export interface StatusMeta extends ColorMeta {
  /** antd Badge status semantics */
  badge: "success" | "processing" | "default" | "warning" | "error";
  icon?: StatusIcon;
}
export type AnyMeta = LabelMeta | ColorMeta | StatusMeta;
export const isColorMeta = (m: AnyMeta): m is ColorMeta => "color" in m;
export const isStatusMeta = (m: AnyMeta): m is StatusMeta => "badge" in m;

/** Look up an entry by runtime string, undefined for unknown enums. */
export function metaOf<M extends Record<string, unknown>>(map: M, key: string): M[keyof M] | undefined {
  return (map as Record<string, M[keyof M]>)[key];
}

export const instanceStatusMap = {
  creating: {
    labelKey: "shared:status.instance.creating",
    color: statusColors.blue,
    badge: "processing",
    icon: "sync",
  },
  running: { labelKey: "shared:status.instance.running", color: statusColors.green, badge: "success", icon: "check" },
  stopping: {
    labelKey: "shared:status.instance.stopping",
    color: statusColors.blue,
    badge: "processing",
    icon: "sync",
  },
  stopped: { labelKey: "shared:status.instance.stopped", color: statusColors.gray, badge: "default", icon: "pause" },
  starting: {
    labelKey: "shared:status.instance.starting",
    color: statusColors.blue,
    badge: "processing",
    icon: "sync",
  },
  frozen: { labelKey: "shared:status.instance.frozen", color: statusColors.orange, badge: "warning", icon: "warning" },
  releasing: {
    labelKey: "shared:status.instance.releasing",
    color: statusColors.red,
    badge: "error",
    icon: "minus",
  },
  released: { labelKey: "shared:status.instance.released", color: statusColors.gray, badge: "default", icon: "minus" },
  failed: { labelKey: "shared:status.instance.failed", color: statusColors.red, badge: "error", icon: "close" },
} as const satisfies Record<InstanceStatus, StatusMeta>;

/** Transitional states: lists / details poll frequently on them. */
const TRANSIENT_INSTANCE_STATUSES: readonly string[] = ["creating", "starting", "stopping", "releasing"];

export function isTransientInstanceStatus(status: string): boolean {
  return TRANSIENT_INSTANCE_STATUSES.includes(status);
}

/** Type an operator picks for a node or a spec, matching skus.tier exactly. */
export type Tier = "dedicated" | "shared" | "cpu";

export const TIERS: readonly Tier[] = ["dedicated", "shared", "cpu"];

export function isTier(value: unknown): value is Tier {
  return typeof value === "string" && (TIERS as readonly string[]).includes(value);
}

export const tierMap = {
  dedicated: { labelKey: "shared:status.tier.dedicated", color: "#4F46E5" },
  shared: { labelKey: "shared:status.tier.shared", color: "#0E7490" },
  cpu: { labelKey: "shared:status.tier.cpu", color: "#475569" },
} as const satisfies Record<Tier, ColorMeta>;

/** GPU type the user console shows: dedicated = whole cards, shared = part of a card. CPU specs have no type. */
export type GpuType = "dedicated" | "shared";

export function gpuTypeOf(tier: string | null | undefined): GpuType | null {
  if (tier === "dedicated") return "dedicated";
  if (tier === "shared") return "shared";
  return null;
}

export const gpuTypeMap = {
  dedicated: { labelKey: "shared:status.gpuType.dedicated", color: "#4F46E5" },
  shared: { labelKey: "shared:status.gpuType.shared", color: "#475569" },
} as const satisfies Record<GpuType, ColorMeta>;

/** Instance form, matching instances.workload_type exactly: dev = SSH + JupyterLab dev box (default, unmarked in lists), service = public HTTPS service container. */
export type WorkloadType = "dev" | "service";

export const workloadTypeMap = {
  dev: { labelKey: "shared:status.workload.dev", color: statusColors.gray },
  service: { labelKey: "shared:status.workload.service", color: colorPrimary },
} as const satisfies Record<WorkloadType, ColorMeta>;

/** Derived online-service status (backend services/state.py::derive_status, not stored). unready = the container runs but the health check has not passed, billed as usual; released is shown as "deleted". */
export type ServiceStatus =
  "deploying" | "running" | "unready" | "stopping" | "stopped" | "frozen" | "failed" | "releasing" | "released";

export const serviceStatusMap = {
  deploying: {
    labelKey: "shared:status.service.deploying",
    color: statusColors.blue,
    badge: "processing",
    icon: "sync",
  },
  running: { labelKey: "shared:status.service.running", color: statusColors.green, badge: "success", icon: "check" },
  unready: {
    labelKey: "shared:status.service.unready",
    color: statusColors.orange,
    badge: "warning",
    icon: "warning",
    hintKey: "shared:status.serviceHint.unready",
  },
  stopping: {
    labelKey: "shared:status.service.stopping",
    color: statusColors.blue,
    badge: "processing",
    icon: "sync",
  },
  stopped: { labelKey: "shared:status.service.stopped", color: statusColors.gray, badge: "default", icon: "pause" },
  frozen: { labelKey: "shared:status.service.frozen", color: statusColors.orange, badge: "warning", icon: "warning" },
  failed: { labelKey: "shared:status.service.failed", color: statusColors.red, badge: "error", icon: "close" },
  releasing: {
    labelKey: "shared:status.service.releasing",
    color: statusColors.red,
    badge: "error",
    icon: "minus",
  },
  released: { labelKey: "shared:status.service.released", color: statusColors.gray, badge: "default", icon: "minus" },
} as const satisfies Record<ServiceStatus, StatusMeta>;

/** Service transitional states: lists / details poll frequently on them; unready is not transitional. */
const TRANSIENT_SERVICE_STATUSES: readonly string[] = ["deploying", "stopping", "releasing"];

export function isTransientServiceStatus(status: string): boolean {
  return TRANSIENT_SERVICE_STATUSES.includes(status);
}

export function isServiceStatus(value: unknown): value is ServiceStatus {
  return typeof value === "string" && Object.hasOwn(serviceStatusMap, value);
}

/** List status filter options (without released). */
export const SERVICE_FILTER_STATUSES: readonly ServiceStatus[] = (
  Object.keys(serviceStatusMap) as ServiceStatus[]
).filter((s) => s !== "released");

/** Purchase mode, matching instances.market exactly (backend core/pricing.py MARKET_* constants); orthogonal to tier. */
export type Market = "on_demand" | "spot" | "subscription";

export const marketMap = {
  on_demand: { labelKey: "shared:status.market.on_demand", color: statusColors.gray },
  spot: {
    labelKey: "shared:status.market.spot",
    color: statusColors.orange,
    hintKey: "shared:status.marketHint.spot",
  },
  subscription: { labelKey: "shared:status.market.subscription", color: colorPrimary },
} as const satisfies Record<Market, ColorMeta>;

/** Inline "reclaimable" marker of spot instances, the same colour as `marketMap.spot`. */
export const spotReclaimTag = {
  labelKey: "shared:status.market.spotReclaimable",
  hintKey: "shared:status.marketHint.spot",
  color: statusColors.orange,
} as const satisfies ColorMeta;

/** Instance event `reason` → copy, values match the backend `transition(reason=...)` literals; free-text reasons are rendered as-is by the caller via metaOf. */
export const instanceEventReasonMap = {
  create: { labelKey: "shared:status.eventReason.create" },
  pod_ready: { labelKey: "shared:status.eventReason.pod_ready" },
  schedule_timeout: { labelKey: "shared:status.eventReason.schedule_timeout" },
  pod_deleted: { labelKey: "shared:status.eventReason.pod_deleted" },
  pod_lost: { labelKey: "shared:status.eventReason.pod_lost" },
  pod_unready: { labelKey: "shared:status.eventReason.pod_unready" },
  node_lost: { labelKey: "shared:status.eventReason.node_lost" },
  user_start: { labelKey: "shared:status.eventReason.user_start" },
  user_stop: { labelKey: "shared:status.eventReason.user_stop" },
  restart: { labelKey: "shared:status.eventReason.restart" },
  failed_recover: { labelKey: "shared:status.eventReason.failed_recover" },
  user_release: { labelKey: "shared:status.eventReason.user_release" },
  released: { labelKey: "shared:status.eventReason.released" },
  retention_reclaim: { labelKey: "shared:status.eventReason.retention_reclaim" },
  failed_retention_reclaim: { labelKey: "shared:status.eventReason.failed_retention_reclaim" },
  subscription_renew: { labelKey: "shared:status.eventReason.subscription_renew" },
  subscription_expired: { labelKey: "shared:status.eventReason.subscription_expired" },
  subscription_freeze: { labelKey: "shared:status.eventReason.subscription_freeze" },
  arrears_stop: { labelKey: "shared:status.eventReason.arrears_stop" },
  arrears_freeze: { labelKey: "shared:status.eventReason.arrears_freeze" },
  arrears_reclaim: { labelKey: "shared:status.eventReason.arrears_reclaim" },
  recharge_unfreeze: { labelKey: "shared:status.eventReason.recharge_unfreeze" },
  admin_force_stop: { labelKey: "shared:status.eventReason.admin_force_stop" },
  tenant_frozen: { labelKey: "shared:status.eventReason.tenant_frozen" },
  preempted: { labelKey: "shared:status.eventReason.preempted" },
  rollout: { labelKey: "shared:status.eventReason.rollout" },
  rollout_retire: { labelKey: "shared:status.eventReason.rollout_retire" },
} as const satisfies Record<string, LabelMeta>;

/** Billing period, matching subscriptions.period exactly (fixed hours, see PERIOD_HOURS). */
export type BillingPeriod = "day" | "week" | "month" | "year";

export const BILLING_PERIODS: readonly BillingPeriod[] = ["day", "week", "month", "year"];

export function isBillingPeriod(value: string | null | undefined): value is BillingPeriod {
  return value != null && (BILLING_PERIODS as readonly string[]).includes(value);
}

export const periodMap = {
  day: { labelKey: "shared:status.period.day" },
  week: { labelKey: "shared:status.period.week" },
  month: { labelKey: "shared:status.period.month" },
  year: { labelKey: "shared:status.period.year" },
} as const satisfies Record<BillingPeriod, LabelMeta>;

/** Purchase-mode column copy key: subscriptions split by period into daily/weekly/monthly/yearly plans, the rest take market; unknown market returns undefined. */
export function marketLabelKey(market: string, period?: string | null) {
  if (market === "subscription" && isBillingPeriod(period)) return periodMap[period].labelKey;
  return metaOf(marketMap, market)?.labelKey;
}

/** Subscription status, matching subscriptions.status exactly. */
export type SubscriptionStatus = "active" | "expired" | "cancelled";

export const subscriptionStatusMap = {
  active: { labelKey: "shared:status.subscription.active", color: statusColors.green, badge: "success" },
  expired: { labelKey: "shared:status.subscription.expired", color: statusColors.orange, badge: "warning" },
  cancelled: { labelKey: "shared:status.subscription.cancelled", color: statusColors.gray, badge: "default" },
} as const satisfies Record<SubscriptionStatus, StatusMeta>;

/** Subscription expired (same definition as the backend subscriptions.assert_active). Always false for non-subscriptions; a missing subscription field counts as expired (fail-closed). */
export function isSubscriptionExpired(
  market: string,
  subscription: { status: string; expires_at: string } | null | undefined,
  now: Date = new Date(),
): boolean {
  if (market !== "subscription") return false;
  if (!subscription) return true;
  return subscription.status !== "active" || new Date(subscription.expires_at).getTime() <= now.getTime();
}

/** Image node cache status (matches image_node_cache.status exactly) */
export type ImageCacheStatus = "pending" | "pulling" | "cached" | "failed";

export const imageCacheStatusMap = {
  pending: { labelKey: "shared:status.imageCache.pending", color: statusColors.gray, badge: "default" },
  pulling: {
    labelKey: "shared:status.imageCache.pulling",
    color: statusColors.blue,
    badge: "processing",
  },
  cached: { labelKey: "shared:status.imageCache.cached", color: statusColors.green, badge: "success" },
  failed: { labelKey: "shared:status.imageCache.failed", color: statusColors.red, badge: "error" },
} as const satisfies Record<ImageCacheStatus, StatusMeta>;

/** Uploaded image (matches CustomImageOut.status exactly); importing / deleting poll transiently. */
export type CustomImageStatus = "uploading" | "importing" | "ready" | "failed" | "deleting";

export const customImageStatusMap = {
  uploading: { labelKey: "shared:status.customImage.uploading", color: statusColors.blue, badge: "processing" },
  importing: { labelKey: "shared:status.customImage.importing", color: statusColors.blue, badge: "processing" },
  ready: { labelKey: "shared:status.customImage.ready", color: statusColors.green, badge: "success" },
  failed: { labelKey: "shared:status.customImage.failed", color: statusColors.red, badge: "error" },
  deleting: { labelKey: "shared:status.customImage.deleting", color: statusColors.gray, badge: "processing" },
} as const satisfies Record<CustomImageStatus, StatusMeta>;

/** Tenant storage mount check state (matches OrgMountOut.status exactly). */
export type OrgMountStatus = "checking" | "ready" | "failed";

export const orgMountStatusMap = {
  checking: { labelKey: "shared:status.orgMount.checking", color: statusColors.blue, badge: "processing" },
  ready: { labelKey: "shared:status.orgMount.ready", color: statusColors.green, badge: "success" },
  failed: { labelKey: "shared:status.orgMount.failed", color: statusColors.red, badge: "error" },
} as const satisfies Record<OrgMountStatus, StatusMeta>;

/** Why an organization mount failed its check (matches the backend's MountErrorCode exactly) */
export type OrgMountError = "path_not_found" | "permission_denied" | "timeout" | "not_configured" | "failed";

export const orgMountErrorMap = {
  path_not_found: { labelKey: "shared:status.orgMountError.path_not_found" },
  permission_denied: { labelKey: "shared:status.orgMountError.permission_denied" },
  timeout: { labelKey: "shared:status.orgMountError.timeout" },
  not_configured: { labelKey: "shared:status.orgMountError.not_configured" },
  failed: { labelKey: "shared:status.orgMountError.failed" },
} as const satisfies Record<OrgMountError, LabelMeta>;

/** Node enrollment / join status (matches node_enrollments.status exactly) */
export type NodeEnrollStatus =
  "pending" | "installing" | "rebooting" | "joining" | "joined" | "failed" | "expired" | "revoked";

export const nodeEnrollStatusMap = {
  pending: { labelKey: "shared:status.nodeEnroll.pending", color: statusColors.gray, badge: "default" },
  installing: {
    labelKey: "shared:status.nodeEnroll.installing",
    color: statusColors.blue,
    badge: "processing",
  },
  rebooting: {
    labelKey: "shared:status.nodeEnroll.rebooting",
    color: statusColors.blue,
    badge: "processing",
  },
  joining: {
    labelKey: "shared:status.nodeEnroll.joining",
    color: statusColors.blue,
    badge: "processing",
  },
  joined: { labelKey: "shared:status.nodeEnroll.joined", color: statusColors.green, badge: "success" },
  failed: { labelKey: "shared:status.nodeEnroll.failed", color: statusColors.red, badge: "error" },
  expired: { labelKey: "shared:status.nodeEnroll.expired", color: statusColors.orange, badge: "warning" },
  revoked: { labelKey: "shared:status.nodeEnroll.revoked", color: statusColors.gray, badge: "default" },
} as const satisfies Record<NodeEnrollStatus, StatusMeta>;

export type LedgerType = "recharge" | "consume" | "refund" | "adjust" | "transfer_in" | "transfer_out";

export const ledgerTypeMap = {
  recharge: { labelKey: "shared:status.ledger.recharge", color: statusColors.green },
  consume: { labelKey: "shared:status.ledger.consume", color: statusColors.blue },
  refund: { labelKey: "shared:status.ledger.refund", color: statusColors.orange },
  adjust: { labelKey: "shared:status.ledger.adjust", color: statusColors.purple },
  transfer_in: { labelKey: "shared:status.ledger.transfer_in", color: statusColors.green },
  transfer_out: { labelKey: "shared:status.ledger.transfer_out", color: statusColors.gray },
} as const satisfies Record<LedgerType, ColorMeta>;

export type OrderStatus = "pending" | "paid" | "closed" | "failed";

export const orderStatusMap = {
  pending: { labelKey: "shared:status.order.pending", color: statusColors.blue, badge: "processing" },
  paid: { labelKey: "shared:status.order.paid", color: statusColors.green, badge: "success" },
  closed: { labelKey: "shared:status.order.closed", color: statusColors.gray, badge: "default" },
  failed: { labelKey: "shared:status.order.failed", color: statusColors.red, badge: "error" },
} as const satisfies Record<OrderStatus, StatusMeta>;

export type PaymentChannel = "wechat" | "alipay" | "stripe" | "mock";

export const paymentChannelMap = {
  wechat: { labelKey: "shared:status.channel.wechat" },
  alipay: { labelKey: "shared:status.channel.alipay" },
  stripe: { labelKey: "shared:status.channel.stripe" },
  mock: { labelKey: "shared:status.channel.mock" },
} as const satisfies Record<PaymentChannel, LabelMeta>;

/** Label key for a channel name coming from the API; unknown names fall back to the raw name. */
export function paymentChannelLabelKey(name: string): string | null {
  return Object.hasOwn(paymentChannelMap, name) ? paymentChannelMap[name as PaymentChannel].labelKey : null;
}

/** Legal document version status (matches the backend exactly) */
export type LegalDocStatus = "draft" | "published" | "archived";

export const legalDocStatusMap = {
  draft: { labelKey: "shared:status.legalDoc.draft", color: statusColors.orange, badge: "warning" },
  published: { labelKey: "shared:status.legalDoc.published", color: statusColors.green, badge: "success" },
  archived: { labelKey: "shared:status.legalDoc.archived", color: statusColors.gray, badge: "default" },
} as const satisfies Record<LegalDocStatus, StatusMeta>;

/** Refund status (matches refund_requests.status exactly) */
export type RefundStatus = "pending" | "approved" | "rejected" | "paid" | "cancelled";

export const refundStatusMap = {
  pending: { labelKey: "shared:status.refund.pending", color: statusColors.blue, badge: "processing" },
  approved: { labelKey: "shared:status.refund.approved", color: statusColors.orange, badge: "warning" },
  rejected: { labelKey: "shared:status.refund.rejected", color: statusColors.red, badge: "error" },
  paid: { labelKey: "shared:status.refund.paid", color: statusColors.green, badge: "success" },
  cancelled: { labelKey: "shared:status.refund.cancelled", color: statusColors.gray, badge: "default" },
} as const satisfies Record<RefundStatus, StatusMeta>;

/** Refund offline payout channel (matches schemas.PayoutChannel exactly) */
export type PayoutChannel = "offline" | "alipay_transfer" | "wechat_transfer";

export const payoutChannelMap = {
  offline: { labelKey: "shared:status.payoutChannel.offline" },
  alipay_transfer: { labelKey: "shared:status.payoutChannel.alipay_transfer" },
  wechat_transfer: { labelKey: "shared:status.payoutChannel.wechat_transfer" },
} as const satisfies Record<PayoutChannel, LabelMeta>;

/** Invoice status (matches invoices.status exactly) */
export type InvoiceStatus = "pending" | "issuing" | "issued" | "rejected" | "cancelled" | "reversing" | "reversed";

export const invoiceStatusMap = {
  pending: { labelKey: "shared:status.invoice.pending", color: statusColors.blue, badge: "processing" },
  issuing: { labelKey: "shared:status.invoice.issuing", color: statusColors.blue, badge: "processing" },
  issued: { labelKey: "shared:status.invoice.issued", color: statusColors.green, badge: "success" },
  rejected: { labelKey: "shared:status.invoice.rejected", color: statusColors.red, badge: "error" },
  cancelled: { labelKey: "shared:status.invoice.cancelled", color: statusColors.gray, badge: "default" },
  reversing: { labelKey: "shared:status.invoice.reversing", color: statusColors.orange, badge: "warning" },
  reversed: { labelKey: "shared:status.invoice.reversed", color: statusColors.gray, badge: "default" },
} as const satisfies Record<InvoiceStatus, StatusMeta>;

/** Invoice kind (matches invoices.kind exactly) */
export type InvoiceKind = "ordinary" | "special";

export const invoiceKindMap = {
  ordinary: { labelKey: "shared:status.invoiceKind.ordinary" },
  special: { labelKey: "shared:status.invoiceKind.special" },
} as const satisfies Record<InvoiceKind, LabelMeta>;

/** Purchase order kind (matches purchases.kind exactly) */
export type PurchaseKind = "instance_new" | "instance_convert" | "instance_renew" | "public_ip_new" | "public_ip_renew";

export const purchaseKindMap = {
  instance_new: { labelKey: "shared:status.purchaseKind.instance_new", color: statusColors.blue },
  instance_convert: { labelKey: "shared:status.purchaseKind.instance_convert", color: statusColors.purple },
  instance_renew: { labelKey: "shared:status.purchaseKind.instance_renew", color: statusColors.green },
  public_ip_new: { labelKey: "shared:status.purchaseKind.public_ip_new", color: statusColors.blue },
  public_ip_renew: { labelKey: "shared:status.purchaseKind.public_ip_renew", color: statusColors.green },
} as const satisfies Record<PurchaseKind, ColorMeta>;

/** Purchase order status (matches purchases.status exactly) */
export type PurchaseStatus = "paid" | "refunded";

export const purchaseStatusMap = {
  paid: { labelKey: "shared:status.purchase.paid", color: statusColors.green, badge: "success" },
  refunded: { labelKey: "shared:status.purchase.refunded", color: statusColors.gray, badge: "default" },
} as const satisfies Record<PurchaseStatus, StatusMeta>;

/** Ticket status (matches tickets.status exactly); shared by both consoles */
export type TicketStatus = "open" | "pending_staff" | "pending_user" | "resolved" | "closed";

export const ticketStatusMap = {
  open: { labelKey: "shared:status.ticket.open", color: statusColors.blue, badge: "processing" },
  pending_staff: { labelKey: "shared:status.ticket.pending_staff", color: statusColors.orange, badge: "warning" },
  pending_user: { labelKey: "shared:status.ticket.pending_user", color: statusColors.orange, badge: "warning" },
  resolved: { labelKey: "shared:status.ticket.resolved", color: statusColors.green, badge: "success" },
  closed: { labelKey: "shared:status.ticket.closed", color: statusColors.gray, badge: "default" },
} as const satisfies Record<TicketStatus, StatusMeta>;

/** Ticket statuses that accept replies (resolved/closed do not, the server answers 409 alike). */
const REPLIABLE_TICKET_STATUSES: readonly string[] = ["open", "pending_staff", "pending_user"];

export function isTicketRepliable(status: string): boolean {
  return REPLIABLE_TICKET_STATUSES.includes(status);
}

/** Ticket category (matches tickets.category exactly) */
export type TicketCategory = "instance" | "billing" | "data" | "account" | "other";

export const ticketCategoryMap = {
  instance: { labelKey: "shared:status.ticketCategory.instance" },
  billing: { labelKey: "shared:status.ticketCategory.billing" },
  data: { labelKey: "shared:status.ticketCategory.data" },
  account: { labelKey: "shared:status.ticketCategory.account" },
  other: { labelKey: "shared:status.ticketCategory.other" },
} as const satisfies Record<TicketCategory, LabelMeta>;

/** Deletion request status (matches account_deletion_requests.status exactly) */
export type DeletionStatus = "pending" | "completed" | "rejected" | "cancelled";

export const deletionStatusMap = {
  pending: { labelKey: "shared:status.deletion.pending", color: statusColors.orange, badge: "warning" },
  completed: { labelKey: "shared:status.deletion.completed", color: statusColors.gray, badge: "default" },
  rejected: { labelKey: "shared:status.deletion.rejected", color: statusColors.red, badge: "error" },
  cancelled: { labelKey: "shared:status.deletion.cancelled", color: statusColors.gray, badge: "default" },
} as const satisfies Record<DeletionStatus, StatusMeta>;

export type DiskStatus = "active" | "grace" | "frozen" | "deleting" | "deleted";

export const diskStatusMap = {
  active: { labelKey: "shared:status.disk.active", color: statusColors.green, badge: "success" },
  grace: { labelKey: "shared:status.disk.grace", color: statusColors.orange, badge: "warning" },
  frozen: { labelKey: "shared:status.disk.frozen", color: statusColors.orange, badge: "warning" },
  deleting: { labelKey: "shared:status.disk.deleting", color: statusColors.red, badge: "error" },
  deleted: { labelKey: "shared:status.disk.deleted", color: statusColors.gray, badge: "default" },
} as const satisfies Record<DiskStatus, StatusMeta>;

/** Private-network gateway state (matches GatewayOut.state exactly); applying / deleting poll transiently. */
export type NetgwState = "applying" | "connected" | "disconnected" | "deleting";

export const netgwStateMap = {
  applying: { labelKey: "shared:status.netgw.applying", color: statusColors.blue, badge: "processing" },
  connected: { labelKey: "shared:status.netgw.connected", color: statusColors.green, badge: "success" },
  disconnected: { labelKey: "shared:status.netgw.disconnected", color: statusColors.orange, badge: "warning" },
  deleting: { labelKey: "shared:status.netgw.deleting", color: statusColors.gray, badge: "default" },
} as const satisfies Record<NetgwState, StatusMeta>;

export const isTransientNetgwState = (s: string): boolean => s === "applying" || s === "deleting";

/** Public IP binding state (matches PublicIpOut.state exactly). */
export type PublicIpState = "in_effect" | "restart_required" | "standby" | "releasing" | "released";

export const publicIpStateMap = {
  in_effect: { labelKey: "shared:status.publicIp.in_effect", color: statusColors.green, badge: "success" },
  restart_required: {
    labelKey: "shared:status.publicIp.restart_required",
    color: statusColors.orange,
    badge: "warning",
  },
  standby: { labelKey: "shared:status.publicIp.standby", color: statusColors.gray, badge: "default" },
  releasing: { labelKey: "shared:status.publicIp.releasing", color: statusColors.gray, badge: "default" },
  released: { labelKey: "shared:status.publicIp.released", color: statusColors.gray, badge: "default" },
} as const satisfies Record<PublicIpState, StatusMeta>;

/** Announcement status (matches announcements.status exactly) */
export type AnnouncementStatus = "published" | "revoked";

export const announcementStatusMap = {
  published: { labelKey: "shared:status.announcement.published", color: statusColors.green, badge: "success" },
  revoked: { labelKey: "shared:status.announcement.revoked", color: statusColors.gray, badge: "default" },
} as const satisfies Record<AnnouncementStatus, StatusMeta>;

/** Node status (matches the nodes inventory status exactly, keys keep the backend casing); the ?status= allow-list relies on isNodeStatus. */
export type NodeStatus = "Ready" | "NotReady" | "Cordoned" | "Missing";

export const NODE_STATUSES: readonly NodeStatus[] = ["Ready", "NotReady", "Cordoned", "Missing"];

export function isNodeStatus(value: unknown): value is NodeStatus {
  return typeof value === "string" && (NODE_STATUSES as readonly string[]).includes(value);
}

export const nodeStatusMap = {
  Ready: { labelKey: "shared:status.node.Ready", color: statusColors.green, badge: "success", icon: "check" },
  NotReady: {
    labelKey: "shared:status.node.NotReady",
    color: statusColors.red,
    badge: "error",
    icon: "close",
    hintKey: "shared:status.nodeHint.NotReady",
  },
  Cordoned: {
    labelKey: "shared:status.node.Cordoned",
    color: statusColors.orange,
    badge: "warning",
    icon: "pause",
    hintKey: "shared:status.nodeHint.Cordoned",
  },
  Missing: {
    labelKey: "shared:status.node.Missing",
    color: statusColors.gray,
    badge: "default",
    icon: "minus",
    hintKey: "shared:status.nodeHint.Missing",
  },
} as const satisfies Record<NodeStatus, StatusMeta>;

/** Verdict of a health check, a journey or the platform (matches the backend HealthState exactly). */
export type HealthState = "ok" | "degraded" | "down" | "disabled" | "unknown";

export const healthStateMap = {
  ok: { labelKey: "shared:status.health.ok", color: statusColors.green, badge: "success", icon: "check" },
  degraded: {
    labelKey: "shared:status.health.degraded",
    color: statusColors.orange,
    badge: "warning",
    icon: "warning",
  },
  down: { labelKey: "shared:status.health.down", color: statusColors.red, badge: "error", icon: "close" },
  disabled: { labelKey: "shared:status.health.disabled", color: statusColors.gray, badge: "default", icon: "minus" },
  unknown: { labelKey: "shared:status.health.unknown", color: statusColors.gray, badge: "default", icon: "clock" },
} as const satisfies Record<HealthState, StatusMeta>;

/** Display order: what needs handling first, healthy last. */
export const HEALTH_STATE_ORDER: readonly HealthState[] = ["down", "degraded", "unknown", "disabled", "ok"];

/** States that need a person: counted in titles and banners. */
export function isHealthAttention(state: string): boolean {
  return state === "down" || state === "degraded";
}

/** Alert severity (matches alerts.severity exactly); badge = icon + text, never colour alone. */
export type AlertSeverity = "info" | "warning" | "critical";

export const SEVERITY_ORDER: readonly AlertSeverity[] = ["critical", "warning", "info"];

export const severityMap = {
  info: { labelKey: "shared:status.severity.info", color: statusColors.blue, badge: "processing", icon: "clock" },
  warning: {
    labelKey: "shared:status.severity.warning",
    color: statusColors.orange,
    badge: "warning",
    icon: "warning",
  },
  critical: { labelKey: "shared:status.severity.critical", color: statusColors.red, badge: "error", icon: "close" },
} as const satisfies Record<AlertSeverity, StatusMeta>;

/** Alert severity → AttentionBar severity. */
export function attentionSeverityOf(s: AlertSeverity): "info" | "warning" | "error" {
  return s === "critical" ? "error" : s;
}

/** Every status table (locales.test walks it to guarantee complete zh/en keys; StatusTag accepts only these tables). */
export const ALL_STATUS_MAPS = [
  instanceStatusMap,
  serviceStatusMap,
  subscriptionStatusMap,
  imageCacheStatusMap,
  customImageStatusMap,
  orgMountStatusMap,
  orgMountErrorMap,
  nodeEnrollStatusMap,
  nodeStatusMap,
  healthStateMap,
  severityMap,
  ticketStatusMap,
  deletionStatusMap,
  diskStatusMap,
  netgwStateMap,
  publicIpStateMap,
  announcementStatusMap,
  orderStatusMap,
  legalDocStatusMap,
  refundStatusMap,
  invoiceStatusMap,
  invoiceKindMap,
  purchaseKindMap,
  purchaseStatusMap,
  tierMap,
  gpuTypeMap,
  workloadTypeMap,
  marketMap,
  ledgerTypeMap,
  periodMap,
  paymentChannelMap,
  payoutChannelMap,
  ticketCategoryMap,
  instanceEventReasonMap,
] as const;

export type AnyStatusMap = (typeof ALL_STATUS_MAPS)[number];
