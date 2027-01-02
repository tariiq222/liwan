# liwan_payments

Shared service (rank 3) for online payments. The tenant is its own merchant: it opens its
own account with a gateway and connects it here; LiwanOS never receives, holds or pays out
tenant money. Feature `payments.enabled` (catalog tier `payments`).

A customer pays a posted invoice or an online order on the public pay page (`/pay/<kind>/<id>`)
through the tenant's own live gateway (Paymob or Moyasar; one in test mode only on a test installation, "Providers"); the gateway's webhook and return are relayed
to the provider's controller. Staff record the refunds the tenant makes at its gateway ("Refunds").

## Online orders

An online order is a stock quotation that a selling application opens for its customer through
`liwan.payments.service` (no HTTP): `_liwan_new_order(company, partner, prepayment_percent)`,
`_liwan_add_line(order, product, quantity)`, `_liwan_orders_of(lines)`,
`_liwan_request_cancel(orders, requested_by_customer, service_start)`, `_liwan_summary(order)`,
`_liwan_payment_path(document)`, and the refund rules of a product it sells: `_liwan_refund_rules(product)`
and `_liwan_set_refund_rules(product, refund_policy, refund_amounts, refund_tiers)`. No method takes a price or an amount:
the product's price and the stock order computation decide them. Before it makes anything, `_liwan_new_order` asks
`_liwan_require_order_invoicing(company, partner)`, as a buy link does before it is issued and on every step of its buyer. It
allows everything here; an addon overrides it to refuse, with `InvoicingRefused(reason, message)`, an order whose payment could
not be invoiced. `liwan_finance` refuses a company registered for VAT whose sales journal is not linked to ZATCA. Staff read
422 `invalid` with `details.reason`; a public route answers its own generic refusal, because the reason describes the
tenant's tax setup. An order that already exists keeps its pay page (`/pay/order/<id>`), and its payments are recorded; the
buy link it came from still leads its buyer back to it until its deadline, and confirming the same quote again answers its
order, paid or not, while the product is still sold. While the buyer is unknown, invoicing closes a buy link only when no buyer
could be invoiced and no order of the link may still be paid. On the public routes of a buy link, a product no longer sold and a
tenant that can take no payment for it (invoicing refused, no live gateway, no sales journal) answer alike: 422 `invalid` with
`details.reason` `buy_link_unavailable`, and no word of the setup, which staff read when they issue a link. `liwan_sales` asks
`_liwan_require_order_invoicing` too before it sends or shares a quotation that asks for payment.
The order asks to be paid online (all of it, or a deposit), asks for no signature, and stock confirms it once paid (and invoices it
when the tenant keeps "invoice when paid" on). The application keeps a link to the order line it
added; this addon has no field pointing at any application.

An online order has no salesperson, whoever is responsible for its customer (`res.partner.user_id`), so everyone who reads
Sales sees it. When it is made, an invoice from an order takes the order's salesperson, or none when the order has none;
any other invoice takes the internal user who made it, or none when a portal or public user did
(`_compute_invoice_default_sale_person`). If Finance later changes the customer
of an invoice that has no salesperson, the user who makes the change takes it, never the employee responsible for the
customer. A final invoice that comes out negative, which stock turns into a credit note and computes again, keeps the order's
salesperson; when the order has none it takes the user who made it, never the employee responsible for the customer. Stock
would name that employee, and its personal rule for the salesman group would open Finance's invoices to them. An order without
a salesperson gets no upsell activity either (`_create_upsell_activity`): stock would assign it to that employee.

A line keeps the taxes stock computed for the product in the order's company, so stock's one establishment-wide
tax mode (`res.company.account_price_include`) decides whether the price the seller typed is charged whole or has
the tax added on top; the order service creates no tax and rewrites none. The one LiwanOS rule, that a line of an
establishment not registered for VAT carries no tax, lives in `liwan_orders` on the stock tax compute of
`sale.order.line`, not here; it installs itself with `liwan_api` and `sale`.

