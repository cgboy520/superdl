/** Write wrappers: generated fetcher + useMutation; on success the queries declared in each hook's invalidates are invalidated. */

import type { ApiError, SshKeyOut, UserOut } from "@superdl/api-client";
import {
  addSshKeyApiV1SshKeysPost,
  bindPublicIpApiV1InstancesUuidPublicIpPost,
  unbindPublicIpApiV1InstancesUuidPublicIpDelete,
  appendMessageApiV1TicketsTicketIdMessagesPost,
  cancelDeletionRequestApiV1MeDeletionRequestCancelPost,
  closeTicketApiV1TicketsTicketIdClosePost,
  confirmHandleApiV1MeHandlesConfirmPost,
  convertToOnDemandApiV1InstancesUuidToOnDemandPost,
  createApiKeyApiV1ServicesSlugApiKeysPost,
  createDeletionRequestApiV1MeDeletionRequestPost,
  createDiskApiV1DisksPost,
  addForwardApiV1NetgwGatewaysUuidForwardsPost,
  attachInstanceApiV1NetgwGatewaysUuidAttachmentsPost,
  createGatewayApiV1NetgwGatewaysPost,
  deleteForwardApiV1NetgwGatewaysUuidForwardsForwardIdDelete,
  deleteGatewayApiV1NetgwGatewaysUuidDelete,
  detachInstanceApiV1NetgwGatewaysUuidAttachmentsInstanceUuidDelete,
  updateGatewayApiV1NetgwGatewaysUuidPut,
  acceptInvitationApiV1OrgInvitationsReceivedUuidAcceptPost,
  attachOrgInstanceApiV1OrgNetgwGatewaysUuidAttachmentsPost,
  createOrgApiV1OrgPost,
  createMountApiV1OrgMountsPost,
  createUsersApiV1OrgUsersPost,
  deleteMemberAccountApiV1OrgMembersMemberIdAccountDelete,
  deleteMountApiV1OrgMountsUuidDelete,
  moveMemberBalanceApiV1OrgMembersMemberIdBalancePost,
  recheckMountApiV1OrgMountsUuidCheckPost,
  resetMemberPasswordApiV1OrgMembersMemberIdPasswordPost,
  setMemberLoginApiV1OrgMembersMemberIdLoginPatch,
  updateMountApiV1OrgMountsUuidPatch,
  changePasswordApiV1MePasswordPost,
  completeUploadApiV1CustomImagesUuidCompletePost,
  deleteImageApiV1CustomImagesUuidDelete,
  startUploadApiV1CustomImagesPost,
  updateImageApiV1CustomImagesUuidPatch,
  createOrgGatewayApiV1OrgNetgwGatewaysPost,
  declineInvitationApiV1OrgInvitationsReceivedUuidDeclinePost,
  deleteOrgGatewayApiV1OrgNetgwGatewaysUuidDelete,
  detachOrgInstanceApiV1OrgNetgwGatewaysUuidAttachmentsInstanceUuidDelete,
  detachOwnApiV1NetgwAttachmentsInstanceUuidDelete,
  dissolveOrgApiV1OrgDissolvePost,
  inviteApiV1OrgInvitationsPost,
  leaveOrgApiV1OrgLeavePost,
  removeMemberApiV1OrgMembersMemberIdDelete,
  renameOrgApiV1OrgPatch,
  revokeInvitationApiV1OrgInvitationsUuidDelete,
  transferOwnerApiV1OrgTransferPost,
  updateMemberApiV1OrgMembersMemberIdPatch,
  updateOrgGatewayApiV1OrgNetgwGatewaysUuidPut,
  createInstanceApiV1InstancesPost,
  cancelInvoiceApiV1BillingInvoicesInvoiceIdCancelPost,
  closeRechargeApiV1WalletRechargesOrderNoClosePost,
  createInvoiceApiV1BillingInvoicesPost,
  createInvoiceTitleApiV1BillingInvoiceTitlesPost,
  deleteInvoiceTitleApiV1BillingInvoiceTitlesTitleIdDelete,
  requestInvoiceReverseApiV1BillingInvoicesInvoiceIdReversePost,
  updateInvoiceTitleApiV1BillingInvoiceTitlesTitleIdPut,
  createRechargeApiV1WalletRechargesPost,
  createRefundApiV1WalletRefundsPost,
  createRevisionApiV1ServicesSlugRevisionsPost,
  createServiceApiV1ServicesPost,
  createTicketApiV1TicketsPost,
  deleteServiceApiV1ServicesSlugDelete,
  deleteDiskApiV1DisksUuidDelete,
  deleteSshKeyApiV1SshKeysKeyIdDelete,
  updateDiskApiV1DisksUuidPatch,
  loginApiV1AuthLoginPost,
  logoutAllApiV1AuthLogoutAllPost,
  logoutApiV1AuthLogoutPost,
  markAllReadApiV1NotificationsReadAllPost,
  markReadApiV1NotificationsNotificationIdReadPost,
  mockWebhookApiV1WebhooksMockPost,
  patchServiceApiV1ServicesSlugPatch,
  resetPasswordApiV1AuthPasswordResetPost,
  releaseInstanceApiV1InstancesUuidDelete,
  removePhoneApiV1MeHandlesPhoneDelete,
  renameInstanceApiV1InstancesUuidPatch,
  requestDeletionCodeApiV1MeDeletionRequestCodePost,
  requestHandleCodeApiV1MeHandlesCodePost,
  renewInstanceApiV1InstancesUuidRenewPost,
  resetJupyterTokenApiV1InstancesUuidResetJupyterTokenPost,
  setInstancePortsApiV1InstancesUuidPortsPut,
  restartInstanceApiV1InstancesUuidRestartPost,
  revokeApiKeyApiV1ServicesSlugApiKeysKeyIdDelete,
  sendVerificationCodeApiV1AuthVerificationCodePost,
  setAutoRenewApiV1InstancesUuidAutoRenewPost,
  setWarnThresholdApiV1MeWarnThresholdPatch,
  startKycApiV1MeKycPost,
  completeKycApiV1MeKycCompletePost,
  kycScanStartApiV1KycScanStartPost,
  kycScanFinishApiV1KycScanFinishPost,
  startInstanceApiV1InstancesUuidStartPost,
  startServiceApiV1ServicesSlugStartPost,
  stopInstanceApiV1InstancesUuidStopPost,
  stopServiceApiV1ServicesSlugStopPost,
  subscribeInstanceApiV1InstancesUuidSubscribePost,
} from "@superdl/api-client";
import type {
  ApiKeyCreateOut,
  DeletionRequestCreate,
  DiskCreate,
  DiskUpdate,
  GatewayIn,
  GatewayOut,
  InvitationCreate,
  InvitationOut,
  BalanceTransferCreate,
  BalanceTransferOut,
  CustomImageCreate,
  CustomImageOut,
  CustomImageUpdate,
  ManagedPasswordOut,
  ManagedPasswordReset,
  ManagedUserCreatedOut,
  ManagedUsersCreate,
  MemberOut,
  MemberUpdate,
  MyOrgOut,
  OrgCreate,
  OrgMountCreate,
  OrgMountOut,
  OrgMountUpdate,
  OrgRename,
  PasswordChange,
  TokenPairOut,
  OrgGatewayOut,
  InstanceForwardIn,
  IntranetForwardIn,
  HandleCodeRequest,
  HandleConfirmRequest,
  InstanceCreate,
  InstanceOut,
  InstancePortsIn,
  PublicIpOut,
  InstanceRenew,
  InvoiceCreate,
  InvoiceReverseRequest,
  InvoiceTitleIn,
  LoginRequest,
  KycScanFinishOut,
  KycScanFinishRequest,
  KycScanStartOut,
  KycScanStartRequest,
  KycStartOut,
  KycStartRequest,
  RechargeCreate,
  RefundCreate,
  PasswordResetRequest,
  RenewOut,
  ServiceCreate,
  ServiceOut,
  ServicePatch,
  ServiceRevisionCreate,
  TicketCreate,
  TicketMessageCreate,
  TicketOut,
  VerificationCodeRequest,
} from "@superdl/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { App } from "antd";
import { useCallback } from "react";

