# liwan_subscriptions

The Subscriptions application (rank 4). A subscription is one customer's plan: the products it pays for, the cycle, and the
state machine that follows its payments. This document describes what the code does today.

Depends on `liwan_api`, `liwan_customers` (the customer is picked through the customer service), `liwan_products` (lines are
picked through the product service), `liwan_notify` (the seller's bell and the customer's mail), `liwan_integrations_sa`
(the outbox its events go to, and the registry of its event types and key scopes; a shared service, rank 3) and
`liwan_payments` (the saved card the invoice of a renewal is charged to; a shared service, rank 3).

## Days and periods

- Every date is a day of the company's timezone (Asia/Riyadh unless the company's contact sets another), read only through
  `_liwan_today()`. A test bans the wall clock in the addon.
- Every `*_until` and `*_ends_on` is the last day included.
- `founding_ends_on` is the **first billing day**: the founding period is the free days before it. It is also the anchor `A`
  of the periods.
- Period `k` starts on `A + k * m months` (m = 1, 3 or 12 for monthly, quarterly, yearly) and ends the day before period `k + 1`
  starts. Every start is computed from `A`, never from the previous start, so an anchor on the 31st or on 29 February returns
  to its own day whenever the month allows it (`models/periods.py`).
- `paid_until` is the last paid day, null until the first payment. The next period is the one that starts the day after
  `paid_until` (or on the later day the series restarts on), or the first one while nothing is paid. It is derived from the coverage, never from the calendar.
- The calendar ends with the year 9999. A period exists only when the one after it starts by then; a first billing day too late
  for that is accepted, and there is no period to bill or settle.
- `covered_until` (computed) is `paid_until`. `renewal_date` (computed) is `paid_until + 1`, or the later day a restarted series
  begins on (see Re-anchor), or `founding_ends_on` while nothing is paid; it is null when the subscription is ended or its renewal is stopped.
- The **coverage end** (internal) is `paid_until`, or `founding_ends_on - 1` while nothing is paid. A subscription is
  **overdue** when it is founding or active, its renewal is not stopped and today is after the coverage end.

### Re-anchor

A payment, or a manual settlement, moves the coverage to the end of the charge's period. When the subscription was suspended,
or the period is already over (its end is before today), the paid period starts today instead: `anchor_date` is set to today,
the series restarts there, and `paid_until` is `period_end(today, m, 0)`. The charge's own period is rewritten to the period
that was really covered. A subscription is therefore never active and overdue on the same day. A payment inside its period
keeps the calendar.

The one exception is the bridge's: when `_liwan_bills_past_period(charge)` answers True, the payment pays for that very period
with its own dates. Settled while the subscription is live, or suspended before that period's end, the calendar stays and the
next period follows it. Settled while suspended after that end, the series restarts today without moving `paid_until`:
`anchor_date` is then later than `paid_until`, the next period starts on it, `renewal_date` shows it, and nothing is billed for
the days between. In both cases the subscription may be active and overdue until the next period is invoiced, with its own
full grace.

## States and transitions

Status is `founding`, `active`, `suspended` or `ended`. Grace is not a status: it is the stored date `grace_ends_on` on a
founding or active subscription. `suspension_ends_on` belongs to a suspended one and `ended_on` to an ended one; database
checks tie each date to its status, an active subscription has a `paid_until` and a founding one has none.

Seven edges are legal; every other pair raises 409 `conflict` (`details.reason = illegal_transition`) from the one method
`_liwan_transition(to, trigger, reason, values, charge)`, which also logs, and on `ended` stamps the day and calls
`_liwan_on_ended()`.

| Edge | Trigger | What happens |
| --- | --- | --- |
| founding to active | invoice paid; manual activation; a due charge with nothing to bill (timer) | `paid_until` set, grace cleared |
| founding to suspended | timer: overdue and today is after `grace_ends_on` | `suspension_ends_on = today + suspension_days - 1`, grace cleared |
| founding to ended | seller with a reason; timer when the renewal is stopped and the coverage is over; refund | `ended_on` = today |
| active to suspended | timer, as above | as above |
| active to ended | as founding to ended | as above |
| suspended to active | invoice paid; manual activation | re-anchored, `suspension_ends_on` cleared |
| suspended to ended | timer when today is after `suspension_ends_on`; seller; refund | as above |

An active subscription whose coverage moves (a payment, a manual cover) stays active; that is not an edge.

### What each action may do in each state

| Action | founding | active | suspended | ended |
| --- | --- | --- | --- | --- |
| Move the first billing day (reason; new day not before today) | only while no charge has a live invoice | refused `not_founding` | refused | refused |
| End (reason) | yes | yes | yes | refused `ended` |
| Stop renewal (reason) | yes, not while overdue | yes, not while overdue | refused `not_billing` | refused |
| Resume renewal (reason) | yes | yes | refused | refused |
| Activate by hand (reason, the period) | only from the first billing day on | refused `not_activatable` | yes | refused |
| Cover by hand (reason, the period) | refused `not_active` | only while overdue (`nothing_due`) | refused | refused |
| Edit lines, quantities, prices, free days (reason) | only while no charge has a live invoice | yes, billed from the next charge | refused `not_editable` | refused `not_editable` |
| Change the modules of lines and nothing else (reason) | yes, also while a charge has a live invoice | yes | refused `not_editable` | refused `not_editable` |
| Change the cycle (reason, a new price per line) | only while no charge has a live invoice | refused `not_founding` | refused | refused |
| Edit administrator, chosen address, external reference, salesperson (reason) | yes | yes | yes | refused `ended` |
| Change the customer | always refused `customer_fixed` | | | |

The administrator login, the external reference and the chosen address (`workspace_slug`) are fixed once `delivery_state` is
`delivered` (409 `conflict`, `frozen`). A voided invoice leaves the
charge without a live invoice, so a founding subscription can still be corrected afterwards. Every seller action takes a
reason, locks the row, performs the due timer step first and then judges the state as it is today. A refused action changes
nothing.

## Editing rules and the revision

Writes are guarded. The protected fields (`reference`, `status`, `revision`, `paid_until`, `founding_ends_on`,
`renewal_stopped`, `anchor_date`, `grace_ends_on`, `suspension_ends_on`, `ended_on`, `company_id`, `partner_id`,
`currency_id`) are written only inside the module-private gate (`models/gate.py`), by the transition and billing methods. Every
row of the child models (line, charge, charge line, log, notice) is created, changed and deleted the same way. A subscription
is never deleted or copied. An ended subscription accepts no write.