An order still unpaid at its deadline (the company's unpaid-order expiry, 60 minutes by default) is
cancelled by a cron every five minutes through stock `_action_cancel`; an order with a payment on its
way or not recorded yet, or a checkout opened in the last 15 minutes, waits for a later run. A payment that arrives after
cancellation is recorded and makes the refund due; it is never refused or refunded automatically.

Money is never left in limbo. A payment the gateway reported as pending or authorized holds its
order for a day. A received payment holds it until it is recorded, however long that takes, and is shown as
needing attention after an hour. No pay link is offered for an order that could not be invoiced once paid (invoice when
paid on, and no sales journal of the company's own: a parent's never serves a branch), nor for one that its payment could not confirm
(`sale.order._liwan_confirmation_held`, 422 `order_held` for the staff who ask for the link).

"Invoice when paid" is one choice for the tenant. While a company is registered for VAT it cannot be switched off (422
`invoice_when_paid_required`), and registering a company switches it on: an advance it receives owes a tax invoice.

### A receipt is always recorded

A captured amount always ends as one posted payment entry (`models/payment_receipt.py`). Stock confirms the order and makes and
posts its invoice before it creates that entry, so a refusal of either undid the entry too. Here each of the two runs in a
savepoint of its own (`_check_amount_and_confirm_order`, `_invoice_sale_orders`), and so does what listens to a recorded
payment (`_liwan_after_receipt`). A refusal is undone alone and leaves its cause on the receipt; a conflict with another
transaction is no refusal: the whole recording is undone and runs again. The confirmation e-mail is sent once the savepoint is out.
Applications take their own orders over through `_liwan_confirm_paid_order`, `_liwan_make_order_invoices` and
`_liwan_mail_confirmation`.

| `liwan_invoice_cause` of a receipt | The order | What the payer reads |
| --- | --- | --- |
| empty | nothing waits | `paid`, invoice `issued` (null when none is made: the tenant invoices by hand, or the order owes none) |
| `pending`: not tried yet, or not by whoever brought the payment | confirmed | `paid`, invoice `preparing` |
| `not_linked` of `liwan_finance`: the sales journal is not linked to ZATCA | confirmed | `paid`, invoice `preparing` |
| `other`: the invoice was refused, or nothing could take the money although the order owes it something | confirmed | `paid`, invoice `preparing` |
| any of these: the order was cancelled and keeps money that has no invoice | cancelled | `cancelled` |
| `follow_up`: what listens to the payment (`_liwan_after_receipt`) refused it | confirmed, or cancelled with money due back | `paid`, invoice `issued` or null; `cancelled` |
| `order_refused`, and `order_held` of `liwan_sales` | open until its deadline | `under_review` |

The payer never reads the cause. The cron `ir_cron_finish_due_invoices` (hourly, and at once for a `pending` receipt) records
every captured payment and refund that has no entry yet and finishes every receipt and refund with a cause, the longest untried first
(a new one before all), each once a run and in a transaction of its own, without an age limit. Stock's own retry stops after four
days; this one does not. One tried less than `RETRY_AFTER` (55 minutes) ago rests until the next run: Odoo calls a cron again at once
while records remain, so a backlog that only fails would never let it end. Only the first refusal of each is logged as an error.

`needs_attention` of an order, and its list filter, name both kinds once the money is an hour old: not recorded yet, or recorded and
still waiting for a cause. A refund of the order counts by the same rule, an hour after it was made (`needs_a_person`).

#### What a receipt waits for

One rule decides it, `sale.order._liwan_due_receipts()`: a receipt waits while some of its own money is open
(`_liwan_open_amount`: its residual after what it was matched with and what was given back) and its order owes it something. A
receipt with nothing open never waits, whatever its order owes. With money open:

| The order | It owes | The receipt | The next run | What ends the wait |
| --- | --- | --- | --- | --- |
| open, holds what it asks | its confirmation, refused | waits, `order_refused` | confirms again | the confirmation, the deadline, a refund below what it asks |
| the same, held (`_liwan_confirmation_held`) | its confirmation | waits, `order_held` | nothing | the release, the deadline, the expiry or reopening of the quotation, a refund below what it asks |
| open, holds less than it asks, or has to be signed first | nothing yet | no cause | nothing | (the next payment or the signature confirms it) |
| a staff quotation that expired, or was reopened | nothing: the money is due back | no cause; a held one that expired gets one note | nothing | |
| confirmed | the match with a posted invoice | `pending` until it is tried | matches it | the match; what is left of the receipt is read again |
| confirmed | a draft invoice | waits | nothing is made beside it | the draft is posted (matched), cancelled or deleted (invoiced) |
| confirmed | an invoice | waits: `pending`, or why it was refused | invoices the open money, for no more than the order owes | the invoice |
| confirmed | any of the three, and nothing can take the money (the invoice is on another account) | waits, `other` | tries again | a person |
| confirmed | nothing (paid twice, or invoiced by another addon) | no cause | nothing | |
| cancelled | nothing: the money is due back | no cause, but `order_held` and `follow_up` stay | tells who listens (`follow_up`) | the refund |
| cancelled, keeps money (`liwan_retained_amount`) | an invoice for it (`_liwan_invoice_owed`) | keeps its cause, or gets `pending` | nothing: it stays flagged; issuing its invoice comes with the final-invoice part | nothing yet: a refund takes only what is due back, never the kept part, so the order stays flagged (`needs_attention`) until the final-invoice part ships and issues the invoice of what it keeps |

"Confirmed" reads as "owes nothing" while the tenant invoices by hand. `ReceiptTable` in `tests/receipt_common.py` runs these rows
for an online order here and for a staff order in `liwan_sales`.

`liwan.payments.service._liwan_finish_order(order)` is the run: it confirms the order if it is still open, then uses the open money
of each receipt that waits, the oldest first. A deposit invoice is linked to that receipt alone; the final one is made when the
payments up to it pay the order whole. The first refusal stops the rest and is the cause of every receipt that waits, and of no other.
Who listens to a receipt is told in every run, also while its invoice is refused.

`payment.transaction._liwan_reconcile_own_refunds()` takes what went back of a payment off it in the ledger, before an invoice is
posted for it or matched with it. A payment recorded without a journal entry can be matched with nothing: its posted invoices count
as paid by it, and claim no other receipt. A refund is no receipt: the rule neither gives it a cause nor clears one. Its own
cause means that nobody finished it yet or that its credit note waits ("Refunds"); the same cron finishes it through
`_liwan_finish_refund`. A refund of a payment without an order never has one.

An order is invoiced only for what `sale.order._liwan_invoice_owed()` answers: by default what it received and must invoice, less
what it invoiced and has not credited. `_liwan_make_order_invoices`, the one step that makes an invoice at the payment and in the
cron, asks it. An addon that invoices its orders itself overrides it to answer zero for them: the payment is
recorded and stays open, the order is confirmed, and nothing waits or is tried again. A staff order of `liwan_sales` answers with the
room of its own billing plan, which asks the same question before it makes an invoice.

Every recording and every finish changes the order's row first (`liwan_finish_revision`), so of two at once the second
waits, fails serialization and runs again on what the first one left.

#### A document that was not mailed yet

Stock mails an invoice only within two days of the payment. What holds one back may end later: no mail sender, a customer without an
address, a tenant that was not active, a ZATCA answer. So the same cron, once its receipts and refunds are done, offers the posted
documents that were not mailed (`is_move_sent`) to `account.move._liwan_mail_online_documents`, the shared entry of "Mail of a document"
that also tells the staff of a document only they can deliver:

- It takes the invoices of the recorded payments of confirmed orders, the credit notes linked to the recorded refunds of any
  order (`MAILED_DOCUMENTS`), and the notes of what nobody paid of a cancelled order, which no refund is linked to (`UNPAID_CREDIT`). This run is the only one that mails a credit note by itself; recording a refund wakes it.
- The payment or refund is of the last 30 days (`MAIL_WINDOW`), or its last try is. A try can match an old payment with an old
  document, so it counts only for a document dated inside those 30 days. The date of the document plays no part when the payment or
  refund itself is recent: a credit note older than 30 days is mailed when its refund is recorded within the last 30 days. The note
  of an unpaid part has no refund, so its own date is of the last 30 days. Each document is judged by itself: an old invoice is
  left out and never hides a newer one of the same payment.
- It does nothing while the tenant invoices by hand, as stock's own run, or may not act outward. That holds for the credit notes too:
  such a tenant mails its documents itself.
- It offers `MAIL_BATCH` documents a call, the orders in random order and the documents of one order as they were made, and commits after each. A batch that mailed something is offered again for
  what the call left; one that mailed nothing is over for this run. If a call fails, each of its documents is offered alone.
- The receipts take the time of the run first. When the time is over, Odoo is asked to call again at once only if something was mailed
  or there was no time to try, so a backlog that can never be mailed lets the run end and waits for the next hour.

While the confirmation is held (`_liwan_confirmation_held`) no run tries it; the first run after it is released does. An order that
received what it asks and is still open at its deadline is finished once more, then cancelled, and the money is due back. A cancelled order owes no invoice, so its causes are cleared, unless it keeps money that has
none; `order_held` and `follow_up` stay until nothing is due back. The cron tries only the second again, so what listens to the payment
of a cancelled order hears of it once it can.

## Gateway keys

The Paymob secret, HMAC and API keys and the Moyasar secret key and webhook secret are stored encrypted
(`liwan_core.models.secret_box`, purpose `liwan_payments`). The `LIWAN_SECRET_KEYS` ring holds the masters; new ciphertext starts with the
`LIWAN_SECRET_KEY_ID` in use. Set the original master as `k1` before upgrading an existing database.
The key fields are computed views over the ciphertext columns, so provider code reads plaintext and a
DB dump holds none. `data/neutralize.sql` empties the ciphertext columns of a neutralized copy.

## Reconciliation

A cron every 15 minutes (`_liwan_cron_reconcile_checkouts`) asks each gateway the provider registry offers
about every checkout it still references: Paymob through its order inquiry, Moyasar by fetching the hosted
invoice (`GET /invoices/<id>`). A checkout is a transaction of such a gateway (`operation` `online_redirect`, no parent transaction, so no refund child and no
other operation) that has a gateway reference and is `draft`, `pending` or `error`. A checkout declined to
`error` is asked too, because a payer can be captured on a retry of the same Paymob order after the decline.
Each run asks at most 50 checkouts, never-asked and longest-unasked first:

- Under a day old: from 30 minutes after creation, with no hourly limit, in 40 of the 50 slots.
- A day old or more: at most one inquiry per checkout per hour, in the other 10 slots.

A slot one group cannot use goes to the other. Only a checkout the run actually asks is stamped
(`liwan_gateway_checked_at`): the stamp is committed and the row's lock released before the request goes out.

The answer counts as a capture only when Paymob reports an explicit `success` (not `pending`) for the same
Paymob order id and merchant reference, with the original amount in exact minor units and the original
currency. That shape is strict: every checked field must come in the type Paymob's documentation gives, and it
has not been verified against the live merchant account. It must be verified there before the cron is relied
on. A recognized capture settles through the same path as the webhook, once. Every other answer (a decline,
pending, a missing or malformed answer, a 404, another 4xx, a 5xx or a timeout) is unknown: it changes
nothing and the checkout stays eligible, except the one guard listed under Known limits. Nothing closes a
checkout by itself. An unanswered gateway checkout also holds its order from expiring for two hours.
[Paymob documents this inquiry](https://developers.paymob.com/paymob-docs/developers/transaction-inquiry-apis/transaction-inquiry/by-order-id-or-reference)
as returning the last transaction of the order (read from the documentation, not verified against a live
account); the cron takes `success` and `pending` from that answer and treats no other field as proof that the
order expired, was cancelled or was refunded.

A signed webhook that arrives while the cron is settling is not acknowledged, and a replay after the settlement
records nothing more, so the two together record one payment. A narrow known change covers a browser return or
a webhook that arrives during that settlement: Odoo's request retry takes the request again, up to five
attempts in all with a random wait between them, and if they run out the payer's browser gets a 500 instead of
the status page. The money is safe and the cron settles it; no test drives the attempts to their end. A late
capture on a cancelled order records the receipt without reopening the order. A replacement checkout neither
closes nor rebinds its predecessor, and when both are captured each is recorded once and the second amount is
due back; nothing is refunded automatically. The customer UI has no state for an unknown answer: it never shows
as paid, expired, cancelled or refunded.

From a day old on, every inquiry that does not confirm the capture writes one structured warning (level
`WARNING`, logger `odoo.addons.liwan_payments.models.payment_transaction`) whose whole message is a JSON
object with exactly `tenant_database`, `company_id`, `provider_order_id`, `transaction_id` and `reason_code`.
A mismatch (another order, reference, amount or currency, a checkout changed under the inquiry, a document of
another company) warns at any age. Under a day, only a failed request is logged, as an info line carrying the
reference and the error class only. The operator procedure is in
[deploy/OPERATIONS.md](../../deploy/OPERATIONS.md#gateway-checkout-reconciliation). No action stops the
polling of one checkout, and clearing its reference or forcing its state must not be used to silence it.

Known limits:

- A checkout Paymob never closes is asked once an hour for good.
- One inquiry in flight can overrun the cron's time budget, and that budget is not tested.
- The one-minor-unit boundary of the amount check is not pinned by a test.
- No test proves that a legitimate checkout of a second company settles with its own credentials.
- A transaction whose reference is not a numeric Paymob order id is still selected; its inquiry fails
  before any request (`inquiry_failed`), it is never recovered, and from a day old it warns hourly for as
  long as it lives.
- The accepted answer shape is strict and taken from Paymob's documentation. If the live account sends a
  checked field in another type (`success` as a string, `amount_cents` as a float), every capture reads as
  an invalid response (`invalid_response`): nothing settles, and only the hourly warning from a day old says
  so. Verify the shape on the merchant account before the cron is relied on; no test sends a field in
  another type.
- One guard breaks the rule that an unknown answer changes nothing: when the strict amount check and stock's
  own amount validation disagree, on a rounding boundary, stock moves the checkout to `error`, the receipt is
  not recorded, the inquiry ends with `capture_not_confirmed`, and the checkout stays eligible.

Evidence, all with simulated Paymob answers:

- `tests/test_reconciliation.py`: the declined-then-captured checkout, the hourly limit, the 40/10 split with
  lending, every unknown answer, the order, reference, amount and currency mismatches, the late capture, the
  replacement checkout, the race with the signed webhook on real cursors, and
  `test_the_cron_commits_the_stamp_and_releases_the_lock_before_the_request`.
- `tests/test_gateway_callbacks.py`: the signed webhook after the cron and the cron after the webhook.
- The logs: `test_the_checkout_start_logs_no_payer_data_or_client_secret` in `tests/test_payer.py`, and
  `test_failed_post_processing_logs_the_exception_class` and
  `test_inquiry_provider_log_redacts_all_response_shapes` in `tests/test_reconciliation.py`.

The `company_mismatch`, `checkout_changed`, `already_posted`, `capture_not_confirmed` and `settlement_deferred`
guards have no test of their own. Not verified: production data, the real Paymob account's answers, and the
delivery of the warning to a named operator.

Moyasar's answer counts as a capture only when the invoice has the checkout's invoice id, its transaction
reference in `metadata.liwan_reference`, the exact amount in halalas and SAR, and a `paid` or `captured`
payment with the same amount and currency. The cron settles nothing else: a decline, an initiated or authorized
payment and any malformed answer change nothing, with the same warnings as Paymob. Evidence:
`tests/test_moyasar.py` (`TestMoyasarReconciliation`), with simulated Moyasar answers. Not verified against a
live Moyasar account.

## Moyasar callbacks

Odoo has no Moyasar module, so `controllers/moyasar.py` holds its two routes, reached only through the relay:
`/payment/moyasar/webhook` (POST JSON) and `/payment/moyasar/return` (GET). In the Moyasar dashboard the tenant
registers the webhook URL `https://<tenant host>/payment/moyasar/webhook` and its secret token, and enters the
same token as `moyasar_webhook_secret`. Moyasar signs nothing. The webhook compares the notification's
`secret_token` in constant time with that secret and refuses a mismatch (403), then refuses an event whose
`live` flag is not the mode of the stored secret key (`sk_live_` or `sk_test_`), whatever the gateway's state,
so a payment on its way is recorded after the gateway is switched off. Replacing the key with one of the other
mode strands the open checkouts of the old mode. The invoice's `success_url` and `back_url` are the return URL
with the transaction `reference`; no `callback_url` is sent, because Moyasar POSTs it unauthenticated
([docs](https://docs.moyasar.com/api/invoices/01-create-invoice)). The return never reads the status Moyasar
appends, and asks Moyasar only for an unsettled checkout, only when a payment `id` is named, and at most once
every 30 seconds per checkout. Both then fetch the invoice from Moyasar with the tenant's secret key and settle from that answer
only, under the same lock and replay guard as Paymob: a paid or captured payment completes the checkout, an
authorized one leaves it pending, a failed or expired one marks the attempt failed, and a refunded or voided one
never confirms a capture. A webhook that cannot reach Moyasar answers 503, so Moyasar sends it again.

A hosted invoice expires when the document may start another checkout (15 minutes, `OPEN_CHECKOUT`), and a new
checkout of the document first cancels at Moyasar (`PUT /invoices/<id>/cancel`) its earlier Moyasar invoices that
have not expired (`_liwan_release_earlier_checkouts`). When Moyasar refuses a cancel, that invoice is fetched and
settled first: a paid one is recorded and the new start answers 409 `not_payable` (returned, not raised, so the
recording is kept); an unpaid one, or one that cannot be fetched (logged by reference and error class), lets the
new checkout start. A refusal is logged by reference and HTTP status. A capture that reached an earlier invoice
anyway is still recorded once and becomes due back.
A cancelled invoice stays eligible for the reconciliation, which keeps asking about it like an unanswered Paymob
checkout. Moyasar
logs carry the provider id and the HTTP status only. The relay checks the webhook body's shape before the
controller reads it (`NOTIFICATION_SHAPES` in `controllers/hooks.py`). Evidence: `tests/test_moyasar.py`.

## Saved cards

A payer may let LiwanOS keep a card at the gateway for later charges without the payer (off-session). Card data goes
from the payer's browser to the gateway and never to LiwanOS. This part holds the model and the charge; the payer's
setup routes are `controllers/cards.py` and `models/card_setup_service.py`.

What each gateway supports (public documentation read on 2026-12-22; "not documented" means nothing is guessed):

| | Moyasar | Paymob (KSA) |
| --- | --- | --- |
| Save a card | Yes: `POST /v1/tokens` from the browser with the publishable key, 3-D Secure on the first save | No |
| Charge a saved card | Yes: `POST /v1/payments` with `source: {type: token}`, 3-D Secure off | No |
| Idempotent retry | Yes: `given_id` becomes the payment id; `GET /v1/payments/{id}` finds it | No |
| Delete a card | Yes: `DELETE /v1/tokens/{id}` | No |

Paymob is marked as not supporting saved cards (`saved_cards` in `provider_registry.py`, `payment.provider._liwan_supports_saved_cards`).
Saving needs the payer to tick save inside Paymob's own checkout and a token callback whose HMAC guide was not
verified; the merchant-initiated pay request (path, body, base URL, 3-D Secure and CVV behaviour, response) and the
deletion of a token are not documented on the official pages that could be read. No Paymob token can exist here.

Moyasar points that are not documented, and what the code does about each: the exact shape of a payment that waits for
3-D Secure (a payment whose status is `initiated` stays an open attempt and is never ended on that alone; only an answer
that carries `source.transaction_url` is a 3-D Secure demand, which is voided at the gateway (`POST /payments/{id}/void`)
and ends the attempt once a fresh `GET /payments/{given_id}` says the payment is failed, voided, refunded or expired; the
page address is never read further, stored or logged); how long a `given_id` is remembered (an open attempt is
asked about by `GET /payments/{given_id}`, and sent again with the same key only when the gateway has no such payment);
the HTTP status of deleting an unknown token (404 is read as already deleted, any other refusal keeps the card); and the
hosted invoice has no save-card option, so a card is added in a separate step, not during the invoice checkout.

Design.

- `payment.token` (stock) gets `liwan_consent_at`; a card of an offered gateway cannot exist without it (a constraint), and
  `payment.token._liwan_save_card(partner, provider, gateway_token, consent_at)` is the only creator. `gateway_token` is what
  `provider._liwan_moyasar_fetch_token(token_id)` returned for the token the browser created, fetched with the tenant's
  secret key and checked strictly (id, status, brand, last four digits, metadata). A gateway token belongs to one customer
  (unique per provider; saving it again for the same customer returns the same card, for another is refused with
  `CardRefused.reason == 'other_owner'`). The save takes the gateway's shared lock (a transaction advisory lock; a change
  of the gateway's mode or keys holds it exclusively, so neither runs inside the other: `provider_busy`), reads the
  gateway's committed state and secret key again under it, and refuses a token whose `key_fingerprint` (the digest of
  the key that fetched it) is not the key now in force (`provider_changed`), so no card outlives the key that can delete
  it. The card setup accepts only a gateway of the statement's own company, not a parent's, so every saved card is chargeable. `provider_ref` is the gateway's token id, `payment_details` the last four digits.
  No card number, expiry, name or security code is stored.
- Deleting at the gateway has one place: `payment.token._handle_archiving`, which stock calls, elevated, before every
  `active = False` write. So archiving a saved card by any path (our own `_liwan_remove`, a change of a gateway's mode,
  a payment method being deactivated, the privacy erase of `liwan_payments_customers`) deletes the token at the gateway
  first; a gateway 404 counts as deleted, any other failure raises `CardRemovalFailed` and nothing is archived (the erase
  is refused as a whole). `_liwan_remove()` then archives the card, replaces `provider_ref` by `removed:<id>` and clears
  `payment_details`, so neither the gateway id nor the last digits outlive it. The row is never deleted: a charge under way
  may reference it.
- Changing a gateway that holds saved cards (providers API, 19.0.1.10.0; assumed default, owner to confirm). A PATCH that
  would change the mode or replace the Moyasar secret key while the provider has active saved cards is refused with 422
  `cards_exist` (`details.count`) unless the body carries `remove_cards: true`. With it, everything that can be checked
  without the gateway runs first (unknown fields, required credentials, the secret and publishable keys that will be in
  force against the target mode, then the new secret key at the gateway itself, so a mistyped key removes no card); then at
  most 50 cards are removed per request with the keys still in force, one cursor per card that commits at once (a later
  failure restores no card the gateway already deleted); the request holds the gateway's exclusive lock from its start to
  its commit (409 `provider_busy` while a card is being saved or charged); while cards remain the
  answer is 422 `cards_remaining` (`details.count`) and the tenant repeats the request; only when none remain are the new
  keys and the mode applied and the gateway check run, and a failure of that check then rolls back the settings only. The
  removal precedes every key write, so a 404 from the gateway really means it does not know the token. A removal the
  gateway refuses is 422 `cards_not_removed`. A new secret key is refused with 422 `charges_unresolved` while an
  off-session charge of the gateway younger than 24 hours is still a draft: a lookup of that charge by another account's
  key would read 404 ("no such payment") for a payment that exists. The block is bounded: before it is decided, every open
  charge (at most 50 lookups a request, never-asked attempts first; more than 50 open overdue attempts does not refuse the
  key change, and a repeat progresses, since every payment found is settled and committed and every other overdue attempt
  looked up is stamped as asked on a cursor that commits at once). Any earlier ask of an overdue attempt counts, the
  15-minute cron's own included (it stamps the attempt in `_liwan_charge_resolve` before every ask, even one refused for
  the key). An overdue attempt beyond the first 50 looked up in a request, asked earlier more than two minutes ago, ends
  without a new lookup as `key_replaced`; a payment captured for one of those is found only by a person checking Moyasar
  (a documented limit). A never-asked or freshly asked one still waits. Each attempt looked up is looked up by its key, and one still open after 24 hours, and not asked about in the last
  two minutes, is ended as `error` / `key_replaced` (never asked about or sent again). The ending runs on the request's own
  transaction, under the attempt's row lock, right before the key is written (a payment found for it is settled there
  first), so any refusal before or after the write leaves the attempt open and in the cron; a request that sends the
  key the gateway already holds looks up and ends nothing. When the stored key is refused by the gateway (401 or 403, a key
  regenerated or revoked there), the new key, which the gateway has just accepted, replaces it for those lookups and for
  the card deletions of the same request, so the key can still be replaced. Only definite answers count: a payment found,
  or a deletion that answers 204. A 404 to the new key is never read as "never sent" or "token gone" (it may be another
  account): the charge stays open, and a card the new key cannot delete keeps the request at 422 `cards_not_removed`.
  Forgetting such a card locally without the gateway's deletion is an owner decision and is not built. The `sudo()` of
  this path are `_liwan_payments_release_cards` and `_liwan_payments_set_credentials`, after the capability and company checks.
- `liwan.payments.service._liwan_charge_invoice(invoice, token=None)` answers a plain dict
  `{state, reason, transaction_id}` (plus `response_code` for a decline that names one). States and reasons: `paid`;
  `in_progress` (`in_progress`); `failed` (`declined`, `authentication_required`, `gateway_refused`); `unknown`
  (`unreachable`, `key_replaced`: an earlier attempt of the invoice was ended by a change of the gateway's key while its
  outcome was unknown, so every charge of the invoice answers `unknown` until a person checks Moyasar); `refused`, nothing attempted (`no_card`, `not_supported`, `not_payable`, `already_paid`, `busy`,
  `token_other_owner`). Reasons are codes, never the gateway's text. The card must be active, of a gateway that takes payments and
  keeps cards, of the invoice's company, and saved for the customer the invoice is booked on, or for the invoice's own
  contact while that contact still belongs to that customer: never a sibling contact ("Whose row it is" below).
- One attempt, one transaction (`operation = 'offline'`, `liwan_given_id` a fresh UUID). Step one runs on a cursor of its
  own, read committed: it locks the invoice and the card (`LockError` is `busy`), reads the earlier attempts and the
  invoice's hosted checkouts, and creates the one new attempt after touching the invoice row (a real row change: a hosted
  checkout that starts on an older snapshot has its lock refused by Postgres, so it cannot miss the attempt), then commits
  and releases the locks. Step two is the gateway request with no lock held. Step three locks the attempt on a
  read-committed cursor, validates the answer (payment id equals the key, exact amount in halalas, currency, reference),
  settles it through stock `_process` and commits; recording the payment on the invoice then runs on a second cursor with
  the default isolation, after the attempt's row is locked there. A payment received but not yet recorded (the recording
  failed; the stock cron retries it) answers `in_progress`, never `paid`. A refusal (HTTP 4xx other than 408, 409, 425 and
  429) ends the attempt; no answer, any transport failure, HTTP 5xx, those statuses or an unreadable body leave it a `draft`
  (unknown outcome), which is asked about, and sent again only with the same key.