import { useApiErrorText } from "@superdl/ui";
import { authStore, readAuthSession } from "../stores/auth";
import { keys } from "./keys";

interface MutationOpts<TData> {
  /** Awaited by TanStack Query, including asynchronous auth persistence. */
  onSuccess?: (data: TData) => unknown;
  silentError?: boolean;
  /** Query keys invalidated by prefix on success; an empty array invalidates nothing. */
  invalidates: readonly (readonly unknown[])[];
}
/** Options the page may pass; the invalidation domain is declared by each hook */
type CallerOpts<TData = unknown> = Omit<MutationOpts<TData>, "invalidates">;

export function useApiMutation<TVars = void, TData = unknown>(
  fn: (vars: TVars) => Promise<TData>,
  opts: MutationOpts<TData>,
) {
  const queryClient = useQueryClient();
  const { message } = App.useApp();
  const errText = useApiErrorText();
  return useMutation<TData, ApiError, TVars>({
    mutationFn: fn,
    onSuccess: async (data) => {
      for (const key of opts.invalidates) void queryClient.invalidateQueries({ queryKey: key });
      await opts.onSuccess?.(data);
    },
    onError: (err) => {
      if (!opts.silentError) message.error(errText(err));
    },
  });
}

export const useSendVerificationCode = (o?: { onSuccess?: () => void; silentError?: boolean }) =>
  useApiMutation((body: VerificationCodeRequest) => sendVerificationCodeApiV1AuthVerificationCodePost(body), {
    ...o,
    invalidates: [],
  });
