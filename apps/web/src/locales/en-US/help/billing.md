## Pay-as-you-go {#on-demand}

Billed per second while the instance is Running, with one bill per hour. Cost = unit price × GPUs × running time; a CPU instance uses its per-instance price.

- Creating and failed creations are free. Billing starts when the instance becomes Running.
- Stopping ends the GPU charge at that very second. A restart counts as a stop and a start: usage is settled at the stop and metered afresh from the start.
- Before you create or start anything, the balance must cover your resources for a while longer. If it does not, you are asked to top up first.
- The only charge that continues while stopped is for data disks; see [Data disks](#disk).

## Subscriptions {#period}

A subscription is paid in full when you order and costs less than pay-as-you-go: the daily, weekly, monthly and yearly plans are charged at {{periodPctDay}}%, {{periodPctWeek}}%, {{periodPctMonth}}% and {{periodPctYear}}% of the pay-as-you-go price. One period always lasts 24 hours, 7 days, 30 days or 365 days.

- Stopping during the period is not refunded. The capacity stays reserved for you, so you can start again at any time.
- Releasing early is not refunded.
- You are notified {{expireWarnDays}} days before expiry. Renew by hand or turn on auto-renew.
- Without a renewal the instance stops and is frozen at expiry. If it is still not renewed {{freezeHours}} hours later, it is released and its instance disk is erased. Data disks are not affected.
- A pay-as-you-go instance can be converted to a subscription: the usage so far is settled first, then the whole period is charged once. Nothing is charged twice.

## Spot {#spot}

A spot instance costs {{spotPct}}% of the pay-as-you-go price. In exchange, the platform may reclaim it when capacity runs short.

- **When.** If a pay-as-you-go or subscription user needs capacity and there is not enough free, spot instances of the same GPU model are reclaimed, newest first.
- **You are warned first.** An in-app notice goes out {{spotGraceSeconds}} seconds ahead, plus a text message if a phone number is bound. The instance keeps running during that window, so save your work.
- **A reclaim is a stop.** The instance disk is kept and the time already run is billed per second as usual. You can start it again once capacity is free.
- **You can switch to pay-as-you-go.** After that the instance is no longer reclaimed and the job is not interrupted; the hour in which you switch is billed entirely at the pay-as-you-go price.
- Not suited to public services or long jobs that cannot be interrupted.

## Data disks {#disk}

Billed by size per day, a partial day counting as a full one, including while instances are stopped. Days follow the site's billing time zone ({{billingTimezone}}). The unit price is shown when you create a disk on the Storage page.

- Expanding: that day is settled at the old size, later days at the new size.
- Deleting: days not yet billed are settled on deletion. A disk created and deleted on the same day still costs one day.

## Public IP {#public-ip}

Prepaid by the month and renewed automatically. See [Public IP](connect.md#public-ip).

## Topping up {#recharge}

Choose an amount and a payment method in [Billing]({{console}}/billing), then scan the code or follow the redirect to pay. The balance is credited automatically once the payment completes.

- The top-up page shows the allowed amounts.
- An order left unpaid for a long time is closed automatically. Start a new one when you need it.
- Sites that require identity verification ask for it before a top-up; see [Account and security](account.md#real-name).

## Low balance {#arrears}

- An in-app notice tells you when the balance is estimated to last less than your alert threshold, plus a text message if a phone number is bound. The default is 24 hours; change it in [Account settings]({{console}}/settings).
- At zero balance, pay-as-you-go and spot instances are stopped. Subscription instances are not affected until they expire.
- If you still do not top up, stopped instances are frozen. After {{freezeHours}} hours frozen, an instance is released and its instance disk is erased.
- Data disks follow their own schedule: {{diskGraceDays}} days read-only, then {{diskFrozenDays}} days frozen, then erased for good. The deadline runs from the first freeze and does not restart if you pay briefly and fall behind again.
- Topping up lifts the freeze, and you can start your instances again.

## Instances left stopped {#retention}

An instance that stays stopped for a long time is reclaimed: its instance disk is erased, data disks are not affected. You are notified in advance. Records of failed creations are also cleaned up after a while.

## Refunds {#refund}

Request a refund per top-up order under **Refunds** in [Billing]({{console}}/billing).

- The amount cannot exceed what is left of the order or your current balance. An order can be refunded in several parts, with one request in progress at a time.
- After approval the payout is made by hand and the amount leaves your balance at payout. Keep at least that much balance until then.
- An order from a month that has already been invoiced cannot be refunded.
- Balance a tenant admin allocated to you can only be spent. It cannot be refunded or invoiced.

## Invoices {#invoice}

Request an invoice per month under **Invoices** in [Billing]({{console}}/billing). A month's top-ups go on one invoice, and only months that have ended can be invoiced. The amount is calculated by the platform and shown on the request form. Invoices are issued by hand and sent to the email address you enter.
