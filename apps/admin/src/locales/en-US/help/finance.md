# Finance

## Orders {#orders}

"Orders" has two lists:

- Top-ups: every top-up order and its status; checking and backfilling are here, see [Payment issues](#anomaly).
- Purchases: every prepaid order: a new plan, a renewal, a switch from pay-as-you-go to a plan, a public IP month. A plan whose instance never started because of a platform fault is returned to the balance and shows "Refunded".

Pay-as-you-go use has no orders; it is in the user's bills.

## Adjustments {#adjust}

An adjustment adds to or deducts from a user's balance directly: a positive amount adds, a negative one deducts. It takes effect on submission; there is no review step. The form shows the balance after the adjustment.

A reason is required and is written into the accounts. Every adjustment notifies the super admins and is written to the operation records.

Finance and super admins can adjust balances.

## Refunds {#refund}

1. The user submits a refund request.
2. Finance reviews it. "Approve" and "Reject" both need a review comment, which shows in the user's refund record.
3. After approval the money is paid out offline, and another finance admin clicks "Register payout" and enters the payout method and the transaction number. The user's balance is deducted only on registration.

The review and the registration cannot be done by the same account. An order that had a channel reversal cannot be refunded, and money that is already invoiced cannot be refunded until an invoice is [red-flushed](#redflush).

A request awaiting payout can be cancelled with "Cancel refund"; a reason is required, the balance is unchanged and the user can apply again.

## Invoices {#invoice}

Users invoice what they have consumed and paid for in cash, less what is already invoiced. Top-ups not yet used, credit added by adjustments and money received from a tenant do not count; money a tenant member allocates counts for the member who paid it.

New requests are "Pending":

- Issue by hand: issue the invoice in the tax system, then click "Issue" and enter its number, and its date when it is not today. The dialog shows the buyer as it must be printed. Then attach the PDF, OFD or XML with "Upload file" so the user can download it.
- Send to the e-invoice system: once an e-invoice system is set up under [Settings]({{console}}/settings) › Integrations › Invoices, "Send" hands the request over and the row shows "With the e-invoice system" until the result comes back. A refusal returns the request to "Pending" with the error and raises an alert; send it again or issue it by hand.
- Reject: with a reason; the user can request the amount again.

"Issue" is refused when the user has since invoiced more than they may, because a refund or a chargeback came later: reject the request.

A special invoice needs a company title with address, phone, bank and account; check them against the business licence.

The title, the receiving email and the buyer details are masked by default. Click "Show unmasked" to see them; no reason is asked and every view is written to the operation records. While they are shown, an export contains them unmasked too. The "Issue" dialog always shows the buyer in full and is recorded the same way.

## Red-flush {#redflush}

An issued invoice is red-flushed to correct it, or before money it covers is refunded. Its amount can then be invoiced again.

- A user's request shows as "Red-flushing". Red-flush the invoice in the tax system, then click "Complete red-flush" and enter the red invoice number. Or "Decline" with a reason: the invoice stays issued and the user is told why.
- To red-flush on your own, use "Red-flush" on an issued invoice. With a red invoice number it is recorded as done; without one, the e-invoice system that issued it applies for the red-letter confirmation and issues the red invoice.
- A special invoice the buyer has already used needs the buyer's red-letter confirmation. A user who has its number enters it with the request; it shows in the row. Handle such a red-flush in the tax system, then "Complete red-flush": the e-invoice system does not take it.
- After a red-flush, attach the red invoice's file with "Upload file".

A refund of money that is already invoiced is refused until an invoice is red-flushed.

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