export const useRequestHandleCode = (o?: { onSuccess?: () => void; silentError?: boolean }) =>
  useApiMutation((body: HandleCodeRequest) => requestHandleCodeApiV1MeHandlesCodePost(body), {
    ...o,
    invalidates: [],
  });
export const useRequestDeletionCode = (o?: { onSuccess?: () => void; silentError?: boolean }) =>
  useApiMutation((body: HandleCodeRequest) => requestDeletionCodeApiV1MeDeletionRequestCodePost(body), {
    ...o,
    invalidates: [],
  });
export const useConfirmHandle = (o?: CallerOpts<UserOut>) =>
  useApiMutation((body: HandleConfirmRequest) => confirmHandleApiV1MeHandlesConfirmPost(body), {
    ...o,
    invalidates: [keys.me],
  });
export const useRemovePhone = (o?: CallerOpts<UserOut>) =>
  useApiMutation(() => removePhoneApiV1MeHandlesPhoneDelete(), { ...o, invalidates: [keys.me] });
export const useLogin = (o?: CallerOpts) =>
  useApiMutation((body: LoginRequest) => loginApiV1AuthLoginPost(body), { ...o, invalidates: [] });
/** Change the password of the signed-in account with the current one; returns a fresh token pair (other sessions end). */
export const useChangePassword = (o?: CallerOpts<TokenPairOut>) =>
  useApiMutation((body: PasswordChange) => changePasswordApiV1MePasswordPost(body), { ...o, invalidates: [keys.me] });
/** Set, change or recover the password with a handle and a verification code. */
export const useResetPassword = (o?: CallerOpts) =>
  useApiMutation((body: PasswordResetRequest) => resetPasswordApiV1AuthPasswordResetPost(body), {
    ...o,
    invalidates: [],
  });

/** Revoke this device or all account sessions. Clear only the initiating session, even on failure. */
export function useLogout() {
  return useCallback(async (scope: "current" | "all" = "current") => {
    const { sessionId } = readAuthSession();
    // Do not hold the persistence lock across a mutator call: a 401 may itself need logout.
    try {
      if (scope === "all") {
        await logoutAllApiV1AuthLogoutAllPost();
      } else {
        await logoutApiV1AuthLogoutPost({ headers: { "X-Requested-With": "fetch" } });
      }
    } catch {
      /* ignored */
    }
    const cleared = await authStore.getState().logout(sessionId);
    if (cleared || !readAuthSession().accessToken) window.location.assign("/login");
  }, []);
}

const INSTANCE_INVALIDATES = [keys.instances.all, keys.wallet, keys.bills.all, keys.billDailySummary.all] as const;
export const useCreateInstance = (o?: { onSuccess?: (d: unknown) => void; silentError?: boolean }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: InstanceCreate; idempotencyKey: string }) =>
      createInstanceApiV1InstancesPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [...INSTANCE_INVALIDATES, keys.skus] },
  );
export const useStartInstance = () =>
  useApiMutation((uuid: string) => startInstanceApiV1InstancesUuidStartPost(uuid), {
    invalidates: [...INSTANCE_INVALIDATES, keys.skus],
  });
export const useStopInstance = () =>
  useApiMutation((uuid: string) => stopInstanceApiV1InstancesUuidStopPost(uuid), {
    invalidates: [...INSTANCE_INVALIDATES, keys.skus],
  });
export const useRestartInstance = () =>
  useApiMutation((uuid: string) => restartInstanceApiV1InstancesUuidRestartPost(uuid), {
    invalidates: [...INSTANCE_INVALIDATES],
  });
export const useReleaseInstance = (o?: { onSuccess?: () => void }) =>
  useApiMutation((uuid: string) => releaseInstanceApiV1InstancesUuidDelete(uuid), {
    ...o,
    invalidates: [...INSTANCE_INVALIDATES, keys.skus, keys.disks],
  });
export const useRenameInstance = () =>
  useApiMutation(
    ({ uuid, name }: { uuid: string; name: string }) => renameInstanceApiV1InstancesUuidPatch(uuid, { name }),
    { invalidates: [keys.instances.all] },
  );
/** Subscription renewal, the idempotency key comes from the caller. */
export const useRenewInstance = (uuid: string, o?: CallerOpts<RenewOut>) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: InstanceRenew; idempotencyKey: string }) =>
      renewInstanceApiV1InstancesUuidRenewPost(uuid, body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [...INSTANCE_INVALIDATES] },
  );
/** On-demand → subscription: same request / response shape as renewal, counting from now; the invalidation domain includes bills. */
export const useSubscribeInstance = (uuid: string, o?: CallerOpts<RenewOut>) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: InstanceRenew; idempotencyKey: string }) =>
      subscribeInstanceApiV1InstancesUuidSubscribePost(uuid, body, {
        "Idempotency-Key": idempotencyKey,
      }),
    { ...o, invalidates: [...INSTANCE_INVALIDATES] },
  );