`revision` starts at 1 and rises by one, with a locked SQL update, on every change of a snapshot field (never backwards, never
written by a caller). Each bump stamps `revised_at` (UTC, to the second) in the same update, and emits one event (see
[Outbound events](#outbound-events)):

- on the subscription: `external_ref`, `admin_name`, `admin_login`, `cycle`, `status`, `founding_ends_on`, `paid_until`,
  `renewal_stopped`, `delivery_state`, `workspace_slug` (`SNAPSHOT_FIELDS`); a write that changes nothing does not bump;
- on its lines: a line added or removed, a changed quantity, free day, choice of modules or limit (a price alone does not bump). One edit
  of the lines is one bump, however many of them it changes;
- on its customer: `name`, `liwan_legal_name` (where the field exists), `vat`, `company_registry`, `street`, `city`, `zip`,
  `country_id`, `phone`, `email`, `image_1920`, `ref` bump every subscription of that customer, ended ones included;
- on a product: a change of `default_code` bumps the subscriptions that have a line on it.

Clearing the code of a product that any subscription uses is 422 (`product_code_in_use`), and a code that is only blanks counts
as empty. Not bumping: prices, usage, `workspace_url`, `delivery_reason`, the seller, charges, notices, the log, the grace and
suspension dates. An ended subscription still rises with its customer, a product code or an erase: its snapshot changes, and a
receiver must see that as a newer revision.

## Outbound events

The snapshot (`serializers/snapshot.py`, `dump_snapshot`) is the `SubscriptionSnapshot` of the integration contract, key for key
(`packages/contracts/src/subscriptions`): the lines (`product_code`, `quantity`, `free_until`, `options` only on a line with a
choice of modules, and `limits` only on a line that has some), `cycle`, `status`, `founding_ends_on`, `renewal_date`,
`covered_until`, `delivery_state`, the administrator, `customer` (`id` and `external_ref` = the partner's `ref`), the
`company_profile` read from the customer (legal name only where the partner has the field, an address object or null, `logo_url`
below), `workspace_slug` only when an address was chosen, `revision` and `updated_at` (= `revised_at`, UTC with `Z`).
`customer_portal_url` comes from the hook `_liwan_customer_portal_url()`, which answers `None` in this addon; the statement portal
supplies the https address, and the contract allows null until then.

## The modules of a line

An application is sold as a base and modules. `options` of a line is the choice of modules for it, and has three values:

| `options` | The line is | Served line and snapshot |
| --- | --- | --- |
| null, the default: no choice was ever made | the whole application, with every module added to it later | no `options` key |
| `[]` | the base alone, only ever by an explicit choice | `[]` |
| a list | exactly those modules | the list |

A list holds feature keys such as `hr.payroll`: at most 50 different keys of at most 64 characters, stored in order.

- In a create or an edit of the lines, `[]` or a list sets the choice. Left out, a line that exists keeps what it has and a new line
  has no choice. `null` is no choice, accepted on a new line and on one that has none. A value of another shape is 422 `invalid` on
  `lines`.
- **A choice is permanent.** `null` on a line that has one, `[]` included, is 422 `invalid` on `lines` with `details.reason`
  `module_choice_kept`, and nothing is written: list the modules instead, all of them for everything the application has today. So
  once a line carries `options` in the snapshot it always carries it, which the integration contract promises: a receiver holds a
  delivered choice whose key disappears.
- A change is logged as one `line` row with its old and new value (`whole application`, `base only` or the keys). The
  same keys in another order are no change.
- Modules change no price and no invoice, so an edit that changes nothing else is allowed while the first charge has a live invoice.
- **Which modules a product has is not known here.** The hook `_liwan_check_line_options(variant, options)` is called before anything
  is written, for each line that gets another list with keys in it, and refuses it (422 `invalid` on `lines`). An extension that knows
  the feature registry overrides it on `liwan.subscription` without `super()`: it raises for a list it does not accept and returns
  for one it does.
- The vendor addon `liwan_platform_center` is that extension: it accepts registered modules listed with every module each one
  requires, and refuses anything else with `details.reason`. The control plane, not Odoo, judges which application a module
  belongs to.
- The upgrade to `19.0.1.6.0` changes no existing subscription: its lines have no choice, so their bodies and revisions stay as they
  were.

## The limits of a line

An application has limits of its own, such as the number of channels. `limits` of a line replaces some of these numbers for one
customer: a map of limit key to whole number, such as `{"inbox.channels": 2}`. It is null by default, and a limit it does not name
stays the application's own. `0` means none allowed, which is not the same as no number.

A map holds at most 50 limits. A key is lower-case segments joined by dots, at least one dot and at most 64 characters, and a value
is a whole number from 0 to 1,000,000,000.

- In a create or an edit of the lines, a map replaces the stored one whole and `{}` clears it. Left out, a line that exists keeps what
  it has and a new line has none. `null`, or a value of another shape, is 422 `invalid` on `lines`, and nothing is written.
- The served line and the snapshot carry `limits` only while the map holds something.
- A change is logged as one `line` row with its old and new value (`key=value` pairs in order, or `default` for none) and raises the
  revision. The same map again is no change.
- `expected_lines` does not take `limits`: every change of them raises the revision, so `expected_revision` is their review.
- Limits change no price and no invoice, so an edit of limits, modules or both is allowed while the first charge has a live invoice.
- **Which limits a product has is not known here.** The hook `_liwan_check_line_limits(variant, limits)` is called before anything is
  written, for each line that gets another map with something in it, and refuses it (422 `invalid` on `lines`). An extension turns
  limits on by overriding it, as it does for [the modules](#the-modules-of-a-line). The vendor addon `liwan_platform_center`
  is what accepts registered limits: it overrides the hook and accepts the numbers for the limits the registry holds.
- The upgrade to `19.0.1.8.0` changes no existing subscription: its lines have no limits, so their bodies and revisions stay as they
  were.

## The workspace to be founded

`models/subscription_workspace.py` holds what the control plane founds the workspace from. All of it is in the snapshot.

- **The address** (`workspace_slug`): optional. Empty means the control plane generates one, and the snapshot then leaves the key out.
  It is trimmed, lowercased and judged by its shape alone (422 `invalid` on `workspace_slug`); whether a name is reserved or taken
  comes back as `delivery_reason` (`workspace_slug_unavailable`, `workspace_slug_invalid`). Whoever holds `subscriptions.manage` sets it
  while `delivery_state` is not `delivered`. It is what the seller asked for, not where the workspace is: the control plane freezes the
  address when it reserves the workspace, and Liwan still reads `pending` then. A later change is accepted here and moves nothing
  there; the control plane only opens its issue `founding_changed`. The real address is `workspace_url`, once a delivery reported it.
- **The administrator's login** is an email of at most 100 characters. An older login that is no email stays, and an edit that sends
  it back unchanged passes.
- **The logo** is the customer's image when it is a PNG or a JPEG. `logo_url` is the address of
  `GET /api/v1/integration/subscriptions/<id>/logo` under `web.base.url`, else null. The snapshot judges the type by the smallest
  stored size and decodes nothing, so a damaged file still has an address, and the route answers it with the 404. A change of
  `web.base.url` raises no revision, so the address has to be right before a receiver is connected.
- The `19.0.1.5.0` migration raises once the revision of every subscription whose customer has an image. It emits no event: the
  feature counts as closed while its module is being upgraded. The `updated_since` pull brings the raised snapshots to a receiver.

Registered with the integrations service: the event types `subscription.created`, `subscription.updated` and `subscription.ended`
(owner `liwan_subscriptions`, feature `subscriptions.enabled`) and the key scopes `subscriptions.read`,
`subscriptions.delivery.write`, `subscriptions.usage.write` and `subscriptions.founding.execute` (unbound, not browser-safe).

**Exactly one event per revision**, inside the business transaction (`liwan.integration.event._liwan_emit`: a rolled-back change
leaves no event and no sequence number). A revision rises in two places only, and both emit through `_liwan_emit_revision`:

- the creation (revision 1, `subscription.created`, emitted once the lines exist);
- `_liwan_bump_where`, the one SQL bump behind every later rise: a write of a snapshot field, the lines, the customer, a product
  code and the delivery report. The type is `subscription.ended` only for the revision in which the status became `ended`, and
  `subscription.updated` for every other, the later revisions of an ended subscription included.

A transaction that bumps twice emits two events with consecutive revisions, each carrying the state of its own moment (the event is
built right after its bump, never at the end of the transaction); nothing is coalesced and no revision is skipped or repeated. The
one exception is a privacy erase: the customer is anonymised in several writes and the administrator last, so
`revision_hold` (module-private, like `gate`) holds the events over the whole erase and emits one `subscription.updated` per
affected subscription afterwards, with the final revision and snapshot (the revisions in between are skipped), so no event
carries what is half erased. The events stored before the erase are redacted by the integrations service: each type registers
`SNAPSHOT_PERSONAL` (`models/integration_registry.py`), which replaces the customer reference, the company profile, the
administrator, the chosen address (where the event has one) and the portal address, and every event names the subscription's customer. The `19.0.1.3.0` migration links the
events stored before it, and redacts those whose customer is gone or already erased. A
write that changes nothing, a price alone, a usage report, a charge, the grace or suspension dates and the log do not bump.
The snapshot is read with one elevated read (`subscription_events.py`): a customer edit or a product edit by a user who cannot read
subscriptions still bumps and emits, and the event reads the same whoever caused it.

## Machine write-back and pull

All four are methods of `liwan.subscription` (`models/subscription_integration.py`, `models/subscription_workspace.py`) that the routes under
`/api/v1/integration/subscriptions` call; none checks the caller (the key scope was checked) and none uses `sudo()`.

| Method | Answer |
| --- | --- |
| `_liwan_apply_delivery(state, reported_at, reason=None, workspace_url=None)` | `{'applied': True, 'revision': n}` or `{'applied': False}` |
| `_liwan_apply_usage(lines, reported_at)` | the same shape |
| `_liwan_pull_snapshots(updated_since, after_id, limit)` | `(subscriptions, total)` |
| `_liwan_logo()` | `(content type, bytes)`, written again without its metadata and at most 512 KiB, or None |

- `reported_at` is a timezone-aware UTC datetime and counts to the second. The row is locked first. A report older than **or
  equal to** the stored one (`delivery_reported_at`, `usage_reported_at`; the two are independent) is ignored: nothing changes,
  `applied` is False. A newer one applies even when nothing differs (idempotent).
- Delivery replaces `delivery_state` and `delivery_reason` (a report without a reason clears it) and sets `workspace_url` only when the
  report brings one (an https address). Only a change of state bumps the revision, emits `subscription.updated`, and writes one
  `delivery` row to the log (old state in `from_status`, new state in `to_status`, trigger `system`, and the reported reason in
  `detail` when one was given).
- Usage writes `usage_used` of each reported line and `usage_limit` only when the report gives a limit. A `product_code` that is
  not a line of the subscription is ignored and the others apply; a line left out keeps its numbers. No revision, no event.
- **Ended subscriptions.** A delivery report on one writes nothing and is answered `applied` True with the current revision (a
  False would make the caller restamp and send it again for ever); nothing is reopened. A usage report is still recorded: usage is
  not in the snapshot and describes real consumption.
- **Machine identity.** Its ACL rows let it write the subscription and its lines, and create rows of the subscription log with
  nothing else on the log (no read, write or delete); `write()` refuses (AccessError) every field but the ones the two reports
  write (`MACHINE_FIELDS`, `MACHINE_LINE_FIELDS`). A key bound to a record is refused (404) before the body or query is read. A
  malformed address, a NUL character or a lone surrogate in a string is 422.
- **Its contacts.** A group rule (`rule_res_partner_subscriptions_integration_key`) opens `res.partner` to it for the customers of the
  subscriptions of the key's company only, shared customers included. Other applications hold rules for the same group; group rules
  add up, so the pull does not depend on which of them are installed.
- The pull returns the rows with `(revised_at, id) > (updated_since, after_id)` in that order, ended ones included, at most `limit`;
  `total` counts every such row, not only the page. `updated_since` may be aware or naive UTC. Which rows are visible is the
  caller's record rule. `revised_at` is moved only by a revision bump, so a usage report never moves a subscription in the pull;
  the field carries an index on `(revised_at, id)`.

### Reading the founding retry deadline

`GET /api/v1/integration/subscriptions/<id>/founding-retry-eligibility` requires the existing secret-key
`subscriptions.read` scope and `subscriptions.enabled`. A bound key, inaccessible company or missing subscription has
the same 404 as a refused key. The response has `Cache-Control: no-store` and contains only `subscription_id`, `revision`,
`allowed`, `reason`, `checked_at` and `retry_before` (UTC timestamps; the deadline is nullable on a refusal).

The decision reads current source state and checks record read access. It allows only a founding or active subscription
with a recorded failed-delivery clock, a pending or failed delivery, no refund mark, and a deadline still in the future.
Refusals are `subscription_not_founding`, `already_delivered`, `refund_due`, `delivery_failure_expired`,
`delivery_failure_not_recorded` or `delivery_failure_clock_invalid`. Exactly 72 hours after the original failure refuses
even before the hourly timer runs. The read changes no subscription, clock, refund mark, log or revision.

The typed control-plane source reader rejects a foreign subscription, unknown or inconsistent response, an expired allowed
decision, or a response older than 30 seconds or more than 5 seconds ahead. This read is a recovery prerequisite, not an
effect authorization: retrying still needs the original job identity, proven physical state and worker fencing. It does
not queue, repeat or delete any workspace operation.

## Refund clock of a failed delivery

Owner rule: a paid deal whose setup breaks is kept 72 hours with the team alerted, then refunded. This addon owns the clock and the
mark; it does not refund (the billing bridge reads the mark).

- `delivery_failed_at`: set (to the current moment, never to the caller's `reported_at`) by a `failed` state while no clock runs.
  `delivered` stops it: a repeated `failed` or a `pending` retry keeps the original start, and so does ending the
  subscription, which sets `delivery_state` to `failed` while the clock runs: no report counts after the end, so a retry that was
  pending can no longer succeed, and an ended subscription whose delivery was still failing reads `failed` (in its `subscription.ended`
  event too). Money that arrives after the end may stop it too (below). It is maintained in `write()`, so any path that changes `delivery_state` follows the clock. A subscription created
  `pending` has none.
- **`refund_due_at`** (datetime, null unless marked) and its computed boolean **`refund_due`** are the state other addons read.
  `DELIVERY_REFUND_HOURS = 72` lives in `models/subscription_integration.py`.
- A failure wakes the hourly timers at once (`ir.cron._trigger`, a moment after the report), and they tell the team: the caller of
  the report is the machine identity of an integration key, which has no right to the notices or to the team's addresses, so the
  alert is never sent inside its request. One alert per failure episode (the notice key carries the moment the episode started, so
  a failure after a success alerts again, and a run of the timers repeats nothing): a bell each to the seller and to every active
  internal member of the company who holds `subscriptions.manage`, one mail to their deliverable addresses while the tenant may
  act outward (notice audience `team`), and one `alert` row in the log. A delivery that arrives before the timers run leaves no
  alert.
- The hourly timer (`_liwan_run_timers`, same lock and savepoint) calls `_liwan_settle_delivery_clock` for every live
  subscription and for every ended one whose clock runs, also when late money marked it already (below): when 72 hours have
  passed since `delivery_failed_at` (`>=`) and `refund_due_at` is null, with a charge settled `paid` and not refunded, or prepaid money that is held
  (prepaid money, below), it sets `refund_due_at` once, writes a
  `refund_due` log row and alerts the team (`refund_due`); with none it alerts once that no payment is left to refund
  (`delivery_unpaid`) and marks nothing (a payment that arrives later on a live subscription is marked at the next run). An ended subscription with
  nothing to refund stops its clock after that alert.
- **Money that arrives after the end** is due at once: `refund_due_at` is set (kept when it was set already), one `refund_due` log
  row (trigger `system`) is written and the team is told `payment_on_ended` in the same transaction, once per arrival (the notice
  key is that log row). A mail that cannot be sent is logged and never undoes the payment. It arrives in two ways: an invoice is reported paid (`_liwan_report_invoice_paid()`), or a bridge hands a
  payment over (`_liwan_receive_payment()`, under the lock), which lets the open invoice take it first and is then one arrival with
  it. An invoice completed otherwise (its own pay link, a receipt, a credit) while a mark stands and unearned money, or prepaid money on
  that very invoice, was held before it rings only the seller (`payment_on_ended`): the team knows already. A mark that is only left over (an accountant gave the money back by
  hand) silences nothing. While the feature is closed the mark is made and the team is not told; the seller's bell for an invoice completed
  while a mark stands does not ask whether the feature is open, so it can still ring then. When the feature opens the hourly
  run sends one notice, for the last arrival, however many there were, if money is still owed (`_liwan_refund_owed_now()`, below).
- **An invoice of a period settled by hand** that is paid after the end is settled money, not late money: no mark, no team notice,
  only the seller's `double_payment`. An invoice of a period that was served unpaid (`_liwan_served_unpaid()`: the bridge keeps the
  period, `_liwan_bills_past_period()`) is settled money too: the charge is `paid`, nothing is due for refund and only the seller is
  told (`owed_invoice_paid`). What a payment brings beyond that invoice stays late money, handed over or recorded in Finance: it is
  marked and the team is told. When a payment recorded in Finance settles that invoice while a mark stands and other late money is still
  held, the team knows already and only the seller is rung (`payment_on_ended`), whether it brought more or not. When the delivery had failed
  (`_liwan_delivery_had_failed()`) the period was not delivered, so either payment is late money like any other.
- An automatic charge captured after the end is late money too, unless its invoice is that of a period served unpaid. When its invoice was already paid another way, the
  charge stays as open credit of the customer in Finance, nothing is marked and only the seller is told (`double_payment`). Once the bridge has cancelled the invoice of the ended subscription
  no charge carries that payment: it stays open on the customer in Finance and nothing is marked, the team is told `charge_unknown` and
  the seller `unknown_payment`.
- A payment from the pay link of an invoice that is already paid stays as open credit of the customer in Finance too, and nobody is
  told: it settles nothing, so nothing is reported here, and only the automatic charge checks for money beyond the invoice.
- **What is owed back** has one definition in two parts. `_liwan_holds_unearned_money()`: prepaid money that is open or on the
  invoice of an unsettled charge that was not served, and an invoice paid after the end that is not refunded. `_liwan_holds_settled_money()`: a charge
  paid before the end and not refunded, and prepaid money on the invoice of a period settled by hand or served unpaid. After an end the first part is
  always owed, the second only when the delivery had failed (`_liwan_delivery_had_failed()`), also once its clock stopped, because
  those periods were delivered otherwise. Late money therefore stops that clock unless the second part is held; then the clock goes on until that part is refunded, and `refund_due` is sent
  when the 72 hours are over although the mark exists already. An accountant who returns that part by hand does not stop the clock:
  `refund_due` is then still sent, once, for the late money the team knows of. `_liwan_refund_owed_now()` is what the notice of late money and the
  mark that comes back ask: all that is owed, without the second part while that clock runs, which announces it itself.
- The hourly run never drops a mark: what an accountant does by hand may be undone. A refund that was recorded
  (`_liwan_payment_given_back()`) or reported (`_liwan_report_invoice_refunded()`) clears it when nothing is left, and so does late
  money that settles a period served unpaid, or goes to its invoice as it is handed over.
- A mark that a refund cleared comes back when money is owed again, such as a payout the bank rejected: the next hourly run
  marks it from then on and tells the team (`_liwan_restore_late_marks()`, which locks only a subscription that owes money). After a late arrival all such money is due, older money
  too. So does late money that a period served unpaid had taken and an accountant took off it again: its arrival is only a `payment`
  row of the log (`SERVED_PERIOD_PAID`), which the run looks for. A subscription that no payment reached after its end is never marked this way.
- Nothing is marked or announced when a subscription ends without a failed delivery, whatever money it still holds.
- A newer `delivered` report is accepted only strictly before the running failure clock reaches 72 hours and while no
  `refund_due_at` mark exists (owner decision Q10, 2026-12-28). The source checks its current time after taking the
  subscription lock; the caller's `reported_at` cannot backdate success. At/after the deadline, or with a mark already
  present, it leaves the state, report timestamp, address, revision and original clock unchanged and returns
  `{"applied": false, "reason": "delivery_deadline_reached"}`. This is a terminal delivery refusal requiring reconciliation,
  not a stale packet to restamp. Ordinary stale packets still return `{"applied": false}`, and ended subscriptions keep their
  existing no-change acknowledgement. A successful delivery with no running failure clock retains normal replay behavior.
- The refusal wakes the trusted timer to check the actual money and emit the existing once-per-episode notice. The machine
  route reads no financial records, awards no refund, and sends no team alert. An expired unpaid/unknown-money delivery is
  held for verification too; the timer still marks no refund when nothing is held. `refund_due_at` is the original
  failure deadline only when currently refundable money is authoritatively proved held by it. The source uses the
  associated non-refunded paid charge's server-created `invoice_paid` log timestamp. Prepaid evidence belongs to the
  billing bridge's `_liwan_prepaid_held_by(deadline)` hook, whose default is False; an old or unallocated receipt or a date
  alone is no proof. Late or unproved receipt time keeps the recognition timestamp and requires team verification,
  so a late first payment is never silently backdated. Subscription log times use the owning trusted UTC clock.
  This source guard does not establish physical execution/routing exclusion or authorize payout; those require the separate
  durable execution and inactive-closure contract.
- An accepted `delivered` report stops `delivery_failed_at`. A failure after it starts a new clock. A refund that leaves
  nothing to give back clears `refund_due_at`, and `delivery_failed_at` only when the subscription is ended: a live one that is still
  failed keeps its clock.
- While the feature is closed the routes refuse reports and the timer writes nothing. The original failure clock keeps
  running: it is never shifted and no new clock is invented (owner decisions Q11/Q12, 2026-12-28). When the feature opens,
  the timer recognizes proven money held by the cutoff as due at that original cutoff and notifies once for the unchanged
  episode. When nothing was paid it refers the case to the team once without awarding money. Both paid and unpaid late
  activations stay refused. The earlier 68-hour/4-hour extension is removed.

## Charges and billing

A charge row exists only once an invoice is reported for a period, or the period is settled without one. The charge that is
due is a computed value: `_liwan_due_charge()` describes the period after the coverage with the lines billed in it. A line is
billed unless its `free_until` is on or after the period's end (a partial overlap is billed in full). A charge whose total is 0
is settled by the timer as `free`, with no invoice and no grace.

When an invoice is reported, the charge takes the invoice and **its lines are copied from the description and frozen**; a later
edit of the subscription never changes them. A charge settles as `paid` (its invoice was paid), `manual` or `free`. Exactly one
charge is unsettled at a time (a partial unique index). The coverage moves only when the charge's period is the period after
the coverage; any other charge is stamped, logged and announced (`mismatch`) and moves nothing. A manual settlement rebuilds an
unsettled charge that has no live invoice from today's lines and period before it settles it.

A manual settlement names the period it means by its first and last day (`period_start` and `period_end`, both required).
`_liwan_settle_answer()` is the one judge of the two actions and of the detail: it says why each action is refused, and which
period the accepted one covers: the period after the coverage (the invoice that waits for its payment must bill it),
re-anchored to today by the rule the settlement itself uses (`_liwan_covered_period()`), which keeps the dates of a period that
`_liwan_bills_past_period()` keeps. The detail shows that period as
`settle_period`, judged as if the due timer step were already done (`_liwan_state_after()`), because the actions perform that
step first; the read itself writes nothing. Under the row lock and after the state refusals, any other start or end is refused
with 409 `period_changed`, before anything is written, so a repeated or stale request never settles a period it did not name. A
re-anchored period starts today, so a request sent after midnight is refused.

Every 409 of the two actions (`founding_not_ended`, `not_activatable`, `not_active`, `nothing_due`, `period_mismatch`,
`period_changed`) names both periods in `details`: `requested_period_start` and `requested_period_end` as the request gave them,
and `period_start` and `period_end`, the period a settlement would cover now. Both are null, like `settle_period`, exactly when
both actions are refused: before the first billing day, while nothing is overdue, for a founding or active subscription whose
due period has nothing to bill (the timer step settles it, and nothing is due after it unless the period kept its past dates), when the subscription has ended or its end is due, and when the due charge or the paid-until day does
not fit the periods. They are never null for `period_changed`.

### What the billing bridge calls (all on `liwan.subscription`)

The caller holds the technical group `group_subscriptions_billing` (the write capabilities imply it). No method here checks
who the caller is, and none uses `sudo()`.

| Method | Answer |
| --- | --- |
| `_liwan_invoicing_linked()` | hook, False here; the bridge answers True. Then the grace clock waits for an invoice |
| `_liwan_on_ended()` | hook, nothing here; the bridge voids the unpaid invoices it does not keep |
| `_liwan_clock_resumes_on()`, `_liwan_refresh_clock()` | hooks, None and nothing here; the bridge pauses the clocks (see Timers) |
| `_liwan_bills_past_period(charge)` | hook, False here; the bridge answers True for a period whose grace a cheque paused (see Re-anchor) |
| `_liwan_billing_subscriptions()` | the subscriptions that can be invoiced: founding, active or suspended, renewal not stopped |
| `_liwan_due_charge(today=None, ahead=False)` | the description of the charge due, or None; `ahead` gives the next one before its day |
| `_liwan_due_charges(today=None, ahead=False)` | on these subscriptions, the due charges with an amount above 0; none on an empty recordset; a subscription whose paid-until day ends no period is skipped and its seller told |
| `_liwan_next_invoice_on()` | the first day the next invoice may be created, or None |
| `_liwan_report_invoice_created(due, invoice_id)` | the charge row; the same invoice again changes nothing; 409 `invoice_taken`, `charge_invoiced`, `stale_charge` (the period or the lines differ from the description) or `ended`; 422 for a bad id |
| `_liwan_report_invoice_paid(invoice_id)` | `applied`, `already`, `ended_payment`, `mismatch` or `unknown` |
| `_liwan_report_invoice_voided(invoice_id)` | `applied`, `already`, `settled` or `unknown` |
| `_liwan_report_invoice_refunded(invoice_id)` | `applied`, `already` or `unknown` |
| `_liwan_refund_allowed()` | `{allowed, reason}` |
| `open_payment`, `prepaid_charge_ids` | computed, empty here; the bridge that hands payments over computes whether prepaid money is open, and the charges whose invoice took some and has not given it back. Read them through `_liwan_held_payments()`, which reads them again |
| `_liwan_apply_prepayment()` | hook, nothing here; the bridge settles the invoice of the unsettled charge with the prepaid money |
| `_liwan_receive_payment()` | after a payment was handed over: the open invoice takes it, and after the end what goes to no period that was served is marked and told |
| `_liwan_payment_given_back()` | after such money was refunded or settled a period served unpaid: drops a refund mark with nothing left |

No report runs the timers first and none raises for a business state; an id that is not a positive integer answers `unknown`.

- **Paid.** Moves the coverage as above. After a manual cover of the same period it only stamps the charge `paid`, moves
  nothing and rings the seller (`double_payment`). That holds after the end too, unless the delivery had failed. After the end the
  payment of a period served unpaid is stamped `paid` and rings the seller (`owed_invoice_paid`), with the same exception. Any
  other payment on an ended subscription stamps the charge `paid_on_ended`, marks the refund as due and tells the team
  (`payment_on_ended`, see the refund clock; the method answers `ended_payment`). The payment of an invoice that was voided answers `unknown` and rings the seller.
- **Voided.** An unsettled charge loses its invoice, its invoice day and the grace clock; the voided number stays in the log. A
  settled charge changes nothing and the seller is told.
- **Refunded.** Only a charge settled `paid` is refunded; any other answers `unknown`, changes nothing and rings the seller. The
  refund of the latest settled period ends a live subscription; the refund of an older period only rings the seller.

### Refund policy

`_liwan_refund_allowed()` is `within_founding` while today is before `founding_ends_on` (strictly), `payment_on_ended` while a
charge marked `paid_on_ended` is not refunded, or while money that arrived after the end made the mark and is still held,
`delivery_failed` while `refund_due_at` is set and anything else is left to give back (see the
[refund clock](#refund-clock-of-a-failed-delivery)), and otherwise not allowed
(`after_founding`). They are judged in that order: `payment_on_ended`, `within_founding`, `delivery_failed`. The founding window never moves with a
re-anchor.

## Automatic charge of a renewal

When the bridge reports the invoice of a **renewal** (the subscription is active and its renewal is not stopped), the charge
row is queued and its invoice is charged **once** to the customer's saved card through
`liwan.payments.service._liwan_charge_invoice` (`models/subscription_autocharge.py`). The first invoice of a founding or
suspended subscription is never charged. There is no setting: without a saved card nothing happens and nobody is told.
Whatever the outcome, nothing here changes a status, a grace day or a suspension: a charge that is not paid leaves the
invoice to its ordinary pay link, and the coverage moves only when the bridge reports the invoice paid.

`autocharge_state` of the charge row, with `autocharge_reason` and `autocharge_tx_id` (the attempt):

| State | Meaning | Leaves it |
| --- | --- | --- |
| null | not a candidate | an invoice of a renewal is reported: `due` |
| `due` | waits for its charge | voided: null; claimed: `requested`; settled, not active, renewal stopped, or covered by a cheque (the bridge): `skipped` |
| `requested` | claimed and committed, then the service is called | an attempt exists: `pending`; a passing refusal (`busy`, another payment on its way): `due`; any other refusal: `skipped`; no invoice left: null; an earlier invoice is gone (`invoice_missing`): `unknown` |
| `pending` | an attempt waits for its outcome | `paid`, `failed` or `unknown` |
| `paid` | the attempt paid | final |
| `failed` | the attempt ended (`declined`, `authentication_required`, `gateway_refused`, `not_resent`) | final, but a capture that arrives after `authentication_required` makes it `paid` |
| `unknown` | the outcome cannot be known (`key_replaced`, `invoice_missing`) | final, but a capture that arrives after `key_replaced` makes it `paid` |
| `skipped` | nothing was attempted (the refusal is the reason) | a new invoice of the row is reported: `due` |

- **One attempt per period.** Only null and `skipped` are queued. Before anything else a run looks for an off-session attempt
  on every invoice the row ever carried (the log keeps the voided ones), by whoever made it; when there is one it is followed
  and the service is never called again. So a void and a new invoice, a run that died anywhere, or two runs at once cannot
  make a second one.
- **The outcome is the stored attempt.** The service's answer gives only the attempt's id: the state comes from
  `_liwan_charge_report` of the stored attempt, in a new transaction, by one mapping for the first run and every later one.
  The payments cron is what asks the gateway about an open attempt.
- **It waits** (`due` stays) before `due_on`, while `payments.enabled` is not writable or the tenant may not act outward, and
  while a posted credit note of the invoice is not reconciled. Outcomes are recorded behind those two gates all the same;
  while `subscriptions.enabled` is closed nothing runs.
- **The run.** An hourly cron (`base.user_root`), also triggered when a row is queued. Each row has an advisory lock on a cursor
  of its own and each step a new cursor opened after it; the claim is committed and no row is locked while the gateway is
  asked. A state changes only under `_liwan_try_lock` of the subscription, else the row waits for the next run. An error
  is logged and costs one row its turn.
- **Notices**, in the transaction of the state they tell of. `charge_failed` rings the seller, unless the row was settled
  meanwhile (the failure is then only logged). `charge_unknown` tells the team (bell and mail) for `unknown`, for a `pending`
  one that is overdue (no outcome for a day), for money received and not recorded for an hour, a given-up row included, and
  for a `paid` row whose payment was deleted before the run read the attempt (`payment_missing`) or paid an invoice the row no longer
  carries on an ended subscription (`paid_after_end`).
  Both are keyed by `due_on` and the row, so the team is told once per row; each distinct outcome still writes one `alert`
  row in the log, which names the invoice id and the reason code.
- **Money in the wrong place.** Every row that becomes `paid` is checked. The seller gets `unknown_payment` when the attempt paid
  an invoice the row no longer carries (a deleted one is named by the row's latest `void` log entry), and `double_payment` when
  the period was covered by hand or the invoice received more than it asks (a part payment before the charge of the rest is
  not that). They are the events and keys of the billing reports, so neither is repeated. A capture on an invoice that was cancelled meanwhile is recorded
  on the customer, open, and the row becomes `paid`: the invoice that replaced it is not charged, and the seller gets
  `unknown_payment`; on an ended subscription the team is told too.
- **Known limit.** When a run dies after the attempt is stored and before it is sent, the payments cron may still send it after
  the subscription ended or was suspended: the payments service checks the invoice and the card only.

## Timers

`_liwan_timer_decision(today)` is a pure read of the stored facts and answers at most one due step:

1. ended: nothing; suspended: `end_suspension` when today is after `suspension_ends_on`;
2. renewal stopped: `end_unrenewed` once today is after the coverage end;
3. overdue: `period_mismatch` when the paid-until day ends no period; `settle_free` when the due charge has nothing to bill;
   then, without a grace date, `start_grace` or `await_invoice`; with one, `suspend` once today is after `grace_ends_on`.

The grace date is stored once: `g0 + grace_days - 1`, where `g0` is the renewal date, or with an invoicing link the later of
the renewal date and the day the invoice was reported. With an invoicing link and no reported invoice the clock never starts:
the seller is alerted daily (`await_invoice`) and a customer who was never invoiced is never suspended. A change of a setting
never moves a date already stored.

A billing bridge may pause the grace and suspension clocks through two hooks. `_liwan_clock_resumes_on()` answers the day the
clock runs again (None here: no clock pauses), and `_liwan_refresh_clock()` brings that day and the stored deadline up to date
(nothing here); the hourly run calls it under the row lock before it settles, and a suspension calls it when it starts, before
its notice. Until that day `suspend` and `end_suspension` are
not due and `payment_overdue`, `suspended` and `suspension_ending` are not sent; a grace that starts meanwhile stores its date
with the wait added (one whose days already ran out ends with the wait). The notices then go with the deadline as it stands, so a moved date is told once.

`_liwan_settle_timers()` performs one step per subscription (so a state's own clock starts on the real day it is reached). The
hourly cron (`ir.cron`, run as `base.user_root`) locks each live subscription (skipping one another transaction holds), settles
it and sends its due notices inside a savepoint, and commits before the next. It does the same for two kinds of ended subscriptions: one
whose delivery clock runs, and one with a refund due. An ended one of the last three days and one that late money reached are looked
at without the lock (the held-back `ended` mail, the mark that comes back, and then only stamped with their turn). While the feature is off it only holds
the delivery clocks. The seller actions call `_liwan_settle_timers()` under the row lock at their start. A subscription that fails is logged and the rest go on.

### The turns of an hourly run

Odoo gives a cron about 10 seconds, calls it again while it reports rows `remaining`, and each call starts afresh. So that every
subscription is reached, `_liwan_visit_in_turn(stamp, queues)` walks them for this run and for the hourly run of the billing bridge:

- Each run keeps one stamp on the subscription, the moment of its last turn (`timers_visited_at` here, `billing_visited_at` in the
  bridge). The one that waited longest comes first, a new one before all. The ended ones that still need something go before the
  live ones.
- A **pass** starts with the first call after one that left nothing (`_liwan_pass_start()`, read from Odoo's `ir.cron.progress`) and
  goes on over as many calls and jobs as it takes. A subscription stamped since then had its turn. When none is left the run reports
  `remaining` 0 and waits for the next hour or trigger, which starts a new pass over all.
- A subscription that fails is logged and stamped. One that another transaction holds cannot be stamped: it is passed over, takes no time
  from the others and stays first in line for the next call; when only such rows are left the pass ends without them.
- `_liwan_visit_first(stamp)` clears the stamp, so a row that had its turn already is taken again by the pass that goes on now. The
  start of a failure clock uses it for the timers and the end of a subscription for the bridge. Code that wakes a run for one
  subscription calls it too: the wake alone does not bring a visited row back before the next pass.
- The stamp is bookkeeping: plain SQL on that column, no revision, log, notice or `write_date`, and no user or export can read it. The
  live rows are found through a partial index on it; the ended ones are searched again in each call.

## Notices

`liwan.subscription.notice` is the sent log; its unique key (subscription, kind, reference day, step, audience) makes every
notice idempotent. The customer is mailed (Arabic then English, through `liwan.mail.send`) only while the tenant may act
outward, the setting is on and the customer has a deliverable address: `founding_ending` (two steps before the first billing
day), `payment_overdue` (when the grace date is set), `suspended`, `suspension_ending` (two steps) and `ended` (also sent by
the cron for subscriptions ended in the last three days whose mail a closed outward door held back). The seller gets a bell of
the kind `subscriptions.notice` whose `event` is one of: those five, `activated`, `await_invoice`,
`period_mismatch`, `void_after_settlement`, `unknown_payment`, `double_payment`, `refund_ignored`, `refund_old_period`,
`charge_failed`, `owed_invoice_paid`, `invoice_not_mailed` (a billing bridge could not mail a paid invoice). The team
(audience `team`: the seller and the holders of `subscriptions.manage`) gets a bell each and one mail for `delivery_failed`,
`refund_due`, `delivery_unpaid` and `payment_on_ended` (see the refund clock) and for `charge_unknown` (see the automatic charge). A seller
alert the system found (a payment that cannot be placed, a void after a settlement, a refund of an unpaid invoice, a missing
invoice, a paid invoice that did not reach the customer) also writes one `alert` row in the log.

## Data model

All models are company scoped except the settings (one per tenant).

- `liwan.subscription`: `reference` (computed from the id, unique per company), `company_id`, `partner_id` (a commercial party of
  the company or an ancestor, never a contact; restrict, fixed), `user_id` (the seller: an internal user of the company who
  reads subscriptions), `external_ref` (unique among live subscriptions of a company), `admin_name`, `admin_login`,
  `currency_id`, `cycle`, `status`, `founding_ends_on`, `paid_until`, `renewal_stopped`, `anchor_date`, `grace_ends_on`,
  `suspension_ends_on`, `ended_on`, `delivery_state` (`pending`, `delivered`, `failed`), `delivery_reason`,
  `delivery_reported_at`, `delivery_failed_at`, `refund_due_at`, `workspace_url`, `workspace_slug`, `usage_reported_at`, `revision`, `revised_at`
  (the moment of the last bump), and the lines, charges and log.
  With the setting on, a customer has one live subscription; the check runs after a real update of the settings row (`_liwan_fence`), so concurrent creates in the tenant (any customer) take turns and the later one is retried on fresh data.
- `liwan.subscription.line`: product (a variant, with a code), `quantity` (>= 1), `unit_price` (per unit per cycle, tax
  exclusive), `free_until`, `options` (the modules chosen for the application, see [The modules of a line](#the-modules-of-a-line)),
  `limits` (the numbers set for its limits, see [The limits of a line](#the-limits-of-a-line)),
  `usage_used`, `usage_limit` (numbers >= 0). One line per product.
- `liwan.subscription.charge`: `sequence`, `period_start`, `period_end`, `due_on`, `invoice_id` (opaque), `invoiced_on`,
  `settlement`, `settled_on`, `refunded_on`, `paid_on_ended`, `autocharge_state`, `autocharge_reason`, `autocharge_tx_id` (the
  attempt; a reader sees it without any right on the payments), and its frozen `liwan.subscription.charge.line` rows.
- `liwan.subscription.log`: append only, no exemption for anyone: `kind`, `from_status`, `to_status`, `old_date`, `new_date`,
  `detail`, `trigger` (`seller`, `timer`, `invoice_paid`, `system`), `reason` (required for a seller), `user_id`, `at`,
  `charge_id`, `invoice_id` (voided numbers), `revision_after`. Money edits keep their old and new values; an edit of the
  administrator's name or login or of the address records only that it changed, so an erase leaves no personal value in the log.
  Each change of `delivery_state` (a delivery report or an end that marks a pending retry as `failed`) writes one `delivery` row
  (trigger `system`), with the old and new delivery states in `from_status` and `to_status` and the reported reason in `detail`.
- `liwan.subscriptions.settings`: see below.

A privacy export lists a customer's subscriptions; an erase is refused (409 `erase_incomplete`) while one is live and for the
ended ones clears the administrator's name and login and the chosen address. The tenant export has one dataset per model.

## Settings

`liwan.subscriptions.settings` is read and written through `/api/v1/subscriptions/settings` (GET, and PUT with the keys to
change and the `revision` they were read at; 409 on a stale revision). Only a holder of `subscriptions.settings.manage` in
the working and the root company writes.

| Key | Range | Default |
| --- | --- | --- |
| `grace_days` | 1 to 90 | 7 |
| `suspension_days` | 1 to 365 | 30 |
| `default_cycle` | monthly, quarterly, yearly | monthly |
| `default_founding_days` | 0 to 365 | 14 |
| `one_live_per_customer` | boolean | true |
| `customer_notices_enabled` (every customer mail: the notices, and the paid invoices a billing bridge mails) | boolean | true |
| `founding_notice_days_first`, `_second` | 1 to 90, 0 to 89, first greater than second | 7, 1 |
| `suspension_notice_days_first`, `_second` | 1 to 90, 0 to 89, first greater than second | 3, 1 |

Not settings: the reason of a manual settlement (always required), the refund rule, the timezone.

## Capabilities, feature and routes

Capabilities: `subscriptions.read`; `subscriptions.manage` (create, edit, lines, cycle, first billing day, renewal);
`subscriptions.activate` (sensitive: settle by hand); `subscriptions.end` (sensitive); `subscriptions.settings.manage`
(sensitive). Each other capability depends on read. The built-in role is `subscriptions_manager`. The feature is
`subscriptions.enabled` and works in `saas` and `non_saas`. A record rule limits every model to the working company.

Routes (`/api/v1/subscriptions`, session API, `{items, total}` lists, structured 403/404/409/422): GET list (`status`,
`customer_id`, `seller_id`, `q`, paging); POST create (when `user_id` is omitted, the salesperson defaults to the customer's
responsible user, `res.partner.user_id`, if they are an internal user of the company who reads subscriptions, otherwise the
caller); GET, PATCH `/{id}`; GET `/{id}/log`; PUT `/{id}/lines` (every desired line, the reason and mandatory
`expected_revision` and `expected_lines`; `options` as in
[The modules of a line](#the-modules-of-a-line) and `limits` as in [The limits of a line](#the-limits-of-a-line)); POST `/{id}/cycle`,
`/founding-end`, `/renewal/stop`, `/renewal/resume`, `/activate`, `/cover`, `/end`; GET and PUT `/settings`. The detail carries
`today`, the day the server judges by, and `settle_period`, whose `period_start` and `period_end` the bodies of `/activate` and
`/cover` name. `product_id` on the wire is the product service's id; `customer_id` is the customer's.

The line edit is atomic: `expected_lines` contains the complete reviewed line set, each with `id`, `product_id`, `quantity`,
`unit_price`, `free_until` and `options` (the reviewed selection or `null`). Under the subscription lock the server compares
both the revision and the full reviewed values before running due timers or changing lines. A stale revision or any changed
reviewed value, including a price-only change, returns HTTP 409 `conflict` with `details.reason='revision_changed'` and writes
none of the proposed edit. Refresh and review the current lines before retrying.

## Assumed defaults that need the owner

- A re-anchored payment gives away the grace days of a late payer (the paid period starts on the payment day).
- Edits to lines, quantities and prices of an active subscription bill from the next charge, while the snapshot shows them at
  once.
- A line whose trial ends becomes billable in the next charge, whole.
- A customer with an invoicing link and no invoice is never suspended; the seller is alerted daily.

## Not built here

- `customer_portal_url` (the hook answers `None` until the statement portal supplies it).
- The 300-second bound on `reported_at` is the route's check, not the model's.
- Adjustment charges and proration for a mid-cycle change.


## Durable founding execution authority (local 19.0.1.7.0)

`POST /api/v1/integration/subscriptions/<subscription_id>/founding-execution` requires the dedicated secret-key scope
`subscriptions.founding.execute`, an unbound key and the company's ordinary machine identity. It never accepts a browser
session or a caller timestamp. Requests and responses use the exact snake-case binding/grant contract; diagnostic errors
never contain submitted values. Every response is `Cache-Control: no-store`. The old retry-eligibility endpoint remains a
read-only diagnostic and grants no execution authority.

The source owns one immutable `liwan.subscription.founding.execution` per subscription, with a source-issued UUID,
generation 1, typed job/request/attempt/fence, source revision, payload/founding digests and physical resources. Issue replay
recovers a lost response; changing any binding member conflicts. No expiry, retry or feature closure releases that row or
issues another generation. Its monotonic path is `issued -> consumed -> publishing -> delivered -> confirmed`, or
`issued/consumed/publishing/delivered -> closing -> closed`. `abort` is durable closing intent, never stopped proof. `close` needs
`{host_closed: true, route_disabled: true, receipt_id: <canonical UUID>}` from the authenticated machine, and the receipt is
immutable. A closed grant cannot activate; only a confirmed grant retains ordinary service lifecycle.

Consume, publication, provisional delivery and confirmation all check the current trusted source time strictly before the original failure
plus 72 hours and reject terminal intent/refund due. The grant's original deadline never moves. An initially null grant
deadline does not bypass a failure clock that begins later. Provisional `deliver` validates the bound URL but changes only the execution state: its failure clock, business delivery and financial hold remain. After exact physical and enabled-route readback, `confirm` takes no URL input and derives it from the immutable host. It atomically commits `confirmed`, the source-owned delivery timestamp, workspace URL and business delivery state strictly before cutoff. Exact confirmed replay/status survives lost acknowledgment, later cutoff or later ordinary termination without another revision or effect; other admission actions refuse. Provisional delivery may abort to closing; confirmed cannot. Generic machine reports and direct ORM
staff writes cannot deliver a managed execution, clear closing intent or beat the deadline. Ordinary unmanaged workflows
retain their contracts and gain the same direct-write deadline protection.

`_liwan_founding_financial_permission()` returns `{allowed, reason}` separately from refund entitlement; actual refund/end
callers must hold the subscription lock, or use `_liwan_require_founding_financial_permission()`, before acting. Issued,
consumed, publishing, provisional delivered and closing rows remain held without a time limit. Refund entitlement and its existing one-time team
notices continue while held, including prepaid/unsettled money. Service activation and new period coverage are held for
**every unconfirmed execution**, including issued, consumed and publishing, not only provisional delivery or terminal intent.
Settlement reports retain the payment fact and original settlement time with pending coverage; neither a payment nor a free
timer activates service before confirmation. After timely confirmation, trusted billing/timer reconciliation awards pending
coverage once without another payment report. Already-earned active coverage stays intact; ordinary delivered active
workspaces with no managed execution, and confirmed executions, retain normal renewal eligibility.

`_liwan_founding_financial_fact()` handles an already-executed refund under the source lock: record failed delivery and start
or preserve its original failure clock **before** moving outstanding authority to closing. All subscriptions of a grouped
refund receive that fact before accounting follow-up. Termination still waits for the closure receipt. The recorded refund
and outbound payment survive a refused post-accounting clock listener, whose cause is retried by the finishing cron without
another payout; neither the refund mark nor later subscriptions' marks are cleared while a credit note or that listener still
waits. Replaying closing with its existing failed-delivery clock preserves the episode. Existing financial facts are never
undone to satisfy an interlock.

The binding fields that can contain a customer-derived hostname/resource are machine-only; ordinary subscription readers
can read authority state for the financial permission check, not the physical binding. No PII is added to logs or diagnostic
responses, and no elevation or application bridge is introduced. This is source-side exclusion only: physical stopped-marker,
route exclusion and control-plane reconciliation must also pass their independent checks before local activation acceptance.
Native regression selectors: `/liwan_subscriptions:TestFoundingExecution` and
`/liwan_subscriptions:TestFoundingExecutionRoutes`; the wire policy also runs offline with
`python3 -B odoo-addons/liwan_subscriptions/tests/test_founding_execution_wire.py`.

Issue explicitly supplies issued state, generation 1 and empty closure receipt, as well as every immutable grant fact; persisted `ir.default` or caller context cannot inject confirmed authority. This extends the same unpublished 19.0.1.7.0 schema, with no additional version or old-data rewrite.