- Any hosted checkout of the invoice (`online_redirect`, any gateway) blocks the charge with `in_progress` while it is
  younger than 15 minutes in a state the gateway can still pay (draft, pending or error: a declined Moyasar invoice stays
  payable until it expires, a Paymob order can be captured on a retry) or while it has no answer yet (two hours). An
  unresolved off-session draft younger than 24 hours makes the payer service refuse a new hosted checkout
  (`CheckoutOpen`), so the payer cannot pay on both paths at once.
- An open attempt younger than 120 seconds answers `in_progress`; an older one is asked about first
  (`GET /payments/{given_id}`). Resolves are serialized: under the attempt's row lock, one asked about less than 120 seconds
  ago is skipped (`in_progress`) and the ask is stamped before the request. Found, the payment is settled and reported. A
  404 proves nothing, so the same request may be sent again with the same `given_id` (the gateway returns the first result
  if the original landed late, else processes it once), but only after the invoice and the attempt are locked and
  everything that made the first request lawful is checked again: the attempt is still open and younger than 24 hours, the
  invoice is still payable for the same amount and currency, the card is still active and the invoice's, and no other
  payment of the invoice is on its way or open on a hosted page. If any check fails nothing is sent and the attempt ends
  as `error` / `not_resent` (`failed` / `not_resent`). A 4xx answer to a resend does not fail the attempt by itself: the
  gateway is asked by the key first (found, it is settled; 404, the attempt ends as `gateway_refused`; anything else is
  `unknown`). Any other failure of the ask is `unknown` and no new attempt starts. A payment the gateway holds
  `initiated` without a 3-D Secure demand stays a `draft` for as long as it stays so (answer `in_progress`, asked again,
  never voided, never ended by age, and no second charge starts beside it); one found paid or captured is recorded as done
  (once), one found failed, expired or voided ends as `error`. A payment that demands 3-D Secure (its answer carries
  `source.transaction_url`) is voided at the gateway at once and asked about again; only when that ask says it is failed,
  voided, refunded or expired does the attempt end, as `error` / `authentication_required` (`failed` /
  `authentication_required`), and it then blocks neither a new attempt nor the payer's hosted checkout. When the void
  cannot be confirmed (the gateway refuses it, or the answer does not come) the attempt stays a `draft` with
  `authentication_required` as a hint: that call reports `failed` / `authentication_required` once, every later call
  `in_progress`, and the cron tries the void again; a later answer that says failed, voided, refunded or expired ends it
  as `authentication_required` too, and it stays in the 30-day watch. Meanwhile the payer's hosted checkout of the same
  document may be blocked for up to 24 hours (the charge was never captured, so the money is safe). So a new attempt
  starts only after every earlier one is final, and a call that names another card than an older open attempt's leaves
  that attempt alone (`in_progress`). A recorded or received payment makes the next call `already_paid` or `in_progress`.
