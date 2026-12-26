# liwan_sales_subscriptions

Bridge (rank 5, `auto_install` on `liwan_sales` and `liwan_subscriptions`): a quotation that
carries subscription terms opens one subscription when it is confirmed, stays attached to it as its contract, and the money
the customer paid on it settles the subscription's invoices. It defines no model (R3), calls no `sudo()`, and neither
application names the other. This document describes what the code does today.

## The terms

A quotation with a `liwan_subscription_cycle` opens a subscription. Its neighbours on `sale.order` are
`liwan_founding_ends_on` (the first billing day; the founding period is the free days before it), the workspace
administrator's name and login, `liwan_subscription_workspace_slug` (the address the seller chose for the workspace, optional), and
`liwan_subscription_id` once opened (one contract per subscription, by a unique index).
None is copied by a duplicate. **Every product line of such a quotation is billed every cycle**: a one-time fee belongs on
another quotation. Sections, notes and lines of quantity 0 are not taken.

The PDF of the quotation prints the billing cycle and the first billing day, so the customer signs them.

### The agreed price

Subscriptions keeps a tax-exclusive price of one unit for one cycle, and Finance adds the tax on top of it. The price of a
line is its untaxed subtotal (discount included, a tax the price contains taken out) divided by its quantity and rounded
down. When the invoice of these prices, computed by stock's tax engine with the order's taxes, would exceed the order's total,
prices are lowered one halala at a time until it does not. A customer who paid the whole quotation in advance is never left
owing a rounding difference; the invoice may be a few halalas less than the quotation.

This holds while the taxes of the products and the VAT registration of the company stay what they were on the quotation.
Finance computes the tax when it makes the invoice, so a company that registers for VAT during the founding period adds the
tax on top of a prepaid deal, and the difference stays to pay.

## When a quotation can open

One check answers, writes nothing, and refuses with 422 `invalid` and `details.reason`:

| `reason` | Meaning |
| --- | --- |
| `subscriptions_closed` | Subscriptions cannot be written in this plan |
| `currency` | the quotation is not in the company's currency |
| `administrator_missing` | the quotation was cancelled, which dropped the administrator, and reopened, or it still has an older login that is no email: save the terms again |
| `seller_not_allowed` | the person it would open in the name of does not hold `subscriptions.manage` in the company, or the salesperson cannot own a subscription |
| `customer_unavailable` | the customer's company is not a customer that person can pick |
| `customer_has_live_subscription` | the settings allow one live subscription per customer and there is one |
| `no_product_line`, `quantity_not_whole`, `price_negative`, `product_repeated` | the lines are not what a subscription takes |
| `product_unavailable`, `product_code_missing` | Subscriptions does not sell the line's product or variant, or it has no code |

It runs when the terms are saved (the lines are judged once there are any), after a quotation was sent or its link shared
(a refusal undoes the send, its mail included) and again when the subscription opens. Before the customer answers, the
**salesperson** is the one judged, whoever saves or sends: the customer's answer or payment may open the subscription in
their name.

## How a tenant uses it

A quotation with terms follows the Sales settings like any other quotation. A tenant that wants a customer's acceptance to
open the subscription at once turns on "acceptance confirms the order" (`acceptance_confirms`) in the Sales settings. With it
off, which is the default, a staff member confirms the accepted quotation and that opens it. Each quotation keeps the setting
it was sent under. This applies to Liwan's own workspace too.

## States

