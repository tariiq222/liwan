# liwan_subscriptions

Subscriptions application (rank 4). Below is the agreed state machine (planner design, independent attack review, v2 corrections binding).

## State machine

Dates: Asia/Riyadh via one helper `_liwan_today()`; every `*_until`/`*_ends_on` is the last day included. Errors: state conflict 409 `conflict` with details.reason; bad value 422 `invalid` with field.
Anchor A = founding_ends_on + 1 day; m = 1/3/12 months; period k start S(k) = A + k*m months (relativedelta from A, never chained), end E(k) = S(k+1) - 1 day.
covered_until = paid_until or founding_ends_on (computed, not stored). renewal_date = covered_until + 1, null when ended or renewal_stopped. Overdue: status founding|active and today > covered_until.

## Status = founding|active|suspended|ended. Grace is NOT a status: stored date `grace_ends_on` on founding/active; `suspension_ends_on` on suspended.
Legal edges (7): founding->active, founding->suspended, founding->ended, active->suspended, active->ended, suspended->active, suspended->ended. Illegal pairs that raise: f->f a->a s->s e->e a->f s->f e->f e->a e->s. One private `_liwan_transition(to, trigger, reason)` with an allowed-edge table; direct write of `status` outside it raises.

| # | Transition | Trigger | Guard | Side effects |
| T0 | new -> founding | seller (subscriptions.manage), later bridge P4b | partner visible commercial party; >=1 line; every product has code; founding_ends_on >= today-1; admin name+login; one-live-per-customer setting | revision=1, delivery_state=pending, log created |
| T1 | founding: set founding end (extend / end early) | seller + reason | status founding; first cycle charge (seq 0) not invoiced/settled; new date differs; extend needs new>=today; early end needs today-1<=new<current | write date; delete open uninvoiced charge 0; clear grace_ends_on; bump; log with old/new |
| T2 | founding -> active | bridge `_liwan_report_invoice_paid` on charge 0 | charge found by invoice id, not settled | paid_until=E(0); clear grace; bump; log; bell seller |
| T3 | founding -> active by hand | seller with subscriptions.activate + reason | today > founding_ends_on (else 409 founding_not_ended) | open charge 0 if missing, settle as `manual`; paid_until=E(0); bump; log |
| T4 | founding -> suspended | timer | overdue and today > grace_ends_on | suspension_ends_on = today+suspension_days; clear grace; bump; log; notices customer+seller |
| T5 | founding -> ended | seller (subscriptions.end)+reason; or timer when renewal_stopped and today>founding_ends_on | - | ended_on=today; delete open uninvoiced charges; bump; log |
| T6 | active, coverage moves | invoice paid on cycle charge k; or manual cover with reason | manual: overdue else 409 nothing_due | paid_until=max(paid_until,E(k)); clear grace; bump; log |
| T7 | active -> suspended | timer | same as T4 | same as T4 |
| T8 | active -> ended | seller; or timer renewal_stopped and today>covered_until | | same as T5 |
| T9 | suspended -> active | invoice paid on the unsettled cycle charge; or manual+reason | | paid_until=max(..,E(k)); clear suspension_ends_on; bump; log; bell. Period calendar does not move |
| T10 | suspended -> ended | seller; or timer today>suspension_ends_on | | as T5 |
| T11 | stop/resume renewal | seller + reason | status founding|active | flip renewal_stopped; drop open uninvoiced next charge on stop; bump; log |
| T12 | change cycle | seller | see edit table | bump; log |
| T13 | delivery report (route in P3b; P3a ships the method) | external | reported_at newer than stored | write fields; bump only if delivery_state changes; never raises on status |
| T14 | usage report (method only) | external | reported_at newer | usage + usage_reported_at; no bump, no log |

Grace clock: g0 = max(renewal_date, charge.invoiced_on); grace_ends_on = g0 + grace_days - 1 stored once (settings change never moves a date already mailed). If an invoicing link exists (hook `_liwan_invoicing_linked()`, false here, true in the bridge) and the due charge has no invoice, the clock does not start and the seller is alerted daily; a never-invoiced customer is never suspended.