- The cron `ir_cron_resolve_card_charges` (every 15 minutes) asks the same way about drafts older than five minutes, at
  most 50 a run, longest unasked first, and, once an hour for 30 days after they were created, about attempts that ended
  as `authentication_required`: a capture that still arrives is recorded (stock allows `error` to `done`) and the attempt's
  `liwan_charge_reason` becomes `paid_after_ended`, the flag the refund part reads to make the money due back.
- Initiation and outcome recording have separate gates. New Moyasar payment requests, resends and 3-D Secure voids
  require both outward permission and `payments.enabled`. When either gate closes, a 404 leaves the existing attempt
  unknown and open without resending, and a 3-D Secure demand remains pending without voiding. The exact GET of a
  registered offline attempt, and an authenticated webhook's exact existing hosted invoice, may still record money
  in `active`, `payment_suspended` or `expired` states even with the payments feature closed. Demo, vendor suspension
  and unknown/future lifecycle states permit no such inquiry. The 30-day watch for an already ended 3-D Secure attempt
  remains in place.
- Immediately before Moyasar transport, both the caller's policy and a fresh committed policy must authorize the
  exact request. A caller-local denial always wins, including uncommitted restrictions. The fresh policy read is the
  send decision: a closure committed before that read wins; no database lock spans the network, and a later closure
  cannot revoke an already authorized/in-flight request. Its existing receipt settles the outcome; uncertainty never
  justifies a blind retry.
- Caller contract. The caller runs on an elevated environment (the gateway keys and the token and transaction models are
  system-only); the cursors of the charge take the caller's user, context and elevation, so this addon adds no `sudo()`
  for it. The charge commits on its own cursors: a caller that created or changed the invoice in its own transaction
  commits first (the cursors cannot see it otherwise) and reads the invoice in a new transaction afterwards (its own
  snapshot predates the work).
- The card setup return address is `/pay/cards/return` with no query: it carries neither the statement nor its access
  token. The page that serves it restores its statement and access token from the browser's own storage; that page is
  the statement portal's. The setup state (signed with `odoo.tools.hmac`, scope `liwan_payments.card_setup`) travels in the token's
  metadata.
- `moyasar_publishable_key` is the public half of the account (`pk_test_` or `pk_live_`, checked against the mode when set),
  stored as is. It is the one credential a gateway is configured without (`optional_credentials` in the registry).
- Logs carry the provider id, the HTTP status, the transaction reference and a reason code only, never a token or key id,
  a `given_id`, a key, card data or the gateway's text.

Limits. An attempt ended as `key_replaced` is not resolved by this code: whether Moyasar captured it is unknown, the
invoice's off-session charges answer `unknown` for good and a person has to check the gateway and the invoice (owner
follow-up: how that manual reconciliation is done and recorded); the payer's hosted checkout is not blocked by it, and a capture that still reaches it is recorded and flagged `paid_after_ended`. A
payment the gateway keeps `initiated` without a 3-D Secure demand is never ended by this code and holds the
payer's hosted checkout only for 24 hours; a capture after that is recorded and flagged as any late payment. Whether the
void of an `initiated` payment is accepted by Moyasar is not documented: it is tried, and its answer is never trusted, only
the confirming lookup. A late capture of an ended attempt is recorded for 30 days after the attempt was created. An
`authorized`-only or `pending` attempt is never captured by this code and stays open. A reopened invoice after a
refund answers `already_paid` until the refund part (P7g) handles it. Nothing here refunds: a payment that arrives paid
after an attempt was ended is recorded and flagged `paid_after_ended`, not paired with a refund. The web settings screen
has no control for `remove_cards` yet. A hosted checkout older than 15 minutes with an answer, or older
than two hours without one, no longer blocks the charge. A buy link, refunds and renewal logic
are later parts.

