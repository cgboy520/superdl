# Settings

## How secrets are stored {#secret}

A saved secret is not shown again; the page only says "Set". To replace it, click "Change", enter the new value and save.

Hover a field name to see where its value comes from: "Deployment default" comes from the deployment's configuration, "Set here" was changed on the page and can be put back with "Restore default".

Integrations, infrastructure, site and sign-in security can be viewed and changed by super admins only. Billing & quotas, announcements, legal documents and admins can be viewed by every role.

## Tests {#test}

Email and SMS have "Send test": enter a recipient email or phone and one real message is sent. The image registry and cluster access have "Test connection".

A test uses the saved settings; with unsaved changes, save first.

CAPTCHA, identity verification and payments have no test button; after saving, look at the matching journey under [Platform status]({{console}}/status).

While a section is not filled in completely, the page says "N still missing" and lists the fields, and the section is marked "Incomplete" in the navigation on the left.

## Getting CAPTCHA credentials {#captcha}

CAPTCHA stops scripts before a verification code is sent. Two services are available.

**Cloudflare Turnstile** (default, free)

1. Sign in to the Cloudflare dashboard and create a Widget under Turnstile.
2. Enter the Site Key and the Secret Key here.

**Alibaba Cloud Captcha 2.0**

1. Sign in to the Alibaba Cloud console and activate "Captcha 2.0".
2. Create a scene under "Scene management" and note its scene ID; note the identity prefix on the "Overview" page.
3. Create a sub-account with only the Captcha permission (AliyunYundunAFSFullAccess), create an AccessKey, and enter its ID and Secret here.

Choose the service under "Provider" on this page. Then switch on "Enable CAPTCHA" at the top of the page and save. Switched on with incomplete credentials, verification codes cannot be sent.

## Setting up email {#email}

Both kinds of mail share the sender. When it is only an address, recipients see the site name from "Branding".

**Verification mail**

Used for sign-up, sign-in, password recovery and binding an email address. With the provider "SMTP" it goes through the SMTP server of the notification mail; for "Aliyun" follow these steps:

1. Create a sending domain in the Direct Mail console and add its DNS records, then create a sender address of the type "Triggered Emails".
2. Create a verification-code template with the variable `VerifyCode` (case-sensitive) and note its template ID. Subject and body come from the template.
3. Create a sub-account with the permission `dm:SingleSendMail` and an AccessKey.
4. Enter the AccessKey ID, AccessKey Secret, verification template ID and sender (the sender address) here, and save.

**Notification mail (SMTP)**

1. Activate SMTP sending at your mail provider and get the server address, port, account and password. For Aliyun Direct Mail the server is `smtpdm.aliyun.com`, port 465, encryption "SSL / TLS"; the username and the sender are both the sender address.
2. Enter the server, port, encryption, username and password, turn "Enabled" on, and save.

Notification mails go only to users with a bound email address; in-app notifications are sent as before.

**Mail templates**

- Each notification mail has its own switch, subject and body. An empty line starts a new paragraph.
- Click a variable to insert it; the real value is filled in when the mail is sent. The platform adds the button.
- Mails go out in the default language of the deployment, which comes first in the editor.

Then use "Send test" to mail yourself.

With the provider "Mock (development only)" no mail is really sent and the verification code is always 123456; it is for testing only and not allowed in production.

## Getting SMS credentials {#sms}

SMS carries verification codes only. Two providers are available.

**Alibaba Cloud SMS**

1. Activate the SMS service and apply for a signature; take the ID of the verification-code template from template management (it starts with `SMS_`; the template variable is `${code}`).
2. Create a sub-account with only the SMS permission and create an AccessKey.
3. Enter the AccessKey ID, the AccessKey Secret, the SMS signature and the verification template ID here.

**Twilio**

1. Get the Account SID and the Auth Token from the Twilio console.
2. Prepare a sending number and enter it under "Sender".

A change of provider takes effect on saving and can be checked with "Send test".