/** Spot → on-demand: only flips market and the unit price, no idempotency key; the invalidation domain includes bills. */
export const useConvertToOnDemand = (uuid: string, o?: CallerOpts<InstanceOut>) =>
  useApiMutation(() => convertToOnDemandApiV1InstancesUuidToOnDemandPost(uuid), {
    ...o,
    invalidates: [...INSTANCE_INVALIDATES],
  });
/** Auto-renew switch: only changes the subscription row, the invalidation domain is instances only. */
export const useSetAutoRenew = (uuid: string, o?: CallerOpts<InstanceOut>) =>
  useApiMutation((enabled: boolean) => setAutoRenewApiV1InstancesUuidAutoRenewPost(uuid, { enabled }), {
    ...o,
    invalidates: [keys.instances.all],
  });
/** Replace the ports the owner mapped; the outside ports arrive with the next instance reads. */
export const useSetInstancePorts = (uuid: string, o?: CallerOpts<InstanceOut>) =>
  useApiMutation((body: InstancePortsIn) => setInstancePortsApiV1InstancesUuidPortsPut(uuid, body), {
    ...o,
    invalidates: [keys.instances.all],
  });
export const useResetJupyterToken = () =>
  useApiMutation((uuid: string) => resetJupyterTokenApiV1InstancesUuidResetJupyterTokenPost(uuid), {
    invalidates: [keys.instances.all],
  });

const PUBLIC_IP_INVALIDATES = [keys.instances.all, keys.publicIp.all, keys.wallet, keys.ledger.all] as const;
/** Bind a public IP: charges the first month; the idempotency key comes from the caller. */
export const useBindPublicIp = (uuid: string, o?: CallerOpts<PublicIpOut>) =>
  useApiMutation(
    ({ idempotencyKey }: { idempotencyKey: string }) =>
      bindPublicIpApiV1InstancesUuidPublicIpPost(uuid, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [...PUBLIC_IP_INVALIDATES] },
  );
export const useUnbindPublicIp = (uuid: string, o?: CallerOpts<PublicIpOut>) =>
  useApiMutation(() => unbindPublicIpApiV1InstancesUuidPublicIpDelete(uuid), {
    ...o,
    invalidates: [keys.instances.all, keys.publicIp.all],
  });

const SERVICE_INVALIDATES = [keys.services.all, keys.wallet, keys.bills.all, keys.billDailySummary.all] as const;
/** Deploy a service: the idempotency key derives from the form snapshot. */
export const useCreateService = (o?: { onSuccess?: (d: ServiceOut) => void; silentError?: boolean }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: ServiceCreate; idempotencyKey: string }) =>
      createServiceApiV1ServicesPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [...SERVICE_INVALIDATES, keys.skus, keys.disks] },
  );
/** Revision update (recreate): the idempotency key derives from the form snapshot. */
export const useCreateRevision = (slug: string, o?: { onSuccess?: (d: ServiceOut) => void; silentError?: boolean }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: ServiceRevisionCreate; idempotencyKey: string }) =>
      createRevisionApiV1ServicesSlugRevisionsPost(slug, body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [...SERVICE_INVALIDATES, keys.skus] },
  );
export const useStopService = (o?: CallerOpts<ServiceOut>) =>
  useApiMutation((slug: string) => stopServiceApiV1ServicesSlugStopPost(slug), {
    ...o,
    invalidates: [...SERVICE_INVALIDATES, keys.skus],
  });
export const useStartService = (o?: CallerOpts<ServiceOut>) =>
  useApiMutation((slug: string) => startServiceApiV1ServicesSlugStartPost(slug), {
    ...o,
    invalidates: [...SERVICE_INVALIDATES, keys.skus],
  });
export const useDeleteService = (o?: CallerOpts<ServiceOut>) =>
  useApiMutation((slug: string) => deleteServiceApiV1ServicesSlugDelete(slug), {
    ...o,
    invalidates: [...SERVICE_INVALIDATES, keys.skus, keys.disks],
  });
/** Rename / auth switch: the invalidation domain is services only. */
export const useUpdateService = (slug: string, o?: CallerOpts<ServiceOut>) =>
  useApiMutation((body: ServicePatch) => patchServiceApiV1ServicesSlugPatch(slug, body), {
    ...o,
    invalidates: [keys.services.all],
  });
/** Create a service access key: the plaintext key appears once in the response and goes only to the one-off success state, never into caches or logs. */
export const useCreateServiceApiKey = (slug: string, o?: CallerOpts<ApiKeyCreateOut>) =>
  useApiMutation((name: string) => createApiKeyApiV1ServicesSlugApiKeysPost(slug, { name }), {
    ...o,
    invalidates: [keys.services.all],
  });