Evidence: `tests/test_saved_cards.py` (token and consent, strict token shape, every refusal reason, a paid charge recorded
and `already_paid` after it, decline then retry as a new attempt, 4xx, 5xx, timeout, transport failures and retryable
statuses as unknown outcomes, an unknown outcome never sent again, an old draft found, resent with its own key or ended
when its card is gone, a payment demanding 3-D Secure voided and ended only on the gateway's confirmation, a payment left initiated never ended by age or charged beside, a late capture of an ended attempt recorded and flagged, an older attempt of another card left alone, the
hosted checkout and the charge blocking each other, ownership by partner, the cron, removal and the provider state change
removing cards first, a mistyped new key removing no card, a key replaced after the open charges were looked up (at most 50 lookups a request, bounded at 24 hours, `key_replaced` after it and only in the transaction of the key write, never by a refused request or for the key the gateway already holds, a payment found while its row was locked settled before the ending, a refused stored key replaced through the new one), no log line with a token, key or given id,
and on real committed cursors the invoice lock, one request for two calls in one window, the survival of the record after
the caller's rollback, and the gateway's lock between a change of its keys and a save or charge, with a token fetched before a key change refused) and `tests/test_card_setup.py`.

## Statement portal

A customer reaches everything it owes the company through one secret link, `/pay/statement/<id>?access_token=<token>`.
The row is the link (`liwan.payments.statement`, one per customer and root company): issuing creates it, rotating replaces
its token, revoking deletes it, and it never expires. The token is 32 random bytes, stored encrypted (`secret_box`, purpose
`liwan_payments.statement`) because staff copy the link again later. `data/neutralize.sql` deletes every row, the tenant
export names the model as credentials, and the privacy erase of `liwan_payments_customers` deletes the row.

`models/statement_service.py` holds the rules:

- Opening. `_liwan_statement_open(id, token)` is the only elevation: the visitor has no session. An unknown id, a wrong,
  malformed, rotated or revoked token, a customer that became a contact of another one and a portal the company switched
  off are the same not-found, and `uniform_refusal` (`controllers/statements.py`) gives a switched-off feature that same
  404. A valid link is told what is wrong (409, 422, 429).
