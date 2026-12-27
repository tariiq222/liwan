# liwan_subscriptions_finance

The bridge between Subscriptions and Finance (rank 5, `auto_install`). It makes the customer invoice of the period a
subscription has due and tells Subscriptions what happens to that invoice. It defines no model, no route and no `sudo()`;
all policy (what is due, what a payment, a void or a refund means, the grace and suspension clocks) stays in
`liwan_subscriptions`, except how long a cheque pauses those clocks. This document describes what the code does today.

Depends on `liwan_subscriptions` and `liwan_finance`.

## What it adds

- `account.move.liwan_subscription_id`: the subscription an invoice bills (readonly, not copied, restrict on delete,
  `check_company`). Nothing in the API writes it; only the hourly run sets it.
- A subscription's unit price excludes tax, while a company (LiwanOS starts each at `tax_included`) may keep prices tax
  included. On a subscription invoice and on the credit notes of that invoice the bridge asks stock's own `total_excluded`
  computation for the lines (`_prepare_product_base_line_for_taxes_computation`), so the untaxed total is the charge exactly
  and VAT is added on top. The document decides, not the line: lines that Finance rewrites on an edit keep the same mode.
- `account.group_account_invoice` implies `liwan_subscriptions.group_subscriptions_billing`, so anyone who may post or
  reconcile an invoice may report its facts. A seller with no Finance role holds only the Subscriptions groups.