/** Revoke a key: writes revoked_at without deleting the row. */
export const useRevokeServiceApiKey = (slug: string, o?: CallerOpts) =>
  useApiMutation((keyId: number) => revokeApiKeyApiV1ServicesSlugApiKeysKeyIdDelete(slug, keyId), {
    ...o,
    invalidates: [keys.services.all],
  });

export const useCreateRecharge = (o?: { onSuccess?: (d: unknown) => void }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: RechargeCreate; idempotencyKey: string }) =>
      createRechargeApiV1WalletRechargesPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.wallet, keys.ledger.all] },
  );
export const useMockPay = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    (vars: { order_no: string; amount: string }) => mockWebhookApiV1WebhooksMockPost({ body: JSON.stringify(vars) }),
    { ...o, invalidates: [keys.wallet, keys.recharge.all, keys.ledger.all] },
  );
/** Request a refund: the idempotency key derives from the form snapshot. */
export const useCreateRefund = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: RefundCreate; idempotencyKey: string }) =>
      createRefundApiV1WalletRefundsPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.refunds.all, keys.refundableOrders, keys.wallet, keys.ledger.all] },
  );
/** Request an invoice from a saved title; an idempotency replay returns the existing request. */
export const useCreateInvoice = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: InvoiceCreate; idempotencyKey: string }) =>
      createInvoiceApiV1BillingInvoicesPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.invoices.all, keys.invoiceSummary] },
  );
export const useCancelInvoice = (o?: { onSuccess?: () => void }) =>
  useApiMutation((invoiceId: number) => cancelInvoiceApiV1BillingInvoicesInvoiceIdCancelPost(invoiceId), {
    ...o,
    invalidates: [keys.invoices.all, keys.invoiceSummary],
  });
export const useRequestInvoiceReverse = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    ({ invoiceId, body }: { invoiceId: number; body: InvoiceReverseRequest }) =>
      requestInvoiceReverseApiV1BillingInvoicesInvoiceIdReversePost(invoiceId, body),
    { ...o, invalidates: [keys.invoices.all, keys.invoiceSummary] },
  );
/** Add or replace a saved title. */
export const useSaveInvoiceTitle = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    ({ titleId, body }: { titleId?: number; body: InvoiceTitleIn }) =>
      titleId == null
        ? createInvoiceTitleApiV1BillingInvoiceTitlesPost(body)
        : updateInvoiceTitleApiV1BillingInvoiceTitlesTitleIdPut(titleId, body),
    { ...o, invalidates: [keys.invoiceTitles] },
  );
export const useDeleteInvoiceTitle = (o?: { onSuccess?: () => void }) =>
  useApiMutation((titleId: number) => deleteInvoiceTitleApiV1BillingInvoiceTitlesTitleIdDelete(titleId), {
    ...o,
    invalidates: [keys.invoiceTitles],
  });
/** Close an unpaid top-up order. */
export const useCloseRecharge = (o?: { onSuccess?: () => void }) =>
  useApiMutation((orderNo: string) => closeRechargeApiV1WalletRechargesOrderNoClosePost(orderNo), {
    ...o,
    invalidates: [keys.recharge.all],
  });
/** Identity verification by QR: start returns the QR URL; complete confirms with the provider ("done on the phone"). */
export const useStartKyc = (o?: CallerOpts<KycStartOut>) =>
  useApiMutation((body: KycStartRequest) => startKycApiV1MeKycPost(body), { ...o, invalidates: [keys.kyc] });
export const useCompleteKyc = (o?: CallerOpts<UserOut>) =>
  useApiMutation(() => completeKycApiV1MeKycCompletePost(), { ...o, invalidates: [keys.me] });
/** Phone side (no sign-in, the QR token authenticates): start the face scan, then settle on return. */
export const useKycScanStart = (o?: CallerOpts<KycScanStartOut>) =>
  useApiMutation((body: KycScanStartRequest) => kycScanStartApiV1KycScanStartPost(body), { ...o, invalidates: [] });
export const useKycScanFinish = (o?: CallerOpts<KycScanFinishOut> & { silentError?: boolean }) =>
  useApiMutation((body: KycScanFinishRequest) => kycScanFinishApiV1KycScanFinishPost(body), { ...o, invalidates: [] });
export const useSetWarnThreshold = (o?: { onSuccess?: () => void }) =>
  useApiMutation((hours: number) => setWarnThresholdApiV1MeWarnThresholdPatch({ low_balance_warn_hours: hours }), {
    ...o,
    invalidates: [keys.me],
  });

/** Request deletion: the server is idempotent per (user_id, pending). */
export const useCreateDeletionRequest = (o?: { onSuccess?: () => void }) =>
  useApiMutation((body: DeletionRequestCreate) => createDeletionRequestApiV1MeDeletionRequestPost(body), {
    ...o,
    invalidates: [keys.deletionRequest],
  });
export const useCancelDeletionRequest = (o?: { onSuccess?: () => void }) =>
  useApiMutation(() => cancelDeletionRequestApiV1MeDeletionRequestCancelPost(), {
    ...o,
    invalidates: [keys.deletionRequest],
  });

