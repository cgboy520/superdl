"""Error-message catalog: the single source for `AppError(key=...)` text. Keys are
`<module>.<camelCase>`, placeholders `{name}` (exported as `{{name}}`). The English source is
exported to packages/ui/locales/en-US/errors.json by apps/api/scripts/export_error_messages.py;
zh-CN/errors.json is hand-maintained and kept key-for-key in parity by tests."""

from collections.abc import Mapping
from typing import Any

from app.core.logging import get_logger

MESSAGES: dict[str, str] = {
    "account.accountDeleted": "Account deleted",
    "account.captchaChannelError": (
        "Human verification service is temporarily unavailable — try again later"
    ),
    "account.captchaRequired": "Complete the human verification first",
    "account.captchaVerifyFailed": "Human verification failed — complete it again and retry",
    "account.codeInvalid": "Incorrect or expired verification code",
    "account.codeSendFailed": "Could not send the verification code, please try again later",
    "account.codeTooFrequent": "Too many requests, try again in {seconds} s",
    "account.credentialRequired": "Provide an SMS code or password",
    "account.currentPasswordWrong": "The current password is incorrect",
    "account.deletionHandleMismatch": "The account you typed does not match the signed-in account",
    "account.deletionManaged": (
        "This account was created by your tenant; ask the tenant's admins to delete it"
    ),
    "account.deletionNotCancellable": "Deletion request is {status} and cannot be cancelled",
    "account.deletionNotPending": "Deletion request is {status} and cannot be processed",
    "account.deletionOrgOwner": (
        "You own a tenant with {members} other member(s) — transfer ownership or dissolve it first"
    ),
    "account.emailRequiredFirst": "Add an email address before removing the phone number",
    "account.emailRequired": (
        "This site requires an email address: enter it together with the email code"
    ),
    "account.emailTaken": "This email is already registered — sign in instead",
    "account.handleTaken": "This contact is already bound to another account",
    "account.kycIdentityInvalid": "The identity number is malformed or fails its checksum",
    "account.kycNotAvailable": "Identity verification is not available on this site",
    "account.kycNotVerified": "This account has no verified identity",
    "account.kycPhoneRequired": "Bind a phone number before verifying your identity",
    "account.kycUnderAge": "Identity verification is not open to people under {age}",
    "account.kycScanExpired": (
        "This QR code is no longer valid — generate a new one on the computer"
    ),
    "account.loginDisabled": "Sign-in to this account is turned off by your tenant's admins",
    "account.loginFailed": "Wrong password, or no password has been set",
    "account.phoneRegionNotAllowed": (
        "This site only accepts phone numbers with dial codes: {codes}"
    ),
    "account.phoneRequired": (
        "This site requires a phone number: enter it together with the SMS code"
    ),
    "account.phoneRequiredByProfile": (
        "This site requires a phone number on file; it cannot be removed"
    ),
    "account.phoneTaken": "This phone number is already registered — log in instead",
    "account.realNameChannelError": (
        "Identity verification service is unavailable — try again later"
    ),
    "account.realNameDisabled": "Identity verification is not available yet",
    "account.realNameDone": "Identity already verified — no need to resubmit",
    "account.realNameIdentityLimit": (
        "This ID is already linked to {max} accounts and cannot be linked to another"
    ),
    "account.realNameFailed": (
        "Face verification failed — check your name and ID number, then start again"
    ),
    "account.realNameIncomplete": (
        "Face verification is not finished yet — wait a moment, or start again"
    ),
    "account.realNameNotStarted": "No face verification in progress, or it expired — start again",
    "account.sshKeyDuplicate": "This public key was already added",
    "account.sshKeyLimitReached": (
        "You have reached the limit of {max} SSH keys — delete unused keys before adding more"
    ),
    "account.termsNotAccepted": (
        "Please read and accept the Terms of Service and Privacy Policy first"
    ),
    "account.userFrozen": "Account frozen — contact support",
    "account.userNotFound": "Account not found",
    "account.usernameNoCode": (
        "Tenant usernames have no email or SMS channel: sign in with the password, or ask "
        "the tenant's admins to reset it"
    ),
    "adminapi.adjustNotZero": "Adjustment amount cannot be 0",
    "adminapi.adminUsernameTaken": "That username already exists",
    "adminapi.alertAlreadyAcked": "This alert has already been acknowledged",
    "adminapi.announcementAlreadyRevoked": "Announcement already revoked — no need to repeat",
    "adminapi.badDayFormat": "day must be YYYY-MM-DD",
    "adminapi.cannotChangeSelf": (
        "You cannot disable or downgrade your own account — ask another super admin to do it"
    ),
    "adminapi.emailTestFailed": "Test email failed: {message}",
    "adminapi.loginFailed": "Wrong username or password",
    "adminapi.mfaCodeInvalid": "Incorrect or expired verification code — try again",
    "adminapi.mfaNotBound": "This account has no authenticator bound",
    "adminapi.mfaResetSelfForbidden": (
        "You cannot reset your own 2FA — use a recovery code or ask another super admin"
    ),
    "adminapi.mfaTicketInvalid": "Login ticket expired — sign in with username and password again",
    "adminapi.passwordChangeRequired": "Change the password you were given before going on",
    "adminapi.roleRequired": "Required role: {roles}",
    "adminapi.roleRequiredAdmin": "Super admin privileges required",
    "adminapi.smsTestFailed": "Send failed: {message}",
    "adminapi.taskNotFound": "Task not found",
    "adminapi.taskStateNotIgnorable": "Task status {status} cannot be ignored",
    "adminapi.taskStateNotReplayable": "Task status {status} cannot be replayed",
    "adminapi.userDisabled": "Account disabled",
    "billing.alipayCallbackMerchantMismatch": (
        "The Alipay notification's merchant details do not match this platform"
    ),
    "billing.alipayCallbackVerifyFailed": "Alipay callback signature verification failed",
    "billing.alipayCreateFailed": "Alipay order creation failed: {message}",
    "billing.alipayCredentialsIncomplete": (
        "Alipay merchant credentials incomplete (Admin · Platform Config)"
    ),
    "billing.alipayQueryFailed": "Alipay order query failed: {message}",
    "billing.alipaySellerIdRequired": (
        "Alipay is enabled but the seller PID (seller_id) is not configured (Admin · Platform "
        "Config)"
    ),
    "billing.amountMismatchAdjust": (
        "Channel amount {channel} does not match order amount {order} — requires a manual "
        "adjustment"
    ),
    "billing.backfillKeyInUse": (
        "This idempotency key was already used to backfill order {order_no} — replay with the "
        "original order, or use a new key for a different order"
    ),
    "billing.badDateFormat": "Date must be YYYY-MM-DD",
    "billing.badMonthFormat": "Month must be YYYY-MM",
    "billing.callbackAmountMismatch": "Callback amount does not match the order",
    "billing.currencyMismatch": "The channel currency does not match the order currency",
    "billing.callbackChannelMismatch": "Callback channel does not match the order",
    "billing.channelCurrencyUnsupported": (
        "This payment channel does not settle in the platform currency — choose another"
    ),
    "billing.callbackOrderUnresolved": (
        "The callback names neither an order nor a channel transaction"
    ),
    "billing.channelNotEnabled": "This payment channel is not enabled — choose another",
    "billing.channelStateNotBackfillable": "Channel-side status is {status} — cannot backfill",
    "billing.insufficientAvailableFrozen": (
        "Insufficient available balance: {frozen} is frozen pending chargeback "
        "reconciliation and cannot be spent on new purchases; contact support if in doubt"
    ),
    "billing.insufficientBalance": "Insufficient balance — top up first",
    "billing.insufficientForInFlight": (
        "Insufficient balance: in-flight resources are expected to burn {inflight} more; "
        "this operation requires a balance of at least {required} (current {balance}) — "
        "top up first"
    ),
    "billing.invoiceAmountBelowMinimum": "An invoice must be at least {min}",
    "billing.invoiceAmountExceeded": "The amount exceeds what you can invoice ({available})",
    "billing.invoiceExceedsBasis": (
        "This user has invoiced {shortfall} more than they may (a refund or chargeback came "
        "later) — reject the request"
    ),
    "billing.invoiceFileInvalid": "The file is not a valid file of the chosen format",
    "billing.invoiceFileNotAllowed": "Invoice is {status} — this file cannot be attached now",
    "billing.invoiceFileNotFound": "Invoice file not found",
    "billing.invoiceFileTooLarge": "The file is larger than {max_kb} KB",
    "billing.invoiceKindUnavailable": "This invoice type is not offered",
    "billing.invoiceNotFound": "Invoice not found",
    "billing.invoiceNothingAvailable": (
        "Nothing to invoice yet: only consumed money can be invoiced (shortfall {shortfall})"
    ),
    "billing.invoiceProviderManual": (
        "No e-invoice system is configured — issue the invoice by hand"
    ),
    "billing.invoiceProviderUnknown": "E-invoice system {name} is not available",
    "billing.invoiceRedNumberRequired": "Enter the number of the red invoice",
    "billing.invoiceSpecialNeedsCompany": "A special invoice needs a company title",
    "billing.invoiceSpecialTitleIncomplete": (
        "A special invoice needs the title's address, phone, bank and account"
    ),
    "billing.invoiceStateNotCancellable": "Invoice is {status} — it can no longer be withdrawn",
    "billing.invoiceStateNotIssuable": "Invoice is {status} — only pending invoices can be issued",
    "billing.invoiceStateNotRejectable": (
        "Invoice is {status} — only pending invoices can be rejected"
    ),
    "billing.invoiceStateNotReversible": "Invoice is {status} — it cannot be red-flushed now",
    "billing.invoiceStateNotReversing": "Invoice is {status} — there is no red-flush to decline",
    "billing.invoiceTaxIdInvalidCn": (
        "Company tax ID must be the 18-character unified social credit code (digits and "
        "uppercase letters)"
    ),
    "billing.invoiceTitleNotFound": "Invoice title not found",
    "billing.invoiceTitleQuota": "At most {max} invoice titles can be saved",
    "billing.mockCallbackParseFailed": "Failed to parse mock callback",
    "billing.mockDevOnly": "The mock channel is dev-only",
    "billing.orderAlreadyPaid": "Order already credited — no backfill needed",
    "billing.orderNotFound": "Order not found",
    "billing.orderNotPending": "Order is {status} — only unpaid orders can be closed",
    "billing.orderStateNotBackfillable": "Order status {status} cannot be backfilled",
    "billing.realNameRequiredForRecharge": (
        "Regulations require identity verification before topping up"
    ),
    "billing.refundAlreadyApplied": (
        "This order already has an active refund request — do not resubmit"
    ),
    "billing.rechargeAmountOutOfRange": "Top-up amount must be between {min} and {max}",
    "billing.refundAmountExceeded": (
        "Refund amount exceeds the refundable cap {max} (order {order}, already "
        "refunded {refunded}, refundable balance {refundable})"
    ),
    "billing.refundBalanceConsumed": (
        "Balance has since been spent and cannot cover this refund (current {balance}, "
        "required {amount}) — cancel the request instead"
    ),
    "billing.refundChannelReversed": (
        "This order's payment was reversed (charged back) by the payment channel and cannot "
        "be refunded — contact support"
    ),
    "billing.refundCumulativeExceeded": (
        "Cumulative refunds would exceed the order amount (order {order}, already refunded "
        "{refunded}, this request {amount}) — data anomaly, investigate and cancel this "
        "refund"
    ),
    "billing.refundInvoiced": (
        "Part of what you paid has been invoiced: only {uninvoiced} can be refunded — "
        "request a red-flush of an invoice first"
    ),
    "billing.refundNotFound": "Refund request not found",
    "billing.refundNotRefundable": (
        "Refundable balance is insufficient ({refundable} remains of channel-paid funds "
        "after consumption/refunds, {amount} required) — cancel the request instead"
    ),
    "billing.refundOrderNotPaid": "Only successfully paid top-up orders can be refunded",
    "billing.refundPayoutChannelMismatch": (
        "Payout channel must match the order's payment channel (expected {expected}); choose "
        "offline only when necessary and keep the voucher"
    ),
    "billing.refundPayoutSamePerson": (
        "The payout registrar must not be the reviewer (two-person rule) — ask another "
        "finance admin"
    ),
    "billing.refundStateNotCancellable": "Refund request in status {status} cannot be cancelled",
    "billing.refundStateNotPayable": "Refund request in status {status} cannot be paid out",
    "billing.refundStateNotReviewable": "Refund request in status {status} cannot be reviewed",
    "billing.settlementBehind": (
        "Settlement is catching up; try converting to a subscription again shortly"
    ),
    "billing.settlementGapNotFound": "Settlement gap not found",
    "billing.settlementGapNotReplayable": (
        "This gap type ({reason}) cannot be replayed — investigate and resolve manually"
    ),
    "billing.settlementGapObjectGone": (
        "The object (id={objectId}) no longer exists — replay impossible, resolve manually"
    ),
    "billing.subscriptionAlreadyActive": (
        "This instance already has an active subscription; use renew to extend it"
    ),
    "billing.subscriptionCancelled": (
        "This instance's subscription has been cancelled and cannot be renewed"
    ),
    "billing.subscriptionExpired": (
        "The subscription has expired. Renew it before starting the instance"
    ),
    "billing.subscriptionMissing": "This instance has no renewable subscription",
    "billing.stripeCallbackVerifyFailed": "Stripe webhook signature verification failed",
    "billing.stripeCreateFailed": "Stripe could not create the checkout session: {message}",
    "billing.stripeCredentialsIncomplete": (
        "Stripe credentials are incomplete (secret key and webhook secret are required)"
    ),
    "billing.stripeQueryFailed": "Stripe checkout session lookup failed: {message}",
    "billing.unknownChannel": "Unknown payment channel: {name}",
    "billing.wechatCallbackMerchantMismatch": (
        "The WeChat Pay notification's merchant details do not match this platform"
    ),
    "billing.wechatCallbackVerifyFailed": "WeChat Pay callback signature verification failed",
    "billing.wechatCreateFailed": "WeChat Pay order creation failed: {message}",
    "billing.wechatCredentialsIncomplete": (
        "WeChat Pay merchant credentials incomplete (Admin · Platform Config)"
    ),
    "billing.wechatCredentialsInvalid": (
        "WeChat Pay merchant keys cannot be loaded (Admin · Platform Config)"
    ),
    "billing.wechatQueryFailed": "WeChat Pay order query failed: {message}",
    "catalog.cpuSkuGpuFieldsMustBeZero": (
        "CPU specs carry no GPU: leave the GPU model and its display model empty, set compute "
        "share / VRAM / GPUs per instance to 0, and leave the slice blank"
    ),
    "catalog.dedicatedUnsupported": (
        "{model} cannot be sold as dedicated: the model is not recognised, or it cannot be "
        "passed through whole"
    ),
    "catalog.gpuSkuNeedsGpuFields": (
        "GPU specs need a GPU model, and compute share / VRAM / GPUs per instance cannot be 0"
    ),
    "catalog.imageNotFound": "Image not found",
    "catalog.imageRefExists": "This image_ref already exists",
    "catalog.isolationChangeNeedsOffSale": (
        "A listed spec cannot change its slice. Delist it first, or create a new spec"
    ),
    "catalog.migLayoutConflict": (
        "{model} is already sold in {profile} slices, and one model is cut one way across the "
        "platform. Delist those specs first"
    ),
    "catalog.migLayoutInUse": (
        "{count} instance(s) on {model} still use another slice. Release them before listing "
        "this one"
    ),
    "catalog.migModelNeedsVram": (
        "{model} comes in several memory sizes; add the size to the model name, as in A100-80G"
    ),
    "catalog.migProfileRequired": "Choose a slice for shared {model}",
    "catalog.migProfileUnsupported": "{profile} is not a slice {model} can be cut into",
    "catalog.modelUnrecognized": (
        "{model} is not a recognised GPU model, so the spec cannot be listed"
    ),
    "catalog.prewarmDisabled": "Prewarming is disabled for this image — enable it first",
    "catalog.priceHourlyTwoDecimals": (
        "Hourly-billed specs are priced to the platform currency's minor unit (2 decimals for "
        "USD / CNY, whole units for JPY / KRW / VND) because each hour posts at that precision; "
        "4-digit precision is only for data-disk GB-month prices"
    ),
    "catalog.priceTooSmall": "Unit price too small: it must not round to 0 at four decimal places",
    "catalog.skuBusinessKeyExists": (
        "A spec with the same model, type, share and vCPU/memory already exists — edit that "
        "one instead"
    ),
    "catalog.skuNotSellable": (
        "No online node of this type carries {model}; instances of this spec would not start. "
        "Confirm to list it anyway"
    ),
    "catalog.skuNotSellableCpu": (
        "No online node has room for this CPU spec; instances would not start. Confirm to list "
        "it anyway"
    ),
    "catalog.skuNotFound": "Spec not found",
    "catalog.skuOffSale": "This spec has been delisted",
    "common.auditUnavailable": (
        "Audit writes are failing persistently; write operations are temporarily rejected — "
        "retry later or contact the platform"
    ),
    "common.badCursor": "Invalid pagination cursor",
    "common.forbidden": "You do not have access",
    "common.httpError": "Request failed ({status})",
    "common.idempotencyKeyMismatch": (
        "The same idempotency key was used with different request parameters and was rejected "
        "as a conflict — retry with a new key for a new operation"
    ),
    "common.internal": "Internal server error — try again later",
    "common.methodNotAllowed": "This endpoint does not support the request method",
    "common.networkError": "Network connection failed. Check your connection and try again.",
    "common.notFound": "Resource not found",
    "common.payloadTooLarge": "Request body too large — trim the content and try again",
    "common.rateLimited": "Too many attempts — try again later",
    "common.retryableConflict": "Conflicts with another operation in progress — please retry",
    "common.unauthorized": "Not signed in or session expired",
    "common.validation": "Request validation failed",
    "customImages.archUnavailable": "This image is built for {arch}; this spec runs {archs}",
    "customImages.chunkIndex": "Chunk index out of range",
    "customImages.chunkMismatch": "The chunk's size or checksum does not match; send it again",
    "customImages.chunksMissing": "Some chunks have not arrived yet; upload them before completing",
    "customImages.countQuota": (
        "You already have {max} uploaded images, the limit; delete unused ones"
    ),
    "customImages.differentFile": "This is not the file the upload was started with",
    "customImages.formatUnsupported": "Upload a Docker image archive: .tar, .tar.gz, .tgz or .zip",
    "customImages.import.archUnsupported": "Only amd64 and arm64 images are supported",
    "customImages.import.corrupt": "The archive is damaged or truncated",
    "customImages.import.interrupted": "The import was interrupted; upload the archive again",
    "customImages.import.layerMismatch": (
        "A layer does not match the image config; the archive is inconsistent"
    ),
    "customImages.import.multipleImages": (
        "The archive holds several images; save one image per archive"
    ),
    "customImages.import.notDockerArchive": (
        "This is not a docker save archive (manifest.json is missing or invalid)"
    ),
    "customImages.import.notLinux": "Only Linux images are supported",
    "customImages.import.registryNotConfigured": (
        "The image registry is not set up for uploads yet; contact support"
    ),
    "customImages.import.tooLarge": "The unpacked image is too large",
    "customImages.import.tooManyLayers": "The image has too many layers (at most 127)",
    "customImages.importing": "The image is still being imported; wait until it finishes",
    "customImages.inUse": "{count} instance(s) still use this image; release them first",
    "customImages.nameTagTaken": "You already have an image {ref}; choose another tag",
    "customImages.notFound": "Image not found",
    "customImages.notUsable": (
        "This image is not yours and not shared with your tenant, or not ready"
    ),
    "customImages.realNameRequired": (
        "Regulations require identity verification before uploading images — complete it "
        "under Settings · Identity Verification first"
    ),
    "customImages.storageQuota": "Your uploaded images would exceed {max} GB; delete unused ones",
    "customImages.uploadClosed": (
        "The upload is closed (finished, expired or deleted); start a new one"
    ),
    "customImages.uploadTooLarge": "The archive is larger than {max} GB, the limit",
    "disks.capacityQuota": (
        "Total data disk capacity would exceed the limit ({max} GB) — delete unused disks or "
        "contact support to raise it"
    ),
    "disks.countQuota": (
        "Data disk limit reached ({max}) — delete unused disks or contact support to raise it"
    ),
    "disks.expandNeedsActive": "Only active data disks can be expanded",
    "disks.inUseDelete": (
        "The data disk is mounted on running instances ({names}) — stop them first"
    ),
    "disks.mountPathInvalid": (
        "Mount point must be /data, /data<suffix>, /workspace<suffix> or /mnt/<name> "
        "(letters, digits, dot, dash, underscore; /mnt/org is reserved)"
    ),
    "disks.mountPathTaken": "Another of your disks already mounts at {path}",
    "disks.realNameRequired": (
        "Regulations require identity verification before provisioning storage — complete it "
        "under Settings · Identity Verification first"
    ),
    "disks.shrinkForbidden": "Data disks can only be expanded, not shrunk",
    "disks.sizeMax": "Maximum size is {max} GB",
    "disks.sizeRange": "Size must be between {min} and {max} GB",
    "legal.docNotFound": "The legal document does not exist or has not been published",
    "legal.draftExists": "A draft already exists for this document and locale — handle it first",
    "legal.publishedNotArchivable": "A published version cannot be archived directly",
    "legal.versionNotDraft": "Version is in status {status} — only drafts allow this operation",
    "metering.badNodeName": "Invalid node name",
    "metering.badRange": "range must be one of 1h/6h/24h",
    "metering.unknownPanel": "Unknown monitoring panel",
    "metering.unavailable": "Metrics are temporarily unavailable; billing is unaffected",
    "netgw.cidrForbidden": "Network {cidr} overlaps a reserved range ({range})",
    "netgw.cidrInvalid": "{cidr} is not an IPv4 network",
    "netgw.cidrOverlap": "Network {cidr} overlaps {other}",
    "netgw.cidrTooWide": "Network {cidr} is too wide — use a prefix of /{min} or longer",
    "netgw.credentialInvalid": "{field} must be 1–256 printable characters without spaces",
    "netgw.dnsIncomplete": "Enter both DNS servers and domains, or neither",
    "netgw.dnsServerOutside": "DNS server {server} must be inside the tunnelled networks",
    "netgw.endpointInvalid": "Endpoint {endpoint} must be host:port",
    "netgw.forwardNotFound": "Forward not found",
    "netgw.forwardQuota": "This gateway already has the maximum of {max} forwards",
    "netgw.gatewayDeleting": "The gateway is being deleted",
    "netgw.gatewayQuota": "You already have the maximum of {max} gateways",
    "netgw.hostInvalid": "{host} is not a valid host name or IPv4 address",
    "netgw.identityInvalid": "{field} contains characters that are not allowed",
    "netgw.attachmentNotFound": "This instance is not attached to the gateway",
    "netgw.instanceAttached": "This instance is already attached to another gateway",
    "netgw.instanceNotEligible": "Only unreleased dev instances can be exposed through a gateway",
    "netgw.l3CidrContainsLocal": "Instance network {cidr} contains the gateway's tunnel address",
    "netgw.l3CidrInvalid": "{cidr} is not an IPv4 network",
    "netgw.l3CidrNotPrivate": (
        "Instance network {cidr} must be inside 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 or "
        "100.64.0.0/10"
    ),
    "netgw.l3CidrOverlapsRemote": "Instance network {cidr} overlaps the tunnelled network {other}",
    "netgw.l3CidrSize": "Instance network {cidr} must have a prefix between /{min} and /{max}",
    "netgw.l3Disabled": "Whole-subnet access is not enabled on this gateway",
    "netgw.l3Full": "The instance network of this gateway has no free address left",
    "netgw.l3InUse": (
        "Detach all instances before turning off whole-subnet access or changing its network"
    ),
    "netgw.l3InstanceUnsupported": (
        "Whole-subnet access is not available for instances on dedicated (VM-isolated) GPUs"
    ),
    "netgw.l3NatRequired": "SSL VPN gateways support whole-subnet access with NAT only",
    "netgw.localAddressForbidden": "Tunnel address {address} is inside a reserved range",
    "netgw.localAddressNotAllowed": (
        "This protocol takes its tunnel address from the server — leave it empty"
    ),
    "netgw.localAddressRequired": "Enter the gateway's tunnel address",
    "netgw.logsUnavailable": "Gateway logs are temporarily unavailable, please try again later",
    "netgw.nameReserved": "The name {name} is reserved",
    "netgw.nameTaken": "The name {name} is already used by one of your gateways or forwards",
    "netgw.notFound": "Gateway not found",
    "netgw.orgGatewayQuota": "The tenant already has the maximum of {max} gateways",
    "netgw.orgL3Required": "Tenant gateways provide whole-subnet access — enable it",
    "netgw.orgNameTaken": "The tenant already has a gateway named {name}",
    "netgw.orgRemoteNotPrivate": (
        "Tenant gateways tunnel private networks only: {cidr} is not inside 10.0.0.0/8, "
        "172.16.0.0/12, 192.168.0.0/16 or 100.64.0.0/10"
    ),
    "netgw.openvpnProfileInvalid": "The OpenVPN profile is not accepted: {reason}",
    "netgw.peerInsideRemote": "The VPN server {host} must not be inside the tunnelled networks",
    "netgw.peerNotPublic": "The VPN server {host} must have a public address",
    "netgw.peerPortBlocked": "Port {port} cannot be used to reach the VPN server",
    "netgw.portReserved": "Port {port} is reserved by the gateway",
    "netgw.portTaken": "Port {port} is already used by another forward of this gateway",
    "netgw.protocolImmutable": "The protocol of a gateway cannot be changed — create a new gateway",
    "netgw.pskInvalid": (
        "The pre-shared key must be 16–128 printable characters without quotes or backslashes"
    ),
    "netgw.realNameRequired": (
        "Identity verification is required before connecting a private network"
    ),
    "netgw.secretRequired": "{field} is required",
    "netgw.serverCertInvalid": "The server certificate pin must look like sha256:… or pin-sha256:…",
    "netgw.serverUrlInvalid": "The VPN server must be an https://host[:port][/path] address",
    "netgw.targetOutsideRemote": "Target {host} is outside the tunnelled networks",
    "netgw.unavailable": "Private-network gateways are not available on this platform",
    "netgw.wireguardKeyInvalid": "{field} is not a WireGuard key",
    "nodes.alreadyTerminal": "Status {status} is already terminal — no need to revoke",
    "nodes.infraNode": "This node runs the platform itself and cannot be removed",
    "nodes.clusterNotConfigured": (
        "Cluster access not configured: a super admin must enter the RKE2 server address and "
        "join token under Platform Config · Cluster Access"
    ),
    "nodes.clusterNotReady": (
        "The cluster scheduler is not ready, so instances cannot start right now. The "
        "platform is checking automatically — please retry shortly"
    ),
    "nodes.clusterProbeFailed": "Cluster connection failed: {error}",
    "nodes.componentProbeFailed": (
        "Live cluster probe returned nothing — the values below are still the latest patrol "
        "snapshot"
    ),
    "nodes.enrollMixedModels": (
        "This machine carries several GPU models ({models}); a node serves one model"
    ),
    "nodes.enrollModelUnknown": (
        "{model} is not a recognised GPU model, so the node cannot serve dedicated instances. "
        "Add it as shared instead"
    ),
    "nodes.enrollNoGpu": "No GPU was found on this machine. Add it as a CPU node instead",
    "nodes.enrollPassthroughUnsupported": (
        "{model} cannot be passed through whole, so the node cannot serve dedicated "
        "instances. Add it as shared instead"
    ),
    "nodes.enrollTransition": "Enrollment status transition {from} → {to} is not allowed",
    "nodes.hostnameMismatch": (
        "Hostname does not match the registration; the token is revoked — verify in the admin "
        "console and regenerate"
    ),
    "nodes.nodeHasInstances": (
        "{count} instance(s) still run on this node. Stop or release them first (stopped "
        "instances keep their disks on the storage cluster and start on any node)."
    ),
    "nodes.enrollmentNotFound": "Enrollment record not found",
    "nodes.nodeNotFound": (
        "Node is not in the ledger: check the node name, or wait for the next patrol round "
        "(60s) to pick it up and retry"
    ),
    "nodes.regenerateNotAllowed": (
        "Status {status} does not allow regeneration (only pending/expired/failed)"
    ),
    "nodes.typeModelUnknown": (
        "The node's GPU model is not recognised, so it cannot serve dedicated instances"
    ),
    "nodes.typeNotSwitchable": "Only nodes with GPUs switch between dedicated and shared",
    "nodes.typePassthroughUnsupported": (
        "{model} cannot be passed through whole, so the node cannot serve dedicated instances"
    ),
    "nodes.typeUnchanged": "This node already serves that type",
    "nodes.storageNotReady": (
        "Cluster storage is not ready, so this cannot be provisioned right now — please contact "
        "platform operations"
    ),
    "notify.mailVariableUnknown": "There is no variable {name}",
    "orchestrator.accessNeedsRunning": "Connection info is available while the instance is running",
    "orchestrator.convertNeedsRunningOrStopped": (
        "Only running or stopped instances can be converted to a subscription"
    ),
    "orchestrator.convertNotOnDemand": (
        "Only pay-as-you-go instances can be converted to a subscription"
    ),
    "orchestrator.cpuSkuNoGpu": "This spec is a CPU instance (no GPU); the GPU count cannot be set",
    "orchestrator.envEntryTooLong": (
        "Environment variable “{name}” is too long: names up to {key_max} characters, values "
        "up to {value_max} characters"
    ),
    "orchestrator.envKeyInvalid": (
        "Environment variable name “{name}” is not valid: letters, digits and underscores "
        "only, and it cannot start with a digit"
    ),
    "orchestrator.envKeyReserved": (
        "Environment variable name “{name}” is reserved by the platform (the JUPYTER_ and "
        "SUPERDL_ prefixes, and AUTHORIZED_KEYS) — pick another"
    ),
    "orchestrator.envSecretKeyUnknown": (
        "Environment variable “{name}” is marked secret but is not in the variable list"
    ),
    "orchestrator.envTooMany": "At most {max} environment variables are allowed",
    "orchestrator.forceStopNeedsRunning": "Only running instances can be force-stopped",
    "orchestrator.frozenNeedsRecharge": "Frozen due to arrears — top up to unfreeze, then start",
    "orchestrator.gpuCountRange": "GPU count must be between 1 and {max}",
    "orchestrator.gpuQuota": (
        "Total GPUs would exceed the limit ({max}) — release some or contact support to raise it"
    ),
    "orchestrator.healthPathSlash": "The health check path has to start with /",
    "orchestrator.imageRefInvalid": (
        "Invalid image reference. Example: registry.example.com/pytorch:2.9"
    ),
    "orchestrator.diskNotFound": "Data disk not found",
    "orchestrator.imageRefNotAllowed": (
        "This image registry is not allowed. Use a platform image or one of: {registries}"
    ),
    "orchestrator.imageRefNotPinned": (
        "Service images must pin a version; latest is not accepted. Example: "
        "registry.example.com/vllm:v0.6.3"
    ),
    "orchestrator.instanceNotFound": "Instance not found",
    "orchestrator.instanceQuota": (
        "Instance limit reached ({max}) — release some or contact support to raise it"
    ),
    "orchestrator.invalidTransition": (
        "The instance's current state ({from}) does not allow this operation"
    ),
    "orchestrator.logsUnavailable": "Failed to read logs — please retry shortly",
    "orchestrator.noCapacity": (
        "{model} has no capacity left right now — retry later or pick another spec"
    ),
    "orchestrator.noCapacityCpu": (
        "No CPU capacity left right now — retry later or pick another spec"
    ),
    "orchestrator.periodNotEnabled": (
        "This spec does not support subscriptions; choose pay-as-you-go"
    ),
    "orchestrator.periodOnOnDemand": "Pay-as-you-go instances cannot carry a billing period",
    "orchestrator.periodRequired": "A subscription instance must have a billing period",
    "orchestrator.preemptNotSpot": "Only spot instances can be reclaimed",
    "orchestrator.realNameRequired": (
        "Regulations require identity verification before renting compute — complete it under "
        "Settings · Identity Verification first"
    ),
    "orchestrator.releaseNeedsStopped": "Stop the instance before releasing it",
    "orchestrator.renewNotSubscription": "Only subscription instances can be renewed",
    "orchestrator.renewReleased": (
        "The instance is being released or already released and cannot be renewed"
    ),
    "orchestrator.restartNeedsRunning": "Only running instances can be restarted",
    "orchestrator.serviceInstanceLifecycle": (
        "This instance belongs to an online service; stop, start or delete the service under "
        '"Services" instead'
    ),
    "orchestrator.servicePortReserved": (
        "Port {port} is reserved by the platform (22 for SSH, 8888 for JupyterLab) — move "
        "your service to another port"
    ),
    "orchestrator.portReserved": "Port 22 is the SSH port and is mapped already",
    "orchestrator.portsNotNow": (
        "Ports can be changed while the instance is starting, running or stopped"
    ),
    "orchestrator.portsTooMany": "An instance maps at most {max} ports",
    "orchestrator.spotNotEnabled": (
        "This spec is not offered on spot; choose pay-as-you-go or a subscription"
    ),
    "orchestrator.sshKeyRequired": (
        "Select at least one SSH public key (instances accept key login only)"
    ),
    "orchestrator.startNeedsStopped": "Only stopped instances can be started",
    "orchestrator.stateChangedRetry": (
        "The instance state was changed by another operation — refresh and retry"
    ),
    "orchestrator.stopNeedsRunning": "Only running instances can be stopped",
    "orchestrator.toOnDemandNotSpot": "Only spot instances can be switched to pay-as-you-go",
    "orchestrator.vcpuQuota": (
        "CPU instances would exceed your vCPU limit ({max} vCPU). Release one first or "
        "contact support to raise the limit"
    ),
    "orgs.alreadyMember": "You already belong to a tenant — leave it first",
    "orgs.cannotRemoveOwner": "The owner cannot be removed",
    "orgs.codeLocked": (
        "The tenant code is part of the usernames of the accounts it created and cannot "
        "change while any exists"
    ),
    "orgs.codeTaken": "The tenant code {code} is already used",
    "orgs.confirmNameMismatch": "The name you typed does not match the tenant name",
    "orgs.consentOutdated": (
        "What administrators can see has changed — review it again before accepting"
    ),
    "orgs.dissolveHasManagedUsers": (
        "The tenant still has {count} account(s) it created; delete them first"
    ),
    "orgs.dissolved": "The tenant has been dissolved",
    "orgs.invitationNotFound": "Invitation not found",
    "orgs.invitationNotPending": "The invitation is {status}",
    "orgs.invitationQuota": "The tenant already has the maximum of {max} pending invitations",
    "orgs.managedCannotLeave": (
        "This account was created by the tenant and cannot leave it; ask its admins"
    ),
    "orgs.managedHasBalance": (
        "The account still holds {balance}; take the balance back before deleting it"
    ),
    "orgs.managedHasResources": (
        "The account still has {instances} instance(s) and {disks} data disk(s); release them first"
    ),
    "orgs.managedSelf": "Use your own account settings for your own account",
    "orgs.managedUseDelete": (
        "Accounts the tenant created are not removed from it: delete the account instead"
    ),
    "orgs.memberNotFound": "Member not found",
    "orgs.memberQuota": "The tenant already has the maximum of {max} members",
    "orgs.notFound": "Tenant not found",
    "orgs.mountNameTaken": "The tenant already has a mount named {name}",
    "orgs.mountNotFound": "Storage mount not found",
    "orgs.mountQuota": "The tenant already has {max} storage mounts, the limit",
    "orgs.mountUserReserved": ("This cephx id belongs to the platform; enter the tenant's own key"),
    "orgs.notManaged": "Only accounts this tenant created can be managed this way",
    "orgs.notMember": "You are not in a tenant",
    "orgs.ownerCannotLeave": (
        "The owner cannot leave — transfer ownership or dissolve the tenant first"
    ),
    "orgs.ownerMustBeOwnAccount": (
        "The owner must be an account that signed up by itself, not one the tenant created"
    ),
    "orgs.ownerRoleViaTransfer": "Use ownership transfer to change the owner",
    "orgs.realNameRequired": "Identity verification is required before creating a tenant",
    "orgs.reclaimNotManaged": "Balance can only be taken back from accounts this tenant created",
    "orgs.roleNotAllowed": "Your role in the tenant does not allow this",
    "orgs.transferAmount": "Enter an amount above zero",
    "orgs.transferSelf": "Choose another member",
    "orgs.transferTargetInvalid": "Choose another member of the tenant as the new owner",
    "orgs.useLeave": "To remove yourself, leave the tenant",
    "orgs.usernamesDuplicate": "The list repeats a username",
    "orgs.usernamesTaken": "These usernames already exist: {names}",
    "publicip.addressInUse": "This address is bound to an instance — release it there first",
    "publicip.addressInvalid": "{address} is not a usable IPv4 host address",
    "publicip.addressNotFound": "Address not found",
    "publicip.addressTaken": "This address has already been added",
    "publicip.alreadyBound": "This instance already has a public IP",
    "publicip.instanceNotEligible": "Only dedicated instances can have a public IP",
    "publicip.noneAvailable": "No public IP is available right now",
    "publicip.notBound": "This instance has no public IP",
    "publicip.quota": "You already have the maximum of {max} public IPs",
    "publicip.realNameRequired": ("Identity verification is required before binding a public IP"),
    "services.apiKeyInvalid": "Invalid API key",
    "services.apiKeyNotFound": "API key not found",
    "services.apiKeyQuota": (
        "This service already has the maximum number of API keys ({max}); revoke unused keys first"
    ),
    "services.deleteNeedsStopped": "Stop the service before deleting it",
    "services.envKeepUnknown": (
        "Secret variables to keep do not exist on the current revision: {keys}"
    ),
    "services.notFound": "Service not found",
    "services.released": "The service has been deleted and can no longer be operated",
    "services.rolloutInFlight": (
        "The service is updating to a new version; try again once it finishes"
    ),
    "services.rolloutNeedsSettled": (
        "The current revision is still changing (deploying / stopping / releasing); update it "
        "once it settles"
    ),
    "services.rolloutSubscriptionUnsupported": (
        "Subscription services do not support revision updates yet"
    ),
    "tickets.messageLimitReached": (
        "This ticket has reached the limit of {max} replies — please open a new ticket to continue"
    ),
    "tickets.notFound": "Ticket not found",
    "tickets.openLimitReached": (
        "You have reached the limit of {max} open tickets — wait for a reply or close some "
        "before submitting a new one"
    ),
    "tickets.stateNotClosable": "A ticket in status {status} cannot be closed",
    "tickets.stateNotRepliable": (
        "This ticket is resolved or closed and no longer accepts replies — please open a new "
        "ticket if the issue persists"
    ),
    "tickets.stateNotResolvable": "A ticket in status {status} cannot be marked resolved",
}


def render_message(key: str, params: Mapping[str, Any] | None) -> str:
    """Render the English text for a key; unknown keys and missing params fall back and log."""
    template = MESSAGES.get(key)
    if template is None:
        get_logger("app.messages").warning("message_key_missing", key=key)
        return key
    try:
        return template.format(**(params or {}))
    except (KeyError, IndexError):
        get_logger("app.messages").warning("message_params_mismatch", key=key)
        return template