- `liwan.subscription.charge.liwan_clock_resumes_on` and `liwan_suspension_resumes_on`: the day the grace, or the suspension, of
  an unpaid period runs again after a cheque paused it. The first also marks the period as touched (see "What a cheque does
  to the billed period").
- An hourly `ir.cron` (`model._liwan_run_billing()`, as `base.user_root`, no `sudo()`).
- Hooks: `liwan.subscription._liwan_invoicing_linked()` is true while `finance.enabled` can be read (included or retained),
  so the grace clock waits for an invoice; `_liwan_on_ended()` calls `super()`, puts the subscription first in line and triggers the
  hourly run.

## The hourly run

It does nothing unless `subscriptions.enabled` **and** `finance.enabled` are writable for the tenant. The subscriptions take
turns by `billing_visited_at`, the one that waited longest first, so a pass that needs several calls of the cron reaches all of
them (`_liwan_visit_in_turn`, "The turns of an hourly run" in the README of `liwan_subscriptions`). Each is
taken with `_liwan_try_lock` (one another transaction holds is skipped), works in its own company
(`with_company`), and is committed before the next. The two steps below run in its one turn, each in its own savepoint, so neither
waits for the other to finish on all subscriptions. A step that fails is logged and the rest go on. In order:

1. **Catch-up.** Every unsettled charge that has an invoice: an invoice that is gone, not posted any more or reversed is
   reported voided; one settled by a real payment (a cheque once collected) is reported paid. This repairs what a hook could
   not tell (a payment cancelled in a way that fires no hook, a row changed outside the ORM).
2. **Invoicing**, per live subscription and per ended one with an open invoice:

   - the due charge is `liwan.subscription._liwan_due_charges()` (amount above 0, from the due day; no advance invoicing);
   - the invoices left alone: one a charge carries, and a reversed one. On an ended subscription the charge must be settled,
     so a period whose money came back (a bounced cheque, an unreconciled payment) keeps its receivable, or touched by a
     cheque (see below);
   - an invoice **bills** a due charge when its `invoice_origin` is `<reference> <period_start>/<period_end>`, and customer,
     company, currency, products, quantities and prices match, with no discount and an untaxed total equal to the charge;
   - an open one that bills the due charge is **adopted**: a posted one (paid or partly paid included) is reported created,
     then paid when a payment or bank line settled it (a cheque once collected); a waiting draft that was never posted is posted. Any other draft or
     unpaid invoice is **retired**: a draft never posted is deleted, anything else is cancelled, and the audit log gets
     `invoice_deleted` or `invoice_cancelled`. A draft that was posted before is never deleted or posted by the run, only
     cancelled when stale. An invoice with money on it that no longer bills the charge is left alone;
   - a new invoice is made only when a charge is due, nothing was adopted and no posted, unreversed invoice carries that
     period: the company's own sale journal, the company currency, `invoice_date` = the subscription's today, due date =
     invoice date, no payment term, lines `product | quantity | price_unit` named `<product> | <period_start> - <period_end>`,
     the taxes left to Finance (the key is omitted). The untaxed total must equal the charge or the draft is not kept. It is
     then posted (`action_post`);
   - an ended subscription is never invoiced; its unpaid invoices that no settled or touched charge carries are cancelled,
     which reports them voided. One that an uncollected cheque covers is not unpaid: it is cancelled once that cheque is gone.
     One that ZATCA made final stays open and is logged again in each run, for the accountant.

A refusal of Finance (locked period, approval or segregation rule, ZATCA, a missing journal) leaves the draft as it is, with
a warning in the log and no charge, so the grace clock does not start; the same draft is tried again in the next run.

### The mail of the paid invoices

Once every subscription had its turn, and while the call has time left, the run mails the invoices that were paid to their
customers (`_liwan_mail_paid_invoices`, through `account.move._liwan_mail_to_customer` of `liwan_payments`). The first report of
a payment asks for the run, so the mail follows within minutes; no PDF is made in the payment or under a subscription's lock.
When the billing used all the time of the call and a paid invoice still waits to be mailed, the run keeps one turn for the
mail (`_liwan_tail_has_time` of `liwan_subscriptions`): Odoo's cron calls again at once and the mail runs before the next pass
of the billing. A call that made no progress hands that turn over once and then leaves the mail to the next hourly run.

- **Which.** A posted invoice of a subscription that real money settled (a saved card, a pay link, a transfer, a cheque once
  collected), whose charge was settled in the last 30 days and is not refunded (`_liwan_charges_to_mail` of `liwan_subscriptions` decides). Each is mailed once: one that was
  sent before, by staff too, is left out (`is_move_sent`).
- **Not by itself**, only by staff: a payment on an ended subscription (`paid_on_ended`, `owed_invoice_paid`), and one the seller was
  told to look at (`double_payment`, `period_mismatch`). A founding or free period has no invoice.
- **Held back.** While `customer_notices_enabled` is off, the tenant may not act outward, there is no sender, ZATCA has not
  accepted the invoice or it belongs to another ZATCA environment than the company's, nothing is queued or marked. The run tries again each hour until the 30 days are over.
- **The seller is told** once per invoice (`invoice_not_mailed`) when the customer has no deliverable address or the mail failed for
  good. An invoice without an address is mailed once the customer has one; a failed mail is sent again by staff only.
- A call queues at most 20 invoices and asks for another run when some are left. A failure is logged and never undoes the
  billing.

## Hooks on the invoice

| Event | Hook | Report to Subscriptions |
| --- | --- | --- |
| A linked draft is posted | `_post` (the subscription is locked first, the due check runs under the lock) | `_liwan_report_invoice_created` for the moves Finance returned as posted; a refusal (409) undoes the post. A draft that does not bill the charge due today (not the next one) is refused. A charge that already carries the invoice (a settled one posted again) is neither checked nor reported created. Every posted invoice whose money arrived while it was a draft is then reported paid (`_liwan_report_invoice_paid`), one of a period covered by hand included |
| The invoice is settled, or the bank collects a cheque that settled it | `_liwan_announce_paid` (the subscription is locked first) | `_liwan_report_invoice_paid`, only when a payment or a bank statement line did it (not a write-off or a credit note alone) and no cheque of it is uncollected; a partial payment fires nothing. A full refund paid out before the collection is reported right after it |
| A posted invoice is reset or cancelled | `button_draft` (the subscription is locked first) | `_liwan_report_invoice_voided` |
| A full credit note settles an unpaid invoice | `account.move.line._reconcile_post_hook` (payment state `reversed`) | `_liwan_report_invoice_voided` |
| A credit note is paid back in money | `_invoice_paid_hook` of the credit note | `_liwan_report_invoice_refunded`, when the posted credit notes of the invoice that an outbound payment paid add up to its whole total |

### Cheques

Odoo calls an invoice paid when its cheque is recorded. The subscription is told when the bank collects the cheque: on the
match of its own transit line or of its deposit. A cheque in hand or deposited, a bounced or a cancelled one never counts, and
a payment that is only linked to the invoice (Finance's register wizard keeps that link after a bounce) counts only while
it has no journal entry. A card, a bank line and cash count at once, and with several payments the last of them pays.

- What "collected" means is Finance's answer alone (`account.move._liwan_uncollected_cheques`). Finance calls
  `_liwan_announce_paid` for every invoice Odoo reports paid and for the invoices of every collected cheque; the bridge
  extends that method and does not depend on whether Finance announced the invoice before.
- After a payment the report runs as the user who registered it. After a collection it runs inside Finance's own elevation
  (its documented case): whoever matches the bank line may read neither the invoice nor its company. The bridge adds no
  `sudo()`; there it writes the subscription, its charge, its log and its notices only.
- The subscription is locked before its invoice is judged, whatever the state of the invoice (a draft, partly paid, waiting
  for a cheque). A cheque that clears at the same time as another cheque, the last payment, the posting of the invoice or
  the run then conflicts with it on that row: one fails to serialize and its retry reports the invoice paid. The bridge
  locks no cheque.
- The bridge does not refuse a payment of the invoice because its payer may not read an entry that settled the invoice or
  one of its credit notes (a branch user, a payment of the parent company): it reports nothing then, and the next run does
  while the charge is unsettled. The run looks at unsettled charges only, so the money of a period already covered by hand
  stays unreported in that case.

### The pause of the clocks

While cheques that settle the invoice in full are uncollected and none of them is past its date, the grace or suspension
clock does not run and no payment notice is sent. Nothing is marked paid and a suspension is not lifted: only its end moves.
The pause of the grace ends with the billed period at the latest; the pause of a suspension has no such cap.

- **The rule.** The last day of the clock is the last day of the pause (the date of the cheque, or for the grace the last day
  of the period when that comes first) plus the days that were left when the pause began (a period of March, its grace of
  seven days until 7 March and a cheque on 5 March: 29 March when it is dated 26 March, 3 April when it is dated 10 May). It is
  never earlier than without a cheque. When no day was left (no job ran in time) it is the last day of the pause.
- The date is the maturity date, or the payment date of a cheque without one, in the company's timezone; the earliest
  uncollected cheque decides (`awaited_until` in `models/account_move.py`). Such a cheque pauses its own day only.
- A cheque of less than the open amount leaves the invoice partly paid and pauses nothing: no one promised the rest. A card, a
  transfer and cash never pause.
- **The saved card.** A renewal that a cheque covers is not charged to the customer's saved card: its automatic charge is
  `skipped` (`already_paid`) as soon as the cheque is seen, also while the outward door or Payments is closed, and it stays so when the
  cheque bounces. Only a new invoice of the period (a void and a reissue) queues it again. An attempt already made is followed to its end.
- The clock goes on the day after the last day of the pause, or on the day the cheque bounced, was cancelled or lost its
  allocation. The customer then gets the ordinary notice of the state with the new date; a cheque gone on the day it came
  moves no date and sends nothing.
- The stored deadline already counts the whole pause, so the date passes correctly even when no job runs that day.
  `_liwan_refresh_clock` corrects it by the difference: in the payment that settles the invoice, under the subscription's
  lock, when a suspension starts, and in the hourly run of `liwan_subscriptions`, which is also what notices a cheque that is
  gone. Only the invoice of the period that is due moves the clock. A payer who may not read the settlement or write the subscription is not refused:
  that run is triggered at once instead, this subscription first (`_liwan_ask_timers`), and so is it when a seller without Finance rights sets off a suspension; the end of a
  suspension is then left to that run. Until it has run a seller's action still judges by the old date, a run after
  midnight counts the pause from the later day, and when no run happens until after the date of the cheque that pause is
  never counted.
- **No notice when no job runs in the days left.** The notice with the new date goes in the first hourly run after the
  pause. If none runs before the last day is over, the next one suspends (and tells the customer so) without it. Holding the
  suspension back for the notice would move the last day past the rule above, so it is not done.
- **What the cheques cannot tell.** Finance deletes the settlement of a cheque that bounced, was cancelled or was unallocated,
  and the bounce date is typed by a person. The days such a cheque already paused exist only in the stored deadline and in
  the subscription's log, and cannot be computed again from the cheques. The day the clock goes on is the day the run finds
  the cheque gone: while the run is stopped (a read-only tenant, a feature off) the clock stays paused, at most until the date
  of the cheque.

### What a cheque does to the billed period

- `P` is the one unpaid period, `E` its last day (the charge's `period_end`), `N` the period after it, `T` the day `P` is settled:
  by its money, by the collection of its last cheque, or by hand (activate, cover: "paid by other means"). `N` is invoiced only
  once `P` is settled, on its first day or on `T` when that day has passed, with a full grace from the invoice day.
- A cheque **counts** while the uncollected cheques cover the whole open amount and none is past its date. It pauses the clock
  that runs and its notices: the grace while the subscription is live (founding or active), the suspension while it is suspended.
- **The cap.** A pause of the grace is over after the date of the cheque or after `E`, whichever comes first; a pause of the
  suspension has no cap. The cap is held by one function, `_liwan_grace_waits_until` in `models/subscription_clock.py`, so it can
  be lifted there.
- `P` is **touched** once a cheque paused its grace, even for part of a day. The mark is on the charge and stays. A pause of the
  suspension does not touch, nor does a cheque recorded after `E` or past its date: it pauses no grace.
- **FULL**: the payment pays for `P` with its own dates, however late. By hand the request names those dates (`settle_period` of the
  detail shows them), so the same request sent again is refused (409 `period_changed`) and never covers `N`.
  **RESTART**: the paid period starts on `T` and `N` follows it, as without a cheque.
- Two dates on the charge: `liwan_clock_resumes_on` (grace; set means touched) and `liwan_suspension_resumes_on` (suspension; the
  days it already paused, which Finance forgets when a cheque bounces). Neither replaces the other.

| State | Cheque recorded | Its date passes | Collected (`T`) | Bounces or is withdrawn | Paid by other means (`T`) | `P` ends unpaid |
| --- | --- | --- | --- | --- | --- | --- |
| 1. Live, grace runs, untouched | up to `E`: grace pauses, `P` is touched: 2. After `E`: nothing pauses | no pause to end | as paid by other means | grace runs on | `T` up to `E`: FULL, `N` the day after `E`. `T` after `E`: RESTART | still live for the days left, `N` waits for `T` |
| 2. Live, grace paused by a cheque (touched) | the earliest uncollected date counts | grace resumes with the days left: 3 | FULL, `N` the day after `E` | grace resumes with the days left: 3 | FULL, `N` the day after `E` | the cap: grace resumes with the days left, whatever the date of the cheque: 3 |
| 3. Live, touched, the pause is over | up to `E`: grace pauses again: 2. After `E`: nothing pauses | no pause to end, grace runs on | as paid by other means | grace runs on | FULL, `N` the day after `E`; when `T` is after `E`, `N` is invoiced on `T` | still live for the days left, `N` waits for `T` |
| 4. Suspended, untouched | suspension pauses, `P` stays untouched: 5 | no pause to end | RESTART | suspension runs on | RESTART, also when `T` is within `P` | nothing served, `N` never billed |
| 5. Suspended, untouched, suspension paused | the earliest uncollected date counts | suspension resumes with the days left: 4 | RESTART | suspension resumes with the days left: 4 | RESTART | as 4, the pause goes on |
| 6. Suspended, touched | suspension pauses: 7 | no pause to end | as paid by other means | suspension runs on | FULL. `T` up to `E`: `N` the day after `E`. `T` after `E`: `N` starts on `T`, `renewal_date` is `T`, nothing is billed for the days between | nothing served; from now on `N` starts on `T` |
| 7. Suspended, touched, suspension paused | the earliest uncollected date counts | suspension resumes with the days left: 6 | as 6 | suspension resumes with the days left: 6 | as 6 | as 6, the pause goes on |

- **Grace runs out.** 1 becomes 4 and 3 becomes 6; when a cheque still counts that day (dated after `E`) the suspension starts
  paused, 5 or 7. The customer is told that the service stopped in either case. A settlement in 4 to 7 lifts the suspension.
- **ENDING.** The timer ends a suspended subscription only when its days are over and no uncollected cheque covers the invoice,
  even one past its date: the suspension days and their notices run on, the end alone waits. A cheque collected meanwhile
  settles as in its row; when it is gone after the last day, the next run ends the subscription. The end also waits while the
  invoice of a touched `P` is still to come (voided and not reissued yet), because an ended subscription is never invoiced; the seller
  gets the `await_invoice` alert each day of that wait. With nothing to bill, or while Finance is off (retained for reading included), none comes and the end does not
  wait. After the reissue, when the suspension days are over, the next run ends the
  subscription and keeps the invoice, unless a cheque covers it. The seller's own end and a refund end it at once. Ending keeps
  the open invoice of a touched `P` as a receivable: `P` was served on the cheque, so money that settles it after the end is settled
  money. The charge is `paid`, nothing is due for refund and the seller is told (`owed_invoice_paid`). Money beyond that invoice (the open
  rest of a payment that settled it after the end counts, `liwan_paid_beyond`), the money of an untouched `P`, and any after a failed delivery (`P` was not served then) are late money: due for refund, and the team is
  told. A mark goes when the money it stands for settles `P`, and comes back in the next hourly run when an accountant takes late money
  off `P` again. Ending also keeps the open invoice of an untouched `P` while an uncollected cheque covers it; the run cancels that one once the
  cheque is gone.
- **VOID and REISSUE.** A void takes the invoice and its cheques off the charge, so a pause is over; the mark stays. While live no
  grace runs until the reissue, which then gives a full one, paused at most up to `E`; while suspended the suspension runs on.
  The reissued invoice bills the same `P`, FULL when touched. When the seller moves the first billing day or the cycle after
  the void, the mark stays and the new dates count.

Accepted limits, not fixed:

- The ordinary grace days of a late payer are free: those of an untouched `P`, and those a touched `P` has left after `E` when it is
  settled after a suspension.
- Suspended days inside a touched `P` are not deducted: a `P` suspended early and paid at its end, or after it, is paid whole.
- A touched `P` paid in grace after `E` makes `N` invoiced late, by at most one grace; when `N` is then paid late and untouched,
  RESTART gives those days away too. It does not add up from period to period.
- Every reissue after the period's end while live gives a new full grace, and no clock runs between the void and the reissue;
  those days can be free. The seller is alerted daily until the reissue.
- Allocate all the invoices of one receipt in one call: when `P` is settled first, its open rest is marked and told as due for refund,
  and a rest that is allocated or paid out later leaves the refund mark until P4e.
- Late money that an accountant allocates to a part of the invoice of a touched `P` leaves its mark until the rest is paid: a partial
  payment is not reported.
- After a failed delivery the open invoice of a touched `P` is kept all the same, although money that pays it is then due for refund.
- The kept unpaid invoice of a touched `P` of an ended subscription that a user resets to draft leaves the unpaid charge; posting it
  again is refused (nothing is due once ended) and the next hourly run cancels the draft, so that receivable is lost.

A credit-and-reissue correction (the credit note reconciled only against the invoice, no money out) reports nothing about
the credit note; it only voids an unpaid invoice.

## Sequences

| # | Situation | What happens |
| --- | --- | --- |
| 1 | First invoice at the end of the founding period | on or after the first billing day: lock, due charge (sequence 0), create, amount check, post, `_post` reports created; the charge has the invoice and `invoiced_on` is the day. A second run changes nothing |
| 2 | Invoice of the next cycle | the same, for the period after the coverage |
| 3 | Late payment after a suspension | payment, `_invoice_paid_hook`, report paid: re-anchored, paid from today, active (a period whose grace a cheque paused keeps its own dates); a repeat answers `already` |
| 4 | Payment after the subscription ended | ending triggers the run (nothing is voided in the seller's session); the run cancels the open unpaid invoice (voided), unless a cheque paused the grace of its period; one that an uncollected cheque covers waits until that cheque is gone. When an invoice that still stands is paid, Subscriptions answers `ended_payment`, the charge is `paid_on_ended` and a refund is allowed; that of a period a cheque paused is only `paid` (see ENDING) |
| 5 | A line added in the middle of a cycle | no call; a waiting draft goes stale and is rebuilt, a posted invoice keeps its frozen lines, the new line bills from the next charge |
| 6 | The free days end | a free charge (amount 0) is never invoiced and the timers settle it as free; the first period after `free_until` bills the line in full |
| 7 | Void | an unpaid invoice reset, cancelled or credited in full is reported voided; the charge keeps its row without an invoice and the next run adopts a live invoice that still matches or makes a new one |
| 8 | Partial payment | no report; the clocks keep running |
| 8a | A cheque of the whole open amount, not collected yet | no report; the grace waits until its date has passed, it is gone or the period is over, a suspension until its date has passed or it is gone; a suspended subscription does not end while it is uncollected |
| 9 | Two workers | the one that loses `_liwan_try_lock` skips; the unique indexes of Subscriptions (one unsettled charge, one charge per invoice) back it up |
| 10 | A crash between create and report | the invoice and the charge are one transaction; the only durable half-state is an unposted draft with no charge, reused by the next run when it still matches, else deleted or cancelled |
| 11 | Credit note on a paid invoice | refunded only when money went back out; the refund of the latest settled period ends a live subscription, an older period only rings the seller |

## Assumed defaults that need the owner

- **D1** A draft that Finance will not post (approval or segregation rule, locked period) waits as a draft. Nothing starts a
  grace clock, and the seller is alerted daily by Subscriptions (`await_invoice`). It needs the owner: the run is the
  superuser, so a segregation rule that stops the creator from posting always stops it.
- **D4** An invoice is due on the day it is issued.
- **D5** No advance invoicing: nothing is invoiced before the period starts.
- **D2** The refund rule is advisory until P4d or the owner decides: the bridge reports a credit note paid out in money
  even after the founding period, when `_liwan_refund_allowed()` would answer no.
  A refund is reported only for a full credit with money returned (an outbound payment reconciled to the credit note).
  Gap: money returned by a bank statement line alone, a credit paid out in several credit notes where one is not paid out, or
  a credit note reconciled to a new invoice is not a refund and is not reported.

## Requests to `liwan_subscriptions`

- **S2** `await_invoice` may ring on the due day itself, before the run has made the invoice.
- **S3** No report exists for an invoice that goes from paid back to unpaid (a payment cancelled); the coverage stays moved.
- **S4** A manual cover leaves a live posted invoice open; the bridge neither voids nor settles it.

## Limits

- A price typed on a subscription invoice draft or on its credit note is read as tax exclusive. Finance's preview route
  computes without the document, so under `tax_included` it shows the tax as part of the price until the draft is saved.
- A duplicate or a debit note of a subscription invoice is not linked to the subscription and follows the company's price
  mode.
- Only invoices in the company currency are made. A subscription in another currency is logged and not invoiced.
- A payment reports the subscription while holding the invoice's reconciliation locks and then the subscription's row lock,
  the opposite order from the run (subscription first). A deadlock is detected by the database and one side retries.
- An invoice that waits for a cheque shows as paid in Finance while its subscription is unpaid.
- Finance deposits a cheque only from its date on, so a postdated cheque is usually still at the bank the day after it: the
  clock goes on and the customer gets the payment notice while the bank clears it.
- A payer of one branch only who pays out a later partial credit note, after the parent company paid out an earlier one, may
  be refused by Odoo's record rules when the bridge reads the earlier one.
- Two partial credit notes of one invoice paid out at the same moment from different journals can leave the refund
  unreported: each payment sees only its own.
- A deposit clears as a whole: a part of it the bank has not matched, a bounced cheque's included, delays its other cheques.
- An invoice settled through the credit note of another invoice, itself paid by an uncollected cheque, is not followed.
- A bank match undone after the report does not move the coverage back.
- A refund paid out by an outgoing cheque counts when it is recorded.
- A full credit note posted while the cheque is uncollected does not stop the collection from counting as paid, the same as
  a credit note after a card payment; the subscription ends when the note is paid out.
- No route, serializer or UI is added here: a subscription's invoice is read through the charge's `invoice_id`.