| Situation | What happens |
| --- | --- |
| Accepted or signed, `acceptance_confirms` on | the acceptance confirms the order and opens the subscription in the same transaction |
| Accepted or signed, `acceptance_confirms` off | the answer and the signature are recorded and the order stays `sent` with its terms and administrator; nothing opens until staff confirm it |
| Asks to be paid | the payment confirms and opens under both settings, before or after the acceptance or the signature, as Sales confirms today |
| Confirmed by staff | opens too, from a draft as well |
| Declined, cancelled | nothing opens, and the administrator's name and login and the chosen address are dropped from the order |
| Expired | nothing opens. When the validity date passes between the acceptance and the staff confirm, Sales refuses the confirm (422 `quotation_expired`): staff reopen the quotation, which clears the answer and the signature and keeps the terms, extend its validity date and send it to be answered again |
| Answered, notified or confirmed again | nothing more opens: an order has at most one subscription |
| Raced | the order row is locked first: the second one gets 409 `conflict` (`details.reason` `being_confirmed`), or fails serialization and is run again |
| Cannot open (held) | the order stays `sent`, the acceptance or the payment stays recorded, `problem` names the reason, and staff confirm it once it is fixed; a paid one is also confirmed by the next hourly run (cause `order_held` of `liwan_payments`). While it cannot open no payment of it is offered (`_liwan_confirmation_held`). A staff confirm answers 422 `subscription_not_opened` with `details.reason`. A paid one asks for attention (`payment_awaits_confirmation`) |
| The agreed first billing day passed before the confirmation | the subscription bills from the day of the confirmation |
| Subscription opened | the order is never reopened (a returning customer gets a new quotation) and is not cancelled; nothing of its money is refundable in Sales, except [once it ended with a refund due](#what-sales-gives-back) |
| Subscription ended before its first billing day, no charge invoiced or settled | the order may be cancelled, and Sales' own rule then lets all its money that is still open go back |

The subscription is created by the person who confirms when they hold `subscriptions.manage`, else by the order's
salesperson, whose deal it is and whose capability is checked again then, with no elevation left on. The system user counts
as nobody. The administrator's name and login and the chosen address move to the subscription and are cleared on the order; the cycle and the
agreed day stay as what the customer signed.

Sales invoices nothing of an order with terms, which the bridge marks `liwan_billed_elsewhere` (the hook of Sales): its quantity, amount and room to invoice are 0, so neither a settled
payment (`sale.automatic_invoice`) nor the invoice route makes a deposit or a final invoice, and the customer's credit to
invoice does not count it.

## The prepayment

`account.payment.liwan_subscription_id` is the subscription a payment prepays. The payments of the order's own done
transactions are handed over once each, when the subscription opens and after each later payment is recorded. The
subscription is locked before they are written, so an invoice being posted and a payment being handed over never miss each
other. A refund recorded in Sales is reconciled with the payment it gives back, at the hand-over when it came before the
confirmation and as it is recorded afterwards, so only the money kept prepays. A hand-over that is refused after the payment is
recorded never undoes the payment: it is tried again every hour, also once the order is cancelled, while the money is open
(`liwan_payments`, "A receipt is always recorded").

When an invoice of the subscription is reported created (inside its posting), the open lines of the handed payments are
reconciled with it on the same receivable account, whoever posts it: the hourly run or an accountant. An invoice settled whole
is reported paid by `liwan_subscriptions_finance`, and the subscription becomes active. What the invoice does not need waits for
the next ones. An error is not caught: a prepaid invoice that could not be settled is not posted, and never sent as unpaid.

### When the delivery fails

Subscriptions keeps a failed delivery 72 hours, then announces the refund (`refund_due`, `refund_due_at`) or that no payment is
left to refund (`delivery_unpaid`). Beside the paid charges it counts prepaid money that is open, and prepaid money that the invoice of
any charge not settled `paid` took, less what was paid out on the credit notes of that invoice. So a deal paid in advance is
announced as due before its first invoice, one paid by half as well while that invoice is open, and a payment that arrives after
`delivery_unpaid` on a subscription that is still live is announced by the next hourly run. Activating or covering the subscription by hand settles the charge
`manual` and leaves its invoice open: the half on it still counts. Once the invoice is paid its charge decides, and a refunded
one is not counted again. The mark stays while any prepaid money is left, a few halalas included, even after the refund of a
charge.

Ending the subscription gives no money back, so an ended one whose delivery failed and that still holds money is announced as due
too. Money refunded in Sales before the 72 hours are over is not: `delivery_unpaid` is sent and the clock stops; after a partial
refund the rest is due.

The mark only announces; a person gives the money back:

- Ended, and the money is open: record the refund in Sales, on the confirmed order as it is or on the cancelled one.
- Otherwise: Finance. An invoiced period goes back by a credit note paid out in money, and what is left of the prepayment by an
  outbound payment to the customer that the accountant allocates to it.

A refund recorded in Sales, or the refund of a charge, that leaves nothing clears the mark, and the clock of an ended
subscription with it.

### Money that arrives after the end

A customer may finish a checkout that was opened before staff confirmed the order by hand, once the subscription has ended. The
payment is handed over like any other, also when the order was cancelled in between, and all of it is due at once, whether a
delivery failed or not, except what goes to the invoice of a period that was served unpaid (below): in the same transaction `refund_due_at` is set (kept when it was set already) and the team is told
`payment_on_ended` (a bell each and one mail). While `subscriptions.enabled` is closed the mark is made and the team is not told; the
first hourly run after it opens sends one notice, for the last arrival, unless the money was given back by then.

- An invoice of the subscription that is still open takes the late payment first. The money is due all the same, unless the invoice
  bills a period that was served although it was unpaid (a cheque had paused its grace, see `liwan_subscriptions_finance`) and no
  delivery failed: it then settles that period, nothing of it is due and the team is not told; only what is left over is due and told.
  When an accountant takes it off that invoice again it is open, and due from the next hourly run on. For any other invoice what the invoice
  took is Finance's to give back, by a credit note paid out in money, and Sales offers only what it did not need. The same holds
  when a receipt, a credit or a second checkout pays that invoice after the end, whoever recorded it.
- Every arrival is told once, to the whole team, the seller included; the arrivals of a time when `subscriptions.enabled` was closed
  are told together, by one notice. A payment that pays the invoice is one arrival. When a receipt or a credit in Finance completes the
  invoice, it marks and tells unless a mark stands and money due was held already, on that invoice or beside it: then the team knows
  and only the seller is rung, also while `subscriptions.enabled` is closed. The same goes for a payment from the invoice's own pay link.
  After an accountant returned that money by hand the mark is only left over, and the receipt or the credit is told.
- The 72-hour clock of a failed delivery stops, unless money is held for a period that was settled before the end: the failed
  delivery owes that one too. The clock then goes on and `refund_due` is sent when it is over, unless that period was refunded before. The mark stays until the late money
  and that period are both given back, in any order.
- Money on the invoice of a period settled by hand is not owed back when the subscription ended without a failed delivery: that
  period was delivered. The same goes for a receipt or a credit that pays that invoice after the end. After a failed delivery it is
  owed. A charge paid and delivered before the end is not owed back either.
- Only a refund recorded in Sales, or the refund of an invoice that Finance reports, clears the mark, when it leaves nothing. What
  an accountant does by hand never clears it (see the limits).
- Money the subscription already held when it ended without a failed delivery is not announced (see the limits). A late payment
  makes it due together with the new money.

### What Sales gives back

Nothing while the subscription is live. Once it has ended with a refund due, whatever made it due, or the order was cancelled,
Sales offers what the order received less its refunds, and never more than what is still open of its payments in the books. The
stored amount follows every reconciliation, cancellation and reset of those payments, so what an accountant paid out and allocated,
or cancelled, is not offered, and is offered again when that is undone.

- **A payout that is not allocated is not seen.** When an accountant records the money going back to the customer and does not
  allocate that payment to the one it returns, the received payment stays open in the books and Sales still offers it: check
  Finance before recording a refund, or allocate the payout. Sales counts only its own payments and recorded refunds, on any
  quotation.
- **Old and late money go back together.** Say 300 was open when the subscription ended, and 300 arrived late: Sales offers 600. By
  default a refund is the whole amount or nothing, so a refund of 300 is refused ("the whole amount due at once") and one of 600 is
  accepted. Where the tenant allows any part (`refund_amounts` `any`, for the company or the product), 300 is accepted and 300
  stays due. To return the late payment alone under the default, Finance pays it out and allocates the payout to it.

Sales records a refund on the newest payment. When an invoice took that one, the refund is reconciled with the other open
payments of the subscription, so it leaves nothing open and cannot be recorded twice.

## Routes

Every route needs both features (`sales.enabled`, `subscriptions.enabled`) and all the capabilities named.

| Route | Capabilities | Answer |
| --- | --- | --- |
| `GET /api/v1/sales/orders/<id>/subscription` | `sales.read`, `subscriptions.read` | `{terms, problem, subscription}` |
| `PUT` the same | `sales.quotations.manage`, `subscriptions.manage` | the same shape; the body is exactly `{cycle, founding_ends_on, admin_name, admin_login}` and optionally `workspace_slug` (left out or null: none), on the caller's own editable draft |
| `DELETE` the same | as `PUT` | the same shape, without terms |
| `GET /api/v1/subscriptions/<id>/contract` | `subscriptions.read`, `sales.read` | the quotation, what it received and how it was signed; 404 when the caller cannot read it in Sales |
| `GET /api/v1/subscriptions/<id>/contract/pdf` | as above | the signed quotation |

The contracts are in `packages/contracts/src/sales/subscription.ts`. The tenant export has one dataset of the orders with terms.

## Personal data

The administrator is a person, named on a quotation only until its subscription opens or it is cancelled. An erase of the
customer is refused (409 `erase_incomplete`, reason `open_subscription_terms`) while a quotation of theirs still names one,
before anything is written: remove the terms or cancel the quotation first. The customer's data export has a sheet of those
quotations.

## Limits

- Without `liwan_subscriptions_finance` no invoice exists: a prepayment is shown on the contract but covers nothing by itself,
  and the seller activates the subscription by hand.
- No VAT document is issued for a prepayment before the first invoice.
- **Money already held when a subscription ends without a failed delivery is not announced**: no mark, no notice, on whatever
  day it ends. Sales gives it back once the order is cancelled, which is possible only when the subscription ended before its first
  billing day with nothing invoiced or settled. Otherwise Sales gives nothing back, and Finance returns it if the company decides so.
- A prepaid subscription that ends on or after its first billing day without an invoice (no founding days, or no Finance)
  and whose delivery failed is announced as due, and Sales or Finance returns the money.
- What an accountant returns by hand in Finance, or the cancellation of the prepayment, does not clear a refund mark, whatever made it:
  `refund_due_at` stays, while a refund is refused from then on (`_liwan_refund_allowed()` answers no after the first billing
  day). Handing a due refund to Finance is part P4e of the plan, and clearing the mark belongs there. An outbound payment that is
  not allocated to the prepayment leaves the money open, so it still counts as due, and Sales still offers it for refund.
- **One notice too many after a payout by hand.** The delivery failed, the period was settled by hand with prepaid money on its invoice,
  and late money arrived after the end. When an accountant then takes the prepaid part off the invoice and pays it out by hand within the
  72 hours, the clock does not see it and goes on: while the late money is still held, one `refund_due` is sent for it, although the team
  was told of it by `payment_on_ended`.
- **A payment from the pay link of an invoice that is already paid is told to nobody.** It stays as open credit of the customer in Finance:
  it is not handed to the subscription and settles no invoice, so nothing is marked. An automatic charge captured then rings the seller
  (`double_payment`).
- **Money that opens again** (a payout unallocated or cancelled, a payment posted again). While the mark stands it is due again at
  once, without a second notice. When a refund had cleared the mark, the next hourly run marks it again and tells the team. That holds for
  all open money of an ended subscription that a payment reached after its end, whenever the money that opens again was received: a
  payment that an accountant takes off the invoice of a delivered period is open money too. A refund that Finance reported stays recorded when its payout is undone, so what was paid on that invoice is not marked again.
- With `payments.enabled` off a late payment is still recorded, marked and told, but recording a refund in Sales answers 403. The money
  then goes back from Finance, by an outbound payment that the accountant allocates to the late one, or from Sales once the feature is
  on again.
- The erase preview does not announce `open_subscription_terms`; the erase itself refuses, as for a live subscription.
- A customer who opens only the link of the quotation sees neither the billing cycle nor the first billing day: the public page
  does not carry them, because `dump_public_quotation` has no hook for a bridge, and only the PDF states them. Terms should not
  be offered to customers before that page carries them.
- Finance refuses to reset or cancel an invoice that has payments (422 `has_payments`), but an accountant may unallocate,
  cancel or reset the prepayment itself. The paid invoice is then unpaid, and posting it again does not take the money back,
  because it is not reported created a second time. A posted prepayment stays marked for the subscription: the accountant
  allocates it again in Finance, else the next invoice takes it. A cancelled one settles nothing.
- The money is settled only on the receivable account it was recorded on; an invoice on another one is refused at posting.
  No LiwanOS route or screen changes a customer's receivable account: it changes only through server-side work, such as a
  script or a chart load, and is set back the same way.
  Once the subscription is open (ended early, the order cancelled), recording a refund in Sales after the account changed is
  refused whole (422 `invalid`): set the account back, then record it again.
- A refund recorded on another account before the confirmation is accepted, and the hand-over that the confirmation runs is
  refused: a staff confirm answers 422 `invalid`; an acceptance that would confirm the order is refused the same way and not
  recorded; a payment that would confirm it is recorded, the order stays `sent`, and the confirmation is tried again every hour.
  To end it: set the customer's account back, cancel the refund's payment in Finance, record the same amount there as a
  new outbound payment to the customer, allocate it to the prepayment, then confirm or wait for the next run. `liwan_payments` posting a refund on the account of the
  payment it gives back would end both refusals (follow-up).
- After an activation or a cover by hand, money the customer adds on the order does not go to the invoice left open: it waits
  for the next invoice or for an accountant who allocates it.

## Both modes

Everything works in `saas` and `non_saas`. With either feature off the five routes answer 403, and a quotation with terms is
neither sent nor confirmed while Subscriptions is closed.