- What the link shows. The posted customer invoices, the received or refunded payments and the saved cards of the customer
  in the root company, the invoices and payments of its active branches too. "Whose row it is" below says which rows are the
  customer's. An invoice or card outside these is a missing one, also for paying and settling. An invoice of an archived
  branch is outside, while its own pay link keeps working and a payment already started is recorded with its credit (where the
  branch uses the root's chart: stock posts nothing on an account that belongs to an archived company alone). The customer's
  credit still counts the archived branch, or its debts there would become money to spend.
- Budgets. Each request that proves the token is counted on a cursor of its own, so a refused one counts too: 120 a minute
  for every route, and 10 a minute for the four POST routes, which may reach a gateway (`liwan.api.public.limit`).
- Paying uses the payer service's `_liwan_start`, so the portal and the invoice's own link share one open checkout. A start
  changes the document's row right after locking it: a start on an older snapshot is refused by Postgres and replayed, so it
  sees the checkout it would have missed. The portal charges the invoice less the customer's credit ("The customer's
  credit" below).
- Cards. A new card is saved only where `statement_cards` is on and a gateway of the root company that takes payments keeps cards with
  a publishable key; removing one always works, at the gateway first (`card_not_removed` keeps it here).
- Staff. Issuing and replacing a link tell its address, which shows the root company and every branch. They need the right in
  the root company and in each active branch. With the right in the root company alone, reading tells when the link was issued
  and no address (`path` is null), and revoking works. The right in a company is
  `payments.links.manage` with `finance.invoices.read`, or with `access.roles.manage` and `payments.settings.manage` (a
  system administrator there) while that company's own `system_admin_links` is on: the root's setting does not cover a branch. A branch counts whether or not it has rows of
  the customer, and one the person is no member of refuses. The live branch policy decides: a role held in the branch
  counts in every mode, a role of the parent only in `inherited` mode where the branch inherits it. An archived branch does
  not count, since nobody works in it and the link shows none of its rows. The session may work in any company where the person
  manages links. A role that a branch only inherits is judged while working in the root company: in the branch's own session
  the product does not know it and answers 403 `forbidden` first. A contact is refused.

### Whose row it is

The statement follows the ledger. A row belongs to customer X when its receivable journal items are booked on X
(`line.partner_id.commercial_partner_id`) and it names or settles nothing booked on anyone else. When these facts
disagree, nobody sees the row. The rule is one SQL domain in `models/statement_service.py`.

These new documents are booked where the document they come from is, so the facts agree from the start:

- A credit or debit note of an invoice whose contact has left the customer is addressed to the invoiced customer
  (`account.move.create`).
- A gateway payment or refund is booked on the customer of the invoices it settles, else of the payment it refunds, else
  of its online orders when they have one customer (`payment.transaction._create_payment`), not on the contact's present
  customer.

Odoo re-books all items of a partner together when its parent changes, so an invoice and what settles it stay together.
The exception is a receipt booked on the contact itself: it goes with the contact while the invoice it settled stays (D1).

Any other new document of a moved contact is booked on the contact's present customer. A document made before the move stays
with its customer: `liwan_finance` addresses its invoices and notes to that customer and `liwan_payments_customers` its
orders and quotations, so saving a draft or invoicing an order after the move changes no owner.

| Row (contact C of A moves to B, or leaves) | Owner | Moved by Odoo |
| --- | --- | --- |
| Invoice; its notes, payments and refunds, early or late | A | no |
| Payment or refund of an online order without an invoice, early or late | A | no |
| Receipt booked on A | A | no |
| Receipt booked on C, unallocated | C's present customer | yes |
| Receipt booked on C that settled A's invoice | nobody | yes |
| Rows of a contact that was a company of its own and no longer is | A, the parent | no, its items name a contact of A again |
| Saved card | the partner it was saved for | no |
| Invoice pay link | whoever holds the invoice's token | no |

- A customer that becomes a contact of B (`liwan_customers` refuses it while the customer has documents): its rows are B's
  and its own link is a 404. Re-booked entries do not come
  back if it later leaves.
- A company filed under a parent that is no longer marked as one gives its rows to the parent, whose cards may then
  pay its invoices. Its own card is on no statement, and may still be charged for an invoice addressed to it.
- Archiving a customer moves nothing and the link keeps working. A customer who is paying a branch's invoice from the
  statement while the branch is archived comes back to a not-found page; the payment itself is recorded. A partner merge gives the rows to the surviving partner; LiwanOS
  offers no merge.
- Posted documents do not change company and a branch does not change root; each root company has its own link.
- Credit notes are never listed. One applied to an invoice shows as a lower amount due on it; an open one is part of the
  customer's credit. A payment names only invoices the link shows. Money recorded only as a bank statement line never
  appears under payments; it lowers the invoice it is matched with, or is part of the credit.
- A saved card is charged only for an invoice booked on the card's customer. The card may also be the invoice contact's
  own, while that contact still belongs to that customer. `_liwan_charge_card` checks this at charge time and again
  before a resend.

### The customer's credit

Owner decision, 2026-12-24: the customer's credit is a line of its own on the statement and is deducted from the amount
due, never below zero; "pay" on the statement charges the net amount. Owner decision of the same day: when that net payment
is recorded, LiwanOS applies the deducted credit to the invoice in the ledger ("Applied in the ledger" below).

`_liwan_statement_account` computes the account on every read and every start. The only thing stored is
`payment.transaction.liwan_statement_credit`, what one payment left out when it started.

What counts, per currency: the net of the customer's open posted receivable items in the root company and its branches that
are not invoices, never below zero. Currencies are not mixed.

- Credits: the open part of a credit note, a receipt (matched at the bank or not), an opening entry or a bank line booked
  on the receivable. A rejected or cancelled receipt is none, even while its entry is still posted.
- Debits always reduce it: a refund paid out, an opening debt.
- The money of an online order is netted per order (per set of orders, when one payment covers several) and currency. A net
  credit is held for the order's own invoice and is no credit of the customer. A net debit reduces the customer's credit:
  a refund whose credit note was refused stays open until that note is posted, and must use it up.
- Nobody's: a credit matched with another customer's item, a payment that names another customer's document, a note that
  reverses one.
- Not in the ledger yet, so not counted: drafts and gateway payments that are pending or authorized. Money on a liability
  account is not counted either.
- With `liwan_finance`, credit that a cheque gave is held back until the bank collects the cheque: its unallocated part; on
  the credit notes of an invoice, what the cheque settled of that invoice, once for all its notes and at most what is open
  of them (the final credit note of a sales order counts against the invoices of the lines it bills, such as a down
  payment); and a debt that is no invoice, such as a refund paid out, that staff matched with the cheque. Finance answers
  the amount in `_liwan_statement_uncollected_credit` and owns when a cheque is collected
  (`account.payment._liwan_uncollected`).
- Not held back: a credit note that names no invoice and bills no order line of one, and credit that staff already matched
  with another invoice. An invoice the cheque settles is not due while the cheque waits; a bounce makes it due again.
  Limits: a credit note on a normal final invoice looks only at that invoice. If staff edit the note to exceed what the
  final itself collected, the part that also returns a down payment paid by a waiting cheque counts as credit until the
  cheque clears; a bounce makes the down payment due again. Held back too much: if staff match a waiting cheque with a
  cancelled online order's refund instead of matching the refund with its receipt, up to the cheque's amount of the
  customer's other credit is held until the cheque clears.

How it is deducted: from the open invoices, oldest due first. A payment on its way or an open checkout holds its amount of
the invoice, and only the rest takes credit, so the deductions computed together never exceed the credit. The balance shows
the whole credit, also while part of it waits for such a payment. An invoice the credit covers is `covered`: it has no
payment options and a start answers 409 `not_payable`; the customer may close it with the credit (below). When an online payment of the customer still
settles a part of it, its page shows the amount paid and the receipt, as a paid invoice does.

A net payment made from the statement changes no other invoice's deduction: invoices of 100 and 100 with a credit of 50 are
charged 50 and 100 in any order, even with both checkouts open. Other events move the credit:

- A full payment (invoice link, order pay, saved card) frees the invoice's part of the credit for the next invoice.
- An invoice due earlier takes the credit first, so a `covered` invoice can become payable again when one is posted.
- A checkout keeps the amount it started with. So two open checkouts can take the same credit: when a full checkout of the
  older invoice is cancelled, or an invoice due earlier is posted, while a net checkout is open. Nothing is lost in the
  ledger: the shortfall stays due on the statement.

| Pay path | Charges |
| --- | --- |
| Statement, `/pay/statement/<id>` | the residual less the invoice's part of the credit |
| Invoice link, `/pay/invoice/<id>` | the whole residual; the credit is not shown, as whoever holds the link would learn of it |
| Order link, `/pay/order/<id>` | what the order asks for; less would never confirm it |
| Saved card, `_liwan_charge_invoice` | the whole residual; after one recorded charge an invoice takes no second one |

#### Applied in the ledger

A net payment stores the credit it left out (`liwan_statement_credit`). When stock records the payment, the same
post-processing sets that credit against the invoice (`_liwan_statement_apply_credit`), so the invoice is paid, its reminders
stop, its subscription settles and `finance.invoice.paid` is sent once. A payment with no such amount applies nothing: the
invoice link, an order, a saved card, a receipt entered by staff, or a statement payment that deducted none.

- At most the stored amount, at most what is left of the invoice, and at most the customer's credit now. If the credit was
  used, refunded, rejected or its cheque bounced meanwhile, what still exists counts and the rest stays due.
- The credits are the ones that count above, oldest first, in the order stock matches items, and only on the invoice's own
  receivable account. What waits for a cheque is never applied. The money of an online order waits for its own invoice.
- The matching is stock's public `js_assign_outstanding_line`, credit by credit. It takes a credit whole or up to what is left
  of the invoice, never a chosen part. A credit of which less than that may be spent now (a refund paid out was left
  unmatched, or a part waits for a cheque) is passed over and stays open. The invoice could not be closed then, except when
  every credit left waits in part for a cheque. The statement goes on deducting it, so the amount due is the same, and the
  next net payment applies it.
- With `liwan_finance`, a receipt that carries withholding or belongs to a source document is not set against another invoice
  (the rule of its allocate route), and each receipt that is gets the audit event `payment_allocated`. A lock date does not
  stop a matching, as it does not stop one by staff.
- Only the call that records the payment applies the credit, so a webhook, a return and a cron run apply it once. The credits
  are locked and touched; a second payment working on them, or on an older snapshot, is undone whole and runs again. So is
  one that finds a record Finance must lock held by someone else.
- It runs in a savepoint after the payment. A failure is logged with the reference only, the payment stays recorded and the
  invoice stays `partial`: the statement shows it `covered`, or due for what the credit no longer pays.

An invoice the credit covers has nothing to charge. It is not closed by opening the page: the customer closes it with a
button (`POST /invoices/<id>/settlement`, `_liwan_settle`), which locks the invoice, releases its earlier checkouts and applies
the credit. Pressing it again changes nothing. The button shows (`settleable`) only when money, a receipt or a bank line, is part
of what settles the invoice. For the button only, when the oldest credits would close it without any money and a receipt or bank
line may be spent, the oldest of those goes first; the amount is the same. A payment on its way, or a checkout opened in the
last minutes, is refused before anything is released at the gateway. Stock calls an invoice settled by credit notes alone `reversed`, a cancelled one: Subscriptions
would void the period and bill it again, and `finance.invoice.paid` is not sent. The route answers 409 `credit_unavailable`
for it.

What stays open for staff, an invoice covered by credit notes only (or by an opening entry), covered from another receivable
account or by a receipt that carries withholding or belongs to a source document (the statement counts and deducts it, and
nothing applies it), or whose application failed. The page then tells the customer to contact the issuer:

- It stays `partial` or `not_paid`, and among the open invoices of the statement as `covered`.
- Payment reminders continue, and they send the invoice link, which asks for the whole residual.
- A subscription is not reported paid, so it can still be suspended.
- Staff match a receipt with the invoice in Finance (`POST /api/v1/finance/payments/<id>/allocate`). Finance has no route
  that matches an open credit note with another invoice.

The charge is what is due when pay is pressed. A credit that changes after the checkout opened loses nothing: a surplus
becomes credit and a shortfall stays due. A net amount that equals an early-payment-discounted amount takes that discount,
as any payment of that amount does.

Evidence: `tests/test_statement_credit.py`; on real cursors, in `tests/test_statement.py`,
`test_a_credit_applied_to_the_invoice_makes_an_older_start_replay`,
`test_a_webhook_and_a_return_that_settle_together_apply_the_credit_once` and
`test_two_payments_recorded_together_never_spend_one_credit_twice`; `tests/test_finance_statement_credit.py` in
`liwan_finance` and `tests/test_statement_credit.py` in `liwan_subscriptions_finance`.

### Owner decisions, 2026-12-23

- D1. A receipt made on a contact that settled its old customer's invoice is hidden from both customers once the contact
  leaves. The invoice still shows paid and the amount due is right.
- D2. Refunds and credit notes made after the contact moved are booked on the old customer and shown to it, not to the new
  one.
- D3. A customer filed under another one passes its rows to that parent, and its old link stops. Odoo does this only for a
  customer not marked as a company (`is_company`); one that is marked keeps its own rows and link.
- D4. An archived customer's link keeps working; staff can cancel it.
- D5. Nothing is built for a partner merge.
- D6. A contact that becomes a company takes its unallocated receipts to its own statement.

Evidence: `tests/test_statement.py`, `tests/test_card_setup.py`, and for refunds and charges after a contact moved
`tests/test_refunds.py`, `tests/test_saved_cards.py` and `tests/test_statement_attribution_attacks.py`.

## Refunds

What a cancelled order gives back follows the refund rules of its products (a company default, which a
product may override): all of it (`full`, the default), a percent by how long before the service the
customer cancels (`notice`, at most five tiers per product), or nothing (`none`). The rules apply only
to a cancellation the customer asks for (`requested_by_customer`): what the merchant keeps is set once,
at cancellation, in `liwan_retained_amount`. A staff cancellation or an expiry gives everything back,
and money that arrives by mistake (a late or second payment) is always due back in full. The amount due
is the stored `liwan_refund_due_amount`.

Stock Paymob has no refund API, so the tenant refunds in its gateway dashboard and staff with
`payments.refund` record it with the gateway's reference: the whole amount due at once, or any part of
it where every product allows partial amounts (`refund_amounts`). The refund is a refund child of each
paid transaction it takes from, newest first; stock post-processing records its outbound payment, on the account of
the payment it gives back. That is the whole record: the money has left, so the amount due falls at once and
nothing that follows undoes it.

`liwan.payments.service._liwan_finish_refund(refunds)` then does the rest, at once and as often as it is called again. A refund
of an order that another path records, stock's own cron included, gets the cause `pending`, and the finishing cron does the rest.
The parts that one refund took from several payments are one refund.

1. An open credit note that staff posted for the order in the currency of the refund is matched with the refund that waits,
   the oldest first, and linked to it. No second one is made for that money, and what it leaves goes to the next refund.
2. On a cancelled order, what the refund still has open is credited. It is never more than what the order invoiced above what
   the merchant keeps, less what earlier refunds of it still wait to credit. With it, and before it, everything the order
   invoiced and nobody paid is credited ("What nobody paid"). The notes are made, posted through
   `_liwan_post_order_documents` and matched in one savepoint. They are posted one at a time, the newest invoice first: the note of
   a deposit invoice is refused while the final invoice that deducts it is not credited. A refusal leaves no note at all and stores its
   cause in `liwan_invoice_cause` of every part of the refund; the next call computes the amount again. A conflict with another
   transaction is no refusal: it is raised, and the recording runs again.
   An invoice in another currency than the refund (staff changed its draft) is never credited here: a refund that reaches one
   makes no note and waits with the cause `other`, until staff credit that invoice by hand.
   Nothing is made beside a draft credit note of an invoice that is not credited whole: it is someone's work in progress and may
   be the note of this refund. The refund waits (`other`) until the draft is posted, cancelled or deleted.
3. What no credit note takes is matched with the payment it gives back, then with the other open payments of the order, also
   while the note waits. Stock matches no less than all that is open, so a payment that would take money the waiting note
   needs is left until the note is posted.

#### What nobody paid

A deposit of 30 is paid, the final invoice of 70 is not, the order is cancelled and the 30 go back: the final is credited whole, then
the deposit. `_liwan_unpaid_to_credit` alone decides what of which invoice nobody paid: what the order invoiced and has not credited, less
what the merchant keeps, less what this refund and those that wait still credit, less the money received that is neither kept nor
given back yet. The sum decides, not what the invoices ask: one paid without a journal entry, or whose payment is not matched with it,
looks unpaid and is not. It is never more than what they ask (`amount_residual`), and these count as asking less or nothing:

- an invoice with a payment through its own pay link that the ledger does not show: not recorded yet, or without a journal entry;
- the invoices of a customer who has open credit on the same account and in the same company that is neither a credit note of the order nor
  a gateway payment that names an order, such as a bank transfer finance did not match yet: that credit is taken off, and what is left
  stays open for staff to match;
- an invoice that also bills an order outside this refund's group, or is in another currency than the order: it gives no unpaid part;
- a deposit while a newer invoice is not credited whole, a newer deposit included: the final that deducts it still counts on it. It is
  credited with the last note made here. It stays open, with no cause, when that note never comes: the merchant keeps something of the
  newer invoice, or a note of staff credits the last of it.

It is credited of the newest invoice first, and the refund of what that leaves. With money still due back the rest waits for its own refund.

The note of the unpaid part is a note of its own, also of an invoice paid in part. It gives no money back, so it is linked to no
refund: a linked note counts as credit of its refund. `account.move.liwan_credits_unpaid` marks it. Its reference reads "Unpaid part of" its invoice, and the order's chatter
says once why more is credited than was refunded. The ledger matches it with its invoice. Staff may reset, cancel or delete it later:
the refund stays finished and no run makes the note again, but a draft of it holds back the note of a later refund, and once it is
gone a later refund of the order credits the unpaid part again. For a staff order the guard of `liwan_sales_finance` refuses to take
it away while the deposit it freed is credited.

#### What a partial credit note states

`account.move._liwan_reversal` makes a note for exactly the amount given back. The lines share it by what is left of each: a line
of an earlier note, also one staff wrote in Finance, is taken off the nearest invoice line of the same taxes. A negative line that
lowers the note puts its amount back there, so the lines left add up to what is left of the invoice at each tax. The note that
credits the rest of an invoice takes what is left of every line: its quantity, its amount and its tax. The amounts are fixed on
the lines in `extra_tax_data`, as stock fixes those of a deposit invoice, because no price reaches every total: with a tax of 15%
about one cent total in eight does not exist. Each tax is rounded once from its share of the total, as stock rounds a tax included
in the price, so it is within a cent of its base times its rate; the last note of an invoice also takes the roundings of those
before it. The total and each tax are exact; cents may move between lines of the same taxes. A line gives back its share of the
quantity, at least the smallest one, at the price that makes its amount, so the price of a note may differ from the one of the
invoice. The ZATCA document takes the amount without taxes from that price again and would state a missing cent as a discount or a
charge. Where the price includes the tax and would do that, it is another one: it may miss its line by a cent or two, or by a few
where a fixed tax is included, while totals and taxes stay exact.

A partial note of a final invoice that deducts a deposit credits the sold lines alone, and the last note gives the whole deduction back.
The ZATCA document states a deposit whole or not at all, so its payable amount is then the total of the note in both.

#### When a refund is finished

A refund of a cancelled order is finished once the ledger holds nothing of it open and its credit note is posted; until then it
keeps the cause `other` and `needs_attention` shows the order. A note that the ledger matched with something else is the note
of the refund all the same: no further one is made, and a person settles the rest. The same holds for a note of staff that misses the
refund by a cent. One for more than the refund leaves an open credit on the customer: the refund waits too, unless another refund is due
that can take it. A refund without a journal entry counts by its notes alone, those of staff included.

A posted credit note may be reset to a draft, cancelled or deleted after its refund was finished. Each hourly run first looks for
such refunds (`_liwan_lost_refunds`) and puts them back in line: while the note is a draft the refund waits, and once it is
cancelled or gone a new note is made for what is not credited. One that cannot be read is logged and does not stop the run.

A refund before any invoice, or of money received twice, has only the last step.

Each posted credit note linked to a refund is mailed to the customer once, by the hourly run ("A document that was not mailed yet"),
which the recording of the refund wakes. A note that staff posted by hand follows the same rule once it is matched with the refund,
unless they mailed it themselves: the sent flag of the note decides. The note of an unpaid part is mailed by the same run and the
same rules, before the note of the refund.

Under the Saudi localization each carries the ZATCA reason "cancellation". If the notes of a refund do not total it, the
order's chatter says so. Release gate: an accountant reviews partial credit notes before the first
release (spec 6.4).

## Mail of a document

`models/account_move.py` declares the hooks through which an application mails an invoice or a credit note to its customer
and reads how that mail stands: `_liwan_mail_to_customer`, `_liwan_mail_delivery` and `_liwan_redirect_customer_mail`, and
`_liwan_mail_online_documents`, through which the documents of online orders are mailed by themselves. Their
docstrings are the contract. This addon sends nothing; `liwan_payments_notify` fills them. `_liwan_pdf_filename` names the PDF.

## Install footprint

`sale` brings the stock modules that auto-install with it and the applications already present:
`sale_crm` (with `crm`), `sale_edi_ubl`, `sale_sms` and `spreadsheet_dashboard_sale`. They add
fields and backend views only; LiwanOS uses none of them. The booking payments code is part of
`liwan_appointments`, which depends on `liwan_payments`, so installing appointments installs payments.

## Routes

Settings, behind `payments.enabled` and `payments.settings.manage` (granted to `system_admin`):

- `GET /api/v1/payments/settings`, `PATCH /api/v1/payments/settings` — `{unpaid_order_expiry_minutes,
  invoice_when_paid, refund_policy, refund_amounts, system_admin_links, statement_portal, statement_cards, revision}`. The expiry (5–1440 minutes) and the
  refund defaults (`full`/`none`, `due`/`any`) belong to the current company; invoice when paid is the one
  tenant-wide stock parameter `sale.automatic_invoice` (on by default). `statement_portal` (on) and `statement_cards` (off)
  are the root company's: a branch reads them and a PATCH of them there answers 422 `root_company_required`. A stale revision
  answers 409 `conflict`.

Online orders of the current company, behind `payments.enabled`:

- `GET /api/v1/payments/orders` (`payments.orders.read`, granted to `system_admin`) — `{items, total}`,
  newest first; filters `refund_due` and `needs_attention` (`true`/`false`, "A receipt is always recorded"), `state` (`open`, `confirmed`,
  `cancelled`), `limit`, `offset`.
- `GET /api/v1/payments/orders/<id>` — the order with its lines, every payment and refund, and whether
  partial refunds are allowed. Another company's order and an order that is not online answer 404.
- `POST /api/v1/payments/orders/<id>/refunds` (`payments.refund`, granted to no built-in role) —
  `{amount, reference}`; 422 on `amount` beyond the rules, 409 `conflict` while another refund of the
  order is being recorded. The answer is the order.

Payer routes, under the public namespace (`auth='public'`, no session, the document's access token):

- `GET /api/v1/public/payments/invoices/<id>`, `GET /api/v1/public/payments/orders/<id>` — the document's
  merchant, number, amounts, status and payment options.
- `POST .../invoices/<id>/transactions`, `POST .../orders/<id>/transactions` — start a payment of what the
  document asks now; one open checkout per document (409 `payment_in_progress`).

The link of one invoice, behind `payments.enabled` and `payments.links.manage`:

- `POST /api/v1/payments/links` — `{invoice_id}`, answers `{path}`. The caller needs in the invoice's company, whatever
  company the session works in, the right the staff side of a statement link asks for ("Statement portal"). Reading the
  invoice through the stock record rules is not enough: a salesman reads those without a salesperson. 403
  `link_access_required` without that right, whatever the state or the kind of the document; 404 `not_found`; 409 `not_payable`; 422 `invalid` (not a customer invoice),
  `not_invoiceable` or `no_gateway`.

Statement portal, under `/api/v1/public/payments/statements/<id>` with the token of the customer's link:

- `GET` (the merchant, the credit and the amount due per currency, saved cards), `GET /invoices` (`open`, `limit`,
  `offset`), `GET /invoices/<invoice id>`, `GET /payments` (`limit`, `offset`). An invoice carries `credit`, its part of
  the customer's credit, and `amount_due` is what is left; an opened one also says whether it is `settleable`.
- `POST /invoices/<invoice id>/transactions`, `POST /invoices/<invoice id>/settlement` (closes an invoice the credit covers;
  409 `credit_unavailable` when it cannot), `POST /card-setups` then `POST /cards` to save a card,
  `POST /cards/<card id>/remove`.

Its staff side, behind `payments.enabled` and `payments.links.manage`: `GET`, `POST`, `DELETE
/api/v1/payments/statements/<customer id>` and `POST .../rotate` — `{customer_id, issued_at, path, can_issue}`; 403
`link_access_required` (the right is missing in the root company or, for the two `POST`, in an active branch), 409
`statement_off` or `conflict`, 422 `contact_has_no_statement`. `can_issue` is the right in every active branch:
without it a caller reads `issued_at` with `path` null, and may only revoke.

Gateways, behind `payments.enabled` and the sensitive capability `payments.providers.manage`
(granted to `system_admin`):

- `GET /api/v1/payments/providers` — the current company's gateways that LiwanOS offers.
- `PATCH /api/v1/payments/providers/<id>` — `{state?, credentials?, account_country?}`.
  Credentials are write-only: the answer reports only whether each one is set. Whenever the
  gateway is on after the update, the gateway check below runs in the same request and a
  failure keeps nothing of the update.
- `POST /api/v1/payments/providers/<id>/sync` — the gateway check: the stock sync action
  validates the keys and **writes to the merchant's account** (Paymob names its integrations
  after the current mode, test or live), so it must run after every mode, key or country
  change. `synced`, or `methods_missing` when the account lacks a payment method the provider
  needs. Failures answer 422 `provider_sync_failed` without the gateway's text; a switched-off
  gateway answers 422 `provider_disabled`.

## Providers

`liwan.payments.provider.registry` lists the offered provider codes: credential
fields, the merchant account country (a tenant choice among the countries the gateway serves,
Saudi Arabia by default; it decides the gateway currency) and the sync action. A provider addon
adds its own definition by inheriting it. Paymob uses the stock module. Moyasar is built in this
addon (`models/payment_*_moyasar.py`, `controllers/moyasar.py`): credentials `moyasar_secret_key`
and `moyasar_webhook_secret` (and the optional public `moyasar_publishable_key`), no account country (the account is in SAR), payment methods card
(Visa, Mastercard) and mada, and a check that the secret key matches the mode (`sk_test_` or
`sk_live_`) followed by one authenticated read of `GET /invoices`. Every root company gets its
Moyasar provider at install and in the 19.0.1.9.0 migration, like a stock provider module.

### Test checkouts

A payment in test mode posts and reconciles a real payment entry, so a test card would settle a real invoice. Payers are
therefore offered only a gateway in `enabled`; with one in `test` alone a pay link answers 422 `no_gateway`.

The operator of a test installation sets `LIWAN_PAYMENTS_TEST_CHECKOUT=1` in the environment of the Odoo process: exactly
`1`, any other value is no. A gateway in `test` then takes payments as a live one does: pay links and pay pages, online
orders, the statement portal, saved cards and off-session charges. One in `disabled` never does. The variable is never a
database setting and no API answers it, so no tenant can read it or turn it on, and the bring-up refuses it outside staging
([A4.25](../../docs/operations/environment-bringup.md)).

`payment.provider._liwan_takes_payments` holds the rule and reads the variable at every check. Nothing is stored: a gateway
already in `test` is offered as soon as the variable is set and Odoo restarts, and stops being offered as soon as it is
removed and Odoo restarts, with nothing to switch in either case. `is_published` stays the mark of a live gateway; while the variable is set
`liwan.payments.payer._liwan_options` asks stock as the root user, because stock hides an unpublished gateway from payers.

The variable decides who may start a payment. A checkout already open at the gateway is still recorded after it is
removed, as after a gateway is switched off, and the Moyasar webhook still takes only the events of its key's own
account mode.

## Access

- The capability group gets read/write on `payment.provider` and joins the group of the one
  key field stock restricts to system administrators (`paymob_secret_key`), so keys are
  written without elevation.
- Switching a gateway's mode is the one documented elevation: stock `write` archives saved
  tokens and toggles payment methods and the payment post-processing cron, all system-only.
  The method checks the capability and the provider's company before it elevates.
- Every route answers the same 404 for another company's provider and for a provider LiwanOS
  does not offer.

## Logs

Stock Paymob logs its token request and response through the payment logger. `const.py` adds
`api_key` and `token` to the stock list of masked keys, the same way stock Stripe adds its own.
The controller's warning on a failed check carries only the provider and the error class.

Stock `_log_request` and `_log_response` write the request payload and, for a non-ok answer, the
gateway's reason phrase, URL and body. A Paymob payload holds the keys or the payer's details, and a
successful Paymob answer carries a client secret or an access token, so this addon marks every
request the Paymob provider makes: the intention creation, the reconciliation inquiry, the nested
token exchange and the provider sync. For all of them the request and response log lines carry
nothing beyond the provider id and the numeric HTTP status. A provider other than Paymob logs as
stock does. Evidence: `test_the_checkout_start_logs_no_payer_data_or_client_secret` in
`tests/test_payer.py` (the real intention call, only the transport replaced),
`test_inquiry_provider_log_redacts_all_response_shapes` in `tests/test_reconciliation.py` (ten answer
shapes, with the token exchange stubbed), and
`test_a_rejected_gateway_check_logs_provider_and_status_but_no_gateway_text` in
`tests/test_payment_providers.py` (the Odoo `HttpCase` layer). The token exchange's own redaction is
already pinned by the stock sync test of that file:
`test_the_real_stock_sync_runs_as_the_manager_and_logs_no_key_or_token`.

The inquiry alone reports a rejected answer by its HTTP status instead of the gateway's body. Every
other Paymob call, the intention creation included, keeps the error text stock builds from the body,
so nothing changes for the payer.

A post-processing that fails after a settlement is logged as an error carrying the transaction
reference and the exception class name only, never the message or the stack: either can hold payer
or credential data. Evidence: `test_failed_post_processing_logs_the_exception_class` in
`tests/test_reconciliation.py`.

Inbound callbacks. The stock Paymob controller logs the whole redirection query and the whole
notification object at INFO, and they carry the card's digits and the payer's name, email, phone and
address (`source_data.pan`, `order.billing_data`). `controllers/hooks.py` installs a filter once at
import on the stock logger `odoo.addons.payment_paymob.controllers.main`: it drops the records whose
message text starts with `Handling redirection from Paymob with data:` or
`Notification received from Paymob with data:` (stock's two payload dumps) and passes every other
record of that logger, with the logger's level and handlers untouched. The relay writes one INFO line
before it calls stock, so a callback that stock then refuses or fails leaves it too:
`Relaying <kind> callback from gateway <code>.` on `odoo.addons.liwan_payments.controllers.hooks`
(for example `Relaying webhook callback from gateway paymob.`). It carries the kind of callback and
the gateway code only. A refused callback answers JSON carrying stock's own reason for the refusal
(`error.name`), never the gateway's body, so the answer follows the same rule as the log. The request
line itself is the platform's to mask: `liwan_platform/secret_mask.py` replaces the value of every
secret parameter with `***` and keeps the parameter name and the route readable, so a payer's return
line reads `billing_data[email]=***` and `source_data.pan=***`. The signature check, the settlement and
the acknowledgements are stock's and are unchanged. Regression evidence at the Odoo `HttpCase`
layer, in `tests/test_gateway_callbacks.py`: `test_the_webhook_log_carries_no_payer_data_or_pan` and
`test_the_return_log_carries_no_payer_data_or_pan` assert that no record of the stock logger or of
the relay logger repeats the card number or a payer value, and
`test_the_relay_still_logs_its_own_safe_line` asserts the relay's own line. The mask's own evidence is
`test_the_payer_return_line_keeps_its_route_and_loses_the_payer_data` in
`liwan_platform/tests/test_access_token_log_mask.py`.

Limits of the filter. It knows a dump by its message text, so a stock upgrade that rewords either
message makes the filter inert and turns the leak test of that callback red. It is installed when the
controllers load, so nothing is filtered before that. It removes nothing already written: lines
logged before this filter was in place stay in the existing logs until they rotate. The tests capture
the stock logger and the relay logger only; no other logger and no log file was checked.

Limits of the mask. It reads three shapes: a query pair (`?name=value`, after `?`, `&` or `;`), a
path token (`/api/v1/public/inbox/catalog/images/<id>/<token>`), and a quoted pair (`'name': 'value'`
or `"name": "value"`; the stock payload dumps are dropped by the filter above, so this shape covers
exception text and other repr-shaped lines). A name is decoded, split on `.`, `_`, `-`, a bracket and
a camelCase boundary, and matched on its segments: `token`, `signature`, `hmac`, `secret`, `password`,
`cvv` and `expiry` match at the end of a segment with any prefix and a trailing digit run
(`clientsecret`, `webhookhmac`, `otpsecret`, `xsignature`, `mytoken`, `token2`), while `pan`, `email`
and `phone` are English words and match a whole segment, optionally followed by a digit run (`pan2`,
`email2`, `phone_number`), which keeps `span`, `japan`, `microphone`, `panorama`, `emailbox`,
`phonebook` and `monkey` readable; `key` matches only exactly, so `key2` stays readable, and `apikey`
and `cardpan` are compounds the mask knows by prefix, so `apikeyzz` masks. A query or quoted name is a
namespace only when its segments run `billing` + `data`: `order.billing_data.iban` loses its value
while `order.source_data.iban` stays readable, and `source_data[pan]` masks through the field word
`pan`, not through its namespace. In a quoted dump, a payer namespace (`billing_data`, `source_data`
and their `.`/`-` spellings, percent-encoded too) masks every value inside its braced or bracketed
region at any depth: a quoted value in either quote, a value holding an apostrophe, or a bare number.
Its field names and its braces, brackets, commas and colons stay, so the printed shape reads on:
`{'billing_data': {'nested': {'pan': '***'}}}` and `{'billing_data': [***, ***]}`. What it does not
catch: a free text sentence that merely names a field, a field name it does not know (`'iban': '…'`),
and a value that is not written as one of those three shapes.