/** Disk creation carries an idempotency key. */
export const useCreateDisk = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: DiskCreate; idempotencyKey: string }) =>
      createDiskApiV1DisksPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.disks, keys.wallet] },
  );
/** Expand and/or move a disk; a new mount path reaches instances at their next start. */
export const useUpdateDisk = (o?: { onSuccess?: () => void }) =>
  useApiMutation(({ uuid, body }: { uuid: string; body: DiskUpdate }) => updateDiskApiV1DisksUuidPatch(uuid, body), {
    ...o,
    invalidates: [keys.disks, keys.wallet, keys.instances.all],
  });

/** Uploaded images: the upload session carries an idempotency key; chunks go through api/imageUpload.ts. */
export const useStartImageUpload = (o?: CallerOpts<CustomImageOut>) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: CustomImageCreate; idempotencyKey: string }) =>
      startUploadApiV1CustomImagesPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.customImages.all] },
  );
export const useCompleteImageUpload = (o?: CallerOpts<CustomImageOut>) =>
  useApiMutation((uuid: string) => completeUploadApiV1CustomImagesUuidCompletePost(uuid), {
    ...o,
    invalidates: [keys.customImages.all],
  });
export const useUpdateCustomImage = (o?: CallerOpts<CustomImageOut>) =>
  useApiMutation(
    ({ uuid, body }: { uuid: string; body: CustomImageUpdate }) => updateImageApiV1CustomImagesUuidPatch(uuid, body),
    { ...o, invalidates: [keys.customImages.all] },
  );
export const useDeleteCustomImage = (o?: CallerOpts) =>
  useApiMutation((uuid: string) => deleteImageApiV1CustomImagesUuidDelete(uuid), {
    ...o,
    invalidates: [keys.customImages.all],
  });
export const useDeleteDisk = (o?: { onSuccess?: () => void }) =>
  useApiMutation((uuid: string) => deleteDiskApiV1DisksUuidDelete(uuid), {
    ...o,
    invalidates: [keys.disks, keys.wallet, keys.instances.all, keys.services.all],
  });

/** Private-network gateways: creation carries an idempotency key; every write returns the gateway with its forwards. */
export const useCreateGateway = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: GatewayIn; idempotencyKey: string }) =>
      createGatewayApiV1NetgwGatewaysPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.netgw.gateways] },
  );
export const useUpdateGateway = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation(
    ({ uuid, body }: { uuid: string; body: GatewayIn }) => updateGatewayApiV1NetgwGatewaysUuidPut(uuid, body),
    { ...o, invalidates: [keys.netgw.gateways] },
  );
export const useDeleteGateway = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation((uuid: string) => deleteGatewayApiV1NetgwGatewaysUuidDelete(uuid), {
    ...o,
    invalidates: [keys.netgw.gateways],
  });
export const useAddForward = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation(
    ({ uuid, body }: { uuid: string; body: IntranetForwardIn | InstanceForwardIn }) =>
      addForwardApiV1NetgwGatewaysUuidForwardsPost(uuid, body),
    { ...o, invalidates: [keys.netgw.gateways] },
  );
export const useDeleteForward = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation(
    ({ uuid, forwardId }: { uuid: string; forwardId: number }) =>
      deleteForwardApiV1NetgwGatewaysUuidForwardsForwardIdDelete(uuid, forwardId),
    { ...o, invalidates: [keys.netgw.gateways] },
  );
export const useAttachInstance = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation(
    ({ uuid, instanceUuid }: { uuid: string; instanceUuid: string }) =>
      attachInstanceApiV1NetgwGatewaysUuidAttachmentsPost(uuid, { instance_uuid: instanceUuid }),
    { ...o, invalidates: [keys.netgw.gateways] },
  );
export const useDetachInstance = (o?: CallerOpts<GatewayOut>) =>
  useApiMutation(
    ({ uuid, instanceUuid }: { uuid: string; instanceUuid: string }) =>
      detachInstanceApiV1NetgwGatewaysUuidAttachmentsInstanceUuidDelete(uuid, instanceUuid),
    { ...o, invalidates: [keys.netgw.gateways] },
  );

export const useAddSshKey = (o?: { onSuccess?: (key: SshKeyOut) => void }) =>
  useApiMutation((body: { name: string; public_key: string }) => addSshKeyApiV1SshKeysPost(body), {
    ...o,
    invalidates: [keys.sshKeys],
  });
export const useDeleteSshKey = () =>
  useApiMutation((keyId: number) => deleteSshKeyApiV1SshKeysKeyIdDelete(keyId), {
    invalidates: [keys.sshKeys],
  });
export const useMarkNotificationRead = () =>
  useApiMutation((id: number) => markReadApiV1NotificationsNotificationIdReadPost(id), {
    invalidates: [keys.notifications.all],
  });
