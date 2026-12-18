# Invoices and orders

Invoices for consumed money (saved titles, request, issue, red-flush, layout files, the e-invoice provider seam) and orders (prepaid purchases and top-up orders). Code lives in the billing module: `invoice_basis.py` (the amount rule), `invoices.py` (lifecycle), `invoice_titles.py`, `invoice_files.py`, `invoice_notices.py`, `invoice_dispatch.py` (provider hand-off), `invoice_providers/` (protocol and registry), `orders.py`. Cases in `apps/api/tests/test_invoices.py`, `test_invoice_provider.py`, `test_orders.py`.

## Data model

- `invoices`: `request_no` unique (`I` + UTC time + 8 hex), user_id, kind (ordinary / special; CHECK special ⇒ company title), title_type (personal / company), title, tax_id?, buyer_address? / buyer_phone? / buyer_bank? / buyer_account? (a copy of the title at request time), email, remark? (≤ 100), amount numeric(14,2) > 0 (tax included), item_name? / tax_rate? numeric(5,4) / tax_amount? (stamped at issue from the configuration), status (pending / issuing / issued / rejected / cancelled / reversing / reversed), provider? (`manual` or a registered provider), provider_serial? unique, provider_pending (a call is with the provider), attempts, last_error?, invoice_number?, issued_by? / issued_at?, reject_reason?, reverse_code? (title_error / amount_error / refund / other) / reverse_reason? / red_confirmation_no? / reverse_requested_at? / reverse_comment?, red_invoice_number?, reversed_by? / reversed_at?, title_id?, period? (requests made before amounts were consumption-based), idempotency_key (unique together with user_id), request_fingerprint, created_at, updated_at
- `invoice_titles`: user_id, title_type, name, tax_id?, address?, phone?, bank_name?, bank_account?, is_default (partial unique per user), created_at, updated_at; at most 20 per user
- `invoice_files`: invoice_id, role (blue = the invoice, red = its red-flush), format (pdf / ofd / xml), filename, content bytea, size, sha256, uploaded_by? (null = from the provider); UNIQUE(invoice_id, role, format), a new file replaces the old one
- `purchases`: `order_no` unique (`P` + UTC time + 8 hex), user_id, kind (instance_new / instance_convert / instance_renew / public_ip_new / public_ip_renew), amount ≥ 0, status (paid / refunded), refunded_amount, refunded_at?, ref_type (subscription / bill_public_ip) + ref_id (UNIQUE together), instance_id?, instance_name? (at purchase time), detail jsonb (period, period_count, unit_price, expires_at — or address, period_start, period_end), created_at

## Contract