Matrix (state x action): set founding end: founding legal if charge0 not invoiced / else raise; active|suspended -> raise not_founding; ended -> raise. report_invoice_paid: founding->active, active moves coverage, suspended->active, ended: NO raise, stamp charge + bell payment_on_ended, no status/coverage change. Manual activation/cover: founding legal after founding end else raise; active legal when overdue else raise; suspended->active; ended raise. End with reason: f,a,s -> ended; ended raise. Stop/resume renewal: f,a legal; s,e raise. Edit lines/prices/qty/free_until: founding legal unless first charge invoiced; active legal unless an invoiced unsettled cycle charge (invoice_open); suspended raise; ended raise. Change cycle: same as lines. Edit admin/external_ref/seller user: legal except ended. Change customer: always raise customer_fixed. report_invoice_created: legal f,a,s; ended raise. Delivery/usage report: legal always. Any write out of ended: raise. unlink: raise always.

Money safety: a charge's lines are copied from the subscription when the charge opens, rebuilt on every edit while it has no invoice, frozen once "invoice created". unit_price edits apply to later charges only.

## Revision
Bumping fields: subscription external_ref, admin_name, admin_login, cycle, status, founding_ends_on, paid_until, renewal_stopped, delivery_state; line create/unlink/quantity/free_until (product fixed); customer res.partner fields name, liwan_legal_name, vat, company_registry, street, city, zip, country_id, phone, email, image_1920, ref (bumps every subscription of that partner, own-addon _inherit); product code change (bumps subscriptions with a line on it; clearing the code while a live subscription uses it -> 422).
Not bumping: unit_price, usage, workspace_url, delivery_reason, seller user, charges, notices, log, grace/suspension dates.
One private `_liwan_bump_revision()`: flush, lock rows in id order (SELECT ... FOR NO KEY UPDATE), one `UPDATE ... SET revision=revision+1, write_date=now()`, invalidate cache. At most one increment per subscription per transaction (cr.precommit.data). revision readonly, copy=False, CHECK(revision>=1); create forces 1; write raises if revision in vals for every caller. Multi-record write bumps only records that changed. No stored computed/related field may be a snapshot source.

## Timers
Pure `_liwan_timer_decision(today)` over stored facts returns at most one due transition. Order: ended -> nothing; suspended and today>suspension_ends_on -> ended; renewal stopped and coverage over -> ended; overdue -> open cycle charge, start grace, or suspend when today>grace_ends_on. Hourly ir.cron as base.user_root, and `_liwan_settle_timers()` at start of every seller action / bridge report under the row lock. Reads never write. One hop per tick; new state's clock starts on the real processing day. Idempotent; each record in its own savepoint, skip when locked. Notices: sent-log row with unique key (subscription, kind, reference date, step); customer mail through liwan.mail.send only when outward action allowed; seller bell via registered notification kind.

## Payment & methods the bridge calls
`_liwan_due_charges(today=None)` pure read; `_liwan_next_invoice_on()`; `_liwan_open_due_charges(today=None)` idempotent write; `_liwan_report_invoice_created(charge, invoice_id)` same id again no-op, other id on same charge or same id on other charge raises, no bump; `_liwan_report_invoice_paid(invoice_id)` -> applied|already|unknown, never raises for business state, settles once, paid_until=max(paid_until,period_end); manually covered charge becomes `paid` with no second move; `_liwan_report_invoice_voided(invoice_id)` unsettled: clear invoice; settled: no change, bell; `_liwan_refund_allowed(on=None)` -> {allowed, reason}: within_founding when on<=founding_ends_on else after_founding(false). founding_ends_on cannot change after activation.