export const useMarkAllNotificationsRead = () =>
  useApiMutation(() => markAllReadApiV1NotificationsReadAllPost(), {
    invalidates: [keys.notifications.all],
  });

/** New ticket: the idempotency key derives from the form snapshot. */
export const useCreateTicket = (o?: { onSuccess?: (d: TicketOut) => void }) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: TicketCreate; idempotencyKey: string }) =>
      createTicketApiV1TicketsPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.tickets.all] },
  );
export const useAppendTicketMessage = (o?: { onSuccess?: () => void }) =>
  useApiMutation(
    ({ ticketId, body }: { ticketId: number; body: TicketMessageCreate }) =>
      appendMessageApiV1TicketsTicketIdMessagesPost(ticketId, body),
    { ...o, invalidates: [keys.tickets.all] },
  );
export const useCloseTicket = (o?: { onSuccess?: () => void }) =>
  useApiMutation((ticketId: number) => closeTicketApiV1TicketsTicketIdClosePost(ticketId), {
    ...o,
    invalidates: [keys.tickets.all],
  });

/** Organization gateways (owners and admins): creation carries an idempotency key; attaching a member's instance refreshes the candidates too. */
const ORG_GW = [keys.netgw.orgGateways, keys.netgw.orgInstances, keys.netgw.myAttachments] as const;
export const useCreateOrgGateway = (o?: CallerOpts<OrgGatewayOut>) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: GatewayIn; idempotencyKey: string }) =>
      createOrgGatewayApiV1OrgNetgwGatewaysPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: ORG_GW },
  );
export const useUpdateOrgGateway = (o?: CallerOpts<OrgGatewayOut>) =>
  useApiMutation(
    ({ uuid, body }: { uuid: string; body: GatewayIn }) => updateOrgGatewayApiV1OrgNetgwGatewaysUuidPut(uuid, body),
    { ...o, invalidates: ORG_GW },
  );
export const useDeleteOrgGateway = (o?: CallerOpts<OrgGatewayOut>) =>
  useApiMutation((uuid: string) => deleteOrgGatewayApiV1OrgNetgwGatewaysUuidDelete(uuid), {
    ...o,
    invalidates: ORG_GW,
  });
export const useAttachOrgInstance = (o?: CallerOpts<OrgGatewayOut>) =>
  useApiMutation(
    ({ uuid, instanceUuid }: { uuid: string; instanceUuid: string }) =>
      attachOrgInstanceApiV1OrgNetgwGatewaysUuidAttachmentsPost(uuid, { instance_uuid: instanceUuid }),
    { ...o, invalidates: ORG_GW },
  );
export const useDetachOrgInstance = (o?: CallerOpts<OrgGatewayOut>) =>
  useApiMutation(
    ({ uuid, instanceUuid }: { uuid: string; instanceUuid: string }) =>
      detachOrgInstanceApiV1OrgNetgwGatewaysUuidAttachmentsInstanceUuidDelete(uuid, instanceUuid),
    { ...o, invalidates: ORG_GW },
  );
/** The instance owner detaches it from whatever gateway holds it. */
export const useDetachOwn = (o?: CallerOpts) =>
  useApiMutation((instanceUuid: string) => detachOwnApiV1NetgwAttachmentsInstanceUuidDelete(instanceUuid), {
    ...o,
    invalidates: [keys.netgw.myAttachments, keys.netgw.gateways, keys.netgw.orgGateways],
  });

/** Organization: membership changes refresh every org view and the gateways (removal detaches instances). */
const ORG_ALL = [keys.org.all, keys.netgw.orgGateways, keys.netgw.orgInstances, keys.netgw.myAttachments] as const;
export const useCreateOrg = (o?: CallerOpts<MyOrgOut>) =>
  useApiMutation(
    ({ body, idempotencyKey }: { body: OrgCreate; idempotencyKey: string }) =>
      createOrgApiV1OrgPost(body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: ORG_ALL },
  );
export const useRenameOrg = (o?: CallerOpts<MyOrgOut>) =>
  useApiMutation((body: OrgRename) => renameOrgApiV1OrgPatch(body), { ...o, invalidates: ORG_ALL });
export const useTransferOrg = (o?: CallerOpts<MyOrgOut>) =>
  useApiMutation((memberId: number) => transferOwnerApiV1OrgTransferPost({ member_id: memberId }), {
    ...o,
    invalidates: ORG_ALL,
  });
export const useDissolveOrg = (o?: CallerOpts<MyOrgOut>) =>
  useApiMutation((confirmName: string) => dissolveOrgApiV1OrgDissolvePost({ confirm_name: confirmName }), {
    ...o,
    invalidates: ORG_ALL,
  });
export const useLeaveOrg = (o?: CallerOpts<MyOrgOut>) =>
  useApiMutation(() => leaveOrgApiV1OrgLeavePost(), { ...o, invalidates: ORG_ALL });