| Endpoint                                                                      | Role / auth | Notes                                                                                                                                                                                                                                        |
| ----------------------------------------------------------------------------- | ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/v1/billing/invoices/summary`                                        | user        | `consumed`, `allocated`, `paid`, `basis`, `invoiced`, `available`, `shortfall`, `min_amount` (policy `invoice_min_amount`), `kinds` (the compliance profile's), `months` (net consumption per billing-zone month, last 12 with activity)     |
| `GET /api/v1/billing/invoice-titles` / `POST` / `PUT …/{title_id}` / `DELETE` | user        | Saved titles, default first. The first title becomes the default; `is_default` moves it; deleting the default promotes the newest. Company titles need a tax ID in the profile's format; personal titles drop every company field. 409 at 20 |
| `POST /api/v1/billing/invoices`                                               | user        | `{kind, title_id, amount?, email, remark?}` + Idempotency-Key → 201 (replay 200 + `X-Idempotent-Replay`, other parameters 409). `amount` omitted = everything available. 20/h per user                                                       |
| `GET /api/v1/billing/invoices` / `GET …/{invoice_id}`                         | user        | The caller's invoices with file metadata, cursor pagination                                                                                                                                                                                  |
| `POST /api/v1/billing/invoices/{invoice_id}/cancel`                           | user        | pending → cancelled                                                                                                                                                                                                                          |
| `POST /api/v1/billing/invoices/{invoice_id}/reverse`                          | user        | `{reason, note?, red_confirmation_no?}`: issued → reversing, waiting for finance                                                                                                                                                             |
| `GET /api/v1/billing/invoices/{invoice_id}/files/{file_id}`                   | user        | `{filename, content_type, content_base64}`                                                                                                                                                                                                   |
| `GET /api/v1/orders/purchases`                                                | user        | The caller's purchase orders, cursor pagination                                                                                                                                                                                              |
| `GET /api/v1/wallet/recharges` `?status=`                                     | user        | The caller's top-up orders with the paid refunds of each (`refunded`), cursor pagination                                                                                                                                                     |
| `POST /api/v1/wallet/recharges/{order_no}/close`                              | user        | pending → closed (`billing.orderNotPending` otherwise); a payment the channel reports later is credited as for any closed order                                                                                                              |
| `POST /api/v1/webhooks/invoice/{webhook_path}`                                | provider    | One route per registered provider with a callback; verify → `apply_result`                                                                                                                                                                   |

Admin endpoints are in [admin.md](./admin.md).

## Rules and invariants

### What can be invoiced

Only consumed money paid in cash (`invoice_basis.py`):

- **basis** = min(net consumption + net allocations out, net cash paid), floored at zero.
- **Net consumption** = consume postings − consumption reversals (positive `refund` postings: hourly fault corrections, unstarted subscriptions). Prepaid purchases count when paid.
- **Net allocations out** = tenant balance moves out − moves in: a move counts for the payer as spent, the recipient's received money offsets its own consumption, so moved money is invoiced once, by the payer.
- **Net cash paid** = paid top-ups without a pending or charged-back channel reversal − refund requests pending, approved or paid.
- **Invoiced** = invoices pending, issuing, issued or reversing. **available** = basis − invoiced; a negative difference is the **shortfall**: later consumption offsets it first, and an invoice cannot be issued while the owner has one (`billing.invoiceExceedsBasis`).
- Adjustments are neither consumption nor cash: credit a user was given or compensated with is spendable, not invoiceable.
- A request is at least `invoice_min_amount` and at most `available`, any amount in between; nothing waits for a month to end. Every write that adds to the invoiced total (request, issue) and every refund request takes the wallet row lock first, then the invoice row.

### Kinds and titles

- `ComplianceProfile.invoice_kinds`: `none` → ordinary only; `cn` → ordinary and special. A special invoice needs a company title with address, phone, bank and account (`special_ready`).
- Tax IDs follow `ComplianceProfile.invoice_tax_id_rule` (`cn_uscc`: the 18-character unified social credit code, upper-cased; otherwise 2–32 characters as typed).
- An invoice copies the title's fields; editing or deleting a title never changes an invoice.

### Lifecycle

| From      | To        | By                                                                                                                                  |
| --------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| pending   | issued    | finance records the number from the tax system (`provider = manual`)                                                                |
| pending   | issuing   | finance sends it, or automatic issue at request time (`invoice_auto_issue` with a provider)                                         |
| issuing   | issued    | the provider's outcome (files stored, user notified)                                                                                |
| issuing   | pending   | the provider refused it, or the call failed `TASK_ATTEMPTS` times: `last_error` set, admin notice `billing.invoice_provider_failed` |
| pending   | rejected  | finance, with a reason the user reads                                                                                               |
| pending   | cancelled | the user                                                                                                                            |
| issued    | reversing | the user's red-flush request, or finance sending it to the provider                                                                 |
| reversing | issued    | finance declines the request, with a reason the user reads                                                                          |
| reversing | reversed  | finance records the red invoice number, or the provider's outcome                                                                   |
| issued    | reversed  | finance records a red-flush made in the tax system                                                                                  |

- Issuing stamps `item_name`, `tax_rate` (the `invoice_tax_rate` percent) and `tax_amount` = amount × rate ÷ (1 + rate) through `core/money.tax_included`.
- Red-flush is always of the whole invoice; the amount is available again once reversed, so a correction is a red-flush plus a new request. For a special invoice the buyer already used, the buyer confirms the red-letter information first and the user enters its number.
- Files: blue files once issued, red files once reversed; PDF, OFD or XML checked by their leading bytes, at most 700 KiB, sent and returned as base64.

### Refunds

- A top-up refund is capped by the cash not yet invoiced (`paid − invoiced`) besides the order remainder, the available balance and the refundable balance ([payment.md](./payment.md)); beyond it the request is refused with `billing.refundInvoiced` (red-flush first) and the candidate list marks the order `invoiced`. The payout re-checks that paid cash still covers what is invoiced.

### E-invoice providers

- `invoice_providers/spec.py::PROVIDERS` is the registry; `manual` (no factory) is the only provider shipped, and the choices of the `invoice_provider` setting equal the registry (a test locks it). A provider implements `base.InvoiceProvider`: `issue(IssueRequest)` / `reverse(ReverseRequest)` return once the provider accepted the serial (a repeated serial must not issue twice), `query(serial)` reads the outcome, `parse_callback(headers, body)` verifies a pushed one; files come back as bytes.
- Hand-off: the outbox tasks `billing.invoice_issue` / `billing.invoice_reverse` (core worker, 5 attempts) carry the serial `<request_no>B<n>` / `<request_no>R<n>`; a stale serial is ignored. The job `invoice_provider_patrol` (every 2 minutes) queries calls older than 60 s; callbacks and queries share `apply_result`.
- The seller is the compliance group's company name, address and phone with `invoice_seller_tax_id` and `invoice_seller_bank`; the line is `invoice_item_name`, `invoice_tax_code` and the rate; `invoice_drawer` / `invoice_payee` / `invoice_reviewer` are passed through ([platform-config.md](./platform-config.md)).

### Orders

- One purchase order per prepaid row, written in the transaction of its debit: subscriptions (`charge_new` with the kind new or convert, `renew` for user and automatic renewal) and public IP periods (first period new, later ones renew). A subscription returned in full because it never ran (`refund_unstarted`) marks its order refunded.
- Pay-as-you-go use has hourly and daily bills, not orders.