## Getting identity verification credentials {#realname}

Identity verification uses the financial-grade face verification of Alibaba Cloud ID Verification: the user enters a name and ID number on the computer, scans a QR code with a phone and does the face scan there; the face is compared with the authoritative ID photo.

1. Activate financial-grade face verification at Alibaba Cloud and create a verification scene (Web SDK integration); enter its scene ID here.
2. Create a sub-account, grant it the ID Verification permission (AliyunAntCloudAuthFullAccess), create an AccessKey and enter it here.
3. Switch on "Enable identity verification" at the top of the page and save. To require verification before a top-up, switch on "Require verification before top-up" as well.

A user whose face check passes is marked as verified. Only the masked ID number is stored; the plaintext is discarded after use.

When a user cannot pass the online check, you can [edit the identity by hand](users.md#kyc).

## Connecting Alipay {#alipay}

Alipay face-to-face payment is used; the user pays by scanning a code.

1. Create an application on the Alipay Open Platform (open.alipay.com) and sign up for "face-to-face payment".
2. In the application's development settings choose "public key mode" for API signing: generate the application private key and public key with the key tool, upload the application public key and receive the "Alipay public key".
3. Under [Settings]({{console}}/settings) › Integrations › Payments switch on "Enable Alipay" and enter the App ID, the app private key, the Alipay public key and the payee PID.
4. After saving, the Alipay entry appears in the top-up dialog of the user console. Confirm with one small top-up that the money arrives.

The platform sends the notification address for payment results with each order; nothing needs to be configured for it on the Open Platform.

## Connecting WeChat Pay {#wechat}

WeChat Pay's scan-to-pay is used.

1. On the merchant platform (pay.weixin.qq.com) › Account centre › API security, download the merchant API certificate and private key, and set the APIv3 key.
2. In the same place apply for the "WeChat Pay public key" and note the public key ID and the public key. Both must be entered together; with one missing the channel does not work.
3. Under [Settings]({{console}}/settings) › Integrations › Payments switch on "Enable WeChat Pay" and enter the merchant ID, the App ID, the merchant certificate serial number, the merchant private key, the APIv3 key, the WeChat Pay public key ID and the WeChat Pay public key.
4. After saving, the WeChat entry appears in the top-up dialog of the user console. Confirm with one small top-up that the money arrives.

The platform sends the notification address for payment results with each order; nothing needs to be configured for it on the merchant platform.

## Connecting Stripe {#stripe}

Stripe Checkout is used: the user is taken to Stripe's payment page and pays by card, in the platform's settlement currency.

1. Create an API key in the Stripe dashboard.
2. Create a webhook endpoint whose address is the site address followed by `/api/v1/webhooks/stripe`, subscribed to these events: `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.refunded`, `charge.dispute.created`.
3. Under [Settings]({{console}}/settings) › Integrations › Payments switch on "Enable Stripe", enter the secret key and the webhook signing secret of that endpoint, and save.
4. Change to the live key before opening to users.

With a test key users cannot pay, and the platform status says so. Refunds do not go back through the channel; for the procedure see [Refunds](finance.md#refund).

## Invoices {#invoice}

- Seller: the name, address and phone printed on invoices are the company fields under Site › Filing; enter the seller tax ID and the bank and account here.
- Invoice line: the line name, the 19-digit tax classification code and the VAT rate in percent. With a rate, each invoice records the tax it contains.
- Drawer, payee and reviewer: the names printed on invoices.
- E-invoice system: "Manual" by default: finance issues each invoice in the tax system and records it, see [Invoices](finance.md#invoice). With "Nuonuo (Aisino)" or "Baiwang Cloud" chosen, invoices are issued and red-flushed through their API and the platform fetches the results; "Issue automatically" then sends each request at once. With an e-invoice system chosen, pending requests can still be issued by hand.
- Smallest invoice: under Business rules › Billing & quotas; 0 lets users invoice any amount.

Connecting Nuonuo (Aisino's invoicing service also runs on Nuonuo):

1. On the Nuonuo open platform (open.nuonuo.com), create a self-use app with the fully digital e-invoice API and note its app key and app secret.
2. In the Nuonuo workbench, register the seller and bind the drawer account of the e-tax bureau. Enter that account's drawer name as the drawer here.
3. Choose "Nuonuo (Aisino)" here, enter the app key and app secret, and save them with the seller and line fields above.

Connecting Baiwang Cloud:

1. Ask Baiwang Cloud for an open platform app and get its app key, app secret, the Baiwang account, its password and the user salt. Ask for the fully digital e-invoice API (the methods starting with `baiwang.s`).
2. At Baiwang Cloud, register the seller and bind the drawer account of the e-tax bureau. When the seller has several invoicing terminals, also enter the terminal here.
3. Choose "Baiwang Cloud" here, enter these values, and save them with the seller and line fields above.

In use:

- The drawer account of the e-tax bureau needs face verification from time to time. When it lapses, sent requests fail and return to "Pending" with the reason the service gave; verify on the service, then send them again.
- Results are first fetched about a minute after sending, then less and less often, at most every half hour. An issue without a result after 24 hours, or a red-flush after 96 hours, returns to finance with a note; check that invoice on the service before sending it again, so it is not issued twice.

## Connecting the image registry {#registry}

Platform images and the images users upload are all kept in Harbor.

1. Create the platform project in Harbor; its default name is `superdl`.
2. Create a robot account with only the permissions to pull images and to list repositories.
3. Enter the registry address, the platform image project, the robot account and the robot secret here. When the registry uses a self-signed certificate, paste the CA certificate.
4. Save, then click "Test connection".

To let users upload their own images, also create a user image project (default name `superdl-users`) and a robot account that can read and write only that project, and enter them under "User image project", "Import robot account" and "Import robot secret". The pull robot must be able to read that project too.

To replace the secret, just save the new value here; nodes do not store the pull credential.

To speed up public images such as those on Docker Hub, create a public proxy-cache project in Harbor and enter one "upstream=project" pair per line under "Proxy cache projects".

"Allowed image sources" limits the image addresses users may enter when creating an instance, one prefix per line; empty means no limit.

## Connecting storage {#storage}

Instance disks and data disks all live in an external Ceph cluster; the local disks of the GPU servers are not used.

1. Ask the Ceph administrator for a management key with restricted permissions and a subvolume group for the platform.
2. Copy fsid and mon_host from the cluster's `ceph.conf` into "Cluster fsid" and "Monitor addresses", then enter the admin key ID and the admin key. The subvolume group and the issued key prefix must be within what the key is allowed.
3. Make sure the platform can reach Ceph's monitor ports (3300, 6789) and the OSD and MDS ports (6800 to 7300).

After saving, check under "Storage" in [Platform status]({{console}}/status) that it is connected.

## Cluster access {#cluster}

When a node is added, the new machine joins the cluster with the values here.

- Server address: the address of the cluster's server node.
- Join token: enter the value of `agent-token` from the server configuration. Do not enter the `node-token`; it can turn the machine into a control node.

After the token is rotated it must be updated here, or newly generated install commands cannot join. After saving you can click "Test connection".

"Install source" defaults to the official source; change to the Mainland China mirror when the official one cannot be reached.

The configuration nodes use to reach the image registry is generated by the platform; leave "Registry configuration override" empty in most cases.

## Monitoring & logs {#monitoring}

- Grafana URL: optional. The platform draws its monitoring charts itself and does not depend on Grafana; with a URL entered, "Diagnostics" in the node details shows "Open in Grafana".

## What the billing parameters mean {#policy}

- Daily, weekly, monthly and yearly plan discounts: a percentage; 80 means 80% of the on-demand price, 100 means no discount. Orders and renewals use the same discount.
- Plan expiry warning: how many days before expiry the user starts being reminded, at most once a day.
- Spot discount: a percentage; 40 means 40% of the on-demand price. It affects only spot instances created afterwards.
- Preemption grace: the seconds between notifying the user and reclaiming a spot instance. A value outside the allowed range is refused on saving, and the limit is shown.
- Balance must cover before start: when an instance is started, the balance must cover this many hours of the existing and the new instances; otherwise it cannot start. The money is not taken in advance.
- Instance kept after arrears: in arrears an instance is stopped and frozen first; if the user has not topped up after this time, the instance is released and its instance disk is erased.
- Data disk grace after arrears: in arrears a data disk becomes read-only first, for this many days.
- Data disk kept after freezing: after the read-only days the disk is frozen for this many days, then erased and cannot be recovered.
- Data disk price: per GB per month. A disk keeps the price it was created at; a price change affects only disks created afterwards.

These parameters are under [Settings]({{console}}/settings) › Business rules › Billing & quotas. Click "Change" on a row to edit its value; it takes effect on saving and affects only billing and reminders that happen afterwards. Only super admins can change them.

## Quotas and limits {#quota}

- Per-user limits on instances, GPUs, vCPUs, data disks and total data disk capacity: they apply to every user, and a single user's limits on instances, GPUs and data disks can be [adjusted separately](users.md#quota).
- vCPUs a shared GPU node lends CPU specs: each Shared node gives CPU instances up to this many vCPUs in total, so a CPU spec with more vCPUs than this never lands there; see [Where CPU specs run](types.md#cpu).
- Minimum and maximum data disk size: the size range of one data disk.
- Largest image archive: the size limit of one image file a user uploads.
- Max uploaded images and max uploaded image space per user: images still uploading and images whose import failed count towards the number until they are deleted.
- Image prewarm coverage threshold: users see "starts in seconds" only when the cached share of a type of nodes reaches this number.
- Prewarm recheck interval: after how many hours a cached node is checked again.

## Top-up amounts {#recharge}

- Minimum and maximum top-up: a top-up outside the range is refused when the order is placed.
- Top-up presets: the amounts shown in the top-up dialog in the order entered, 1 to 8 of them, separated by commas, all within the minimum and maximum.

## Security switches {#security}

All four switches are under [Settings]({{console}}/settings) › Security › Sign-in security; the CAPTCHA and identity switches also sit at the top of their own pages.

Switching one off skips the matching check, and saving asks once more. Enter the matching credentials before switching one on.

- CAPTCHA: when on, users pass a CAPTCHA before getting a verification code. When off, the verification code endpoint is protected by rate limits only.
- Identity verification: when on, users can submit their identity in the account settings. When off, users cannot complete verification.
- Require verification before top-up: when on, unverified users cannot top up or start instances. Identity verification must be on first.
- Admin two-factor sign-in: when on, every admin enters a one-time code at sign-in. When off, a password alone signs in and accounts already bound are not checked either; switching it back on restores the check.

When these switches are off in production, the platform status marks the matching journey.

## Deployment identity {#identity}

The compliance rules, the currency and the billing time zone are set by environment variables at deployment and are shown under "Deployment identity (read-only)" below the navigation of the settings page. The currency and the time zone are locked at first start and cannot be changed afterwards.

With "Mainland China" the rules on phone numbers, identity verification and filing apply; with "Generic" there are no such requirements.

## Site information {#site}

- Branding: the site name (at most 32 characters) and the slogan (at most 64 characters) show in the top bar, the browser title, the home page and the sign-in page of the user console. The site name is also used in code emails, Twilio messages and the title of top-up orders; the signature of Alibaba Cloud messages needs the carriers' approval and is entered in the SMS settings. Left empty, the default name is used. All languages share one value, so write it in the main users' language.
- Filing: the ICP filing number and the public security filing number show in the footer of the user console and link to the filing systems. The company name, address, phone and business licence link show in the footer too; fields left empty are not shown.
- Support: the support email and WeChat show in the footer and on the help page of the user console; fields left empty are not shown.