export const useUpdateMember = (o?: CallerOpts<MemberOut>) =>
  useApiMutation(
    ({ memberId, body }: { memberId: number; body: MemberUpdate }) =>
      updateMemberApiV1OrgMembersMemberIdPatch(memberId, body),
    { ...o, invalidates: [keys.org.all, keys.netgw.orgGateways, keys.netgw.orgInstances] },
  );
export const useRemoveMember = (o?: CallerOpts) =>
  useApiMutation((memberId: number) => removeMemberApiV1OrgMembersMemberIdDelete(memberId), {
    ...o,
    invalidates: ORG_ALL,
  });
export const useInvite = (o?: CallerOpts<InvitationOut>) =>
  useApiMutation((body: InvitationCreate) => inviteApiV1OrgInvitationsPost(body), {
    ...o,
    invalidates: [keys.org.invitations],
  });
export const useRevokeInvitation = (o?: CallerOpts) =>
  useApiMutation((uuid: string) => revokeInvitationApiV1OrgInvitationsUuidDelete(uuid), {
    ...o,
    invalidates: [keys.org.invitations],
  });
export const useAcceptInvitation = (o?: CallerOpts<MyOrgOut>) =>
  useApiMutation(
    ({ uuid, consentVersion }: { uuid: string; consentVersion: string }) =>
      acceptInvitationApiV1OrgInvitationsReceivedUuidAcceptPost(uuid, { consent_version: consentVersion }),
    { ...o, invalidates: ORG_ALL },
  );
export const useDeclineInvitation = (o?: CallerOpts) =>
  useApiMutation((uuid: string) => declineInvitationApiV1OrgInvitationsReceivedUuidDeclinePost(uuid), {
    ...o,
    invalidates: [keys.org.all],
  });

/** Tenant-created accounts: the passwords come back only in these responses (no idempotent replay stores them). */
export const useCreateTenantUsers = (o?: CallerOpts<ManagedUserCreatedOut[]>) =>
  useApiMutation((body: ManagedUsersCreate) => createUsersApiV1OrgUsersPost(body), {
    ...o,
    invalidates: [keys.org.all],
  });
export const useResetMemberPassword = (o?: CallerOpts<ManagedPasswordOut>) =>
  useApiMutation(
    ({ memberId, body }: { memberId: number; body: ManagedPasswordReset }) =>
      resetMemberPasswordApiV1OrgMembersMemberIdPasswordPost(memberId, body),
    { ...o, invalidates: [] },
  );
export const useSetMemberLogin = (o?: CallerOpts<MemberOut>) =>
  useApiMutation(
    ({ memberId, disabled }: { memberId: number; disabled: boolean }) =>
      setMemberLoginApiV1OrgMembersMemberIdLoginPatch(memberId, { login_disabled: disabled }),
    { ...o, invalidates: [keys.org.members] },
  );
export const useDeleteMemberAccount = (o?: CallerOpts) =>
  useApiMutation((memberId: number) => deleteMemberAccountApiV1OrgMembersMemberIdAccountDelete(memberId), {
    ...o,
    invalidates: ORG_ALL,
  });
/** Allocate to / reclaim from a member; one idempotency key per confirmed dialog. */
export const useMoveMemberBalance = (o?: CallerOpts<BalanceTransferOut>) =>
  useApiMutation(
    ({ memberId, body, idempotencyKey }: { memberId: number; body: BalanceTransferCreate; idempotencyKey: string }) =>
      moveMemberBalanceApiV1OrgMembersMemberIdBalancePost(memberId, body, { "Idempotency-Key": idempotencyKey }),
    { ...o, invalidates: [keys.org.transfers, keys.org.finance, keys.wallet, keys.ledger.all] },
  );

/** Tenant storage mounts: every write returns the mount with its check state. */
export const useCreateOrgMount = (o?: CallerOpts<OrgMountOut>) =>
  useApiMutation((body: OrgMountCreate) => createMountApiV1OrgMountsPost(body), {
    ...o,
    invalidates: [keys.org.mounts],
  });
export const useUpdateOrgMount = (o?: CallerOpts<OrgMountOut>) =>
  useApiMutation(
    ({ uuid, body }: { uuid: string; body: OrgMountUpdate }) => updateMountApiV1OrgMountsUuidPatch(uuid, body),
    { ...o, invalidates: [keys.org.mounts] },
  );
export const useRecheckOrgMount = (o?: CallerOpts<OrgMountOut>) =>
  useApiMutation((uuid: string) => recheckMountApiV1OrgMountsUuidCheckPost(uuid), {
    ...o,
    invalidates: [keys.org.mounts],
  });
export const useDeleteOrgMount = (o?: CallerOpts) =>
  useApiMutation((uuid: string) => deleteMountApiV1OrgMountsUuidDelete(uuid), {
    ...o,
    invalidates: [keys.org.mounts],
  });