## Data model (all company-scoped except settings)
liwan.subscription: reference (sequence, unique per company), company_id, partner_id (restrict, fixed), user_id, external_ref (unique per company where set), admin_name, admin_login (required), currency_id (fixed), cycle, status, founding_ends_on (required), paid_until, renewal_stopped, anchor_date+anchor_sequence (null until a cycle change, both or neither), grace_ends_on, suspension_ends_on, ended_on (CHECKs tie them to status), delivery_state/reason/reported_at, workspace_url, usage_reported_at, revision, line_ids, charge_ids, log_ids. Indexes (status,founding_ends_on),(status,paid_until),(write_date,id),partner_id.
liwan.subscription.line: subscription_id cascade, product_id restrict, quantity int CHECK>=1, unit_price monetary CHECK>=0 (per unit per cycle, tax exclusive), free_until, usage_used, usage_limit. UNIQUE(subscription_id, product_id).
liwan.subscription.charge: subscription_id, kind (cycle only in P3a), sequence, period_start, period_end, due_on, invoice_id (opaque int), invoiced_on, settlement (paid|manual), settled_on. UNIQUE(subscription,sequence); UNIQUE(invoice_id) where not null.
liwan.subscription.charge.line: charge_id cascade, line_id set null, product_id, quantity, unit_price.
liwan.subscription.log (append-only): kind, from/to status, old/new date, trigger (seller|timer|invoice_paid|system), reason (required for seller trigger), user, at, charge_id, revision_after. write/unlink refused except superuser.
liwan.subscription.notice (sent log).
Also required: privacy hook for partner link, tenant export entry, customer and product pick hooks. Manifest depends: liwan_api, liwan_customers, liwan_products, liwan_notify.
Snapshot sources: customer/company_profile from res.partner (P2 fields); lines product_code from default_code; `external_ref`, `admin{name,login}` new fields on the subscription; `logo_url` and `customer_portal_url` have no source yet (P3b/P7c): P3a ships fields, SNAPSHOT_FIELDS, zod schema, fixtures and a pure python `_liwan_snapshot_values` ; the wire builder lands in P3b.

## Settings (liwan.subscriptions.settings, one per tenant, /api/v1/subscriptions/settings)
grace_days int 1..90 default 7; suspension_days 1..365 default 30; default_cycle monthly; default_founding_days 0..365 default 14; one_live_per_customer true; customer_notices_enabled true; notice days before founding end (two ints, defaults 7 and 1); notice days before suspension end (3 and 1). Not settings: reason on manual activation (always), refund rule, timezone.

## Capabilities
subscriptions.read; subscriptions.manage (create/edit/founding end/renewal/cycle); subscriptions.activate (sensitive: manual activation/cover); subscriptions.end (sensitive); subscriptions.settings.manage. Others depend on read. Feature `subscriptions.enabled`. Notification kind subscriptions.notice.

## Cut from P3a by the orchestrator (noted as follow-up)
Adjustment charges and proration (mid_cycle_billing, owner option O1): P3a bills cycle charges only; edits that add or raise lines in an active subscription take effect from the next charge (default O1(b) is NOT accepted: instead, adding a line to an active subscription is allowed but starts billing next period, reported as assumed default needing the owner). O2: trial end -> application stays and becomes billable (assumed). O3: late payment keeps period calendar (assumed).

