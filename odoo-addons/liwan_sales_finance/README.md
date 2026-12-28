# liwan_sales_finance

Bridge (rank 5, `auto_install` on `liwan_sales` and `liwan_finance`): the route that makes a draft customer invoice, or a
down payment, from a confirmed staff order, and the links between the order and its invoices. It defines no model (R3) and
neither application names the other. It keeps the caller's authorization and the wire facts: the invoice, what may be billed
and the order's invoicing figures come from the Sales billing plan (`liwan.sales.billing`), which a gateway settlement uses
too. It extends the Sales hooks (`_liwan_staff_extras`, `_liwan_actions`, the settings parsers and wire extras), one Finance
hook (`account.move._liwan_detail_extras`) and stock's `account.move.action_post`, and reads stock's `sale.order`; it copies
none of their methods (R9).

## The route

`POST /api/v1/sales/orders/{id}/invoices` answers the staff order shape, whose `invoicing` lists the new invoice first. The
body is one of:

| Body | Makes |
| --- | --- |
| `{method: 'order'}` | An invoice of the invoiceable quantity, less the down payments already invoiced (stock's regular invoice with `deduct_down_payments`). Stock's `invoice_status` decides, so a posted deposit that covers the whole sale still leaves this final invoice, at zero |
| `{method: 'percent', percent}` | A down payment of 1 to 100 percent of the order total |
| `{method: 'amount', amount}` | A down payment of that total, taxes included, above zero |

The invoice is a draft customer invoice in finance (`account.move`, journal of the order's company, the order's currency,
customer and payment terms). The bridge never posts: finance staff post it under finance's own rules (period locks, ZATCA),
and a later regular invoice deducts the down payments, as stock does. An `Idempotency-Key` header repeats the first answer
instead of making a second invoice, as in finance. The creation is written in finance's audit trail (`invoice_created`).

## Who may do it

The route needs both applications in the plan (`sales.enabled` and `finance.enabled`, write) and, in the working company,
`sales.orders.confirm` (the right to take an order forward) and `finance.invoices.manage` (the right to draft a customer
invoice); no capability was invented. Neither capability alone suffices (403 `forbidden`), and an order the caller does not
read in Sales (another company or branch, or another salesperson's under `own` visibility) is 404.

Whose order they may invoice is a per-company policy, the setting `invoice_actor`:

- `owner` (the default): the order's salesperson or a holder of `sales.documents.assign`, the same actor rule Sales uses for
  confirm and cancel (`liwan.sales.visibility._liwan_acts_for`). Any other caller who reads the order gets 403 `forbidden`
  with `details.reason` `not_the_salesperson`, and `can_invoice` and `can_down_payment` are false for them.
- `any_biller`: any caller who reads the order and holds both capabilities, even if the order is a colleague's (an accountant
  who also sells invoices what the salesperson sold).

The policy is read on the server for the route and mirrored in `can_invoice` and `can_down_payment`.

## Refusals

| Case | Answer |
| --- | --- |
| Not readable by the caller | 404 `not_found` |
| An online order (not a staff document) | 403 `forbidden`, `details.reason` `online_order`: `liwan_payments` owns its invoicing, which stock does when it is paid (`sale.automatic_invoice`, on by default) |
| Not the caller's order while `invoice_actor` is `owner` | 403 `forbidden`, `details.reason` `not_the_salesperson` |
| Another request holds the order right now | 409 `conflict` (retry; see Concurrency) |
| Not confirmed (draft, sent, cancelled) | 422 `order_not_confirmed` |
| Nothing left to invoice: `{method: 'order'}` while stock's `invoice_status` is not `to invoice` (every quantity invoiced, or nothing due under the delivery policy); a down payment while no amount is left (all invoiced or drafted) | 422 `nothing_to_invoice` |
| A down payment while the setting refuses it | 422 `down_payment_refused` on `method` |
| `percent` outside 1 to 100, `amount` not above zero, a body with another key or a figure that does not suit its method | 422 `invalid` on the field |
| A down payment above what is left to invoice | 422 `invalid` on `percent` or `amount`, `details.max_amount` |
| A final invoice that deducts a down payment the order no longer holds (its deposit invoice was cancelled, or a credit note reduced what backs it) | 422 `invalid`; checked when the draft is made and again when it posts, naming the deposit invoice that left the ledger and the way back (reset it to draft and post it again) |
| A credit note, full or partial, that reverses a down payment invoice a live final invoice (draft or posted) deducts, whether the sale stands or was cancelled since. A final whose posted credit notes gave its deduction back deducts nothing and frees the deposit | 422 `invalid` at the note's post, naming the deposit invoice and the final: reset that final invoice to draft and cancel it first |
| A credit note on a down payment invoice in another currency than that invoice's | 422 `invalid` at the note's post, naming the credit note and the deposit invoice: a deposit is credited in its own currency |
| A credit note on a down payment invoice that posted credit notes already gave back whole, or one that gives back more than is left of it, whether the sale stands or was cancelled | 422 `invalid` at the note's post, naming the deposit invoice: nothing is left of it, or the note is more than what is left |
| A credit note that gives back a part of a down payment invoice no final deducts, while the sale stands | 422 `invalid` at the note's post, naming the deposit invoice: credit the whole deposit, or reset the deposit invoice to draft, edit it and post it again. A full credit note is allowed (the final then bills the whole sale), and once the sale is cancelled any part of what is left may be credited |
| A posted deposit invoice a live final invoice (draft or posted) deducts, reset to draft or cancelled | 422 `invalid`: reset that final invoice to draft and cancel it first. The bridge's `account.move.button_draft` and `button_cancel` enforce it on every path and for every caller, the superuser included, and cancelling the sale does not lift it |
| A posted credit note of a final invoice, reset to draft or cancelled, once the deposit that final deducts no longer holds what all its live finals would deduct without the note (the freed deposit was credited, reset to draft or cancelled since, or a new final deducts it again) | 422 `invalid`, naming the credit note, the deposit invoice and the finals that would deduct it: put the deposit back (post it again, or reset its credit notes to draft), or reset a final that deducts it to draft and cancel it, first. Same doors, same callers; while the deposit still holds the amount the note may leave, and the final deducts the deposit again |
| Another request holds the order of the deposit while it is reset, cancelled or credited, or while a credit note of the final that deducts it is reset or cancelled | 409 `conflict` (retry): the guards take the order lock of the billing plan before they read |
| The company has no sales journal (a branch has none of its own until one is made) | 422 `no_journal` on `journal_id` |
| Cancelling a branch order whose draft invoice is in a parent company's journal the caller cannot read | 422 `parent_journal` with finance's message; the action stays offered on the order |
| Either application not included | 403 `feature_not_included` |

## Concurrency

The route locks the order row (`lock_for_update(allow_referencing=True)`, the same `NO KEY UPDATE` lock Sales takes when a
payment confirms an order: the invoice only adds lines that point at the row) right after the caller is allowed to act on it
and reads the order again before it counts anything. The lock is the Sales billing plan's (`_liwan_lock`), so the gateway
settlement takes the same one on the same order. Two requests for one order therefore never both find room: the second finds the row held and
answers 409 `conflict` (the client may retry; with an `Idempotency-Key` a retry of the first request replays its answer), and
a later one finds the first invoice among the figures (422 `nothing_to_invoice`, or the down payment room that is left).
`tests/test_invoice_lock.py` pins that the lock is taken before the figures are read.

## What the order says

The staff order shape gains `invoicing`, `null` for a caller without `finance.invoices.read` in the order's company (and
while Finance is not included), so no number or amount leaves the server:

`{status, amount_invoiced, amount_credited, amount_drafted, amount_to_invoice, amount_paid, invoices, can_invoice, can_down_payment}`
in the order's currency.

- `invoices` (newest first): `{id, number, state, kind, payment_state, invoice_date, invoice_date_due, amount_total,
  amount_residual, currency}`; `number` is `null` until posted, `kind` is `invoice`, `down_payment` (every product line is
  one) or `credit_note` (found by the invoice it reverses).
- `amount_invoiced` and `amount_credited` count posted invoices and posted credit notes; `amount_drafted` counts draft
  invoices, which claim an amount until they are posted or cancelled (cancelling one gives it back); `amount_to_invoice` is
  the order total less both and never below zero while the order is confirmed. A credit note does not open it again, as in
  stock: finance drafts a new invoice if the credited work is billed again.
- `status`: `none` (not confirmed, a zero total, or nothing live to show), `to_invoice` (no live invoice yet), `partial`,
  `invoiced` (nothing left to invoice, even if every invoice is still a draft).
- `can_invoice` (the whole order) needs the rights above, a confirmed staff order and stock's own `invoice_status` to be
  `to invoice` (an undelivered good is not due under the delivery policy); `can_down_payment` needs an amount left and the
  setting.

The finance invoice detail gains `source_order: {id, number}`: the order the invoice (or the invoice a credit note reverses)
was made from, only for a caller who reads that order in Sales now (Sales is included, they hold `sales.read` in the
document's company and the visibility setting shows it to them); otherwise `null`.

## Payments and invoices

Money reaches an order through two doors and `amount_paid` counts one: what payments settled on the posted invoices, less
what posted credit notes gave back. The amounts come from the Sales billing plan, which counts the order's customer invoices
and credit notes only (no payments table, no elevated read), so the order's two doors cannot disagree.

- `sale.automatic_invoice` on (the LiwanOS default, set by `liwan_payments`): the settlement hook of `liwan_payments`
  (`payment.transaction._liwan_make_order_invoices`) sends a confirmed staff order to the Sales billing plan instead of billing it
  again. The plan settles the posted receivables of the order first and links them, then makes at most the one invoice the
  receipt still earns: stock's final invoice when the receipt pays the order whole and a quantity is left to invoice, else a
  down payment of what the receivables did not cover, within the amount the order has left to invoice. A sale already
  billed in full therefore gains no invoice when a late settlement arrives: the money settles the posted invoice,
  `amount_paid` counts it and `amount_to_invoice` stays zero. The invoices the plan makes are posted with it and reconciled
  with the payment; a repeated notification bills nothing more and applies its payment once. An invoice that is refused never
  undoes the payment: it is made by a later run of the finishing cron, through the same plan.
- Off: the transaction stays on the order and only the payment block of `liwan_sales` shows it. When staff make the
  invoice here, stock links the transaction to it, and when finance posts the invoice stock reconciles them: `amount_paid`
  counts the money from that moment. Until then `amount_paid` is 0 and the money is the order's `payment.amount_received`.
- A payment registered in finance on a posted invoice counts at once; a partial one counts its part. A credit note posted
  against an unpaid invoice cancels it (paid stays 0); money paid before the credit note stays paid and the credit note is
  open for finance to give back.

## Cancelling an invoiced order

The Sales state table gets one rule (`sale.order._liwan_actions`): an order with a posted invoice cannot be cancelled
(403 `transition_forbidden`, and `actions.cancel` is false): finance credits the invoice first. An order with only draft
invoices is cancelled by someone who may cancel them (`finance.invoices.manage` while `finance.enabled` can be written), and
stock cancels its drafts with it; a caller without that right, or while Finance is kept for reading only, does not get the
action. Cancelling a draft invoice in finance gives its amount back to
`amount_to_invoice`. A duplicate of an invoiced order carries no down payment line.

## Down payment lines

Stock records a down payment on the order itself: a section line and a line with `is_downpayment`, quantity zero, in
`order_line`. They are invoicing bookkeeping, so Sales hides them in its owning place (`sale.order._liwan_lines()`): the
staff `lines`, the public quotation shape and the quotation PDF (`_get_order_lines_to_report`) never list them, the lines
write cannot name or remove them, and `amount_total` does not change because of a down payment (the line has quantity zero).
`tests/test_down_payment_lines.py` pins each of these, and that a reopened or duplicated order shows only what was sold (a
reopened order keeps stock's own line in the database, tied to its invoice, and Sales still hides it).

## Setting

Two fields added to `liwan.sales.settings` (tenant scope, `sales.settings.manage`, through `PATCH /api/v1/sales/settings`),
present in the settings only while the tenant has Finance; writing either without Finance is 403 `feature_not_included`:

| Setting | Values | Default | Effect |
| --- | --- | --- | --- |
| `invoice_down_payment` | `allow`, `refuse` | `allow` | Read each time an invoice is made. `refuse`: only `{method: 'order'}` is accepted (422 `down_payment_refused`), `can_down_payment` is false |
| `invoice_actor` | `owner`, `any_biller` | `owner` | Read each time an invoice is made, on the server and in `can_invoice` and `can_down_payment`. `owner`: the order's salesperson or a holder of `sales.documents.assign`; `any_biller`: any caller who reads the order and holds both capabilities (see Who may do it) |

## Credit hold at delivery

`sale.order._liwan_delivery_hold` refuses a delivery with 422 `credit_limit_hold`, naming no figure and no customer, when
the finance credit mode of the order's company is `block` and the customer's other debt is above the limit. The rule, its
locks and the 409 `conflict` of a concurrent admission are owned by `liwan_finance` ("Customer credit limits").

## Credit hold before a payment

In `block` mode an order whose confirmation the limit would refuse takes no online payment (`_liwan_confirmation_held`, no lock):
the payer reads `not_payable`, and the staff who ask for its link get 422 `order_held`. An online order that asks to be paid
whole is exempt from the limit once paid, so it stays payable. A deposit whose checkout started before the limit was passed is
recorded: the order stays open with the cause `order_held` until its deadline, then its confirmation is tried once more, and it
is confirmed and invoiced or cancelled with the deposit due back.

## `sudo()`

The bridge has one elevated read, `account.move._liwan_ledger` (`self.sudo()`, kind `required` in
`tools/arch_documented_sudo.json`): the billing guards of `action_post`, `button_draft`, `button_cancel` and
`_liwan_require_backed_deductions` read the order lines behind an invoice through it, because stock's
`sale.sale_order_line_personal_rule` hides the lines of another salesperson from a caller whose Sales visibility is `own`,
and a guard that found no line would let a deducted deposit leave the ledger. It writes nothing but the order lock, and
only a refusal that names invoices (never the sale) leaves it. Every other read and write runs as the caller. The draft
invoice is made by the Sales billing plan
(`liwan.sales.billing._liwan_draft_invoice`), which runs stock's wizard elevated with the order's company, as stock itself
creates the invoice with `sudo()` so that a salesperson need not hold billing rights: the preparation reads `project.project`
(stock `sale_project`, readable only by project groups) and a branch session cannot read the root company's taxes, so a down
payment computed there would carry none. That is Sales' documented case (`own_design`, one site in `staff_billing.py`). The
elevation runs after every check, touches one order and its invoice, never posts, and the invoice returns in the caller's
environment.

## Stock entry points

`sale.advance.payment.inv` (`_create_invoices`, `_check_amount_is_positive`, `advance_payment_method`, `amount`,
`fixed_amount`, `deduct_down_payments`, `consolidated_billing`, `sale_order_ids`), `sale.order` (`_create_invoices`,
`_prepare_invoice`, `_get_invoiceable_lines`, `invoice_ids`, `invoice_status`), `sale.order.line._prepare_invoice_line` and
`account.move.line.is_downpayment` are pinned by `tests/test_stock_entry_points.py`, so a stock rename fails there; the
wizard is now called by the Sales billing plan, not by the bridge. The invoice takes its company's own sales journal from
`liwan_finance` (`account.move._search_default_journal`); `_prepare_invoice` is extended (a public hook) to drop a parent
company's journal a quotation template names. `account.move.action_post` is extended to refuse a final invoice whose deducted down
payment the order no longer holds or a credit note of a deposit a live final deducts (or of a part of one the standing sale
will deduct), and `button_draft` with
`button_cancel` to keep a posted deposit invoice a live final deducts on the ledger, and the posted credit note of a final
whose given-back deduction the deposit no longer holds.

## Both modes

Every route and field works in `saas` and `non_saas`. With either application off, the other shows nothing of the bridge: no
`invoicing` while Finance is off, no route and no setting.

## Tests

`python3 -B tools/odoo_test.py --addons liwan_sales_finance,liwan_sales,liwan_finance --no-dependents`, and the bridge job
`deploy/ci/odoo-bridge.sh liwan_sales_finance`.
