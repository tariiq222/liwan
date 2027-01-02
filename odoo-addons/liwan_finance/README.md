# liwan_finance

The Finance application over stock `account`, `base_vat` and `l10n_sa`: reads of invoices,
payments, accounts and journals, writes for partners, invoices and payments, the company setup
and the VAT summary. The financial statements, partner statements and aging, fixed assets, bank
statements with reconciliation and the Zakat base come from pinned, unmodified OCA modules
(see [OCA-backed reports, assets and bank](#oca-backed-reports-assets-and-bank)).

## Routes (`/api/v1/finance`, lists are `{items, total}` envelopes)

| Route | Capability |
| --- | --- |
| `GET /invoices`, `GET /invoices/<id>` (carries the `zatca` block), `GET /invoices/<id>/pdf` | `finance.invoices.read` |
| `POST /invoices` (201, a draft), `PATCH /invoices/<id>`, `DELETE /invoices/<id>` (204) | `finance.invoices.manage` |
| `POST /invoices/<id>/post`, `/cancel`, `/reset-to-draft`, `/send` (mails the document to its customer) | `finance.invoices.post` |
| `GET /invoices/<id>` also carries `source_order` (`{id, number}`, else `null`) when `liwan_sales_finance` is installed, for a caller who reads that order in Sales | `finance.invoices.read` |
| `GET /payments` | `finance.payments.read` |
| `POST /payments`, `/payments/standalone`, `/payments/transfer` (201); `PATCH /payments/<id>`, `POST /payments/<id>/cancel`, `/reset-to-draft`, `/allocate`, `/unallocate` | `finance.payments.manage`; immediate creation and cancelling or resetting a booked payment also require `finance.payments.post` |
| `POST /payments/<id>/post` | `finance.payments.post` |
| `POST /payments/withholding-preview` (nothing persisted) | `finance.payments.manage` |
| `GET /cheques`, `/cheques/summary`, `/cheques/<id>`, `/cheques/<id>/pdf`, `/cheques/deposits`, `/cheques/deposits/eligible`, `/cheques/deposits/<id>[/pdf]` | `finance.payments.read`, cheques enabled |
| `POST /cheques` (201), `PATCH /cheques/<id>`, `POST /cheques/<id>/mark-printed`, `POST /cheques/deposits` (201), `PATCH/DELETE /cheques/deposits/<id>` | `finance.payments.manage`; immediate creation also requires `finance.payments.post` |
| `POST /cheques/<id>/{post,bounce}`, `POST /cheques/deposits/<id>/{validate,reset-to-draft}` | `finance.payments.post` |
| `POST /cheques/<id>/{cancel,reset-to-draft}` | `finance.payments.manage` for drafts; `finance.payments.post` for booked cheques |
| `POST /cheques/setup-journal` | `finance.journals.manage` and `finance.accounts.manage` |
| `GET /{invoices,entries,payments}/<id>/approval`, `POST …/approval/submit`, `…/withdraw` | Matching read; submit and withdraw require manage. Only the requester or a setup manager may withdraw, with a reason. |
| `POST /{invoices,entries,payments}/<id>/approval/approve`, `…/reject` | Current reviewer with matching read and `finance.approvals.review` |
| `GET /approval-processes/<kind>`, `GET …/editor`, `GET …/editor/resolvers`, `POST …/default`, `PATCH …/editor`, `DELETE …/<process_id>` | `finance.setup.read` for binding; `finance.setup.manage` in the governing company for editing |
| `GET /accounts` (`archived=true\|false`, `account_type`, `q`), `GET /accounts/<id>` | `finance.accounts.read` |
| `POST /accounts` (201), `PATCH /accounts/<id>`, `POST /accounts/<id>/archive`, `/unarchive` | `finance.accounts.manage` |
| `GET /taxes` (`type_tax_use`, `archived`, `q`), `GET /taxes/<id>` | `finance.taxes.read` |
| `POST /taxes` (201), `PATCH /taxes/<id>`, `POST /taxes/<id>/archive`, `/unarchive` | `finance.taxes.manage` |
| `GET /payment-terms` (`archived`, `q`), `GET /payment-terms/<id>` | `finance.payment_terms.read` |
| `POST /payment-terms` (201), `PATCH /payment-terms/<id>`, `POST /payment-terms/<id>/archive`, `/unarchive` | `finance.payment_terms.manage` |
| `GET /journals` (`type`, `archived=true\|false`), `GET /journals/<id>` | `finance.journals.read` |
| `POST /journals` (201), `PATCH /journals/<id>`, `POST /journals/<id>/archive`, `/unarchive` | `finance.journals.manage` |
| `GET /setup` | `finance.setup.read` |
| `GET /currencies`, `/currencies/<code>/rates` | `finance.currency.read` in the root company |
| `PATCH /currencies/<code>`, `POST /currencies/<code>/rates`, `PATCH` or `DELETE /currency-rates/<id>` | `finance.currency.manage` in the root company |
| `GET /fx-revaluations`, `/fx-revaluations/preview?date=YYYY-MM-DD`, `/fx-revaluations/<id>` | `finance.currency.read` in the run company |
| `POST /fx-revaluations` (201), `POST /fx-revaluations/<id>/cancel` | `finance.currency.manage` and `finance.entries.post` in the run company |
| `GET /settings` (the optional-section switches), `GET /settings/presets` | `finance.setup.read`, `finance.setup.manage` |
| `PATCH /settings` | `finance.setup.manage` (working company and its parent) |
| `GET /partners/<id>/credit-limit`, `PATCH /partners/<id>/credit-limit` | `finance.partners.read` + `finance.setup.read` in the working company (`PATCH` also requires `finance.partners.manage` + `finance.setup.manage` here and in the parent) |
| `PATCH /setup/fiscal` | `finance.setup.manage` |
| `POST /setup/fiscal/lock` | `finance.setup.manage` |
| `GET /reports/vat?date_from&date_to`, `GET /reports/vat-return?date_from&date_to`, `GET /reports/vat-return/items?code&column&date_from&date_to`, `GET /reports/withholding?date_from&date_to` | `finance.reports.read` |
| `GET /entries` (`state`, `journal_id`, `date_from`, `date_to`, `q`), `GET /entries/<id>` | `finance.entries.read` |
| `POST /entries` (201, a draft), `PATCH /entries/<id>`, `DELETE /entries/<id>` (204) | `finance.entries.manage` |
| `POST /entries/<id>/post`, `/reset-to-draft`, `/unreconcile` | `finance.entries.post` |
| `POST /invoices/<id>/debit-note`, `POST /invoices/<id>/credit-note` (201, a draft) | `finance.invoices.manage` |
| `GET /countries` (`q`), `GET /countries/<id>/states` (`q`) | `finance.partners.read` or `finance.setup.read` |
| `GET /reports/trial-balance`, `/reports/general-ledger`, `/reports/cash-flow`, `/reports/aged-partner-balance`, `/reports/partner-statement`, `/reports/profit-loss`, `/reports/balance-sheet` | `finance.statements.read` |
| `GET /reports/zakat-base`, `GET /zakat/adjustments?date_to`, `GET /zakat/reviews?date_to` | `finance.zakat.read` |
| `POST /zakat/adjustments` (201), `DELETE /zakat/adjustments/<id>` (204) | `finance.zakat.manage` |
| `POST /zakat/reviews` (201) | `finance.zakat.review` |
| `GET /asset-profiles` (`archived`), `GET /asset-profiles/<id>`, `GET /assets`, `GET /assets/<id>` | `finance.assets.read` |
| `POST /asset-profiles` (201), `PATCH /asset-profiles/<id>`, `POST /asset-profiles/<id>/archive`, `/unarchive` | `finance.assets.manage` |
| `POST /assets` (201, a draft), `PATCH /assets/<id>` and `DELETE /assets/<id>` (204), draft only, `POST /assets/<id>/validate`, `POST /assets/<id>/correct`, `POST /assets/<id>/reset-to-draft`, `POST /assets/<id>/lines/<line_id>/reverse`, `POST /assets/<id>/dispose`, `POST /assets/compute-depreciation` | `finance.assets.manage` |
| `GET /bank-statements`, `GET /bank-statements/<id>`, `GET /bank-statement-lines/<id>/reconcile-proposals`, `GET /reconcile-models` (`archived`, `journal_id`, `q`), `GET /reconcile-models/<id>` | `finance.bank.read` |
| `POST /bank-statements` (201), `POST /bank-statements/import/preview`, `POST /bank-statements/import` (201), `PATCH` and `DELETE` (204) `/bank-statements/<id>`, `POST /bank-statements/<id>/auto-reconcile`, `POST /bank-statements/<id>/proposals/confirm`, `POST /bank-statement-lines/<id>/reconcile`, `/reconcile-preview`, `/unreconcile`, `/proposal/confirm`, `/proposal/reject`, `POST /reconcile-models` (201), `PATCH /reconcile-models/<id>`, `POST /reconcile-models/<id>/archive`, `/unarchive` | `finance.bank.manage` |
| `GET /budgets` (`state`, `q`), `GET /budgets/<id>`, `GET /reports/budget-vs-actual?budget_id[&date_to]` | `finance.budgets.read` |
| `POST /budgets` (201), `PATCH /budgets/<id>`, `POST /budgets/<id>/lines/distribute` (201), `POST /budgets/<id>/confirm`, `/cancel`, `/reset-to-draft`, `POST /budgets/<id>/lines` (201), `PATCH` and `DELETE` (204) `/budgets/<id>/lines/<line_id>` | `finance.budgets.manage` |
| `GET /zatca/status`, `GET /zatca/documents` (`state`), `GET /invoices/<id>/zatca` | `finance.zatca.read` |
| `POST /zatca/mode` (`{mode, confirmation, acknowledge_responsibility?, acknowledge_test_documents?, test_documents?}`) | `finance.zatca.environment` |
| `POST /zatca/journals/<id>/onboard` (`{otp}`) | `finance.zatca.manage` |
| `POST /invoices/<id>/zatca/submit`, `POST /invoices/<id>/zatca/retry` | `finance.zatca.submit` |
| `GET /analytic-plans` (`q`), `GET /analytic-plans/<id>`, `GET /analytic-accounts` (`q`, `plan_id`, `archived=true\|false`), `GET /analytic-accounts/<id>`, `GET /reports/analytic?date_from&date_to&plan_id?`, `GET /reports/analytic/lines?account_id&date_from&date_to` | `finance.analytic.read` |
| `POST /analytic-plans` (201), `PATCH /analytic-plans/<id>`, `POST /analytic-accounts` (201), `PATCH /analytic-accounts/<id>` (`active` archives) | `finance.analytic.manage` |
| `GET /fiscal-years`, `GET /fiscal-years/<year>/closing-preview` | `finance.closing.read` |
| `POST /fiscal-years/<year>/close` | `finance.closing.manage` |
| `GET /audit-events` (`action`, `date_from`, `date_to`) | `finance.audit.read` |
| `GET /partners` (`q`, `kind=customer\|vendor`, `archived=true\|false`), `GET /partners/<id>` | `finance.partners.read` |
| `POST /partners` (201), `PATCH /partners/<id>`, `POST /partners/<id>/archive`, `/unarchive` | `finance.partners.manage` |
| `GET /invoices/summary`, `GET /entries/summary`, `GET /budgets/summary`, `GET /assets/summary` (all tile counts for the list filters, independently of the selected state and page) | matching read (`finance.invoices.read`, `finance.entries.read`, `finance.budgets.read` with the `budgets` section, `finance.assets.read` with the `assets` section) |
| `GET /branch-strictness`, `PATCH /branch-strictness` (`{enabled}`) | `finance.setup.read`; `PATCH` `finance.setup.manage` in the governing company |

Every route also requires the `finance.enabled` feature (writes check it as a write). There is
no partner delete: archive instead. Capability dependencies: `partners.manage` needs
`partners.read`; `invoices.manage` needs `invoices.read`; `invoices.post` needs `invoices.manage`;
`payments.manage` needs `payments.read` and `invoices.read`; `payments.post` needs `payments.manage`; `setup.manage` needs `setup.read`; `entries.manage` needs
`entries.read`; `entries.post` needs `entries.manage`; `assets.manage` needs `assets.read`; `bank.manage` needs
`bank.read`; `analytic.manage` needs `analytic.read`; `budgets.manage` needs `budgets.read`; `currency.manage` needs `currency.read`; `zatca.read` needs `invoices.read`; `zatca.manage` and `zatca.submit` need `zatca.read`; `closing.manage` needs `closing.read` and `setup.manage`. The built-in
`finance_manager` role holds the full catalogue. Posting payments never implies the right to review them.

Two more built-in roles (sets defined once in `models/access_service.py`):

- `finance_accountant` (محاسب): invoices, payments, partners, entries, bank each `read` + `manage`; `zatca.read` + `zatca.submit`;
  `accounts`, `journals`, `reports`, `statements`, `budgets`, `assets`, `analytic`, `currency` `read`. It registers payments (Odoo posts the
  payment move), cancels payments, enters bank statements and reconciles them (including write-offs to accounts other than
  receivable, payable and liquidity). It does not post invoices or journal entries, close years, change setup or onboard ZATCA,
  and cannot manage budgets, assets or cost centers, or read the audit trail or zakat.
- `finance_auditor` (مدقق): the twenty `.read` capabilities, listed literally and nothing that changes data.

## Cheques

`modules.cheques` opens the section for each company. It cannot be closed while an unsettled cheque or an unmatched
deposit exists. `cheques_postdated` defaults to `off`; enabling it permits a maturity date later than the payment date,
not deposit before that maturity. A company cannot turn off postdating while it has unsettled postdated cheques.

Cheques use standard `account.payment` accounting and approval. Incoming cheques use an unlinked bank journal's manual
inbound method and a separate, reconcilable Checks-in-Hand account. Outgoing cheques use the Community check-printing
method and its outstanding account. Deposits use OCA's posted journal entry; clearing follows reconciliation, not the
invoice's paid state. A returned cheque creates a separate reversal, reopens the invoice, and leaves other cheques in
its deposit intact. Deposit and return journal entries follow the Payments posting permission and the period lock.
The PDF routes only render documents; `mark-printed` assigns a pre-printed number and records printing explicitly.

An incoming cheque must be in the currency of its journal (the company's when the journal has none), because a deposit
takes one currency only: otherwise 422 `journal_currency_mismatch` on `journal_id`, at creation, when the cheque's
journal or currency changes and when it posts. Bouncing, cancelling or unallocating a settlement made at another rate
than its document reverses the exchange-difference entry as the system `exchange_difference` kind, so the Payments
posting permission is enough and entry segregation or approval does not apply to it; an ordinary manual entry still needs
the entries right.

## Record actions (`allowed_actions`, `blocked_actions`)

Finance is not left to the client to decide what a record offers. The detail of an invoice, a journal entry, a budget and an
asset, and every payment, carry two lists built by `liwan.finance.actions` (`models/action_service.py`), the one place that
decides it from the record's state, the caller's capability in the record's company, the tenant's write entitlement and the
facts that refuse the action:

- `allowed_actions`: the actions that can run now (invoice `edit delete post reset_to_draft cancel debit_note credit_note register_payment
  pdf send zatca_submit zatca_retry`; entry `edit delete post reset_to_draft unreconcile`; payment `cancel reset_to_draft post edit
  allocate unallocate`; budget `confirm reset_to_draft cancel edit_lines`; asset `validate edit delete dispose`);
- `blocked_actions`: `[{action, reason}]` for an action the state and the caller's role offer but a fact refuses, so the page
  shows the button disabled and says why. `reason` is the code of the refusal the route would answer with: `tenant_read_only`,
  `tenant_suspended` or `feature_not_included` (every write while the tenant cannot write; a read such as `pdf` is not blocked
  by it), `period_locked` (post, cancel or reset of a document in a closed period), `has_payments` (cancel or reset of an
  invoice with a live payment), `parent_journal` (a write on, or through, a branch document in a closed parent journal, below),
  `has_reconciliations` (reset of an entry with reconciled lines), `zatca_not_onboarded` (a ZATCA submission),
  `zatca_pending`, `customer_email_missing` and `mail_waiting` (`send`, below).

An action in neither list is not offered. The routes still enforce everything; the lists only say what they will answer.

## Repeated requests (`Idempotency-Key`)

These routes of this addon accept an optional `Idempotency-Key` header (8 to 128 of letters, digits and `_ . : -`): those that
create a document or a payment (`POST /invoices`, `/payments`, `/payments/standalone`, `/payments/transfer`, `/entries`,
`/bank-statements`, `/bank-statements/import`, `/invoices/<id>/credit-note` and `/invoices/<id>/debit-note`) and
`POST /invoices/<id>/zatca/retry`, which sends a posted invoice of the working company again. `POST /api/v1/sales/orders/<id>/invoices`
consumes the same store from the `liwan_sales_finance` bridge (`liwan_sales_finance/controllers/order_invoices.py`) and is
outside this README's scope. A client that lost the answer sends the request again with the same key and gets the first answer
back (on the three routes of the next paragraph, while it still holds access); nothing is created twice. The key is claimed in
the route's own transaction, so a refused request leaves no key and can be sent again corrected. The same key with another route, user or body is 422 `idempotency_key_reused`; the loser of two requests with
one key racing each other is 409 `duplicate_request`. Keys are per company, kept two days (`liwan.finance.idempotency`, the
caller's own rows only) and need no cron: the next request purges the old ones. Without the header nothing changes. The 409
answer is covered by a test that injects the `IntegrityError` of the unique `(company, key)` constraint; a real race between two
requests is not exercised (the test cases run in one transaction).

**Live access check.** `POST /payments`, `POST /invoices/<id>/credit-note` and `POST /invoices/<id>/debit-note` can write in a
branch company, and a route's capability gate is met by a grant in the working company or in one of its descendant memberships,
so the gate alone does not notice a grant lost in the company that owns the records. These three routes therefore declare a
read-only guard (the `guard` argument of `idempotent` in `controllers/idempotency.py`). It runs before the first answer is delivered, with or without a key, and again before a stored
answer is replayed. The caller must still hold the route's capability in the owning company of the created record and of every
referred record, and must see each of them through the ordinary rules: for a payment, the payment, the `invoice_ids` of the
request and the `invoices` of the stored answer; for a credit or debit note, the source invoice and the new note. The ids come
from the stored serializer-whitelisted body and from the hash-matched request.

When the grant is gone, or a record is deleted, hidden or unreadable, the route answers 403 `forbidden` carrying `code` and
`message` only. None of the stored answer leaves with it: no amount, memo, id or invoice reference. The claim is left as it
was, so once the grant is back the same request gets the original answer and status, and the write is not run again. A first
request whose source the caller can read without holding the grant in its company is refused with the same 403 before anything
is written. A source that cannot be found keeps the route's usual answer (404 for the invoice of a note, 422 `invalid` on
`invoice_ids` for a payment). A refusal raised after the write has run undoes the record and the claim through the API
savepoint. Unchanged: the key, its owner and digest, the status and body of a stored answer, the two-day retention, the `201`
answers, 422 `idempotency_key_reused` and 409 `duplicate_request`.

The other keyed routes of this addon declare no guard and behave as before. A matched replay on them returns the stored body
without reading the record, so only the company scope is checked again. The claim row is visible only in the companies of the
request's capability scope (`rule_finance_idempotency_company_user` plus the fresh company fence of `liwan_core`). When the
caller's grant in the working company is gone and survives only in a branch, the outcome splits in two. If a claim for that
key already exists in the working company, it is invisible: the request is treated as a first delivery, the new claim meets
the store's unique `(company, key)` constraint, and the request is answered 409 `duplicate_request` with its generic message
and none of the stored answer. If no claim exists (a true first delivery), the company fence refuses the write with 403
`forbidden` and nothing is stored. A caller with no grant left in any company is stopped by the capability gate itself. The
limit: a record deleted, hidden or unreadable inside the working company, while the caller still holds the grant there, still
replays its stored answer on these routes.

Tests (`tests/test_finance_idempotency.py`) cover the replay refused after the branch grant is revoked (payment, credit note,
debit note), the claim left unchanged by the refusal, the original answer after the grant is restored, a payment or an invoice
made invisible by a record rule, an authorized branch replay, a first payment refused without the grant (no payment, no claim),
the injected race and the grant-loss case of an unguarded route
(`test_unguarded_route_replay_after_grant_loss_gets_no_stored_answer`: 409 `duplicate_request`, no stored answer). Not
exercised by a test: a refusal that arrives after the write has created the record, because the test revokes the grant before
the request; the same lost grant on a first delivery with a new key, whose 403 comes from the company fence; and an unguarded
route whose record becomes invisible while the caller still holds the grant in the working company. The last two were read
from the code.

## Write semantics

- Request bodies are strict: an unknown key is a 422 `invalid` naming it. Money is a plain JSON
  number, never a string. Records named by id (partner, tax, account, journal, invoices) must be
  visible in the current company, else 422 `invalid` on that field. A path record outside the
  company is a 404.
- Invoices (`out_invoice | in_invoice | out_refund | in_refund`) are created as drafts, in the optional `journal_id` (a
  journal of the document's kind in the company, chosen at creation only) or else the first journal of that kind, with at
  least one line `{name, price_unit, quantity=1, discount=0, tax_ids?, account_id?}`. Omitted
  `tax_ids` means the account's default taxes, `[]` means no tax. `currency` is a code and
  defaults to the company currency; `ref` is the customer/bill reference.
- An invoice, bill or note of a branch is always recorded in the branch's own journal, whoever creates it (`account.move`
  `_search_default_journal` and `copy_data`): 422 `no_journal` on `journal_id` when the branch has none, and a parent's
  journal in `journal_id` is 422 `invalid`. An older document in a parent company's journal stays readable from the branch
  with `journal: null` (an empty code in the general ledger) and names nothing of that journal. Whoever cannot read the
  journal gets 422 `parent_journal` on:

  - the invoice, bill or note itself, or a note that reverses it: `PATCH`, `DELETE`, post, cancel, reset, tax preview,
    schedule, approval actions, credit and debit note, ZATCA submit and retry, mailing it to its customer (`send`), and a new pay link
    (`POST /api/v1/payments/links`; the payer's page and links already sent keep working);
  - settling it: `POST /payments` and its withholding preview, allocate, `POST /cheques`, posting a staged payment or cheque,
    a bank match (auto-reconcile lists the line as `failed` with the code);
  - undoing a settlement of it: cancel or unallocate of a posted payment or cheque, a cheque bounce, bank and entry unreconcile;
  - cancelling its sales order while it is a draft.

  A draft payment staged against it can still be cancelled. An entry that is itself in a parent journal is not covered (only
  its schedule and unreconcile are): the branch cannot read it, and the entries list that holds it answers 403. A payment that
  is itself in a parent journal is outside this rule: reading it, the payments list that holds it and most writes on it answer
  403, but allocating it is not refused.

  One exception is deliberate: recording a gateway refund that already happened still credits a cancelled online order's
  paid invoice in a parent journal, because the money has left. The credit note takes the branch's own sales journal.
  While the branch has none, or it is not linked to ZATCA, the refund is recorded and its credit note waits, as the
  invoice of an online payment does (`liwan_invoice_cause`, README of `liwan_payments`); the hourly run makes it later.
- A line of a customer invoice or credit note (`out_invoice`, `out_refund`) may name `product_id`, a product of the
  products service (`liwan_products`, plan D20) that the caller can pick. Finance registers `finance.enabled` and
  `finance.invoices.manage` with the service, so whoever writes an invoice picks its products and `/api/v1/products/pick`
  is open to a tenant with Finance. With a product, `name` and `price_unit` are optional: the label is the product's, and
  the unit price is the price as typed on the product (the service's price function, in the company currency), converted
  to the invoice's currency at the invoice date with the rate the invoice itself uses (`res.currency._convert`; no rate
  is the invoice's own 422 `missing_exchange_rate`). Both stay editable. Omitted `tax_ids`
  means the taxes stock puts on the product for the company (`[]` is still no tax). For an establishment not registered
  for VAT (`res.company._liwan_vat_registered`) a sales line carries only the taxes it keeps
  (`account.move.line._liwan_kept_taxes`), with or without a product, one rule: the API refuses any other tax in
  `tax_ids` on such a line (422 `invalid` on `lines[i].tax_ids`, on create and on edit; `[]` is accepted),
  `account.move.line._compute_tax_ids` drops the other taxes of every invoice line of a sale document on every
  recompute (the product's or the account's defaults), a constraint on `tax_ids` refuses one written through the ORM,
  and `account.move._post` refuses to post a document that carries one (a draft taxed before the establishment left the
  registration), the rule `liwan_orders` applies to an order line. A line keeps the taxes of the invoice its credit
  note reverses (an `out_refund` whose `reversed_entry_id` is an `out_invoice`; the invoice stock makes by reversing a
  credit note is a new invoice and keeps none), so an establishment that left the registration still credits an invoice
  it issued with VAT. A bridge adds the taxes of the document the line was made from: `liwan_sales_finance` adds those
  of the order lines the line invoices, which `liwan_orders` lets a confirmed order keep. A line typed through the API
  is a new line of the draft, so it keeps what the document keeps and nothing of the line it replaces.
  The ZATCA format follows the same registration: `account.edi.format._is_compatible_with_journal` keeps
  `sa_zatca` off the sale journals of an unregistered establishment, so it posts invoices and credit notes without
  onboarding, and `account.journal` recomputes the link for the root and its branches when the registration changes. A
  journal that issued ZATCA documents keeps the format after deregistration, and `_get_move_applicability` then covers
  only the moves that already have a ZATCA document and the credit notes of invoices that have one. The
  tax-lock pre-check counts the default taxes of a product line, so it answers `period_locked` as for typed taxes. Otherwise a line with no product
  is unchanged. A product that does not exist, belongs to another company or is archived is 422 `invalid` on
  `lines[i].product_id`; a draft may send back a product it already carries after the product was archived, and a posted
  invoice never changes when its product is archived. A vendor bill or vendor refund line with a `product_id` is 422
  `invalid` on `lines[i].product_id`, because a service product is a thing the company sells. The line serializer
  returns `product: {id, name} | null` (the template's id, as the products API names it); a line of a product stock made
  returns null. A credit note made from a posted invoice keeps its lines' products.
- `PATCH` of a draft: a body with `lines` replaces every line, a body without `lines` keeps
  them. The move type cannot change. A non-draft invoice answers 422 `not_draft` to
  `PATCH`, `DELETE` and `post`; `cancel` on a cancelled and `reset-to-draft` on a draft invoice
  answer 422 `invalid_state`.
- `POST /payments` takes `{invoice_ids, amount, payment_date, journal_id, payment_method_line_id?,
  memo?}` and runs Odoo's `account.payment.register` wizard as one batch: the invoices must be
  posted (`not_posted`), of one partner and one currency. `amount` above the open balance is
  422 `amount_exceeds_residual` (Odoo itself would take the overpayment). A payment can be
  cancelled; only a cancelled or rejected one can be reset to draft. The journal must be
  of the invoices' currency (`journal_currency_mismatch`), and the invoices must be of one
  document type, so an invoice and a credit note are never paid together.
- Cancelling or resetting a posted invoice that has reconciled payments is always 422
  `has_payments` (`details.payment_ids`): cancel or reset the payments through the payments
  route first. Receipts can be read but have no write route (404). Line taxes must be of the
  document's kind (sale taxes on customer documents, purchase taxes on vendor ones). Numbers are
  below 10^12 in absolute value; dates are exactly `YYYY-MM-DD`.
- Partners are the commercial parties of `liwan_customers` (`liwan_party`) that are shared or belong to a
  pinned company. Users' partners, the companies' own partners and employee work contacts are never parties:
  they are 404 on every partner route and a 422 `invalid` when a document names them. The identity of a
  partner (`name`, `is_company`, archive and restore) is written through `liwan.customers.service`, which
  also decides the company of a new one from the customers sharing setting; Finance writes its accounting
  fields (`vat`, `company_registry`, address, country, state, ranks) under its own marker of the `liwan_core`
  partner write guard. A contact (a party with a parent) carries none of the company's documents or address:
  `PATCH` with a changed `vat`, `company_registry`, `street`, `city`, `country_id` or `state_id` on it is a 422
  `invalid` on that field (the first changed address key for the address; clearing one included), the same rule
  `liwan.customers.service` applies, so a contact never changes its company's identity; edit the company instead.
  A value equal to what the contact already shows is ignored, so the unchanged half of the country and state pair, which the form sends together, is not reported as the change. A model the caller cannot read at all is 403.
- `PATCH /invoices/<id>` with the `partner_id` the draft already has does not write it again: the customer it is booked on, its terms and
  its fiscal position stay.
- Odoo refusals are 422 `invalid` with its message, except: `invalid_vat` (partner VAT, checked
  by `base_vat`: Saudi numbers are 15 digits starting and ending with 3; a new partner defaults
  to the company country so the check always has a country), `period_locked` (a lock date covers
  the date; the original text is in `details.detail`; a payment date in a closed period is
  refused up front because Odoo would silently move it) and `zatca_not_onboarded` (posting a
  Saudi sale document is refused while its sales journal, which carries the ZATCA e-invoicing format, is not
  linked to ZATCA; `details.reason` is `test_link` when it is linked to a test environment only; Odoo lists every configuration error in one refusal, so other errors may be
  named next to the onboarding one in `details.detail`). Posting makes no network call; onboarding and
  submission are the explicit ZATCA routes below.

## A contact that leaves its customer

A document belongs to the customer it was booked on. When a contact moves to another customer or becomes independent, its
invoices, bills, credit notes and receipts stay with the former customer, in every state and in every company
(`res.partner._liwan_contacts_left` of `liwan_customers`, extended in `models/res_partner.py`): `partner_id`, and
`partner_shipping_id` where it was a contact that left, become the customer the document is booked on, which is the one its
journal items name. When that customer had joined another company itself, stock re-booked those items on that company and
left `commercial_partner_id` as it was; that field is then written too, also on a posted document. An invoice of the
customer or of its other contacts that only delivers to the contact keeps its `partner_id` and gets the customer as delivery
address. Amounts, journal items, due dates, terms, fiscal position and matching do not change. The ZATCA document, the PDF
and the payment reminders then name that customer, no longer the contact. Only a person who picks another customer on a draft
changes its customer. Other documents of the customer and of its other contacts, and those of another customer that
deliver to the contact, are not touched.

The save of the contact is refused, and nothing is written, with:

- 422 `approval_frozen` when a draft of the contact waits for or holds an approval; the message names each draft by its
  kind and number only (`#<id>` while it has none), never its reference, because the caller may hold no finance right;
- 409 `zatca_environment_busy` when one of the documents is a ZATCA one and a ZATCA operation runs for its company: retry.

This works around stock Odoo; the removal rule is in `docs/odoo-update-assessment.md`, section 9.

A customer with documents of its own is never attached to a company: 422 `customer_has_documents`
(`res.partner._liwan_owns_documents` of `liwan_customers`, extended in `models/res_partner.py`). Every
uncancelled journal item that names it or a contact under it counts, in every company: an invoice, bill, credit note,
receipt or payment, and a manual entry (an opening balance) or a bank statement line too. What the refusal does not cover is
in [liwan_customers](../liwan_customers/README.md#when-a-customer-becomes-a-contact). A customer that was
attached before this refusal existed keeps the old result: stock re-booked its journal items on the company then, and its
documents stay with that company when it is detached.

## Deliberate ORM grant

The routes read and write in the caller's own environment (the `sudo()` cases are listed in `tools/arch_documented_sudo.json`), so each capability
group implies the least stock group that lets the ORM do the operation (documented per group in
`security/finance_capability_groups.xml`):

- the read capabilities (`entries.read` included), the setup and report capabilities and `partners.read`:
  `account.group_account_readonly` (partners: nothing, every internal user reads `res.partner`);
- `partners.manage`: `liwan_customers.group_customers_party_writer` (writes commercial parties only) plus its own
  read, write and create rows on `res.partner.bank` and `res.bank`; the stock `base.group_partner_manager` is not
  implied;
- `invoices.manage`, `invoices.post`, `payments.manage`, `entries.manage`, `entries.post`: `account.group_account_invoice`;

- `statements.read`, `zakat.read`, `bank.read`: `account.group_account_readonly`;
- `assets.read`: `account.group_account_readonly` plus read-only ACLs on `account.asset`, its lines, profiles and groups
  (`security/ir.model.access.csv`): it cannot write assets or create journal entries through the ORM;
- `assets.manage`: `account.group_account_invoice` (the lowest stock group with write access to `account.asset`);
- `bank.manage`: `account.group_account_basic`, the stock group for basic bank reconciliation. **This grant is broader
  than the capability**: Basic implies Invoicing, so the holder can also create, edit and post invoices, bills and
  payments through the ORM (the route is the only per-capability gate, as for the other write capabilities).

`account.group_account_manager` is never implied. Consequence: the stock groups are broader than
the capabilities (any write capability allows ORM writes on every invoice and payment), so only
the route gates per capability (`tests/test_finance_capability_isolation.py`,
`tests/test_finance_write_access.py`). The same approach is used by `liwan_hr`
(`hr.group_hr_user`).

The capability split is route-level and relies on the pending closing of Odoo's generic ORM
endpoints, which would otherwise let the broader stock groups act directly.

## Accounts

`finance.accounts.manage` (needs `accounts.read`) creates, edits and archives the accounts of the current company; there
is no delete. The writes use no `sudo()`: `security/ir.model.access.csv` gives the capability group create and write (not unlink) on
`account.account`, as for cost centers and budgets, and every audit write is in the caller's environment. A body is
`{code, name, account_type, reconcile?, currency?}` (`currency` is a code or `null`); `PATCH` takes any of them. Odoo's own
constraints stay in force (unique code, receivable/payable must reconcile, currency and reconcile switches on used
accounts). On top of them: an account that has journal items keeps its type (422 `account_in_use`), and an account cannot
be archived while it has a posted balance in any company or a setting names it for future postings (422 `account_in_use`,
the kind of use in `details.reason`). `ACCOUNT_USES` in `models/account_account.py` lists those settings; a bridge adds the
ones of its own models in `_liwan_account_uses`. The check is elevated (documented R7 case), so a use the caller cannot read,
such as the payroll settings or a branch's journal, blocks too and is named by its kind only. The only active retained
earnings account of a company blocks as well: the year-end closing and the ledger find it by type. The type rule reads the items of every company, also of a branch the caller cannot read, and the only
active retained earnings account keeps its type as well (`details.reason` `account_company`). A scheduled entry blocks;
an ordinary draft entry or invoice does not, because a person edits it and posting refuses the archived account.
An archived journal, asset profile or bank rule does not hold its accounts (a profile does while an asset of it is not yet
disposed of), so restoring one whose account is archived is 422 `account_archived`.
A branch books to its own accounts and to the chart it shares with its parent: `_liwan_usable_by(company)` decides it for a
record, and `_check_company_domain(company)` is the same rule as a search domain.
Each write leaves an audit event (`account_created`, `account_changed`, `account_archived`, `account_unarchived`) with
field names only. The list hides archived accounts unless `archived=true`.

## Journals

`finance.journals.manage` (needs `journals.read`) creates, edits and archives the journals of the current company, with
create/write ACL rows on `account.journal`. `POST {name, code, type, currency?, default_account_id?}`:
a `bank` or `cash` journal must name its `default_account_id` (an account of the company, made through the accounts
routes), so the journals route never creates an account. The type is chosen at creation and `PATCH` refuses it. The
code is unique per company (422 `invalid` on `code`). Odoo refuses to archive a journal that holds draft entries.

The code of a sales journal is unique in the whole establishment, the root company and all its branches, archived journals
included, because Odoo numbers the documents after it and one taxpayer never issues a number twice. `R` and `D` before
another sales code are refused too: they are the numbers of its credit and debit notes (`models/sale_codes.py`). So is a code
that differs from another only in a final year (`S2025`, `S2026`), which Odoo rewrites every year. Odoo goes on with the last
number of a journal whatever its code is, so the codes of the series a journal has issued are taken as well as its own. A new
branch gets the next free code (`INV1`, `INV2`), and so does a copy or a journal created without a code. A taken code is
422 `journal_code_taken` on `code`, with a free one in `details.free_code`; it never says which branch uses it. Once the
journal has numbered a document its code is final, also when that document went back to draft: 422 `journal_code_in_use`.
An archived journal issues nothing and keeps its codes reserved. Restoring it is 422 `journal_code_taken`, without a field or a
free code, while an active sales journal of the establishment uses one of them, or while any other one, archived or not, holds a
higher last number in a series that the restored journal continues or would start: create another sales journal instead.
Reading the codes of the other branches is the one elevated entry of `models/account_journal.py`.

A bank journal's payment methods name a `payment_account_id`. The route enforces what stock offers in its view only: an
active account of the journal's company that is a current asset or current liability (or the journal's own default
account), and reconcilable unless it is that default account; anything else is 422 `invalid` on `inbound_payment_methods`
or `outbound_payment_methods`. While an unsettled cheque or a draft deposit depends on a cheque journal, changing the
account of its cheque method, giving it its first bank account, changing its currency or archiving it is 422
`cheques_unsettled`. The check follows the direction that changes: the incoming `manual` account and the first bank
account look at incoming cheques and draft deposits, the outgoing `check_printing` account at outgoing cheques, and the
currency and the archive at both.

## Taxes and payment terms

`finance.taxes.manage` and `finance.payment_terms.manage` (each needs its `.read`) work through ACL rows, no `sudo()`.
A tax is a single `sale` or `purchase` tax, `percent` or `fixed`, with the default repartition (100% base, 100% tax).
`tax_account_id` is required on creation and is where the tax amount is booked, on both the invoice and the credit-note
distribution (a tax without one would book its amount on the line's expense or income account, and a receivable or payable
account is refused by Odoo); group taxes, cash-basis settings and tax tags are not edited here. A sale tax follows the
establishment's one tax mode, stock's `res.company.account_price_include`: it carries no override, and `price_include` in a
create or patch body is refused (422 `invalid` on that field). A purchase tax always carries its own answer, "tax added"
unless the accountant sends `price_include: true`, so a vendor bill stays outside the sale mode. The answer is read back as
`price_include`, the computed value, with `price_include_editable` true only for a purchase tax. A tax that changes its
`type_tax_use` loses its override when it becomes a sale tax and takes `tax_excluded` when it becomes a purchase tax.
Once journal items use a tax (`used`), its kind, rate, price-include setting and tax account are fixed (422 `tax_in_use`); it
can still be renamed or archived. Reactivating an unused archived sale tax clears its old override only when it agrees
with the company mode. Reactivating a used tax with an override or a tax with a conflicting override returns
`tax_in_use`; create a new sale tax for new documents.
The 19.0.1.8.0 migration lists and refuses any open sales documents whose calculation would change. Restore the
pre-upgrade database and filestore, resolve those documents in the old version, and retry the upgrade from there.
A payment term is `{name, note?, lines: [{value: percent|fixed, value_amount, nb_days, delay_type?}]}`; the
percent lines must add up to 100 and a `PATCH` with `lines` replaces them. Terms without a company come with the chart
and are shared: listed and readable, but 422 `shared_record` on every write. Both resources are archived, never deleted,
and each write leaves an audit event with field names only.

## Receipts, advances and allocation

`POST /payments` still pays posted invoices and refuses an amount above their open balance. Money that names no invoice
goes through `POST /payments/standalone` `{payment_type, partner_id, amount, payment_date, journal_id, partner_type?,
payment_method_line_id?, memo?}`: `inbound` is a receipt from a customer, `outbound` a payment to a vendor (`partner_type`
overrides that, so a refund of a customer advance is an outbound payment to a customer). It is created and posted in one
step and leaves its whole amount `unallocated`. Every payment carries `unallocated` (what it still holds open on the
partner's receivable or payable account, zero until posted) and `invoices` (the invoices it is set against now, read from
its reconciliations).

- `POST /payments/<id>/allocate` takes exactly one of `invoice_ids` or `payment_ids` and reconciles the payment's open
  balance with the open items of those posted documents (same partner, currency and account); a partial result is allowed.
  A refund of an advance is an outbound payment allocated against it (`payment_ids`). Nothing to allocate is 422
  `nothing_to_allocate`; a document that is not of the payment's partner, currency or side is 422 `invalid`.
- `POST /payments/<id>/unallocate` removes those reconciliations (a locked period refuses it, 422 `period_locked`).
- A cancelled payment reset to draft can be edited (`PATCH`, drafts only, else 422 `not_draft`) and posted again
  (`POST /payments/<id>/post`). Odoo forgets the invoice of a payment reset to draft, so posting it again leaves its amount
  unallocated; allocate it to the invoice again.
- `POST /payments/transfer` `{from_journal_id, to_journal_id, amount, payment_date, memo?}` moves money between two different
  bank or cash journals of one currency. Odoo 19 Community has no transfer payment of its own, so it creates two payments
  (out of one journal, into the other) against the company's `transfer_account_id`, links them as a pair and reconciles
  their transfer-account items so that account nets to zero. A company without that account is 422
  `transfer_account_missing`; a date in a locked period is 422 `period_locked`; journals of different currencies are 422
  `journal_currency_mismatch`. Each leg leaves an audit event.
- The two legs of a transfer are acted on together, in id order: `cancel`, `reset-to-draft` and `post` on either leg act on
  both, each leg leaves its own audit event, and a standalone payment is unchanged. The pair must be two visible payments
  of the same company that point at each other; any other pair is 422 `invalid` and nothing is acted on across companies.
  Each action needs both legs eligible:

  - `cancel` refuses with 422 `invalid_state` when either leg is already cancelled or rejected. It then cancels the legs one
    after the other through Odoo, which decides about a locked period (422 `period_locked`); a refusal on any leg undoes the
    whole request, so no leg stays cancelled alone.
  - `reset-to-draft` accepts only a pair that is cancelled or rejected on both legs (else 422 `invalid_state`) and checks the
    period lock of each leg's date and journal before either changes (422 `period_locked`).
  - `post` accepts only a pair that is draft on both (else 422 `not_draft`) and checks the period lock of each leg before
    posting either. It posts both and reconciles their transfer-account items on the account the legs were created
    with, not the company's current setting, so changing that setting later does not move the transfer. Items that do not
    net to zero and match are 422 `invalid`, and the posting is undone.

  Use a dedicated transfer account: if a bank or cash journal uses the company's transfer account as its outstanding
  payment account, the legs' items on it cannot be told apart from the two transfer items, so the pair is refused
  (422 `invalid`) instead of matched.
- A leg of a transfer is not edited on its own: `PATCH` on a draft leg is 422 `transfer_leg` (after the `not_draft` check,
  so a leg that is not a draft keeps `not_draft`), with a message in the request's language, and its `allowed_actions`
  carry no `edit`.
- Every create, edit, post, allocation and unallocation leaves an audit event.

## Bank statement import (CSV, OFX, CAMT)

Both routes take `{journal_id, content}` (the file text, at most 2 MiB; a CSV at most 5000 rows) and an optional `format`
(`csv`, `ofx`, `camt`). Without it the format is detected from the start of the file (`OFXHEADER` or `<OFX>`; a
`urn:iso:std:iso:20022:tech:xsd:camt.` namespace; anything else is CSV). One route family serves all three:

1. `POST /bank-statements/import/preview` writes nothing. An OFX or CAMT file answers at once with every line the
   import would create (flagged `duplicate` when the journal already holds it), every unreadable row with its number, the
   totals and the balances the file suggests (`balance_start`, `balance_end_real`, for the lines that are not duplicates,
   `null` where the file does not say). A CSV file also takes `delimiter?`, `has_header?`, `date_format?`,
   `decimal_separator?`, `mapping?` (refused for OFX and CAMT, 422 `invalid` on that field): without `mapping` it
   answers the header, a sample and the columns the header names suggest (`suggested_mapping`, English and Arabic words);
   with a `mapping` (`date`, `payment_ref`, and `amount` or `debit` with `credit`; columns by header name, or by position
   when `has_header` is false) it answers the same lines, errors and totals.
2. `POST /bank-statements/import` creates one statement, whole or not at all: an unreadable row is 422 `invalid_rows`;
   lines the journal already holds are 422 `duplicate_lines` (`details.rows`) unless `skip_duplicates` is true; opening
   balance plus the new lines that is not the closing balance is 422 `balance_mismatch` (`details.expected`,
   `details.given`). A CSV import takes `balance_start` and `balance_end_real` (both required). An OFX or CAMT import
   takes them from the file when omitted. The import is audited (`bank_statement_imported`, the outcome names the format).

A file that is not a readable statement of its format, holds more than one statement, has a document type declaration
(CAMT), nests OFX elements more than 12 deep or is in another currency than the journal is 422 `invalid` (`field`
`content` or `journal_id`). When the file and the journal's bank account both have a number and the numbers differ
(compared without spaces, in capitals; a local number matches the IBAN that ends with it) the answer is 422
`account_mismatch` (`field` `journal_id`); a file with no number, or a journal with no bank account, is accepted.

- **OFX** (version 1 SGML and version 2 XML, bank and credit-card statements) is read by `serializers/statement_ofx.py`,
  a small pure reader (no XML parser, so a file cannot declare entities). A line is `DTPOSTED`, `TRNAMT` and `NAME`/`MEMO`;
  the closing balance is `LEDGERBAL`, else `AVAILBAL`. OFX states no opening balance: the suggested one is where the
  journal's latest statement ended (`null` when it has none, then the caller gives it). The `FITID` of each transaction
  is stored on the line as `unique_import_id` (`<journal id>-ofx-<FITID>`, the OCA field with a database unique
  constraint). A line with an id is a duplicate when the journal holds that id, whatever its text and whatever manual
  line looks like it; only lines without an id use the content rule below. A FITID repeated inside one file keeps its
  first use and the next ones become `FITID#2`, `FITID#3` in file order, so the same file imported again is caught.
- **CAMT** (camt.052/053/054) is parsed by the OCA `account_statement_import_camt` engine
  (`account.statement.import.camt.parser.parse`, no wizard); `serializers/statement_camt.py` maps its answer. The file's
  opening and closing balances are used; the opening one moves by the lines the journal already holds, so skipping
  duplicates keeps the check meaningful. A balance the file does not state (camt.052 and camt.054 usually state none) is
  `null`, never 0, and the import asks the caller for it. The engine gives no transaction ids, so CAMT duplicates use the content rule below.

Numbers in a CSV accept thousands separators, parentheses or a sign for negatives, `decimal_separator` `.` or `,`, and
Arabic-Indic digits; dates use one of the listed formats (`DD/MM/YYYY` is not guessed, it is chosen). Every amount of a
file (CSV, OFX, CAMT) and both balances are rounded with the journal currency's rounding, so a three-decimal currency
keeps its fils and a half-up case rounds away from zero. A line is a duplicate
when the journal already holds at least as many lines with the same day, amount and reference as the file has shown so
far, so two identical coffees in one file are both kept; amounts are compared at the journal currency's precision, which
is what `currency.compare_amounts` means. Statements and imports work on bank and cash journals.
The API takes text; the screen decodes the file by its declared charset (byte order mark, XML declaration, OFX 1 `CHARSET`)
and refuses a file with bytes that have no character in it.

## Asset profiles

`POST /asset-profiles` `{name, asset_account_id, depreciation_account_id, expense_account_id, journal_id, method?, method_time?,
method_number?, method_period?, prorata?, plus_value_account_id?, min_value_account_id?}` makes a depreciation profile for the
current company: the asset and accumulated depreciation accounts must be fixed or non-current asset accounts, the expense an
expense account, the journal a general journal. `method` is `linear` or `degressive` here. A profile is archived, never deleted,
and an archived one cannot be chosen for a new asset. Once an asset uses the profile its accounts, journal and method are
fixed (422 `profile_in_use`), so the depreciation of a running asset is never re-based silently; the name and the gain and
loss accounts stay editable. Changing a profile never touches the entries already posted.

## Draft assets: edit and delete

`PATCH /assets/<id>` takes any key of a creation body (`profile_id`, `name`, `code`, `purchase_value`, `salvage_value`,
`date_start`, `opening_date` (`null` clears it), `partner_id` (`null` clears it), `note`, `analytic_distribution`), at
least one, and returns the asset with its board. A new `profile_id` also changes the method. Only a draft is edited (422
`not_draft`); on a bill-linked draft asset (`bill_linked: true`), changing `purchase_value` or `profile_id` is 422
`asset_linked_to_bill`. Setting, changing or clearing `opening_date` requires `finance.setup.manage` in addition to
`finance.assets.manage` (403 `forbidden`); on an ordinary asset (no `opening_date`), a `date_start` in a locked period
is accepted when `locked_depreciation` is `carry_forward` and refused (422 `period_locked` on `date_start` with
`details.lines`) when it is `refuse`; a salvage value above the purchase value is 422 `invalid`. A plain `write` does
not refresh the acquisition line of the board (OCA does that only in an onchange), so the route sets that line to the
asset's depreciation base and start date itself, and the board computed when the asset is validated follows.
`DELETE /assets/<id>` removes a draft through `unlink` (OCA's own refusals, such as posted depreciation lines, are 422
`invalid`). Both write one audit event (`asset_changed`, `asset_deleted`).

## Validated asset correction, reset to draft, and line reversal

- `POST /assets/<id>/correct` (supports `Idempotency-Key`) updates a running (`open`) asset while preserving posted
  moves, opening entries, locked-period immutability and Register == GL parity. Metadata fields (`name`, `code`,
  `partner_id`, `note`, `analytic_distribution`) apply directly without recomputing the board (`reason` optional;
  new non-empty `analytic_distribution` requires `modules.analytic` on `asset.company_id`). Prospective estimate fields
  (`salvage_value`, `method`, `method_number`, `method_progress_factor`) require a non-empty `reason` (422
  `reason_required`), spread the remaining depreciable base prospectively over remaining open periods (IAS 8.36 /
  IAS 16.51, respecting `locked_depreciation` on `asset.company_id`), close the asset if remaining depreciable value
  reaches zero (IAS 16.54), refuse `base_below_depreciated` / `duration_before_posted` / `period_locked`, and refuse
  structural/historical keys (`purchase_value`, `date_start`, `opening_date`, `profile_id`, `method_time`,
  `method_period`, `prorata`) with 422 `immutable_with_posted_entries` (or `asset_linked_to_bill` for bill-linked
  cost/profile). Writes one `asset_corrected` audit event with structured before/after pairs (`<field>: <old>><new>`).
- `POST /assets/<id>/reset-to-draft` returns an `open` asset with zero posted depreciation entries back to `draft`
  (422 `has_posted_depreciation` when any depreciation line is posted; also requires `finance.setup.manage` on
  `asset.company_id` when `opening_date` is set), unlinking unposted lines and writing `asset_reset_to_draft`.
- `POST /assets/<id>/lines/<line_id>/reverse` (supports `Idempotency-Key`) reverses the **latest** open-period posted
  depreciation line (LIFO, 422 `not_latest_posted_line` otherwise) via a balanced reversing journal entry
  (`account.move.reversal`, never unlinking the original posted move), reopening `close` to `open`, and writes
  `asset_line_reversed`. Locked move/reversal dates are refused with 422 `period_locked`. `POST /entries/<id>/reset-to-draft`
  refuses asset depreciation/disposal moves with 422 `asset_linked_entry`.

## Asset disposal

`POST /assets/<id>/dispose` `{date_remove, sale_value?, sale_account_id?, plus_account_id?, min_account_id?, note?}` sells
(`sale_value` above zero, proceeds debited to `sale_account_id`: a bank, cash or receivable account) or scraps a running
or fully depreciated asset, through OCA's removal wizard (`account.asset.remove`, with create/write ACL for the capability
and no `sudo()`). The wizard first posts the depreciation up to the day before the date (an early removal), clears the asset
and its accumulated depreciation, and books the gain on `plus_account_id` or the loss on `min_account_id` (profile
defaults; a missing one the result needs is 422 `invalid`). The removal entry is posted, the asset becomes `removed` and
carries `date_remove`. A date in a locked period is 422 `period_locked`; a date before the last posted depreciation is
refused by the wizard (422 `invalid`); a draft or already removed asset is 422 `invalid_state`.

## Undoing, correcting and matching automatically

- `POST /bank-statement-lines/<id>/unreconcile` undoes a reconciliation through OCA's `unreconcile_bank_line`: the journal's
  reconcile mode decides whether the matching and the entries made for it are removed (`edit`) or the matched entries are
  reversed (`keep`). A line that is not reconciled is 422 `invalid_state`.
- `PATCH /bank-statements/<id>` corrects the name and the opening and closing balances; `DELETE` removes a statement none
  of whose lines is reconciled (422 `has_reconciliations`, `details.line_ids`: undo them first). Both are audited.
- `POST /bank-statements/<id>/auto-reconcile` `{apply?}` answers `{applied, scope, matched, proposed, review}` (`proposed` is
  empty unless the company matches with review, below) and matches only the lines
  that have exactly one certain item: one open item that clears the line exactly, at the company currency's precision,
  and is tied to it by the same partner or by its entry number in the line reference. Uniqueness is proven over every
  row the search can see, never sampled: the search is narrowed in SQL to the posted, unreconciled items of the line's
  company on reconcilable accounts, on the line's side of the money, within one rounding of its signed amount and tied
  to the line, and is read in id order until it is exhausted, with no cap (the 1,000 limit belongs to the manual
  proposals alone). The entry number must be a whole token of the reference, compared without case (`INV/0001` does not
  match `INV/00010`). One proven item matches; two or more make the line `ambiguous`, and nothing is written for it: no
  residual, statement or audit change. A line in a currency other than the company's, and an open item in a foreign
  currency on its own, are never auto-matched (`no_match`); not covered by a test. Without `apply: true` nothing is
  written. Every other line is listed in `review` as `ambiguous`, `no_match` or `failed` (with the refusal's `message`,
  and its `code` when it has one, as `withholding_*` for a vendor withholding refusal, which the dry run reports too);
  nothing is guessed, and each line is matched in its own savepoint so one refusal does not stop the rest. A statement line that a competing apply
  reconciled meanwhile appears in neither `matched` nor `review`.
- With `apply: true` the line is locked, then its item, and both are checked again before OCA reconciles them: a line
  that someone reconciled meanwhile is left alone, an item that no longer qualifies makes the line `no_match`, and a row
  another request holds is `failed`.
- Not done: partial matches proposed automatically.

## Reconciliation rules and the matching scope

A bank reconciliation rule is a stock `account.reconcile.model` of the company (conditions on journals, partners, the
signed line amount and the label; 1 to 20 counterpart lines). `/reconcile-models` reads and writes them, always as
`trigger='manual'`: the API neither reads nor writes the stock trigger. A rule needs one condition (partners, an amount
or a label); the amount parameter a mode does not use is stored as 0. A counterpart line books an account that is not
receivable, payable, liquidity or off balance, as `percentage` of what is left, `percentage_st_line` of the statement
line, a `fixed` amount, or an amount read from the label (`regex`, one capture group, or two for the integer and the
decimal part); it may carry taxes, a partner and a cost-center distribution. A rule stock seeded without accounts reads
as `configured: false` and never proposes. Archiving a rule removes its pending proposals.

`auto_match_scope` (company setting, `finance.setup.manage` in the company and its parent) is `certain_only` (default:
`auto-reconcile` is exactly the matching above, reads no rule and no proposal, and answers `proposed: []`) or
`rules_with_review`. Under `rules_with_review` the lines no open item settles are tried against the active rules in
`sequence, id` order, in Python over the loaded rules (no SQL on Odoo tables); the first rule that fits and whose lines
clear the line becomes one pending `liwan.finance.bank.proposal` (written only with `apply`, `proposed` in the answer;
a rule whose lines do not clear the line is `rule_unbalanced` in `review`, a line in a locked period `failed`). A rule
never reconciles a line: `POST /bank-statement-lines/<id>/proposal/confirm` books it (the lines come from the rule as it
is at that moment; 409 `conflict` when the proposal is no longer the line's pending one, 422 `rules_disabled`,
`invalid_state`, `rule_inactive`, `period_locked` (the tax lock too when a rule line carries a tax), `not_balanced`);
`/proposal/reject` turns it down, keeps the rejection and never proposes that rule for that line again; the batch
`POST /bank-statements/<id>/proposals/confirm` settles each line in its own savepoint and names the failures. A manual
reconcile (`reconcile_model_id`, alone or after items) books the leftover with a rule; a manual or certain
reconciliation clears the line's pending proposal. Lock order: statement line, then proposal, then journal items.
A proposal belongs to one rule: when a run finds another rule for the line, the pending row is deleted and a new one is
made, so the id a person saw answers 409 `conflict` and the person never confirms a rule other than the one shown. A proposal belongs to the rule as it was when it was made: archiving a rule, or changing its conditions or lines
(`PATCH` with any condition or `lines`; a name or sequence alone keeps them), removes its pending proposals; a matching run that read the rule before the change was saved can still add a proposal of the old version, and confirming it checks the rule again and books from its current version; confirming
a proposal whose rule has since been archived, left incomplete, outside the pattern subset below, no longer fits the line's
conditions or books fixed amounts in a currency other than the line's is 422 `rule_inactive`, and booking such a rule by
hand (`reconcile_model_id`) is 422 `invalid` on `reconcile_model_id`. An `apply` run also removes the pending proposal of a
line that has become ambiguous or failed since (a dry run writes nothing). A run that applies while a rule is being changed can
still write a proposal of the rule's old version after the change removed the old ones; confirming it checks the rule as it is
then (`rule_inactive` when it no longer fits), so nothing is booked from a rule that changed. Two runs that apply to one
statement at once write one pending proposal per line: the later answers 409 `conflict`. The matching is computed first, without locks,
so postings and other writers of the company are never held up by a long run; only to write the proposals does the run lock
the lines and then the settings row that answers for the company, as the settings write does. A switch to `certain_only`
either commits first (the run is retried on its new snapshot and reads the new scope) or is refused as busy, so no proposal
is written behind it; a statement shows its pending proposals only while the company matches with review, and one whose
rule can no longer propose is shown with no lines and `balanced: false`. The patterns of the rules run for at most
`MATCH_SECONDS` (5 s) in one request, whichever route runs them, and the budget is checked before every rule and before
every pattern: `auto-reconcile` lists the lines it did not reach in `review` as `failed` with a message to apply again, unless
a line already has a pending proposal, which stays untouched and is left out of the answer; the lines without a pending
proposal are matched first, so a statement too large for one request is finished by the next runs and loses no proposal (a
line no rule fits keeps being tried first, so many such lines can still use the whole time of every run). `GET
/bank-statements/{id}` shows a proposal it could not compute in time as clearing nothing (`balanced: false`, no lines), and
the batch confirm lists the proposals left when the time is spent in `failed` with code `time_spent` (they stay pending); a
single confirm or a manual booking whose patterns find the time spent is 503 `time_spent`. A rule may read the amount of at
most 3 lines from the label (`regex` lines): more is 422 `invalid` on `lines[n].amount_type`, and a stored rule with more is
`configured: false`.
Switching to `rules_with_review` turns every rule of the company that would reconcile by itself (archived ones too)
into a manual one in the same operation; switching back removes the pending proposals and keeps the rules. Both write
the settings audit event with the count. A company in `rules_with_review` refuses `trigger='auto_reconcile'` on
create, write and `action_set_auto_reconcile`. The ACL rows that make this possible without `sudo()` are
`finance.setup.manage`: read and write `account.reconcile.model`, read and delete proposals.

Conditions on the amount compare the signed amount of the line: money out is negative, so `lower 50` matches every
outgoing payment (and every incoming one below 50); a rule for fees of at most 50 is `between -50 and 0`. A rule that books
a bank fee together with its VAT, so that the tax and the base together are the whole line, needs a price-included tax on
its line (`price_include_override: tax_included`): with a price-excluded tax the tax comes on top of the amount, the lines
exceed the bank line and the rule is `rule_unbalanced`.

Patterns (`match_regex` and the amount of a `regex` line) run on text from the bank, and Python's `re` backtracks, so
`models/safe_regex.py` accepts a bounded subset only, at validation (422 `invalid` on the field) and again before a stored
pattern is compiled (a rule that fails it is `configured: false`, proposes nothing and cannot be booked). A pattern has a
budget of choices that must stay under 20,000 over the first 128 characters of the reference or note (nothing longer is
searched); the message of a pattern over it suggests bounding the repeats (`\d{1,10}` instead of `\d+`) or putting the
captured amount last. Each variable quantifier (`?`, `*`, `+`, `{m,n}`) multiplies it by the lengths it can take (`?` 2, `\d{1,3}` 3,
`.*` 129), an alternation (at the top level too: `a|b|c` adds its three branches) adds its branches, a group repeated a fixed number of times is raised to that power, and a
quantifier at the very end of the pattern counts 1 because the first match ends the search. A group with a choice inside
(`(a+)+`, `(a|b)*`) is never repeated a variable number of times; backreferences, lookaround, conditionals, comments and
inline flags are refused, groups nest at most 16 deep, a repeat count is at most 100 and a pattern at most 255 characters;
anything the scanner does not understand is refused. The cap was set by measurement (the worst accepted random pattern
stays under about 50 ms from every start position of adversarial texts). `INV\s*(\d+)`, `FEE (\d+[.,]\d+)`,
`fee.*?(\d+[.,]\d+)` and `\bVAT\s*(\d+)%` pass; `fee\s*(\d+[.,]\d+)\s*SAR` (three open repetitions before a required
tail) and `a?` repeated thirty times do not. An amount read from the label follows the separators: when `.` and `,` both
appear the last one is the decimal mark; a repeated separator groups thousands; a single `,` before exactly three digits
groups thousands (`1,250` is 1250) except in a currency of three decimals, where it is ambiguous; a single `.` before exactly
three digits is the decimal mark in a currency of three decimals (`2.500` is 2.5) and ambiguous in every other (`12.500`);
any other single separator is the decimal mark. Arabic and Persian
digits and separators, the Arabic comma included, are read. A text that stays ambiguous gives no amount: that rule proposes
nothing for the line, and a later rule may still propose.

Amounts are computed in the currency of the bank transaction (the line's foreign currency, else its journal's) and
carried to the company currency at the rate the bank applied (`company amount / transaction amount`), the rounding
settled on the largest line when the lines clear the transaction, so a foreign line is booked without converting twice.
A fixed or label-read amount is in the currency of the rule's journals: it applies to a line in another currency than the
company's only when the rule pins journals of that currency. A line may carry `foreign_currency` and `amount_currency`
(multi-currency section; 403 `module_disabled`); reconciling it, or an item in a foreign currency, needs the exchange
journal and accounts (422 `exchange_config_missing`). The open items list gives `currency`, `amount_residual` (company
currency), `amount_residual_currency` (the item's currency), `amount_residual_line_currency` and
`estimated_exchange_difference` (company currency; positive is a gain at the bank's rate). A line's `amount_residual` is in
the currency it was paid in (its foreign currency, else its journal's), so the items to match are summed in
`amount_residual_line_currency`: the item's own residual when it is in that currency, else its company-currency residual
converted at the line's date, which is how the booking counts it (not capped at what is left of the line).

OCA reconciles a statement line by itself when it is created outside a test; `_auto_reconcile` is overridden to do
nothing, so every reconciliation is asked for through a route.

## Cash flow statement

`GET /reports/cash-flow?date_from&date_to` (`finance.statements.read`) is the statement of cash flows by the indirect method,
built from the posted journal items of the current company with the year-end closing entries left out. Cash is the
accounts of type `asset_cash`. Operating is net income, the depreciation added back, and the change of receivables, prepayments,
other current assets, payables, credit cards and other current liabilities; investing is the change of the fixed and
non-current asset accounts less the depreciation (so only purchases and sales remain); financing is the change of equity,
the retained earnings account included, and of non-current liabilities. Each line is an account with its cash effect
(positive when cash comes in), so it can be opened down to the entries. `difference` is the check against the change of the cash accounts: it is zero when every account kind
is classified, and a kind outside the three sections would show there, not be hidden. `basis` is `indirect` and `statutory`
is always `false`: this is an accounting statement from the books, not a filed one; a Saudi accountant must review its
classification before it is relied on. The direct method is not offered (it needs the payment-to-document chain that Odoo
Community's reports do not keep).

## VAT return boxes

`GET /reports/vat-return?date_from&date_to` gives the sixteen boxes of the Saudi VAT return (standard rated sales, private
healthcare and education, zero rated, exports, exempt, total sales; standard rated, customs, reverse charge, zero rated and
exempt purchases, total purchases; the VAT due, corrections, carried-forward credit and the net VAT) with a `base` and/or
a `tax` column. LiwanOS reads the definition `l10n_sa.tax_report_vat_filing` that the Saudi localisation ships as data (the
engine that evaluates it is Enterprise) and applies its rule: a tag box is the balance of the posted items that carry the
tag, negated when the formula starts with a minus; a total box adds and subtracts boxes by code. Stock ships box 2 without the
minus of the other sales boxes, so LiwanOS negates that box itself until stock is corrected
([local workarounds](../../docs/odoo-update-assessment.md#9-local-workarounds-over-odoo)). A tax therefore lands in
the box its tax tags name, which a company must check for any custom tax it adds. `GET /reports/vat-return/items?code&column`
lists the journal items behind one column of one box (entry, type, account, partner, balance and contribution), so every
figure opens down to the documents. The answer is `status: draft_for_review` and `filed: false`: LiwanOS prepares the figures,
the taxpayer reviews them and files on the ZATCA portal. Opening a custom tax's tags, the correction boxes 14 and 15 (which
come from tagged manual entries) and the review by a Saudi accountant are not automated.

## Zakat workpaper

The Zakat base is the books' figure (the MIS template, simplified, for management information) plus what only the company
knows. `finance.zakat.manage` records **adjustments** for a fiscal year end: `{date_to, kind: add|deduct, label, amount, note?}`;
`GET /reports/zakat-base` then answers `template_base`, the `adjustments`, `adjustments_total`, and `base` and `zakat_due`
after them (a negative base owes nothing). `finance.zakat.review` records a **review**: the reviewer states a `credential`
(for example a SOCPA licence number; LiwanOS does not verify it) and the row keeps the base and Zakat due as reviewed, the
reviewer, the time and a fingerprint of the books' figures and the adjustments. `status` is `management_information` until a
review exists, `reviewed` while the latest review still matches, `review_stale` after any later posting or adjustment; reviews are
never edited or removed. Preparing the adjustments and reviewing them are separate capabilities, so one person need not do both.
`filed` is always `false`: this is a workpaper; filing the Zakat return is the taxpayer's, and the formula's compliance with
ZATCA's rules is for a qualified Saudi accountant to confirm (see the template's `disclaimer`).

## Journal entries

`/entries` is the manual journal entries of the current company: `move_type = entry` without a payment or bank
statement origin and without a cash-basis tax origin. Invoices, payments (and their reversals) and the entries Odoo generates (cash-basis, exchange-difference) are 404
on every entries route, reads included. Entries are in the company currency: a request has no `currency` key, a response reports the company currency code.

- `POST` takes `{journal_id, date, ref?, lines}`; the journal must be a `general` journal of the company, each line is
  `{account_id, partner_id?, name, debit, credit}` with exactly one of `debit` and `credit` above zero (else 422
  `invalid` on `lines[i]`) and at least two lines are needed to balance. The totals must be equal in the company
  currency, else 422 `unbalanced` (`details.debit`, `details.credit`) before Odoo is called. No tax keys exist.
- `PATCH` of a draft follows the invoice semantics: a body with `lines` replaces every line (and is balance-checked
  again), a body without keeps them. A non-draft entry answers 422 `not_draft` to `PATCH`, `DELETE` and `post`;
  `reset-to-draft` on a draft is 422 `invalid_state`.
- `reset-to-draft` of a posted entry with a reconciled line is 422 `has_reconciliations` (`details.line_ids`):
  `POST /entries/<id>/unreconcile` first (it removes the reconciliation of the entry's reconciled lines through
  `remove_move_reconcile`, 422 `invalid_state` when there is none, lock dates mapped like the reset). An entry date in a closed period is 422 `period_locked` (field `date`) on create, `PATCH`
  and `post`, refused up front because Odoo would silently move the date when posting; a refused reset maps to the same code.

## Schedules and entry templates

`PUT /entries/{id}/schedule` or `/invoices/{id}/schedule` sets `auto_post` (`at_date`, `monthly`, `quarterly`,
`yearly`) and `until` (null, or an inclusive end date for periodic schedules). The document must be an unfrozen
draft manual entry, vendor bill or customer invoice. The caller needs the family's posting permission in that
company. `DELETE` on the same path needs manage permission and stops future automation even on a frozen draft.
Both return the document detail. Lists accept `schedule=scheduled` or `schedule=held`; each row and detail includes
the schedule, author, series origin and any hold reason.

Odoo's auto-post cron selects the due drafts. Each occurrence must pass the live author, entitlement, approval,
segregation and posting checks. The origin creator and scheduler, not the last poster, count as creators of a
copy. A refusal leaves a draft with a reason, an audit event and a bell notification for authorized recipients.
The next occurrence keeps the original calendar, including across a date adjustment. Catch-up after an outage is
one occurrence per series per cron selection. A held draft can be reviewed and posted manually without a second copy.
Taxed bills need human confirmation of the supplier invoice. Untaxed bills follow `locked_bill_date`. A bill's vendor
withholding is checked again when it is due: a wrong selection holds it as `withholding_invalid` in every mode, and under
`enforce` a service line of a non-resident vendor without its withholding tax holds it as `withholding_required`; the
other due documents of the run post. A sale in
a locked period stays held. An earlier issue date requires human review unless the invoice policy sets it at post.

`GET /entry-templates` and `GET /entry-templates/{id}` require entry read permission. Entry managers may create,
patch (replace all lines together) and delete templates. Computed lines use numbers, earlier `L<sequence>` references,
parentheses and `+ - * /` only. `POST /entry-templates/{id}/entries` takes `date`, one amount per input sequence,
optional `partner_id`, `ref` and `schedule` (requires posting rights). OCA `account_move_template` generates a
balanced draft; the template itself never runs on a timer. Both POST routes accept `Idempotency-Key`.

## Cost centers (analytic accounting)

Cost centers are stock `analytic` plans (`account.analytic.plan`) and accounts (`account.analytic.account`);
nothing is added to the schema. A plan is shared by every company of the database (stock plans have no
company); an account belongs to the current company. Shared (company-less) and other-company accounts are
404 on the account routes and 422 in a distribution.

- Plans: `POST {name, parent_id?}`, `PATCH {name}`. The parent is chosen at creation only, because moving a plan
  makes Odoo rebuild the plan columns of its analytic items. **Schema side effect:** creating or renaming a
  ROOT plan (no parent) makes Odoo add a column and an index to `account_analytic_line` (and the other analytic
  tables, `project_project` among them) and reload the registry, so those two calls need `finance.setup.manage`
  in addition to `finance.analytic.manage`; a sub-plan only adds a grouping field and needs
  `finance.analytic.manage` alone. Accounts: `POST {name, plan_id, code?, active?}`, `PATCH` any of them;
  `active: false` archives and `true` unarchives, there is no delete anywhere. An account moves to a plan of
  another ROOT plan only while no analytic item and no journal item distribution names it (422
  `analytic_account_in_use`; Odoo's own `RedirectWarning` is answered the same way); a move between sub-plans of
  the same root is always allowed. Lists are `{items, total}`; accounts list `archived=false` by default.
- `analytic_distribution` on an invoice line or a manual entry line is a strict object
  `{"<account id>": percent}`: each percent is above 0 and at most 100 and each account an active account of the
  current company (422 `invalid` on `lines[i].analytic_distribution`). Odoo's own rule: the percentages of one
  root plan add up to at most 100 (the rest is unallocated), and a plan its applicability marks mandatory must
  reach 100 when the document is posted (Odoo's refusal comes back as 422 `invalid`). Keys are canonical account
  ids (`^[1-9]\d*$`). **An absent key is not the same as `{}`:** a line without `analytic_distribution` is left to
  Odoo, so its analytic distribution models (partner, product, account prefix) may fill it in; `{}` is an explicit
  "none" and is stored as such. A `lines` PATCH replaces every line, so a line loses its distribution unless
  it is sent again (an absent key then means the Odoo default again). Every line in a response carries
  `analytic_distribution: [{account, percent}]` where `account` is `{id, name, code}`. A stored key naming several
  accounts at once (`"1,2"`, made by Odoo's own screens and distribution models) is flattened to one entry per
  account, which keeps each plan's percentage but is **lossy** to send back, so a `lines` PATCH that would rewrite
  a line holding such a key is refused (422 `invalid` on `lines`). An account the caller cannot read (legacy data
  of another company) keeps its percentage and shows as `{id, name: '', code: ''}` instead of failing the whole
  document. A writer needs only the invoice or entry capability for this, not
  `finance.analytic.read`, and a reader of invoices sees the cost center names of the lines.
- `GET /reports/analytic` returns income, expense and net per cost center in the company currency, for the
  posted items of the period, optionally for one plan and its sub-plans (every active account of the company is
  listed, zeros included, plus any archived account with activity; shared company-less accounts are left out, so
  every row has a working drill-down). The source is `account.analytic.line`,
  the items Odoo creates when a distributed journal item is posted and removes when it returns to draft, read with
  `_read_group` per root plan column; it holds the share of each account with the percentages already applied.
  Only items on income and expense accounts count (`internal_group`): income is the credit balance, expense the
  debit balance, net is income less expense. `GET /reports/analytic/lines` lists the items behind one row (newest
  first, `limit`/`offset`), with the same scope, so its amounts add up to the row.

## Debit notes

`POST /invoices/<id>/debit-note` takes the optional `{reason, date, copy_lines}` (date defaults to today in Odoo, the
lines are not copied by default) and runs the public `account.debit.note` wizard of `account_debit_note`. Only a posted
customer invoice or vendor bill that is not itself a debit note can be debited: a draft is 422 `not_posted`, a credit
note or a debit note 422 `invalid_state`. It answers 201 with the new draft invoice (`debit_origin_id` links it to the
original), which is then posted through the normal `/invoices/<id>/post` route.

## Credit notes

`POST /invoices/<id>/credit-note` takes the optional `{reason, date}` (date defaults to today in Odoo) and runs the public
`account.move.reversal` wizard of `account`, which always reverses every line (no partial amount: edit the draft's lines
before posting for a partial credit). Only a posted customer invoice or vendor bill can be credited: a draft or cancelled
invoice is 422 `not_posted`, a credit note 422 `invalid_state`, a date in a locked period 422 `period_locked`. It answers 201
with the new draft credit note (`out_refund` / `in_refund`; `credit_origin` links it to the invoice, the serializer's name for
`reversed_entry_id`). Posting it through `/invoices/<id>/post` reconciles it with the invoice and lowers its residual.

## Lookups

`GET /countries` and `GET /countries/<id>/states` feed the partner and company address fields, so either
`finance.partners.read` or `finance.setup.read` opens them (403 otherwise). `q` matches the name or the code. Names are
Odoo's translated names, in the language of the request user; nothing is hardcoded. Lists are paged
(`limit`, `offset`, the shared API maximum), an unknown country is 404.

## Setup and VAT report routes

- `GET /setup`: `finance.setup.read`, held in the company the read returns. The route gate also admits a
  grant held in a descendant branch, but the answer is one company's own identity and lock dates, so the
  read rechecks the capability in the working company: a reader granted only in a branch answers 403
  `forbidden` from a parent session and the body carries no field of the parent. Switched into the branch
  (`POST /api/v1/me/company`), the same reader reads the branch setup (`tests/test_finance_setup.py`).
  Chart, company tax identity (read-only here; written by the company profile, `PATCH /api/v1/admin/company`), fiscal settings, journal and tax counts,
  ZATCA readiness, `ready` and stable `blockers` codes (`vat_15_tax_missing`,
  `company_vat_missing`, `company_registry_missing`, `company_address_incomplete`, `zatca_not_onboarded`, or
  `zatca_test_environment` in its place while a sales journal is linked to a ZATCA test environment that does not count).
  `company_vat_missing` and the ZATCA codes block only an establishment registered for VAT. A branch's tax counts include the
  taxes of the chart it shares with its ancestors. `company.vat_registered` is the establishment's registration for VAT.
  `warnings` (`zatca_test_documents_allowed`) never hold `ready` back.
  The chart is not a setup step: provisioning makes the root company Saudi (`liwan_platform`) before
  `account` installs, so stock loads the `sa` chart and its VAT taxes, and stock loads the root's chart
  into every new branch. This module's install hook rounds the taxes of the Saudi companies globally.
- `PATCH /setup/fiscal` (`fiscalyear_last_day`, `fiscalyear_last_month`, the sale, purchase, tax and
  global lock dates; never the irreversible hard lock date): `finance.setup.manage` (needs
  `finance.setup.read`), held in the company it writes. The route gate also admits a grant held in a
  descendant branch, but every setup write acts on one company's own fiscal settings, so the write
  rechecks the capability in the working company: a manager granted only in a branch answers 403
  `forbidden` from a parent session and nothing is written. Switched into the branch
  (`POST /api/v1/me/company`), the same manager writes the branch setup
  (`tests/test_finance_setup.py`); it returns the full setup status
- `POST /setup/fiscal/lock` (`hard_lock_date`, `confirm: true`): `finance.setup.manage`, held in the
  company it writes. The route gate also admits a grant held in a descendant branch, but the lock write
  acts on one company's own lock date, so the write rechecks the capability in the working company: a
  manager granted only in a branch answers 403 `forbidden` from a parent session and nothing is written.
  Switched into the branch (`POST /api/v1/me/company`), the same manager hard locks the branch
  (`tests/test_finance_setup.py`). The confirmed date only moves later; drafts or unreconciled bank
  lines up to it refuse the lock (422)
- `GET /reports/vat?date_from&date_to`: `finance.reports.read`. Per tax base and tax amount for sales
  and purchases of the posted entries of the current company, and `net_payable` (output minus input VAT)

## Finance settings: the optional sections (`liwan.finance.settings`)

One record per company (`_liwan_scope = 'company'`) holds the tenant's switches for the optional sections of Finance. A new
branch starts with a copy of its parent's values. `res.company.create` provisions the record for every company it creates, whoever the creator is and whether or not the
creator holds a finance capability (the provisioning runs elevated). The product creates
its companies as the superuser (the administrator flow `_liwan_create_branch` in `liwan_platform/models/entitlement_service.py`
and the operator's branch fulfilment in `tools/shared_saas_lifecycle/subscription_effect.py`); the migration provisions the
companies that already exist. A company whose record was removed or that was created another way reads its parent's values
(the defaults for a root) when the caller is a member of that parent, the defaults otherwise, and gets its record, copied
from its parent, on its first write.

| Switch (`modules.<key>`) | Default | Switch-off rule |
| --- | --- | --- |
| `assets` | on | refused (422 `assets_running`) while an asset is running (`open`), and (422 `assets_in_draft_bills`) while a draft vendor bill carries an asset profile on a line; the data stays |
| `budgets` | on | allowed; the data stays and `models/budget_guard.py` keeps guarding it |
| `analytic` | on | allowed; the data stays, and a draft keeps saving the distribution its lines already hold |
| `multi_currency` | on | refused (422 `foreign_currency_items_open`) while a posted, unreconciled item of a reconcilable account is in a foreign currency, (422 `foreign_currency_drafts`) while a draft document is in a foreign currency, (422 `foreign_currency_journals`) while an active journal carries a foreign currency, and (422 `foreign_currency_accounts`) while an active account does; a foreign-currency sales order cannot be invoiced while it is off (403 `module_disabled`, and its invoicing hints say false) |
| `recurring` | off | stops the company's periodic draft schedules and disables templates; keeps drafts, templates, holds and `at_date` posts; switching on does not restart schedules |
| `cheques` | off | stored, editable and returned; no route is gated by it |
| `approvals` | off | closes pending requests and releases approved drafts in this company, preserving evidence. Review and segregation stop; payment mode, invoice dating and statutory locks remain. |

- `recurring_on_lock` (company scope, copied on branch creation) defaults to `refuse_notify`: hold locked entries.
  `next_open_day` uses Odoo's first open accounting date for an unbound entry only. The scheduler checks the setting
  when the document is due. `scheduled_document_count` counts periodic drafts for settings managers only.
- `statement_locked_lines` (company scope, default `refuse_file`; a branch copies its parent's value) is what a bank
  statement import does with lines dated inside a locked period, for future imports only. `refuse_file` refuses the whole
  file (422 `period_locked` on `lines[i].date` of the first locked line, `details.rows` naming the file rows of all of
  them). `import_open_lines` leaves the locked lines out and moves the opening balance by their amounts, so the
  statement still closes where the file does; the answer carries `skipped_locked: {rows, total}` (empty and zero
  otherwise), and a file whose every line is locked is refused. A manual `POST /bank-statements` always refuses.
- `locked_depreciation` (company scope, default `carry_forward`; a branch copies its parent's value) is what fixed-asset
  depreciation does when an ordinary asset (no `opening_date`) starts in a locked period, for future validations only.
  `carry_forward` zeroes locked-period lines and carries their sum into the first open depreciation line (whole-life
  locked ordinary assets are refused). `refuse` refuses creating, editing or validating ordinary assets whose start date
  or depreciation falls in a locked period (422 `period_locked` on `date_start` with `details.lines`), blocks closing or
  locking over draft ordinary assets (`draft_assets_in_period`), and refuses switching to `refuse` while a draft ordinary
  asset starts in a locked period (`assets_draft_in_locked_period`). Explicit `opening_date` (`liwan_opening_date`,
  requiring `finance.setup.manage` in addition to `finance.assets.manage`) is the sole path to non-zero `init_entry`
  depreciation lines.
- `locked_bill_date` (company scope, default `first_open_period`; a branch copies its parent's value) governs purchase
  documents (`in_invoice`, `in_refund`, `in_receipt`) whose `invoice_date` lies in a locked period: `first_open_period`
  keeps `invoice_date` and posts on Odoo's first open accounting `date` (exposed on invoice shapes; assets created from
  the bill start on that moved date); `refuse` refuses them (422 `period_locked`). Sale documents (`out_*`), manual
  entries and payments in a locked period are always refused (ZATCA).
- `vendor_withholding` (company scope, default `suggest`; a branch copies its parent's value once; not part of the
  inherited approval policy) governs settling a service bill of a non-resident vendor: `off` no prompt, `suggest` the
  invoice preview prompts and the payment goes through, `enforce` refuses the settlement while a service line lacks its
  withholding tax. A change applies to future settlements only (drafts and old unpaid bills are checked at their next
  payment, posting or allocation); see 'Vendor withholding at settlement'.
- `GET /sections` (signed-in working-company member, `finance.enabled`): `{modules}`, the on/off map alone. Finance
  navigation and connected app screens use it without gaining access to the settings or Finance records.
- `GET /settings` (`finance.setup.read`, held in the working company) returns the local switches, locked-period choices,
  approval controls and policy source, `can_manage` and `revision`. `PATCH /settings` requires `revision` and at least one field
  (`finance.setup.manage` in the working company and in its parent, else 403
  `forbidden`; a stale `revision` is 409 `conflict`; a write that changes no switch keeps the revision and writes nothing).
  `GET /settings/presets` (`finance.setup.manage`): the sectors `services`, `trading`, `contracting`, `import_distribution`
  with the switches each writes (`cheques` off for services, on for the others; `multi_currency` on) and whether the
  settings already hold them; applying one is an ordinary `PATCH`. Except for services they also separate bill creation
  from posting when the policy is locally editable. No preset enables review or selects reviewers.
- A section is open when its entitlement (`finance.enabled`, `requires_feature`, 403 `feature_not_included`) and its switch
  (`require_finance_module(key, company)` in `controllers/common.py`, 403 `module_disabled`) both hold, in that order.
  Record routes use the record's company after resolving it in the caller's scope (an unseen record stays 404).
  Collections and shared analytic plans use the working company; budget versus actual uses the selected budget's company.
  ZATCA has no switch and works with every one off. The routes of `assets` and `asset-profiles`, `budgets` and the budget report,
  `analytic-plans`, `analytic-accounts` and the analytic reports are gated; a currency other than the company's on an
  invoice, account or journal is the `multi_currency` section's (`liwan.finance.settings._liwan_require_currency`); a
  non-empty `asset_profile_id` on an invoice line is the `assets` section's and a non-empty `analytic_distribution` on an
  invoice or entry line is the `analytic` section's (empty values always pass, and so does a distribution identical to one
  the document's existing lines already hold, so a draft saved before the section was switched off can still be saved; reads are never gated).
- Each write that changes a switch or a policy choice is one `finance_settings_changed` audit event naming the keys and `old>new`; a refused
  write leaves none. The export carries the `finance_settings` dataset and the AI agent reads the settings with
  `finance.get_settings`.

## Exchange rates and period-end revaluation

The `multi_currency` switch gates the routes above for the **record company**. Rates belong to
the root. A branch uses its root's rates but has its own revaluations, lock dates, journals and
switch. A manager gets both permissions; accountants and auditors get read only. Custom roles
receive neither on upgrade. Managing currencies requires read. Running and cancelling also
require entry posting rights; changing exchange accounts requires setup management instead.

A quote is the number of company currency units for **one** foreign unit. Enter `date` and a
positive finite `rate`, send `expected_rate` on an edit or `expected_active` to toggle a currency.
Global rates are read-only. The last root rate on or before the date takes priority over global
rates. A missing rate blocks posting; there is no future or one-for-one fallback. A date covered
by the root's lock is immutable. Currency status is shared in Odoo; do not deactivate the company
currency or currencies needed by open items, drafts, active accounts or journals.

`PATCH /setup/fiscal` sets the company's `currency_exchange_journal_id` (active general journal),
`income_currency_exchange_account_id` and `expense_currency_exchange_account_id`. A missing
reference blocks posting with `exchange_config_missing`. The following `/settings` choices have
company scope; a new branch copies its parent's choices. A setup manager in that company and
its parent can change them. A change applies only to future runs.

- `fx_revaluation_method`: `open_items` (default) includes foreign items on all reconcilable
  accounts. `account_balances` restricts them to accounts denominated in foreign currency. Both
  include non-reconcilable foreign accounts by balance. Reconcilable positions are always tracked
  individually so partner, maturity and settlement remain attributable to the right item.
- `auto_match_scope`: `certain_only` (default) or `rules_with_review` (see Reconciliation rules and the matching scope;
  the switch normalizes or clears existing rules and proposals).
- `fx_reversal`: `next_day` (default) reverses the target carrying adjustment on the following
  day. Odoo posts a future reversal on its due date even if the section is later switched off.
  `none` carries the adjustment until the next run or settlement. Partial payments release the
  corresponding share; removing a reconciliation offsets its release. A late run and cancellation
  both take account of later payments already recorded.

Preview a date no later than today. Send that date and `basis_digest` to post. One posted run is
allowed per company and date, including zero adjustments. A new run cannot predate another
posted run. After a stale preview, refresh before retrying. The adjustment equals the rounded
foreign residual at the closing rate less the historical book residual and any carrying amount
already outstanding. Only generated lines are matched, never customer items. The lines have
zero foreign amount. They remain readable as entries but cannot be reset, edited or matched
through manual entry or bank reconciliation routes. The dedicated `fx_revaluation` kind is not
subject to manual-entry review; posting still checks the lock. A company-row fence serializes
posting and cancellation with foreign settlements without changing the public settings revision.

Corrections to rates or backdated settlements can make a run stale. Before locking or closing,
post any pending reversal due in the period, cancel affected runs newest first (`revision` and
`reason`), then preview and post again in date order. The lock check counts descendants even
outside the manager's company rules; only counts are returned. Audit events record rate/status
changes and posting/cancellation. The tenant export includes runs, basis lines and CE rate rows
(`rate` there is Odoo's stored rate, not the inverse quotation on the API).

## Approval and posting controls

`branch_policy` defaults to `inherit_parent`. Branches use the nearest governing company's live policy,
`payment_posting_mode` and `approved_invoice_max_age_days`, not its approvals switch. A branch switching to `own`
confirms the displayed local policy with `confirm_own`; returning to inheritance keeps local rows dormant. Send the
`effective_source_revision` with edits based on inherited choices so a changed parent produces 409 `conflict`.

Each registered policy has `approval` (`off`, `always`, `above_threshold`), `threshold` in company currency, an optional
published `process_id` and `segregation` (`off`, `creator_cannot_post`, `create_approve_post`). The last mode requires
active review. Thresholds use magnitudes and exclude equality. Credits and receipts follow the corresponding invoice or
bill policy. Only customer invoices can use `invoice_date_on_post: set_at_post`; `keep` is the default. For approved
customer invoices of VAT-registered establishments the original date is checked before any rewrite: a null age limit
disables the age test, zero permits no prior day. Saudi companies use the Riyadh calendar. Locks still apply.

The shared service snapshots each submitted process. A pending or approved request freezes the draft, lines and
attachments. Rejection or withdrawal releases it. The final decision does not post. The post action rechecks content,
the current company policy, actual approvers, posting rights and accounting locks. Resetting a posted document to draft
requires a new approval. Payroll documents are resumed only through the originating application.

One rule, `generated_document(move)` in `models/payment_transaction.py`, says which documents the payment flow posts without
a person: without `finance.enabled`, a posting right, an approval request or segregation. A tenant with online payments and
without Finance issues them too, whoever brings the money. The rule holds only while
`liwan.payments.service._liwan_post_order_documents` posts the documents the flow just made, on that cursor, and ends with that
call, a refused one included. The document is a draft without an approval request, of the company of its orders, which are
online orders or staff quotations (`sale.order._liwan_invoices_receipts`). Every product line of an invoice, deposit lines
included, comes from the lines of those orders; a credit note reverses a posted invoice of them. Accounting locks, VAT, ZATCA,
exchange rate and asset checks still apply. Every other posting needs a person's right and approval: a staff draft of the same
order posted meanwhile and a person's own credit note included. When the sales journal is not linked to ZATCA, the money is
recorded and what waits keeps the cause `not_linked` (`liwan_payments`, "A receipt is always recorded").

No new online order starts on that path: `payments_tax_gate.py` overrides `_liwan_require_order_invoicing` of `liwan_payments`
and refuses one whose invoice `zatca_blocks_posting` would refuse. `details.reason` is `zatca_not_linked` when the tenant has
Finance, and `tax_invoicing_needs_finance` when it does not, since the journal is linked inside Finance only.

A captured gateway payment is always recorded, whatever became of the invoice it was paid for. One that was cancelled or went
back to a draft meanwhile is never posted by the payment; the payment stays open on the customer that
invoice was booked on (`_liwan_payment_customer`), for staff to allocate or refund, and settles the draft when staff post it. Starting a payment of such an invoice is
still refused. A refund the gateway made is recorded the same way beside a draft or cancelled document, on the customer its
payment is booked on; recording one requires `payments.refund` in the order's company. A document of another company that
the refund itself names refuses it (`not_posted`). One that only its payment is linked to is no obstacle in any state: the
refund is never matched with it.

`payment_posting_mode` defaults to `immediate`, incompatible with active payment review or separation. Choose
`draft_then_post` in the same settings write to enable them. Registering against invoices then records the intended
allocations without settling invoices. Posting compares outstanding amounts and recalculates the settlement before
booking it. A stale allocation must be cancelled and registered again. Transfer legs share one decision and post together.

## Setup elevation (documented `sudo()` cases)

Stock refuses `res.company` writes without the Access Rights group. `liwan.finance.setup` elevates in exactly
one method, which checks `finance.setup.manage` itself before it elevates (a direct call without it raises
`AccessError`), the R7 case "finance setup (company fiscal settings)": `_liwan_write_company` writes the current
company only, restricted to a field whitelist (the fiscal year day/month and the four non-hard lock dates). Any
other field, including `hard_lock_date`, raises `AccessError`.

Through `POST /setup/fiscal/lock` a hard lock date earlier than the stored one is 422
`lock_date_loosening`; the date only moves later and is never removed. `PATCH /setup/fiscal` never
compares lock dates: a soft lock accepts `null` or any earlier date, so loosening one answers 200, and
`hard_lock_date` sent there is refused as 422 `invalid` by the payload whitelist (the `AccessError`
above appears only on a direct ORM write of a field outside the whitelist). Stock `RedirectWarning`s
(for example unreconciled bank lines before a lock date) become 422 `invalid` without the action link.

It re-checks that the record is the current company. Reads, validation and serializers stay in the
caller's environment. A caller without `finance.setup.manage` gets 403 and nothing changes
(`tests/test_finance_setup.py`).

## Logs and audit trail

The irreversible and elevated actions leave two records, never a secret, a value or an amount (ids and field
names only): an INFO/WARNING log record with a stable event name, and an audit row in the immutable model
`liwan.finance.audit.event` (company-scoped by a record rule; actor = `create_uid`, time = `create_date`;
`write`, `unlink` and a direct `create` raise `AccessError` for everyone, rows are only created by `_liwan_log`
in the caller's own environment, no `sudo()`; the ACL grants create to the setup, closing and ZATCA capability
groups). Read: `GET /audit-events` (`finance.audit.read`, in the finance manager role) with `action`, `date_from`,
`date_to`, `limit`, `offset`, answering `{items, total}` newest first; each item is
`{id, action, actor, created_at, res_model, res_id, fields_written, outcome}`.

Log event, then the audit `action` it writes (company, journal and so on in parentheses):

- `finance.setup.company_written` (also the lock date of a year close): `company_written` (company, `fields_written`)
- `finance.fiscal_year.closed`: `fiscal_year_closed` (closing entry or company, outcome = `<year>:<state>`)
- `finance.zatca.onboarded`: `zatca_onboarded` (journal)
- `finance.zatca.onboard_failed` (WARNING; the request rolls back, so only the log survives): none
- `finance.zatca.submitted` (WARNING unless `accepted`): `zatca_submitted` (invoice, outcome = state)
- none: `zatca_test_document_issued` (invoice, outcome = the environment), one row per document posted under a link to a ZATCA test environment
- `finance.zatca.mode_changed` (carries `test_documents`): `company_written` or `zatca_production_enabled` (company, outcome = `<old>><new>`), plus
  `zatca_test_documents_acknowledged` (company, outcome = the acknowledged count) when the count is above zero

Stock also tracks the lock-date change on the company; the audit row is the uniform record. The closing entry has a
unique index per company and fiscal year (`liwan_closing_year`); a concurrent second close is 422 `already_closed`.
The backlog and the invoice submission state are parsed from the stock error HTML on every request (a per-request cost).

## Fiscal year-end closing (`finance.closing.*`)

Stock Odoo already needs no closing entry for its reports: the balance sheet adds the unallocated earnings of
the open and earlier years to the `equity_unaffected` account itself. Closing is therefore the accounting act of
allocating the year's result and locking the year. OCA `account_fiscal_year_closing` (account-closing, 19.0)
exists but is a wizard over closing templates that the Saudi chart has none of, so it is not pinned; the
smallest correct close is built here from public ORM reads in the caller's environment, except the blocker counts below.

- The year list, the preview and the close need their capabilities in the working company itself: the route gate also admits
  a grant held in a descendant branch, so each rechecks it and a grant held only in a branch answers 403 `forbidden` from a
  parent session.
- Four blocker counts are elevated (documented `sudo()` cases), because the lock date binds every branch while the caller may
  read none of them: `unreconciled_bank_lines` (`account.bank.statement.line._liwan_unreconciled_count`),
  `unposted_depreciation` (`account.asset.line._liwan_unposted_depreciation_count`), `draft_assets_in_period`
  (`account.asset._liwan_locked_draft_count`), and `fx_reversal_pending` or `fx_revaluation_stale`
  (`liwan.finance.fx.revaluation._liwan_lock_blockers`). Each covers the company and its branches up to the year end, and only
  a number leaves the elevated call (`details.count`), never a record, a company or an amount.
- A fiscal year is named by the calendar year in which it ends; its dates come from the company's fiscal year
  day and month (`compute_fiscalyear_dates`). `result` is net profit (negative: loss) of the posted income and
  expense lines, closing entry excluded.
- `state`: `closed` = the close posted its closing entry; `locked` = `fiscalyear_lock_date` covers the year end
  without a closing entry (locked through `PATCH /setup/fiscal`, or closed while it had no income or expense);
  `open` otherwise. A `closed` or `locked` year answers 422 `already_closed` to a close and a preview.
- `GET /fiscal-years` lists the years from the first posted line to the current one (today in the user's time
  zone). `GET /fiscal-years/<year>/closing-preview` returns the lines the close would create (each non-zero income
  or expense account reversed, the net result on the retained-earnings account), the rounded totals, and
  `blockers`: the refusals a close would hit now (`code`, `message`, `details`). It writes nothing.
- `POST /fiscal-years/<year>/close` creates and posts ONE balanced entry dated the last day of the year in the
  company's first miscellaneous journal, then sets `fiscalyear_lock_date` to the year end. A year with no income
  or expense is only locked. Refusals (422), in this order: `already_closed`, `fx_reversal_pending` or `fx_revaluation_stale`
  (`details.count`), `year_not_ended` (the year end is not before today), `has_drafts` (`details.drafts`),
  `unreconciled_bank_lines` (`details.count`: the check of the lock dates, bank statement lines of the company and its branches
  up to the year end), `unposted_depreciation` and `draft_assets_in_period` (`details.count`), `previous_year_open`, `account_not_closable`
  (`details.account_ids`: an archived account or one with a forced foreign currency holds a balance),
  `no_retained_earnings_account`, `no_general_journal`, and `period_locked` (a lock date, for example the hard
  lock, covers the year end). Closing lines carry no analytic distribution.
- `previous_year_open` looks only at earlier years NOT covered by the fiscal-year or hard lock date: a locked
  earlier year may keep unallocated income and expense (the balance sheet shows it as earlier-years earnings).
- The retained-earnings account is the company's `equity_unaffected` account: the Saudi chart (`l10n_sa`) has no
  other equity account than `999999` "Undistributed Profits/Losses".
- The closing entry is marked by the server-set stored field `account.move.liwan_closing_year` (the fiscal year
  number; `ref` `FYC/<year>` is only a human label). Nothing in the API writes it, so a manual entry with that
  ref is an ordinary entry, and a later change of the fiscal year end does not lose the link. Any consumer of
  profit-and-loss actuals (the reports here, the budgets later) must leave out moves with `liwan_closing_year`
  set; `liwan.finance.closing._liwan_closing_moves` returns them.
- The lock date is written through `liwan.finance.setup._liwan_write_company`, the existing documented setup
  elevation, so `POST /close` requires BOTH `finance.closing.manage` and `finance.setup.manage` (the dependency map
  makes a role with the first carry the second). Only ever a later date (the tighten-only rule). It is the only elevated
  write LiwanOS makes in the close; its elevated reads are the four counts above.
- Reopening a year is deliberately not offered: lock dates only tighten here, so a reopen needs an approved
  policy first. Until then an accounting administrator loosens the lock in Odoo.
- `GET /reports/profit-loss`, `GET /reports/zakat-base` and the year `result` leave the closing entries out, so a
  closed year still reports its real result (the Zakat base is the same as before the close). The balance sheet
  keeps them: the result sits in the `equity_unaffected` account and the current-year earnings are zero, never
  counted twice.
- Schema: version 1.1.0 adds the stored field. No data moves: the stored integer reads 0 where it is not set, and no
  year-end closing entry existed before it (the close route ships with this version). No migration directory exists under
  `liwan_finance` for `19.0.1.1.0`: it was removed with the other early migration directories on 2026-10-30, so the reason is
  recorded here instead.

## VAT report scope

`GET /reports/vat` groups posted journal items per individual tax: a group tax appears as its child
taxes, cash-basis taxes count at the invoice date, and only the current company is read (not branches). Withholding taxes (the taxes of the stock Saudi 'Withholding Return', see
'Withholding summary source') are not VAT and are left out of both sections, so they never change `net_payable`.

## ZATCA e-invoicing (Fatoora phase 2)

`l10n_sa_edi` (stock, LGPL, Community) is a hard dependency; the routes drive its public flow and never copy or
override its access methods. The Saudi company needs a complete identity first (`GET /setup`): VAT, address,
registry; the seller's identification and building number are what ZATCA warns about otherwise.

**Seller identity.** The XML, the QR code and the print of a sales document name one seller (`models/zatca_seller.py`): the
root company, `<root> - <branch>` for a branch at any level, or the branch name alone when it already contains the root's as whole words.
The name is cut to 255 UTF-8 bytes, the most a QR code value holds. `res.company.liwan_establishment_name` keeps the root's
name on every branch, so a member of the branch only never reads the root. The seller's identifier is the additional
identifier of the company profile, else its commercial registration (`company_registry`, scheme `CRN`). The certificate
request shortens names and address text to 64 bytes and never a number. The buyer stays as stock names it, and a vendor bill
or refund prints as stock prints it. A document ZATCA accepted keeps the QR code and the XML it was sent with: a reprint after
a rename shows the present name in the letterhead and the sent name in the QR code. This is a
[local workaround over Odoo](../../docs/odoo-update-assessment.md#9-local-workarounds-over-odoo).

**Sandbox, simulation and production.** All three environments are usable (owner decision 2026-12-09). The company
model refuses unsupported values before stock changes certificates or the hash, and a direct mode write is refused
before stock resets anything. The native wizard and Saudi EDI post callback check the same company fence.
`POST /zatca/mode` (`{mode, confirmation, acknowledge_responsibility?, acknowledge_test_documents?, test_documents?}`) requires the independent
`finance.zatca.environment` permission and the exact target name. It can confirm the current mode without resetting
a journal and moves forward only (sandbox, simulation, production), directly if wanted; leaving production is refused.
Every forward switch needs complete company data (422 `company_profile_incomplete`) and no waiting document: none
`to_send`, `retry`, `rejected` or `blocked`, and none in flight (one sent without an answer, which keeps its chain index;
422 `zatca_backlog_pending` with `details {to_send, retry, rejected, blocked, in_flight}`). A waiting document is sent
now, or returned to draft and posted after the switch, so none of them is sent to the later environment. The answer is
`{api_mode, changed, test_documents}`.

**One environment per establishment.** `l10n_sa_api_mode` is delegated from the root company to its branches
(`_get_company_root_delegated_field_names`): the switch is a decision of a session on the root, and a session on a branch gets
403 `zatca_environment_is_set_on_the_root`, as does any write of another environment on a branch. The switch takes every branch
along, nested, archived and read-only ones included, and stock clears the certificates of their journals, so each branch journal
is linked again with its own OTP. Its checks (company data, waiting documents, the forward ladder, the lock) and the count of
test documents cover the branches first, then the root; a refusal about a branch names it in `details.branch` `{id, name}`. The
audit row is one, on the root. A new branch is created in the environment of its root, production included. An archived branch that
missed a change takes the root's values when it is restored. The 19.0.1.31.0 upgrade copies the root's environment to every branch and
stops, naming it, at a branch in production under a root that is not.

**What counts as a link.** `account.journal._liwan_zatca_linked()` is true for a journal with a certificate of the production
environment, an expired one included. Stock's `_l10n_sa_ready_to_submit_einvoices` asks only whether there is a certificate, so
it also answers for a sandbox one. A test link counts only while the Odoo process runs with `LIWAN_ZATCA_TEST_DOCUMENTS=1`
(exactly `1`; an operator variable of test installations, never a database setting; the bring-up refuses it for production). Without
it the journal state is `test_link`, its invoices do not post (`account.edi.format._check_move_configuration`, 422
`zatca_not_onboarded` with `details.reason` `test_link`), a document that already waits is refused at `guarded_post` and by the
manual routes and loses its chain index (there or on the reset to draft, even if ZATCA never answered it), so it can return to draft, and `GET /setup` lists the blocker `zatca_test_environment`. Linking a journal in the sandbox or the simulation
still works, to try the certificate. With the variable, `GET /zatca/status` says `test_documents_allowed: true`, `GET /setup`
warns, and each posted document leaves a `zatca_test_document_issued` audit row. It is a
[local workaround over Odoo](../../docs/odoo-update-assessment.md#9-local-workarounds-over-odoo).

**Test documents.** Each ZATCA EDI document records the environment it was created in
(`account.edi.document.liwan_zatca_environment`: `sandbox`, `preprod` or `prod`, stamped once by `create`) and is
never sent to another one. After the switch the documents a sandbox or simulation accepted stay accepted and are test
documents: `test_documents` counts them over the current company and its branches (also in `GET /zatca/status`), and they are not "reported to ZATCA" (that is a
document in state `sent` whose environment is `prod`). A switch that finds `test_documents > 0` needs
`acknowledge_test_documents: true` with `test_documents` equal to the count the user saw (a stale count asks again):
otherwise 422 `zatca_test_documents_not_acknowledged` (field `acknowledge_test_documents`,
`details {test_documents}`). The switch writes a second audit row, `zatca_test_documents_acknowledged` (the company,
outcome = the count). The single send point is `guarded_post` in `models/zatca_runtime.py`, which the hourly cron and
the manual routes both reach: a document whose environment differs from the company's, or has none, gets a blocking
error and is never sent; for an invoice that was never accepted (no chain index) that error says to reset the invoice to
draft and post it again. Stock deletes the waiting document of an invoice that is cancelled or reset to draft (`account.move.button_draft`), so a document posted again is a new one stamped with the company's current environment. An invoice whose document carries another
environment than the company's offers no `credit_note` or `debit_note` action, and `POST /invoices/<id>/credit-note` and
`.../debit-note` answer 422 `zatca_test_document`: the note would be reported to ZATCA against an invoice it never received.

**Changed buyer.** `guarded_post` also refuses, as `blocked` and before a chain index is taken, a document whose booked customer
(`commercial_partner_id`) is no longer the customer of its contact (stock would name the present one to ZATCA), and a credit or debit note
booked on another customer than the document it corrects, unless it was already sent without an answer. For a moved contact, undo its change and send again; a document that can return to
draft (unpaid, open period, no chain index) can be saved on the booked customer instead, which the error names. A note is saved on the customer
of its original document. An unanswered document (it keeps its chain index) that is blocked holds every later invoice of its journal until it is
sent. The text is stored in Arabic, or in English where Arabic is not installed. It is a
[local workaround over Odoo](../../docs/odoo-update-assessment.md#9-local-workarounds-over-odoo).

A switch to production also needs `acknowledge_responsibility: true`
(422 `zatca_responsibility_not_acknowledged`): the
customer, as taxpayer, owns its FATOORA portal access, OTPs, certificate revocations and the correctness of its
invoices, and LiwanOS, as solution provider, owns the e-invoicing unit behaviour. Certificates cannot be renewed before
expiry (Odoo limit): onboarding a production journal whose certificate is still valid answers 422
`zatca_certificate_still_valid` (`details.valid_until`) unless ZATCA refused the certificate (a document of the journal
is `unauthorized`), and finance managers get a bell notification (`finance.zatca_certificate_expiring`) 30, 7, 1 and 0 days
before it. Switching to production makes stock clear the journal certificates: every sales journal must be onboarded
again with a production OTP. A move backwards, and so leaving production, answers 422 `zatca_mode_not_allowed`. A root company is created only in the default environment. The switch to production is
logged as the audit action `zatca_production_enabled`. See the
[release policy](../../docs/superpowers/specs/2026-10-20-zatca-production-policy.md) and
[recovery runbook](../../docs/operations/zatca-recovery.md).

- `GET /zatca/status`: `{api_mode, private_key_present, journals: [{journal, onboarded, state, expires_at, expiry_warning_days, renewable}], onboarded, backlog, overdue_reporting, test_documents, environment_editable, test_documents_allowed}`.
  `environment_editable` is false on a branch.
  The embedded finance setup readiness is unchanged.
  `state` is `not_started`, `compliance_checked`, `test_link` or `onboarded`. `backlog` counts the posted ZATCA documents of the
  current company still waiting (read in the caller's environment, no `sudo()`): `to_send` (no attempt blocked yet),
  `retry` (blocked with a warning or info level: no verdict, the cron tries again), `rejected` (error with ZATCA validation codes) and
  `blocked` (error before any verdict, including signing, certificate or chain-head failure). `overdue_reporting`
  counts waiting simplified documents issued more than 12 hours earlier. The setup `zatca` block contains
  journal readiness without the backlog. Expiry warning thresholds are 30, 7 and 1 day, with 0 for expiry. `renewable` is true for an onboarded journal whose
  certificate ended or that has an `unauthorized` document: the only cases where onboarding it again is accepted in production.
- `POST /zatca/journals/<id>/onboard {otp}`: `otp` is the six-digit one-time password of the Fatoora portal (the
  sandbox accepts `123345`). It runs the stock `l10n_sa_edi.otp.wizard` (key and CSR when missing, compliance CSID,
  the six compliance checks, production CSID) for one sales journal of the current company, then updates the
  integrations connection (`connected` when every sales journal is onboarded, else `pending`). Onboarding again is the
  re-onboarding; there is no reset route. A journal holding an `unauthorized` document (ZATCA answered 401 or 403) is
  onboarded again even while its certificate is valid: the request first clears the chain index stock kept on that
  document (stock refuses a stuck journal otherwise) and a failure rolls it back. Answer: the journal row. A failure is 502 `zatca_unavailable` (ZATCA could not
  be reached: connection errors, timeouts, or any HTTP status stock did not interpret other than 400, including 401;
  the generic message never carries the raw answer) or 422 `zatca_rejected` with a sanitized message.
  The Liwan request uses an in-memory stock wizard so its OTP does not persist. A failure rolls back the request
  and preserves a previously working onboarding.
  Stock folds every failure into one text, so the 502/422 split reads that text (a `[NNN]` status marker other than
  400, or connection-error words); a transport failure during the compliance checks is indistinguishable from a rejection and answers 422.
- `GET /invoices/<id>/zatca` and the `submission` block of the invoice detail `zatca`:
  `{state, mode, errors, warnings, qr_present, retry_count, last_attempt_at, next_retry_at, environment}` (`environment` is
  the environment the document was created in, `null` without a ZATCA document; the invoice list and detail rows carry it as `zatca_environment`). `state`: `not_applicable` (draft, or no ZATCA document), `pending`
  (posted, waiting; the stock cron also sends it), `accepted` (`warnings` hold ZATCA's warnings), `rejected` (ZATCA's
  validation errors in `errors: [{code, message}]`), `retry` (no verdict yet: ZATCA unreachable, a 5xx, or warnings
  only; ZATCA's codes are shown when it gave any, else a generic message; stock keeps the chain index only when ZATCA
  may have received the document and resets it on a definite answer), `blocked` (a local failure before any verdict:
  signing, certificate, chain-head block, unexpected answer; a short stock message, never a dumped response) and
  `unauthorized` (ZATCA refused the journal certificate: onboard the journal again).
  `mode` is `clearance` for a standard (B2B) invoice and `reporting` for a simplified (B2C) one. Warnings are kept
  by stock only in the chatter, so they are read from the newest alert box of the invoice (best effort).
- `POST /invoices/<id>/zatca/submit` and `/retry`: send that one posted invoice now (no waiting for the cron).
  `submit` refuses a rejected document (`invalid_state`: correct it and retry); `retry` clears the stock error first.
  Every manual send stamps `last_attempt_at` on the document; sending a document that was already sent by hand once (`retry`, or `submit` after a failed send) also adds one to `retry_count` and is spaced by an
  escalating wait after the previous send, 30 s, 2 min, 5 min, 15 min and then 1 h (`RETRY_SPACING_SECONDS`, the last value is
  the cap). An earlier retry is 422 `retry_too_soon` with `details.next_retry_at` and nothing is sent or counted. `retry` honours
  `Idempotency-Key`; the web client sends `zatca-retry-<invoice id>-<retry_count>`.
  An accepted document, or one being sent by another process, is 422 `invalid_state`; a draft or non-ZATCA document 422 `zatca_not_applicable`; a journal
  that is not linked 422 `zatca_not_onboarded` (with `details.reason` `test_link` as on posting). Answer: the submission block. Otherwise the answer is an error
  carrying `details.submission`, committed (stock keeps the rejected XML and the chain index of a document ZATCA may
  have received): 422 `zatca_rejected`, 502 `zatca_unavailable` (state `retry`), 422 `zatca_local_error` (`blocked`),
  422 `zatca_unauthorized` (`unauthorized`).

Error codes: `zatca_unavailable` 502, `zatca_rejected` 422, `zatca_local_error` 422, `zatca_unauthorized` 422,
`zatca_environment_is_set_on_the_root` 403, `zatca_mode_not_allowed` 422, `zatca_backlog_pending` 422, `zatca_test_documents_not_acknowledged` 422, `zatca_responsibility_not_acknowledged` 422,
`company_profile_incomplete` 422, `zatca_not_onboarded` 422,
`zatca_not_applicable` 422, `invalid_state` 422, plus the usual 403 `forbidden`, 404 `not_found` and 422 `invalid`
(`otp`: exactly six digits, no other key).

**The cron.** `account_edi.ir_cron_edi_network` ("EDI: Perform web services operations") ships inactive
(`noupdate`, `active=False`, every 1 day) in stock `account_edi`. Creating an EDI format whose `_needs_web_services()` is
true activates it (`account.edi.format.create`); `l10n_sa_edi` creates `sa_zatca`, which needs web services, so
installing it leaves the cron active. Liwan Finance sets the shared stock fallback to one hour.
Posting or retrying a document also triggers the cron right away (`_trigger()`), so the hourly interval is only the
fallback. The cron skips documents blocked with `error` (the `rejected` and `blocked` backlog); `retry` and `to_send`
ones are sent again in the company's own api mode, which must be an admitted mode: a company whose runtime mode
is production is skipped, not sent.

**Elevation.** Stock needs `res.company`, `account.journal` and `ir.sequence` writes and system-only fields, which no
finance group has, so `models/zatca_service.py` (`liwan.finance.zatca`) is the one documented `sudo()` place
(two calls, one per public entry, R7 owner approval 2026-10-19). Each entry checks the capability, finds the journal or
invoice in the current company, and refuses an unadmitted mode before it elevates. No key, CSR, CSID, token or raw
ZATCA response leaves it (`tests/test_finance_zatca_flow.py` scans every response).

Tests mock the gateway at `requests.request`, where stock calls it (`tests/zatca_common.py`; the fake issues real
certificates for the CSR it receives and fails on any URL outside the sandbox developer portal). One live smoke
test is skipped unless asked for:

    LIWAN_ZATCA_SANDBOX=1 python3 -B tools/odoo_test.py --addons liwan_finance --no-dependents

It needs outbound HTTPS to the sandbox, onboards a fictitious company and clears one standard and reports one
simplified invoice.

## VAT summary source

The Saudi 'VAT Return' (`l10n_sa.tax_report_vat_filing`) is data only in Community: the `account.report`
engine that evaluates its `tax_tags` expressions ships with Enterprise `account_reports`. The summary
therefore groups posted `account.move.line` rows with `_read_group` (base by `tax_ids` on product lines,
tax by `tax_line_id`), signed as a return reads. A reverse-charge tax shows its base and a net tax of
zero.

## Invoice PDF and ZATCA fields

`GET /invoices/<id>/pdf` returns the stock invoice report of a posted invoice, bill or credit note as
`application/pdf` with a `Content-Disposition: attachment` filename, the one the customer's mail
gives the document (`_liwan_pdf_filename` of `liwan_payments`; Arabic is kept, RFC 5987 `filename*`; quotes, slashes and control
characters are replaced). The report lists the
invoice's payments, so it is `account.account_invoices` only for a caller who also holds `finance.payments.read`;
anyone else gets `account.account_invoices_without_payment`. For a Saudi company Odoo prints the `l10n_sa` tax
invoice (its file name is the ZATCA one, `<seller VAT>_<issue time>_<number>`, or the document's display name when the company has no VAT number), with the ZATCA QR code once the company has a VAT number. Saudi customer invoices always print Arabic as the primary language and direction, with English accompanying
non-Arabic customers automatically. Arabic customers also get English when `l10n_gcc_dual_language_invoice` is on.
Other document types retain Odoo's native partner language. Saudi customer invoices
use one LiwanOS presentation for standard and simplified tax invoices: a separate title and reference, clear seller
and buyer blocks, a compact date strip, an ink table header and a prominent total, and an embedded ZATCA QR. Uploaded company
logos appear; Odoo's default placeholder does not. Header, body and footer use the deployed Noto Arabic and Latin fonts. Every SAR monetary value uses the official Saudi
riyal symbol to the left of Western digits in one isolated LTR group, including precise unit prices, discounts, tax totals,
payments and remaining amounts. The symbol is an embedded local SVG, with no network request or currency-data change;
other currencies and other document types retain their existing formatting.
Known untranslated stock VAT captions have a scoped Arabic fallback; custom tax-group and fiscal-identifier labels remain data.
Line unit prices and monetary discounts print excluding VAT, with the original discount percentage retained. Unit prices
and discounts retain the least precision needed to reproduce the native subtotal through both the printed discount amount
and percentage (up to 10 decimal places), with the currency shown separately. Gross and discount values also retain their
native currency rounding. If no pair fits the bounded precision, both native projections print at full precision without a
synthetic adjustment or refusing the report. Tax-treatment
reasons accompany zero-rated or exempt lines. These print values come from Odoo's tax engine without changing the invoice. Ordinary sales-line VAT and VAT-inclusive
amounts use the native allocation rounded against posted tax lines, as Saudi UBL does. Retention, special/prepayment
lines and incompatible tax bases retain their stock display.
This presentation does not change bills, credit notes, debit
notes, the localization's monetary calculations, legal-document warnings or payment visibility. A draft or cancelled invoice
is 422 `not_posted`, an invoice of another company 404, a missing `finance.invoices.read` 403, a missing or
failing `wkhtmltopdf` 503 `pdf_unavailable` (any other render error stays 422 `invalid`).

The same route accepts `paper=a4|80|58`; omitted paper remains the ordinary A4 download.
`inline=1` opens the PDF in the browser viewer, where the operator chooses a system printer or saves a PDF.
Every other `inline` value keeps attachment disposition. Unknown paper values answer 422 `invalid` on `paper`.
The thermal sizes are only for posted Saudi customer invoices, excluding debit notes, and share the invoice's
standard or simplified tax type. Both sizes use a dedicated QWeb template and hidden report action, with physical
58 or 80 mm paper and 3 mm print gutters. The native renderer lays out 600 mm sheets, then trims the final sheet
of each receipt to its actual rendered footer with a 4 mm bottom gutter; long invoices paginate at the same width.
An inert local footer annotation supplies that position and is removed from the finished PDF. Missing or malformed
markers refuse generation instead of risking clipped content. Content streams and ordinary hyperlinks remain intact.
No shared paperformat or attachment is updated. Direct native report access rechecks the finance feature,
invoice capability, record access, supported document type and separate payments permission. Email attachments
and A4 rendering remain on their existing report actions. These checks do not establish physical printer testing.

- The route is the only `type='http'` finance route: a file download is not JSON (the same convention as the
  meeting minutes PDF). After authentication `api_handler` answers every refusal with the JSON error shape; an
  expired session follows Odoo's 303 redirect to `/web/login` like the meeting minutes PDF, so the future Nuxt
  proxy must treat a 3xx or `text/html` answer as 401.
- The report is rendered in the caller's own environment (`_render_qweb_pdf`, no `sudo()`): the stock groups
  the capability implies are enough. The report stores no attachment, so the route writes nothing
  (`readonly=True`).
- Rendering needs `wkhtmltopdf` on the server. Under test Odoo renders HTML instead, so the tests replace the
  renderer for the PDF headers and render the real stock template separately.

The invoice detail carries `zatca`: `null` unless the document is a Saudi sale document, else `{qr_code,
confirmation_datetime, submission}`. `qr_code` is the base64 TLV payload `l10n_sa` prints (seller, VAT number, issue time, total,
VAT; `null` until the document is posted and the company has a VAT number) and `confirmation_datetime` the
ISO-8601 UTC time `l10n_sa` stamps when it is posted.

## Sending a document to its customer

`POST /invoices/<id>/send` (`finance.invoices.post`, body `{resend?: boolean}`) mails a posted customer invoice, debit note or
credit note with its PDF, and answers the invoice detail. The mail itself is `account.move._liwan_mail_to_customer`, declared in
`liwan_payments` and filled by its mail bridge; that method checks nothing about the caller, so the route checks the feature,
the capability, the company and the document first. Each mail queued writes one `invoice_sent` audit row (outcome `sent`, or
`resent` for a document already marked sent).

- **State.** The invoice detail carries `delivery`: `{status, at, to, with_document}`, where `status` is `not_sent`, `waiting`,
  `sent` or `failed`, `at` is ISO-8601 UTC and `with_document` is `false` for an invoice that went as its pay link because the
  PDF is too large. `at`, `to` and `with_document` are `null` when no mail is on record. `to` is also `null` for a reader who
  holds neither `finance.invoices.post` nor `customers.read`. A sent or failed document is mailed again only with `resend: true`.
- **A corrected address.** When the email of the contact or of the customer changes, a mail that has not left and would go to
  the old address is cancelled (`res.partner.write` in `models/res_partner.py`), whoever corrects it and in every company. The
  document counts as not sent again and may be sent to the new address; the invoice of an online payment and the credit notes of its
  refund and unpaid part leave by themselves.
- **Offer.** `send` is offered to a holder on a posted document of the current ZATCA environment, and blocked with the code the
  route refuses with: `zatca_pending` (ZATCA has not accepted it yet), `customer_email_missing`, `mail_waiting` (the last mail
  has not left yet).
- **Refusals.** 422 `not_customer_document`, `not_posted`, `zatca_test_document`, the three above, `already_sent` (without
  `resend`), `document_too_large` (a credit note, which has no pay link) and `mail_unavailable` with `details.reason`
  (`no_sender`, `mail_domain_unverified`, `mail_paused` or `tenant_inactive`); 409 `conflict` when another transaction holds
  the document; 503 `pdf_unavailable` when its PDF or mail could not be made. A refusal queues, marks and audits nothing.

## Withholding summary source

`GET /reports/withholding` has no withholding model to read in Community: `l10n_account_withholding_tax` lets a
payment withhold a tax (its `account.payment.withholding.line` is read by the invoicing group, `finance.payments.read`
and `finance.approvals.review`, never by the report capability alone, within the allowed companies), and the Saudi chart ships the withholding taxes of the three groups (5%, 15%,
20%). The summary therefore groups posted journal items, as the VAT summary does, and selects the withholding tax
lines the way the stock 'Withholding Return' (`l10n_sa.tax_report_withholding_tax`) does: by the tax tags of its
'tax' column (whose `tax_tags` engine is Enterprise). One row per withholding tax:

- a deducted (`... D`) tax, archived in the stock chart, is withheld by the payment: its tax line is in the
  payment's journal entry;
- a gross (`... G`) tax is a cash-basis tax of the vendor bill: it counts when the bill is paid, through the
  cash basis entry.

`withheld` is the credit balance of the tagged tax lines (reversals net out), `base` is added in the direction of
the withheld amount, both in the company currency; a cancelled payment or an unpaid bill is not included. Only
the current company is read. A custom withholding tax without the stock tags is not recognised: it stays in the VAT
summary. A customer withholding from a sale is not reported.

A cash-basis entry copies the bill's whole `tax_base_amount` onto every partial payment's tax line, so the base of a
gross tax is read from the prorated base lines of the same cash-basis entry (the signed balance of the lines whose
taxes include it, once per line and tax): a bill paid 40/60 over two periods reports 40% and 60% of its base.

## Vendor withholding at settlement

The selection is a fact of the bill: one stock withholding tax in a service line's `tax_ids`, next to its T1 VAT tax.
A deducted (D, default family) tax is withheld from the payment; a gross (G) tax is borne by the company. The valid
taxes are the stock `l10n_sa` templates (`sa_withholding_tax_<rate>_<category>`, `_d` for D) whose company, use,
scope, amount, computation, exigibility, withholding flag and Withholding Return tag match their kind
(`models/vendor_withholding.py`); a copy or another tax is refused (422 `invalid`, `details.reason`
`withholding_tax_invalid`). Every mode refuses two withholding taxes on a line (`withholding_duplicate`), D with G
(`withholding_mixed`) and withholding on a goods or customs VAT line or a sale document (`withholding_not_service`) on
preview, create, edit and post.

Who must carry one: a service line (service product, or `purchase_nature` `service`; an unknown nature is never taken
for goods) of a vendor bill whose commercial vendor is declared non-resident (`non_resident` on the partner routes,
written by `liwan_customers`; a contact reads its party's, a shared party also needs `finance.partners.manage` in the
root company; the partner detail shows the value settlement applies, the party's or one a former commercial party made
itself, which only it can clear). `POST /invoices/tax-preview` answers `withholding: {mode, applicable, options,
missing_line_indexes}`; `options` (every valid tax of the company, archived D taxes with `active: false`) are listed only
when `applicable`. Each tax of an invoice line, in the invoice detail and the preview's lines, carries `withholding`
(`D`, `G` or null), read from the tax itself in every mode.

Settlement (`enforce`): `POST /payments` (immediate and `draft_then_post`), `POST /payments/{id}/post`, the payable
reconciliation of every route (allocation, bank matching, a direct ORM reconcile) and an outgoing advance refuse with
422 `withholding_required` (`details.invoice_ids`, `details.lines` `{bill id: [line indexes]}`). A bill carrying a D tax
is settled only by a payment registered against it (its withholding lines name the tax); an advance to a non-resident
vendor is refused (owner decision `bill_first`). In every mode the registration refuses `withholding_setup_missing`
(`details.setup`: `tax_active` for an archived D tax, `withholding_sequence_id` for a D tax without the sequence that
numbers its lines, `tax_cash_basis_journal_id` without cash basis for a G tax) and `withholding_split_required` for a
partial payment of several bills with a D tax. The stock register wizard derives the D lines from the bills (the
registration body takes none); the payment stays gross: SAR 1,000 at 5% settles payable 1,000, credits outstanding 950
and the liability 50, plus the stock base pair. A G tax pays the vendor 1,000 and its cash-basis entry recognises 52.63.
Each chart company gets one numbering sequence (`liwan_finance.withholding_tax`, `WHT/<year>/`) on the deducted taxes
that have none, when the chart loads, when a company is provisioned and on upgrade (`_liwan_provision_all`), as the
installer; a configured sequence is never replaced. A withholding tax that open vendor bills (draft, or posted and
unsettled) use is not archived (422 `invalid`, `details.reason` `withholding_in_use`, on the route and the ORM).
An outgoing payment to a non-resident party is decided by the commercial partner and the money direction, never by
`partner_type`: under `enforce` it is refused at creation, edit (partner, type, direction, amount, currency) and every
posting (route, action offer, approval-driven, ORM) unless it was registered against bills, is a transfer leg, or is a
refund to a non-resident customer that fits its open receivable credit. A bank line or a payment that settles a
non-resident vendor's payable credit which is no bill (a manual entry) is refused the same way. A journal entry typed
by hand (posting kind `entry`, a reversal included) is judged per non-resident party under `enforce`. When it credits a
money account (a bank or cash account, an outstanding payments or suspense account of the company's or its ancestors'
bank and cash journals, a credit card), every debit that names the party on an account that is not money (a payable, a
receivable, an expense, a prepayment) must be covered by that party's own credits on accounts that are not money, a
netting or a reclassification; a credit on money, with no party or with another party is no cover. When it credits no
money account only the debits on payables are judged, the same way. A debit on a payable that names no party is refused
(`withholding_bill_first`, "name the vendor on the line"). An entry that names no party and touches no payable cannot be
traced and posts. So an entry that pays a resident vendor from the bank and also moves a non-resident vendor's debit to
another account of that vendor posts; "Dr payable / Cr outstanding payments", "Dr expense, vendor named / Cr bank", an
opening entry that debits a non-resident payable, and a refund to a non-resident customer typed as an entry (use a
payment) do not. The refusal names the vendors the caller can read and lists them in `details.partner_ids`. An approved
or scheduled entry is judged when it posts, and the refusal of one scheduled entry leaves the others of the same cron
run posted (it stays a draft with its schedule off); entries of every other kind (payment, bank statement line, rate
difference, cash basis, revaluation, closing, asset, payroll) post as before. A bank statement line is judged by the
reconciliation routes instead (`check_bank_match`, `check_bank_booking`): the reconcile preview and the booking answer
an item a bank line may not settle with that item's own refusal on `move_line_ids` (`details.move_line_id` names it), and
under `enforce`, for a line going out, a rule line or the leftover booked on an account that debits any account that is
not money naming a non-resident party (the rule line's partner, else the statement line's), as for an entry typed by
hand, and not netted by that party's own credits is refused with `withholding_bill_first` on `reconcile_model_id` or
`account_id`, in the preview, the booking and the confirmation of a proposal (single or batch). Money paid out (an
outgoing statement line or payment, an entry crediting a money account) never settles a non-resident party's item that
is off a payable and no document (`check_unbacked`, in the bank routes and in every partial): only that party's
receivable from an invoice or credit note, or an item of a payment, a statement line or a rate difference entry, may
be, so "Dr payable / Cr clearing, vendor named" followed by money out matched with the clearing credit is refused with
`withholding_bill_first`; a reconciliation that moves no money is not judged. A bank charge cannot be told from a payment
by anything but the party, so on a line naming a non-resident party it is booked with no vendor on the rule line and the
bank line. The automatic matching reports such a line (`failed` with `code`) and goes on, proposes no rule for it, drops
a pending proposal it can no longer offer, and the statement shows such a proposal as clearing nothing with its
`refusal`. One request reads each company's withholding setting and money accounts once (`MatchBudget`). A payment with
withholding is matched to the bank at its net amount. Rate difference entries settle
nothing and pass: stock's own (made for a reconciliation, or linked to one) and revaluations, never an entry merely
in the exchange journal. Two refunds of one open credit are serialized by the company's finance settings fence: a
later one that read before the first committed is retried on fresh data. A cancelled payment
with withholding lines is not reset to draft (`payment_intent_stale`): register a new one. A registration locks its
bills, so a concurrent one answers 409 `conflict`. A staged draft carries the derived lines (`liwan.finance.payment.intent` binds them in its fingerprint and compares
them with a fresh calculation at posting; the approval digest covers them). A payment with withholding lines is never
allocated again nor unallocated (`withholding_payment_reallocation`): cancel it and register again. A route refusal
carries the same `details` as the contract and the preview (`invoice_ids`, `lines`, `setup`, `full_amount`, `partner_ids`). `finance.payments.read` and `finance.bank.read`
also read the root's taxes from a branch (`SHARED_SETUP_READERS`), because their routes serialize and check them, and so does
`finance.setup.read`, because `GET /setup` counts them. Stock payment withholding lines are created only
by a registration, written only while their payment posts and never removed but with it.

Payments answer `withholding_lines` (`{tax, kind, base, amount, currency, stage}`, `estimated` on a draft, `posted`,
`reversed` once cancelled; G rows from the cash-basis entries of the payment's reconciliations, or estimated from a
draft's intended allocations) and `net_amount` (amount less D). `POST /payments/withholding-preview`
(`finance.payments.manage`, the registration body) answers `{amount, net_amount, currency, withholding_lines,
blockers}` from a register wizard inside a rolled-back savepoint: nothing persists.

Cheques follow the same rules. `POST /cheques` naming no bill is an advance: the outgoing one to a non-resident vendor
under `enforce` is refused with `withholding_bill_first` before it is kept (one helper with `POST /payments/standalone`)
and again when it posts. `POST /cheques` with `invoice_ids` locks the bills and runs the registration checks above
(`withholding_required`, `withholding_setup_missing`, `withholding_split_required`); the cheque carries the derived
withholding lines and `net_amount`, and is written for the net: its amount in words and its printed amount are the
amount less D. The printed stub lists the bills at gross and adds the tax withheld and the net paid
(`_check_build_page_info`, one row each, Arabic and English). `GET /cheques/summary` totals a cheque at the net the bank pays
out (a bounced or cancelled cheque paid nothing and counts its full amount, as its own `net_amount` does). Replies of
`POST /cheques/deposits` kept for replay embed cheques, so the 19.0.1.24.0 migration carries their `withholding_lines` and
`net_amount` like the other payment replies. Bouncing a cheque with withholding reverses its withholding lines with its entry (the rows answer
`reversed`, the Withholding Return nets out) and reopens the bills in full; cancelling it does the same, and a new
payment or cheque is registered against the bills. The customer credit exposure counts incoming customer cheques only,
so withholding never changes it.

## OCA-backed reports, assets and bank

`liwan_finance` depends on `account_financial_report`, `partner_statement`, `account_asset_management`,
`account_reconcile_oca` (which pulls `account_statement_base`), `account_statement_import_camt` (with `_file` and `_base`: the CAMT
parser and the `unique_import_id` line field), `mis_builder` and `mis_builder_budget` from the pinned repositories of
`deploy/oca-addons.json` (see [docs/oca-addons.md](../../docs/oca-addons.md)); they are AGPL-3 and used unmodified
through their models, in the caller's own environment (no `sudo()`). `account_tax_balance` and
`account_fiscal_year` are not used and not declared. All amounts are in the company currency (the partner statement
excepted), the current company only. Dates are `YYYY-MM-DD`; `target_move` is `posted` (default) or `all`.

### Statements (`finance.statements.read`)

- `GET /reports/trial-balance?date_from&date_to`: per account `{account, initial_balance, debit, credit, balance,
  ending_balance}` and `totals` (a complete ledger has `debit == credit` and zero balances; the earnings of
  earlier fiscal years sit on the unaffected-earnings account's opening balance). Runs the OCA trial balance
  (`trial.balance.report.wizard` as a virtual record plus `report.account_financial_report.trial_balance`).
- `GET /reports/general-ledger?date_from&date_to[&account_id][&partner_id][&limit][&offset]`: per account the opening
  balance (balance sheet accounts: every earlier item; profit and loss accounts: the fiscal year's; the earlier years
  sit on the unaffected-earnings account, listed when no account is named), the period debit and credit, the closing
  balance and `lines` `{items, total}`. `total` counts the period's lines; `items` is one SQL page (`limit`/`offset`,
  date order) of the one `account_id` they require (without it 422 `invalid` on `account_id`, and `items` is empty),
  and every line carries the running `balance` of its account. The sums are grouped reads on the journal items and the
  page is `search(limit, offset)` with one sum for the lines before it, so the cost does not grow with the ledger; the
  OCA general ledger is the reference of the parity tests, not run by the route. The fiscal year is the company's
  (`compute_fiscalyear_dates`, so a year ending in June works). Year-end closing entries (`liwan_closing_year`) are
  ordinary posted entries: they appear as lines of the profit and loss accounts and of the unaffected-earnings account
  `999999`. Deliberately unlike the OCA engine, a ledger of `999999` alone has the same opening balance as its row of the
  full ledger (the earlier years' result is added back); the engine leaves it out when an account is named. No
  centralization or grouping.
- `GET /reports/aged-partner-balance?date_to[&kind=receivable|payable][&partner_id]`: open balances at `date_to`, aged
  from the due date into `current`, `days_1_30`, `days_31_60`, `days_61_90`, `days_91_120`, `days_over_120` and `total`,
  per account and partner (supplier reports, `kind=payable`, show amounts owed positive and advances paid negative; items without a partner form the row with `partner` null).
  One grouped read of `amount_residual` per bucket; a reconciliation dated after `date_to` still counts its amount as
  open at that date (the OCA engine does so only when `date_to` is in the past). The items it touched are found by a
  subquery on their partial reconciles within the report's accounts and partner, and aged one by one; the other items
  are excluded from the bucket sums the same way, so the query count stays constant.
- `GET /reports/partner-statement?partner_id&date_from&date_to[&kind]` (`partner_id` must be a company or a person, not a
  contact of one: 422 `invalid`): the OCA activity statement (opening balance, the
  period's items with a running balance, aging buckets). `type=outstanding` takes only `date_to` and lists the open
  items. One block per currency of the partner's items, in that currency; the partner is named explicitly, so the OCA
  filters that hide partners without due items are off. Weekly or monthly aging and the detailed statement are not exposed.
- `GET /reports/profit-loss?date_from&date_to` and `GET /reports/balance-sheet?date_to`: `lines` of
  `{code, label, value}` (stable `code`, English `label`). Profit and loss: `revenue`, `cost_of_revenue`, `gross_profit`,
  `operating_expenses`, `depreciation`, `operating_profit`, `other_income`, `other_expenses`, `net_profit`. Balance sheet:
  `cash`, `receivables`, `current_assets`, `prepayments`, `fixed_assets`, `non_current_assets`, `total_assets`,
  `payables`, `credit_cards`, `current_liabilities`, `non_current_liabilities`, `total_liabilities`, `equity`,
  `retained_earnings` (the unallocated result of earlier fiscal years plus the unaffected-earnings account),
  `current_year_earnings` (from the start of the fiscal year of `date_to`), `total_equity`,
  `total_liabilities_and_equity` and `difference` (zero when the books balance).

**Decision: profit and loss, balance sheet and Zakat share one engine, mis_builder.** The three are `mis.report`
templates shipped as data (`data/finance_mis_reports.xml`) and evaluated by `report.evaluate()` (the simplified public
API) by `liwan.finance.mis.report`. A figure is a KPI expression on the Saudi chart's account types
(`balp[('account_type', '=', 'income')]`), so a report is changed by editing data, not code, and the Zakat base needs
the engine anyway. Deriving them from the trial balance by account type would have meant a second set of rules and no
way to adjust a formula without code. The templates are updated with the module (not `noupdate`).

### Zakat base (`finance.zakat.read`)

`GET /reports/zakat-base?date_to` returns `lines` (every step of the formula), `base`, `rate` (2.5% of the lunar year
scaled to the Gregorian fiscal year, 0.025 x 365/354, about 2.5776%, as the data expression of the `zakat_rate` line),
`zakat_due` (the rate on the positive base), and a `disclaimer` that states the scaling. **This is a simplified base for management information, not a
ZATCA filing computation; the formula must be reviewed by a Saudi certified public accountant before it is relied on.**
The formula (`mis_report_zakat_base`): equity + earnings of earlier years + long-term liabilities (`liability_non_current`)
+ provisions (the accounts 201005 and 201006) + the adjusted net profit of the fiscal year to date (net profit plus the
Zakat and income tax expense, accounts 400072 and 400055), less net fixed assets (`asset_fixed`, accumulated depreciation
included) and long-term investments (`asset_non_current`). Account codes are those of the `l10n_sa` chart; the
`disclaimer` is the template's description. Adjust the expressions in the data file.

### Fixed assets (`finance.assets.*`)

`GET /asset-profiles`, `GET /assets` (`state`, `profile_id`, `q`), `GET /assets/<id>` (with the depreciation board),
`POST /assets` (`{profile_id, name, purchase_value, date_start, opening_date?, code?, salvage_value?, partner_id?, note?}`;
a draft that takes the profile's method; `opening_date` needs `finance.setup.manage` and locked `date_start` follows
`locked_depreciation`), `POST /assets/<id>/validate` (draft to running, computes the board; 422 `not_draft`, or 422
`period_locked` on `date_start` with `details.lines` in `refuse` mode / whole-life locked) and
`POST /assets/compute-depreciation {date}` (`date` not in the future, else 422 on `date`; posts the entry of every due
line of the running assets up to `date`, and applies the pending recompute triggers, through OCA's
`account.asset._compute_entries(date, check_triggers=True)` in the caller's rights; the OCA wizard is not used because it
needs the full Accountant group. A line that cannot be posted refuses the whole request with 422, nothing is posted).
`salvage_value` above `purchase_value` is 422. A draft is edited and deleted (see "Draft assets: edit and delete"), a
running asset is sold or scrapped (see "Asset disposal") or corrected prospectively / reset to draft / reversed in
open periods (see "Validated asset correction, reset to draft, and line reversal"), and a vendor-bill line with an
`asset_profile_id` becomes a draft asset when the bill is posted (`controllers/finance_assets.py`,
`tests/test_finance_invoice_assets.py`). Not covered: asset revaluation, groups, and the recompute triggers (a board is
not recomputed when the fiscal year changes).

### Bank (`finance.bank.*`)

`POST /bank-statements {journal_id, date, lines[{date, payment_ref, amount, partner_id?}], name?, balance_start?,
balance_end_real?}` creates a statement on a bank or cash journal (at least one line, none with a zero amount).
`GET /bank-statement-lines/<id>/reconcile-proposals` lists the open journal items on reconcilable accounts that could
clear the line (same direction of money, the line's partner when it has one), the exact-amount ones first (`exact`),
at most 1000 examined. `POST /bank-statement-lines/<id>/reconcile {move_line_ids?, account_id?, label?}` matches the line
with those items through account_reconcile_oca's reconciliation data (`reconcile_data_info`, `reconcile_bank_line`);
what the items leave over is booked on `account_id`, a company account that is not receivable, payable or liquidity
(else 422 `invalid` on `account_id`). Without leftover `account_id` is unused; with leftover and no `account_id` the
answer is 422 `not_balanced`; a reconciled line is 422 `invalid_state`. The items settle in the order sent, each capped at
what the ones before it leave; an item sent after the line is already settled is 422 `invalid` on `move_line_ids`
(`details.move_line_id`), because OCA would otherwise take it whole. `POST /bank-statement-lines/<id>/reconcile-preview`
takes the same body and answers what that booking would settle, from the same code inside a savepoint that is rolled
back: per item what it settles of the line and what stays open of it, what is left in the line's currency and the
company's, and `balanced`. It covers the matching and the leftover only; Odoo's own checks when the entry is posted
run at the booking.
The reconcile and proposal routes call private methods of account_reconcile_oca (`_default_reconcile_data`,
`_add_account_move_line`, `_recompute_suspense_line`): **a pin bump of `account_reconcile_oca` must re-run
`test_finance_bank`.** The auto-reconcile route also calls the core `Model.lock_for_update`, an `@api.private` method
used here without override.
Reconciliation rules and their proposals are described in "Reconciliation rules and the matching scope" above and in
`models/bank_rule_engine.py`; foreign-currency lines book the rate difference through OCA.

## Budgets (`finance.budgets.*`)

**Decision: budgets are OCA `mis_builder_budget`, budget by account.** Odoo 19 Community ships no budget model
(`account_budget` is Enterprise). `OCA/account-budgeting` 19.0 has only `account_budget_oca`, a port of the old stock
budget (budgetary positions and analytic-account budget lines, which needs a new repository pin and an analytic account
on every line). `mis_builder_budget` is in the already pinned `OCA/mis-builder` repository (AGPL-3, used unmodified; no
new pin), is account-based, and prorates a budget with the engine's own function. Of its two models only
`mis.budget.by.account` (states `draft | confirmed | cancelled`, items with an account, a period, debit/credit and an
analytic distribution) is used; the by-KPI budget needs a hand-made MIS template per customer and is not exposed.

- A budget has a name, a period and the current company; a line is `{account_id, amount, date_from?, date_to?, label?,
  analytic_account_id?}` and defaults to the period of the budget. Lines of one account cannot overlap (the engine
  refuses with 422 `invalid`). An account group is not a line target: the budget is per account.
- `amount` is in the company currency, in the natural direction of the account: a debit for assets and expenses, a
  credit for income, liabilities and equity (stored as the item's `debit` or `credit`). A budget of 10000 on an expense
  account and a posted expense of 7500 are both positive numbers.
- Only a draft budget (and its lines) can be edited (422 `not_draft`). `confirm` freezes it, `cancel` closes it from
  draft or confirmed, `reset-to-draft` reopens a confirmed or cancelled one (422 `invalid_state` otherwise).
  `state` is not writable through `PATCH`. Changing the period cannot leave a line outside it.
- `GET /reports/budget-vs-actual?budget_id[&date_to]`: `date_to` defaults to the end of the budget; a line counts from its own
  start up to `min(line end, date_to)`. Its **budget** is the amount prorated over the days elapsed (mis_builder_budget's own
  `_intersect_days`); its **actual** is read in one `_read_group` per distinct (period, analytic account): the posted journal
  items of the account, or, for a line with an analytic account, the analytic lines of that account (a 50% share of a
  1000 expense counts 500), both in the company currency. Per line `{budget, actual, variance, variance_percent, nature,
  favorable}`: **variance is budget minus actual** (25 on a 10000 budget with 7500 spent), `variance_percent` is that over
  the budget (`null` when the budget is zero), `nature` is `debit` or `credit` (the direction the amounts are read in) and
  `favorable` is true when a debit line is at or under its budget, or a credit line at or over it. `totals` never adds
  debit and credit lines: `{debit, credit, net}` where `debit` and `credit` carry `{budget, actual, variance,
  variance_percent}` and `net` is the credit side less the debit side. Draft entries are not counted (`target_move` is
  always `posted`). The budget detail lines carry `nature` too, but no `favorable` (there is no actual in a detail).
- The rules live in the ORM too, for any caller: `mis.budget.by.account.item` create, write and unlink are refused unless the
  budget is a draft; `action_confirm`, `action_cancel` and `action_draft` check the same source states as the routes; a copy
  of a budget is a draft. A request body that repeats a path key (`budget_id`, `line_id`) is 422 `invalid`.
- OCA's overlap rule is kept by default: lines of one account cannot overlap in time. A budget with `cost_center_split: true`
  (OCA's own `allow_items_overlap` switch) lets one account be budgeted for several cost centers in the same period, one
  line per cost center. LiwanOS keeps an account from being counted twice: on such a budget, lines of one account that overlap
  in time must each name a different cost center (422 `cost_center_overlap`, so neither a repeated cost center nor a line
  without one beside a line with one).
- `POST /budgets/<id>/lines/distribute` `{account_id, amount, shares: [{analytic_account_id, percent}], date_from?, date_to?,
  label?}` splits one account's budget between cost centers: one line per cost center for `amount` times its percent (the
  percents add up to 100, each cost center once; the rounding difference goes to the largest share). It switches the split on.
  The report then compares each cost center's budget with the analytic lines of that cost center, so no data is stored twice.
- Not covered: budget by KPI, account-group lines, copying a budget, commitments (purchase orders), budget control on
  postings, and several analytic accounts or shares on one line.

## Customer credit limits

- **Single source of truth.** Enabling (`res.company.account_use_credit_limit`), the company fallback ceiling
  (`ir.default` on `res.partner.credit_limit` per company), and per-partner ceilings (`res.partner.credit_limit`,
  `use_partner_credit_limit`) stay in stock `account`. The only new stored field is
  `liwan.finance.settings.credit_limit_block` (`False` → `warn` when enabled, `True` → `block`; disabled → `off`).
  Zero means no ceiling, not cash-only.
- **Exact company scope and CE receivable semantics.** Settings (`credit_limit_mode`, `account_default_credit_limit`)
  and partner limits apply to the exact company (`document.company_id`). Per stock `account`, posted unreconciled
  receivables (`res.partner.credit`) aggregate across the root and its branches while unbilled confirmed sales orders
  (`credit_to_invoice`) and the configured ceiling are exact-company. New branches receive a one-time copy of parent
  mode and default at creation; subsequent edits are independent.
- **Verdict, alerts and rights.** `models/credit_limit.py::credit_verdict` returns only `'allow' | 'warn' | 'block'`
  and never exposes balances, ceilings or CE's warning text. `POST /api/v1/finance/invoices/<id>/post` evaluates
  draft `out_invoice` moves only (never `out_refund`, vendor bills or entries), never blocks, and returns
  `warnings: ['credit_limit_exceeded'] | []`. Sales-order confirmation enforcement (`block` raises 422
  `credit_limit_exceeded`; `warn` returns action-only `warnings`; fully collected non-staff online orders are exempt
  under `exempt_paid`) lives in `liwan_sales_finance`. Partner limit reads require `finance.partners.read` +
  `finance.setup.read` in the exact working company; edits require both manage grants here plus `finance.setup.manage`
  in the immediate parent and target only active shared or exact-company commercial parties.
- **Hold at delivery (block mode only).** `prepare_deliver_credit_check` judges a confirmed order before its goods leave:
  it is held when the customer's exposure without this order is above the limit (equality passes; compared in the company
  currency's precision). Left out are what the order still has to invoice, when it is billed to this customer, and what
  its posted invoices and their credit notes still owe at their booked company amounts, in the root company and its
  branches; an invoice of several orders is shared by the signed totals of their lines. Uncollected cheques stay counted,
  those that settled this order's invoices included. Confirmation and delivery take one set of locks (settings row of the
  order's company, commercial customer, order, lines) and touch the credit fence when they pass, so two admissions of one
  company never share a snapshot: the second is 409 `conflict` while the first runs, and is retried after it.
- **Open cheques stay in the exposure.** A received customer cheque lowers the receivable at once, so a post-dated one
  would free credit the bank may never pay. With the company choice `credit_open_cheques` = `count` (default; `ignore`
  restores the stock figure; same card, rights, parent-copy on a new branch, presets and audit as `credit_limit_mode`, and
  read in the company of the document being checked), the exposure adds back what the customer's posted incoming cheques
  that are `in_hand` (also in a draft deposit) or `deposited` and not matched at the bank took out of the stock
  `credit`: the part of the cheque's receivable line reconciled with invoices (so an invoice of 1,000 settled by a 980
  cheque with a 2% discount stays 1,000 until it clears, and a cheque that settles several invoices counts once), plus
  its open residual (an unallocated credit) only when that line belongs to the customer itself. A contact person's
  unallocated cheque never lowered `credit`, so it adds nothing. Amounts are the booked company amounts. A cleared
  cheque leaves it; a bounced or cancelled one is not counted (its invoice is open again), and a draft cheque counts
  nothing. A deposit is cleared only when the whole batch is matched at the bank: when the bank matches only part of it,
  all its cheques stay counted. The scope is that of `credit`: the commercial party's cheques across the root company and
  its branches, and a cheque counts only while the cheques section of its own company is on. The search loads only
  cheques whose transit line is unmatched or whose deposit still has an open reconcilable line, never the cleared
  history. One definition serves every check: `account.move._build_credit_warning_message` (sales-order confirmation,
  invoice warnings) adds `account.payment._liwan_open_cheque_amount` through `credit_limit.open_cheque_exposure`.
  `GET /partners/<id>/credit-limit` returns it as `open_cheque_amount` (company currency; `null` unless the caller holds
  `finance.payments.read` in the root company and in every active branch, by the live branch policy, because a sum of some
  companies would understate the exposure; it includes the cheques of archived branches, since the exposure is one net; `0` when no check applies: mode off, a customer with no ceiling, `ignore`). The
  credit check itself always uses the full amount.

## Payment reminders

- **Setting.** `payment_reminders_enabled` (default off) and `payment_reminder_offsets` (default `[-3, 0, 7]`) on
  `GET/PATCH /api/v1/finance/settings`, per company (`finance.setup.read` / `finance.setup.manage`, same revision and
  audit as the other settings; a new branch starts with a copy of its parent's). An offset is a whole number of days
  from -30 to 90 relative to the invoice due date (negative before, 0 on, positive after); 1 to 6 unique offsets, stored
  as `liwan.finance.payment.reminder.step` rows and returned sorted. Anything else is 422 `invalid` naming the field.
- **Daily run.** `models/payment_reminder.py` (cron as `base.user_root`, no `sudo()`): for each company whose schedule
  is on and whose tenant has `finance.enabled`, every posted `out_invoice` of exactly that company with
  `payment_state` `not_paid` or `partial`, a residual and a due date. At most one mail per invoice per run: the latest
  step whose day (`due date + offset`, company timezone) has come, only when that day is at most 3 days old (switching
  reminders on never sends old steps) and the step was not sent for this due date; a step whose day lies before the
  invoice date is ignored. The invoice is locked (a busy one waits for the next run) and its payment state read again
  just before sending. An invoice whose ZATCA document belongs to another environment than its company's is never reminded
  (`is_other_environment_invoice`, the rule that also keeps it from being mailed), and asks for no address below. The rule is asked again
  just before each reminder leaves (`mail.mail._send`), so one that waited while the company switched its environment (a ceiling, a
  retry, a held domain) is cancelled instead. The mails are committed after each company and every 50 invoices, and the run stops once the
  cron's time is up.
- **Mail.** Through `liwan.mail.send._liwan_send` (kind `finance.payment_reminder`, the tenant's own sender), to the
  invoice partner's email or that of the customer it is booked on (`document_mail_address`); no deliverable email skips the invoice, and
  `reminder_email_missing` on the invoice detail response is then `true` (a posted customer invoice with something left to
  pay, in a company whose schedule is on), which the invoice page shows as a warning. The invoices of a contact that left its customer go to that customer's own email, and a reminder
  still queued for the contact is cancelled and its step goes to that email in the next run. The bilingual body
  (`views/payment_reminder_mail.xml`, Arabic then English) carries the amount due, the due date, the days late or left
  and, when the tenant has `payments.enabled` and the invoice is payable, the pay link
  `/pay/invoice/<id>?access_token=…` of `liwan_payments`. A reminder that may still leave (queued, held back or
  waiting for a retry) is cancelled through `liwan.mail.send._liwan_cancel_queued` when the invoice is paid or in
  payment (`_invoice_paid_hook`), reset to draft or cancelled (`button_draft`, which `button_cancel` goes through), or
  settled in full by a credit note (`reversed`, `account.move.line._reconcile_post_hook`). A refused domain or no sender stops the
  company for this run and nothing is logged, so the step is retried the next day.
- **Log.** `liwan.finance.payment.reminder` (read with `finance.setup.read`, written by the cron only) keeps one row per
  step sent, unique on `(move_id, offset_days, due_date)`: two overlapping runs cannot send the same step twice, and a
  changed due date starts its steps again.

## Customer privacy export and erase

`models/privacy_hooks.py` lists, counts and erases as the caller, within the companies where they hold the capability that
reads the data on its finance route: `finance.invoices.read` for documents, drafts and entry lines, `finance.payments.read`
for payments, `finance.bank.read` for statement lines. The ACL is not the gate, because stock groups that other
applications imply (`sales.read`, `crm.leads.assign`, `purchase.orders.read`) read accounting documents too. What the caller
does not reach is on the export's "Not included" sheet and refuses the erase (409 `erase_incomplete`), both with
`caller_cannot_reach_all_records`. The paid-invoice announcements (below) are opened by the privacy capabilities. Journal
entries (`move_type` `entry`) follow `finance.invoices.read` here and not the `finance.entries.read` of their own route, on
purpose: these requests are about a customer's documents, which one right opens. An erase clears the copied address on a
draft, so it is also refused while a draft belongs to a company where the caller lacks `finance.invoices.manage`.

## Event `finance.invoice.paid`

- Registered in the integrations event registry (`models/integration_registry.py`, feature `finance.enabled`) and emitted
  by `models/invoice_paid_event.py` from `_invoice_paid_hook`, in the transaction that pays the invoice: once per customer
  invoice (`out_invoice`, debit notes included; never credit notes, bills or receipts) that Odoo reports as `paid` or
  `in_payment`, whatever created it (payment route, bank reconciliation, payment gateway, zero total at posting).
- An invoice settled by a received cheque is announced when the bank collects the cheque, not when it is recorded or
  deposited, although Odoo reports it as `paid` from the recording on. `account.move.line._reconcile_post_hook` asks again
  when the cheque's transit line, or the entry of its deposit, is matched. An invoice waits for every cheque reconciled with
  it (other payments included), and a bounce announces nothing. The cheques section of the settings plays no part.
- Current limit: a final invoice that deducts a down payment is announced when it is paid (or at posting if its total is
  zero) even while the down payment invoice's cheque is uncollected or that invoice is unpaid, because only cheques
  reconciled with the invoice itself are waited for.
- `data` is exactly `{invoice_id, customer_external_ref, lines: [{product_code, quantity}]}`: the `res.partner.ref` of the
  commercial party (or null), and one entry per product line with a quantity above zero in sequence order (a line without
  a product or without a code is sent with a null `product_code`). No totals, number or currency.
- Quantities are net of the invoice's posted credit notes at the moment of the event, allocated to it or not. Credit lines
  are matched by product, or by label for a line without one, and consume the invoice lines in document order, converted to
  the unit of the invoice line. A line credited in full is left out, so `lines` can be empty; a credit above the invoiced
  quantity, or in a unit that does not convert, is ignored. A credit note that only lowers the price but carries a quantity
  counts as written. An invoice settled by credit notes alone (`reversed`) emits nothing, and a credit note posted after
  the event changes nothing.
- What is announced is stored: `liwan.finance.paid.announcement` (one row per invoice: `announced_at` and `company_id` follow
  the invoice, `commercial_partner_id` is its commercial party at that moment, `customer_external_ref`) with its lines (`position`, `product_code`, `quantity`), written in the transaction
  of the claim also when no endpoint is active or a feature is off. `serializers/paid_invoice.py` builds the event and the
  pull from that row, so both carry the same `data` and later credit notes, product codes or customer references change
  neither. Nobody can write a row; it goes with its invoice, or with an erase of the customer (below).
- Exactly once: `liwan_paid_announced_at` is written and flushed before the emit. The announcement is decided once, also
  when nobody listens or the feature is off, so an endpoint created later never receives history (the `19.0.1.26.0`
  migration marks every already paid invoice, and `19.0.1.27.0` removes the mark again from those that still wait for a
  cheque, only where nothing can have been sent: no event of the invoice in the outbox, and a mark younger than the 30
  days the outbox keeps its events. An invoice that is not fully paid keeps its mark, so one whose cheque bounced before
  the upgrade is not announced when paid later). Odoo's REPEATABLE READ makes a
  concurrent claim fail with a serialization error: a request is retried, a cron (e.g. autopost posting a zero-total
  scheduled invoice) rolls back and its next run does it, so nothing is lost or doubled. Two cheques clearing at once, or a
  last payment and a clearing, conflict on the cheque's own row for the same reason, so neither overlooks the other. A copy
  or a reversal does not inherit the mark. An invoice unreconciled and paid again is not announced again, and a refund is
  its own later fact.
- The event names the party stored on the announcement, and its type registers `customer_external_ref` as the one personal value:
  when that customer is erased the stored body keeps the invoice and its lines and the reference becomes null, and a pending
  event is still sent. The `19.0.1.29.0` migration links the events stored before it to the party of their invoice's
  announcement (the invoice's commercial party when it has none). It redacts those whose invoice is gone, those whose
  customer is already erased, and those without an announcement whose reference is not the one the party has now: such an
  event may be about a customer the invoice named before. A customer whose reference merely changed is redacted too.
- The claim, the event and the search for the invoices of a cleared cheque are elevated (documented `sudo()` cases): a
  branch invoice may use the journal and products of its parent company, which a payer scoped to the branch cannot read, and
  a cheque of the parent may settle an invoice of a branch its bank clerk cannot read; announcing must refuse neither the
  payment nor the bank match.
- An erase of the customer deletes the announcements made about it, with their copy of its `res.partner.ref` (free text a
  user typed), in the transaction that clears the reference (`models/privacy_hooks.py`, preview item
  `finance_paid_announcements`). The party is the one stored on the announcement, whatever party the invoice names later.
  The invoice keeps its mark, so it is not announced again, and it leaves the pull. A payment and an erase that overlap
  never miss each other: the erase holds the customer, which the announcement refers to, and looks again in a new
  snapshot; the one that comes second is replayed by Odoo, and an erase that meets a running payment answers 409. The copy
  in the body of an event already in the outbox is redacted in the same transaction (`liwan_integrations_customers`).

### Pull `GET /api/v1/integration/finance/paid-invoices`

- `controllers/integration.py`, contract section 17: a machine route by integration key (scope
  `finance.paid_invoices.read`, secret and unbound keys only, feature `finance.enabled`; every refusal is the same 404).
  Query `updated_since` (required), `after_id`, `limit` (1 to 200, default 100); answer
  `{items: [{announced_at, data}], total}`, where `data` is the event's.
- Order and cursor are `(announced_at, invoice id)`; `total` counts what is left after the cursor. The machine identity reads
  the two announcement models and nothing else of Finance, in the key's company only.
- Invoices announced before `19.0.1.28.0` have no announcement and are never returned.

## Fiscal positions and Saudi import VAT

- `GET /fiscal-positions[?q=&archived=&limit=&offset=]` and `GET /fiscal-positions/<id>` (`finance.taxes.read`), plus
  `POST /fiscal-positions`, `PATCH /fiscal-positions/<id>` and `POST /fiscal-positions/<id>/archive|unarchive`
  (`finance.taxes.manage`, owning company only; never delete). Automatic `l10n_sa` fiscal positions (`ksa`, `gcc`) stay
  active and immutable in their detection criteria; CE computes `account.move.fiscal_position_id` natively.
- Partner overrides use stock company-dependent `res.partner.property_account_position_id` through `POST /partners` and
  `PATCH /partners/<id>` (`fiscal_position_id`, requiring both `finance.partners.manage` and `finance.taxes.manage`,
  commercial party only). `GET /partners/<id>` exposes `fiscal_position_override` and `effective_fiscal_position` under
  `finance.taxes.read` (null otherwise).
- Vendor bills and vendor refunds carry nullable `purchase_nature` (`goods`, `service`, `customs_vat`) on lines and
  `fiscal_position` on invoice detail, with non-persisting `POST /invoices/tax-preview` (`finance.invoices.manage`)
  sharing the same resolver as draft save and model posting.
- Worked Saudi import goods example (SAR 1,000): supplier bill (`purchase_nature='goods'`) uses
  `sa_import_tax_paid_15_paid_to_customs` (0%): box `sa_8` base +1,000, payable 1,000. Separate actual customs VAT bill
  (`purchase_nature='customs_vat'`, even for a domestic collector) uses `sa_import_tax_paid_15_paid_to_customs_vat`
  (100% division, included) on the actual VAT paid (e.g. 150): box `sa_8` tax +150, debit `101060` +150, zero additional
  taxable base.
- Worked Saudi import services example (SAR 1,000): supplier bill (`purchase_nature='service'`) uses `sa_rcp_tax_15`:
  box `sa_9` base +1,000, box `sa_9` tax has both posted legs (`104043` +150 and `201017` -150, net 0), payable 1,000.
  Refunds reverse signs.