# v2 CORRECTIONS (binding; override v1 where they differ). From the independent attack review.
1. Bridge reports (`_liwan_report_invoice_*`) NEVER run timers first. `report_invoice_paid` applies the payment judged by the real payment, before any timer. `settle_timers` runs only in the cron and seller actions. Paid on `ended`: stamp, bell `payment_on_ended`, return `ended_payment`; `_liwan_refund_allowed()` then returns allowed, reason `payment_on_ended`. Ending (T5/T8/T10) calls hook `_liwan_on_ended()` (no-op here; the bridge voids open invoices). Add `_liwan_report_invoice_refunded(invoice_id)`: marks the charge refunded, moves a non-ended subscription to ended, logs. Return values of paid: applied|already|unknown|ended_payment.
2. Reactivation after suspension (T9) and manual activation long after founding end (T3) RE-ANCHOR: the paid period starts on the payment day (anchor_date = that day, series restarts), so a late payer is never active-and-overdue the same day. Assumed default, needs the owner (gives away the grace days).
3. Exactly one unsettled cycle charge at a time, and it is the one right after coverage. Next sequence is derived from coverage, never from the calendar. A partial unique index enforces one unsettled charge per subscription. `paid_until = E(k)` set by equality with the expected next period; a mismatch raises/bells instead of max().
4. A charge row exists ONLY once an invoice is reported, or it is settled by hand. A "due charge" is a computed value (no stored open charge). This removes "delete uninvoiced charge" and "rebuild lines". Charge lines are frozen at report_invoice_created. Edits to lines/qty/price in `active` are allowed with `manage` and take billing effect from the next charge (assumed default O1; needs the owner because the snapshot shows the change at once). A charge whose total is 0 is settled at creation (no invoice, no grace). free_until rule: a line is billed in a charge unless free_until >= that charge's period_end (partial overlap is billed in full). Adjustment charges and proration are NOT built.
5. Cycle change only in `founding` (not in active); with new unit_prices in the same action. No anchor fields set during founding. Keep only anchor_date (series start) for re-anchor; sequence derived.
6. Protected field set (status, revision, paid_until, founding_ends_on, renewal_stopped, anchor_date, grace_ends_on, suspension_ends_on, ended_on, company_id, partner_id, currency_id) writable only inside the model's private transition methods through a module-private sentinel (not a context key); create forces founding defaults; copy raises.
7. Void: clears invoice_id, grace_ends_on and invoiced_on; the voided invoice ids are kept in the log so a later payment of that id is recognised (bell, return `unknown`, never silent). Cap: grace clock may not wait for an invoice longer than grace_days.
8. Every mutating path starts with a real UPDATE of the subscription row (SET write_date = write_date) to serialize under REPEATABLE READ, and treats a unique violation (savepoint) as "already done".
9. Drop the once-per-transaction revision dedup: a bump is `revision = revision + 1` per changing write; gaps are fine, never backwards.
10. ended: explicit whitelist of allowed writes (none by seller). Clearing a product code used by any subscription is refused 422. `customer_portal_url` and `logo_url` are not built in P3a (P3b/P7c); the zod snapshot schema follows the 0.1 spec exactly (portal url as the spec says; note the spec-change request in the report).
11. g0 = max(renewal_date, processing day the invoice was reported); grace_ends_on = g0 + grace_days - 1 and suspension_ends_on = last day included = today + suspension_days - 1; guard null grace dates explicitly; renewal_stopped has no grace.
12. Authorization: extending founding_ends_on after creation needs manage + reason and is logged; stop renewal refused while overdue; admin_login and external_ref frozen once delivery_state = delivered.
13. Log every money edit (price, quantity, free_until: old/new). The log has no superuser exemption; created only by transition methods.
14. NOT built in P3a (P3b owns): delivery/usage report methods, snapshot wire builder, 300s reported_at bound. P3a ships their fields (delivery_state/reason/reported_at, workspace_url, usage per line, usage_reported_at), SNAPSHOT_FIELDS and the revision machinery.
15. Timezone: company tz, default Asia/Riyadh; test bans fields.Date.today in the addon. Cron commits in batches.
16. external_ref unique among non-ended subscriptions per company.

# v3 date semantics (binding; matches the 0.1 event fixtures)
`founding_ends_on` is the first billing day: free days are before it. Anchor A = founding_ends_on. Snapshot `covered_until` = `paid_until` (null until the first payment). `renewal_date` = paid_until + 1, or founding_ends_on while nothing is paid; null when ended or renewal stopped. A charge is due on `renewal_date`; grace g0 = max(renewal_date, processing day the invoice was reported), `grace_ends_on = g0 + grace_days - 1`. Manual activation is allowed when today >= founding_ends_on. `_liwan_refund_allowed()` is true only while today < founding_ends_on (reason `within_founding`), else false (`after_founding`); `payment_on_ended` is allowed.
Where v1/v2 text above says founding_ends_on + 1, `covered_until or founding_ends_on` or `on <= founding_ends_on`, this section wins.
