# Finance

## Adjustments {#adjust}

An adjustment adds to or deducts from a user's balance directly: a positive amount adds, a negative one deducts. It takes effect on submission; there is no review step. The form shows the balance after the adjustment.

A reason is required and is written into the accounts. Every adjustment notifies the super admins and is written to the operation records.

Finance and super admins can adjust balances.

## Refunds {#refund}

1. The user submits a refund request.
2. Finance reviews it. "Approve" and "Reject" both need a review comment, which shows in the user's refund record.
3. After approval the money is paid out offline, and another finance admin clicks "Register payout" and enters the payout method and the transaction number. The user's balance is deducted only on registration.

The review and the registration cannot be done by the same account. An order that had a channel reversal or already has an invoice cannot be refunded.

A request awaiting payout can be cancelled with "Cancel refund"; a reason is required, the balance is unchanged and the user can apply again.

## Invoices {#invoice}

After a user requests an invoice, finance issues it offline, comes back here and clicks "Issue" to register the invoice number; the user is notified.

A request that cannot be invoiced can be rejected with "Reject" and a reason; the user may request the same period again.

The title and the receiving email are masked by default. Click "Show unmasked" to see them; no reason is asked and every view is written to the operation records. While they are shown, an export contains them unmasked too.

## Payment issues {#anomaly}

The list holds five types:

- Payment result missing, closed on timeout, payment failed: click "Check" to ask the payment channel about the order. When the channel shows it paid with the same amount you can "Backfill"; a backfill needs a reason and credits the user's balance.
- Channel reversal: see [Channel reversals](#reversal).
- Negative balance: click "Adjust" to handle it.

## Channel reversals {#reversal}

When a payment channel reports that an order was reversed (a chargeback, for example), the amount is frozen first.

After checking, choose one of two under "Payment issues"; both need a reason:

- Release: it was a false report. The freeze is lifted and the balance stays unchanged.
- Charge back: the reversal is confirmed. The freeze is lifted and the same amount is deducted from the balance.

## Missed periods {#gap}

Billing is settled period by period. A period that was not settled appears under "Missed periods", and "Billing" on the platform status page reports it too.

Most of them can simply be settled with "Settle again"; several can be selected and settled together. For one that cannot be settled again, check it and use "Mark handled" with a note.
