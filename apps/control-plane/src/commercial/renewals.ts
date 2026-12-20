import { deletionClockRunningSql } from './tenant-deletion-read.js'
import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { addCadence, riyadhDate } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { renewalChargeOf } from './renewal-charge.js'
import { dateOnly } from './date-only.js'
import { issueInvoiceFromCharge } from './invoices.js'
import { clearUnpaidChange, orderView } from './orders.js'
import { deferScheduled, isScheduledStart, startScheduled, USAGE_UNAVAILABLE } from './scheduled-agreement.js'
import { firstPeriodOwesSql } from './agreement-records.js'
import { CommercialHttpError } from './http-error.js'
import { digestOf } from './digest.js'
import type { ReturnOrigin } from './return-origin.js'
import { enqueueOutbox } from './outbox.js'
import { enqueueBillingNotice } from './billing-notices.js'
import { recordSubscriptionState } from './process-log.js'
import { billingSettings } from './billing-settings.js'
import { invoiceDueSql, invoiceGraceSql, invoiceOverdueSql, invoiceStopsSql, replacesHeldSql, transferRejectedSql } from './invoice-due.js'
import { lockCustomerOf } from './form-payments.js'
import { topupInvoiceSql } from './topup-order.js'
import { collectsFirstPeriodSql, FIRST_INVOICE_DAYS, inThisLifeSql, LATE_FIRST_INVOICE_DAYS, neverPaidTrialSql } from './first-period.js'

const date = (v: any): string => dateOnly(v)

export function trialEndsAt(days: number, at: Date | string = new Date()): string {
  const instant = new Date(at).getTime()
  if (!Number.isSafeInteger(days) || days < 0 || !Number.isFinite(instant)) throw new Error('invalid_trial')
  return new Date(instant + days * 86_400_000).toISOString()
}

export async function onRenewalPaid(client: PoolClient, order_id: string, now = new Date()) {
  const renewal = (await client.query(`SELECT r.*,r.period_start::text AS start,${replacesHeldSql('o')} AS used,${collectsFirstPeriodSql('o.id')} AS first_period FROM renewals r JOIN orders o ON o.id=r.order_id
    WHERE r.order_id=$1 AND o.payment_state IN ('paid','not_required') AND NOT o.cancelled FOR UPDATE OF r`, [order_id])).rows[0]
  if (!renewal || renewal.status === 'paid') return
  await client.query("UPDATE renewals SET status='paid' WHERE id=$1", [renewal.id])
  // The replacement of a period the customer already had pays for that one, so its dates stay.
  if (renewal.first_period && !renewal.used) await startPeriodOnPayment(client, renewal, riyadhDate(now))
  // Fulfillment receipt, not payment, advances the applied subscription period.
  await endDunning(client, renewal.subscription_id, { now, actor: 'system:billing', reason: 'payment_received', invoice_id: renewal.invoice_id ?? undefined })
}

/** A first invoice paid after the account went read-only buys a whole period from the payment day. The invoice keeps the dates printed on it. */
async function startPeriodOnPayment(client: PoolClient, renewal: Record<string, any>, today: string) {
  const sub = (await client.query(`SELECT r.snapshot->'cadence' AS cadence FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id
    WHERE s.id=$1 AND s.state='suspended'`, [renewal.subscription_id])).rows[0]
  if (!sub || renewal.start >= today) return
  await client.query('UPDATE renewals SET period_start=$2,period_end=$3 WHERE id=$1', [renewal.id, today, addCadence(today, sub.cadence, 1)])
  await client.query('UPDATE subscriptions SET renewal_at=$2,revision=revision+1 WHERE id=$1', [renewal.subscription_id, today])
}

/**
 * The one way back for an account that dunning, or the trial's end, moved: an invoice was paid, or an unpaid one was voided. With nothing else overdue it
 * is `active`; with another invoice overdue but still in its own grace it is `past_due` until that ends; after that it stays as it is. An invoice whose
 * transfer finance reviews does not count, as in dunning. The first paid period makes a trial active whatever else is owed, and a trial customer who
 * has paid no period yet goes on owing the first one, whatever else it paid for. A suspension the vendor ordered stands beside the state and stays.
 * The state change is a plain revisioned update: the triggers clear the time it left service and queue the workspace resume, which the status sync
 * delivers. Returns the state afterwards.
 */
export async function endDunning(client: PoolClient, subscriptionId: string, { now = new Date(), actor, reason, invoice_id }: { now?: Date; actor: string; reason: 'payment_received' | 'invoice_voided'; invoice_id?: string }): Promise<string> {
  const before = (await client.query(`SELECT s.id,s.customer_id,s.state,s.grace_ends_at,${neverPaidTrialSql('s')} AS never_paid FROM subscriptions s WHERE s.id=$1 FOR UPDATE OF s`, [subscriptionId])).rows[0]
  const stopped = ['past_due', 'suspended'].includes(before.state) && !before.never_paid
  const trialPaid = before.state === 'trialing' && reason === 'payment_received' && !before.never_paid
  if (!trialPaid && !stopped && !(before.state === 'active' && before.grace_ends_at)) return before.state
  const next = trialPaid ? undefined : (await client.query(`SELECT i.id,${invoiceGraceSql('i', 's')} AS grace FROM invoices i JOIN subscriptions s ON s.id=i.subscription_id
    WHERE s.id=$1 AND ${invoiceOverdueSql('i', '$2')} ORDER BY grace,i.id LIMIT 1`, [subscriptionId, now])).rows[0]
  if (next && (!stopped || next.grace <= now)) return before.state
  // A grace already given is not shortened.
  const grace = next ? before.state === 'past_due' && before.grace_ends_at > next.grace ? before.grace_ends_at : next.grace : null
  const to = next ? 'past_due' : 'active'
  await client.query('UPDATE subscriptions SET state=$2,grace_ends_at=$3,revision=revision+1 WHERE id=$1 AND (state,grace_ends_at) IS DISTINCT FROM ($2,$3::timestamptz)', [subscriptionId, to, grace])
  if (next) await client.query("UPDATE renewals SET status='past_due' WHERE subscription_id=$1 AND status='suspended'", [subscriptionId])
  if (before.state === 'suspended') {
    if (next) await enqueueBillingNotice(client, `overdue:${next.id}`, { type: 'overdue', subscription_id: subscriptionId, invoice_id: next.id, grace_ends_on: riyadhDate(grace) })
    await recordSubscriptionState(client, { actor, subscription: before, to, reason, invoice_id })
  }
  return to
}

/** Issues one period's renewal on the applied revision, at its agreed amount. The first one after a trial falls due at the trial's end. */
export async function buildRenewalOn(client: PoolClient, sub: Record<string, any>, { now, start, firstDueAt }: { now: Date; start: string; firstDueAt?: Date }) {
  const snapshot = (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [sub.applied_revision_id])).rows[0].snapshot
  const end = addCadence(start, snapshot.cadence, 1)
  const renewalId = randomUUID()
  const inserted = await client.query(`INSERT INTO renewals(id,subscription_id,period_start,period_end)
    VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING RETURNING id`, [renewalId,sub.id,start,end])
  if (!inserted.rowCount) return null
  const charge = await renewalChargeOf(client, sub, snapshot, { start, end })
  const row = (await client.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,expected_applied_revision_id,
    payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
    VALUES($1,$2,$3,'renewal',$4,$5,$5,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING *`,
  [randomUUID(),sub.customer_id,sub.id,charge.id,sub.applied_revision_id,charge.total_minor ? 'awaiting_payment':'not_required',
    charge.total_minor ? 'not_started':'queued',`${start}T00:00:00+03:00`,`renewal:${sub.id}:${start}:${renewalId}`,digestOf({subscription_id:sub.id,period_start:start,quote_digest:charge.digest}),charge.total_minor,charge.currency,charge.exponent])).rows[0]
  const order = orderView(row)
  const invoice = await issueInvoiceFromCharge(client, { order, charge, dueAt: firstDueAt })
  await client.query('UPDATE renewals SET order_id=$2,invoice_id=$3 WHERE id=$1', [renewalId,order.id,invoice?.id ?? null])
  if (!invoice) {
    await onRenewalPaid(client, order.id, now)
    await enqueueOutbox(client,{kind:'fulfillment.enqueue',aggregate_id:order.id,dedupe_key:order.target_revision_id,
      payload:{order_id:order.id,subscription_id:sub.id,target_revision_id:order.target_revision_id}})
  }
  return { order, invoice }
}

/** The first renewal of a trial: it starts on the day the trial ends and falls due at that moment. One issued after it still gives days to pay. */
export function buildFirstRenewalOn(client: PoolClient, sub: Record<string, any>, now: Date) {
  const end = new Date(sub.trial_ends_at)
  return buildRenewalOn(client, sub, { now, start: riyadhDate(end), firstDueAt: end > now ? end : new Date(now.getTime() + LATE_FIRST_INVOICE_DAYS * 86_400_000) })
}

/** A trial that still needs its first invoice: running, or ended without one. Its clock does not stop for a vendor suspension. */
const inTrialSql = (s: string) => `(${s}.state='trialing' OR (${s}.state='suspended' AND ${neverPaidTrialSql(s)}))`
/** What makes a subscription's next renewal due, at `$1` (the Riyadh day) and `$2` (the moment). */
const renewalDueSql = (s: string) => `(CASE WHEN ${inTrialSql(s)} THEN ${s}.trial_ends_at - interval '${FIRST_INVOICE_DAYS} days' <= $2
  ELSE ${s}.state IN ('active','past_due') AND NOT ${s}.manual_suspension AND ${s}.renewal_at <= $1::date END)`
/**
 * Generates every due renewal, and the first invoice of every trial about to end. Each customer's return origin is resolved before anything is invoiced, so a
 * customer without a usable one is skipped (it is picked up again once fixed) while the rest are processed. The
 * skipped subscription is marked billing-blocked, which the vendor attention list shows until an order is generated
 * for it, and the run then fails with `return_url_forbidden` so the skip is never silent.
 */
export async function generateRenewals(pool: Pool, { now = new Date(), returnOrigin, subscription_id }: {
  now?: Date; returnOrigin: ReturnOrigin; subscription_id?: string
}) {
  const today = riyadhDate(now)
  // `has_renewal`: the period already has its renewal (an unpaid invoice may be waiting); nothing is left to generate for it.
  // `owes`: what its next invoice asks for is not nothing; a trial's first one includes the setup fee. A renewal that owes nothing needs no return origin and is never billing-blocked.
  const candidates = (await pool.query(`SELECT c.* FROM (SELECT s.id,s.customer_id,${inTrialSql('s')} AS in_trial,EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id
      AND (${inTrialSql('s')} OR r.period_start=s.renewal_at) AND r.kind='renewal' AND r.status<>'superseded' AND ${inThisLifeSql('r.created_at', 's')}) AS has_renewal,CASE WHEN ${inTrialSql('s')} THEN ${firstPeriodOwesSql('sr')} ELSE (sr.snapshot->'recurring_minor')::bigint>0 END AS owes
    FROM subscriptions s JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
    WHERE ${renewalDueSql('s')} AND ($3::uuid IS NULL OR s.id=$3)
    AND s.cancel_requested_at IS NULL AND NOT ${deletionClockRunningSql('s.customer_id')}) c ORDER BY c.id`, [today, now, subscription_id ?? null])).rows
  // A subscription that is no longer a candidate (suspended, cancelled, changed, or already renewed) has nothing left to fail.
  await pool.query(`UPDATE subscriptions SET renewal_failure=NULL,renewal_failed_at=NULL,usage_awaited_since=NULL WHERE (renewal_failure IS NOT NULL OR usage_awaited_since IS NOT NULL)
    AND ($2::uuid IS NULL OR id=$2) AND (NOT (id = ANY($1::uuid[])) OR id = ANY($3::uuid[]))`,
  [candidates.map(c => c.id), subscription_id ?? null, candidates.filter(c => c.has_renewal).map(c => c.id)])
  let unusableOrigins = 0
  const generated: ReturnType<typeof orderView>[] = []
  const failures: unknown[] = []
  for (const candidate of candidates) {
    // One subscription that cannot renew is recorded (log + vendor attention) and never stops the ones after it.
    try {
    if (candidate.owes) try { await returnOrigin(candidate.customer_id) }
    catch (error) {
      if ((error as { code?: string }).code !== 'return_url_forbidden') throw error
      // A period that already has its renewal blocks nothing, so an outage must not flag it.
      if (candidate.has_renewal) continue
      await pool.query('UPDATE subscriptions SET billing_blocked_at=COALESCE(billing_blocked_at,now()) WHERE id=$1', [candidate.id])
      unusableOrigins++
      continue
    }
    // A trial that will owe nothing gets no invoice: its end activates it.
    else if (candidate.in_trial) continue
    if (candidate.has_renewal) {
      // A usable origin and an existing renewal: nothing is blocked any more, whatever an earlier outage flagged.
      await pool.query('UPDATE subscriptions SET billing_blocked_at=NULL WHERE id=$1 AND billing_blocked_at IS NOT NULL', [candidate.id])
      continue
    }
    const result = await transaction(pool, async client => {
      // Judged again with the subscription locked: a payment, a change or an end may have come first.
      await lockCustomerOf(client, candidate.id)
      let sub = (await client.query('SELECT * FROM subscriptions WHERE id=$1 FOR UPDATE', [candidate.id])).rows[0]
      if ((await client.query(`SELECT ${deletionClockRunningSql('$1')} AS running`, [sub.customer_id])).rows[0].running) return null
      const { due, in_trial, has_first } = (await client.query(`SELECT ${renewalDueSql('s')} AS due,${inTrialSql('s')} AS in_trial,
        EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id AND r.status<>'superseded' AND ${inThisLifeSql('r.created_at', 's')}) AS has_first FROM subscriptions s WHERE s.id=$3`, [today, now, sub.id])).rows[0]
      if (!due || (in_trial && has_first) || sub.cancel_requested_at || !sub.applied_revision_id) return null
      if (sub.target_revision_id) {
        if (!await clearUnpaidChange(client, sub, now)) {
          await assertStartMoves(client, sub)
          return null
        }
        sub = (await client.query('SELECT * FROM subscriptions WHERE id=$1', [sub.id])).rows[0]
      }
      const scheduled = in_trial ? null : await startScheduled(client, sub, { on: date(sub.renewal_at), now })
      if (scheduled?.outcome === 'wait') return null
      // The wait for a usage sample is over: one came, or a day passed without.
      await client.query('UPDATE subscriptions SET usage_awaited_since=NULL WHERE id=$1 AND usage_awaited_since IS NOT NULL', [sub.id])
      if (scheduled?.outcome === 'placed') return { order: scheduled.order, invoice: null }
      const renewal = in_trial ? await buildFirstRenewalOn(client, sub, now) : await buildRenewalOn(client, sub, { now, start: date(sub.renewal_at) })
      if (!renewal) return null
      if (scheduled?.outcome === 'unfit') await deferScheduled(client, sub.id, scheduled, renewal.order.due_now)
      // The block ends with the order it was blocking, in the same transaction: a run that fails or finds nothing to
      // generate leaves the flag for the vendor.
      await client.query('UPDATE subscriptions SET billing_blocked_at=NULL,renewal_failure=NULL,renewal_failed_at=NULL WHERE id=$1 AND (billing_blocked_at IS NOT NULL OR renewal_failure IS NOT NULL)', [sub.id])
      return renewal
    })
    if (!result) continue
    generated.push(result.order)
    if (!result.invoice) continue
    // A setup fee on a deal that costs nothing a cycle is still paid through the card form: resolve the origin now.
    if (!candidate.owes) {
      try { await returnOrigin(candidate.customer_id) }
      catch (error) {
        if ((error as { code?: string }).code !== 'return_url_forbidden') throw error
        await pool.query('UPDATE subscriptions SET billing_blocked_at=COALESCE(billing_blocked_at,now()) WHERE id=$1', [candidate.id])
        unusableOrigins++
        continue
      }
    }
    } catch (error) {
      await recordRenewalFailure(pool, candidate.id, error, now)
      failures.push(error)
    }
  }
  // A candidate that failed is already logged and flagged for the vendor; it must not hide what the others generated or fail the
  // job past the rest of the tick. A caller that asked for one subscription still gets its error.
  if (failures.length && subscription_id) throw failures[0]
  if (unusableOrigins) throw new CommercialHttpError('return_url_forbidden', 422)
  return generated
}

/**
 * A scheduled agreement whose delivery failed holds the renewal until the recovery settles it: it may have been written, so nothing is billed beside it. Failing
 * the renewal keeps that in front of the vendor.
 */
async function assertStartMoves(client: PoolClient, sub: Record<string, any>) {
  const order = (await client.query("SELECT idempotency_key FROM orders WHERE target_revision_id=$1 AND NOT cancelled AND fulfillment_state IN ('failed','needs_intervention')", [sub.target_revision_id])).rows[0]
  if (order && isScheduledStart(order)) throw new CommercialHttpError('scheduled_start_unsettled', 409)
}

/** Explicit log and a durable mark the vendor attention list shows (`renewal_failed`) until a renewal is generated for the subscription. */
async function recordRenewalFailure(pool: Pool, subscriptionId: string, error: unknown, now: Date) {
  const code = String((error as { code?: string })?.code ?? (error instanceof Error ? error.message : 'renewal_failed')).slice(0, 200)
  console.error(JSON.stringify({ event: 'commercial_renewal_failed', subscription_id: subscriptionId, error: code }))
  await pool.query(`UPDATE subscriptions SET renewal_failure=$2,renewal_failed_at=COALESCE(renewal_failed_at,now()),
    usage_awaited_since=CASE WHEN $3 THEN COALESCE(usage_awaited_since,$4) ELSE usage_awaited_since END WHERE id=$1`, [subscriptionId, code, code === USAGE_UNAVAILABLE, now])
}

export async function applyDunning(pool: Pool, { now = new Date() }: { now?: Date } = {}) {
  const due = (await pool.query(`SELECT s.id FROM subscriptions s WHERE s.state IN ('active','past_due')
    AND EXISTS (SELECT 1 FROM invoices i WHERE i.subscription_id=s.id AND ${invoiceOverdueSql('i', '$1')})
    ORDER BY s.id`, [now])).rows
  const results: { subscription_id: string; state: string }[] = []
  for (const { id } of due) {
    try {
      const state = await transaction(pool, async client => {
        if (!await lockCustomerOf(client, id, { skip: true })) return
        const row = (await client.query(`SELECT s.*,sr.snapshot FROM subscriptions s
          JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
          WHERE s.id=$1 AND s.state IN ('active','past_due') FOR UPDATE OF s SKIP LOCKED`, [id])).rows[0]
        if (!row) return
        // An invoice whose transfer waits for finance is held alone, read after the lock: every other one still follows its own dates.
        const oldest = (await client.query(`SELECT i.id,${invoiceDueSql('i')} AS due_at,${invoiceStopsSql('i', 's')} AS stops_at,i.total_minor,
            ${transferRejectedSql('i.id')} AS transfer_rejected
          FROM invoices i JOIN subscriptions s ON s.id=i.subscription_id WHERE i.subscription_id=$1 AND ${invoiceOverdueSql('i', '$2')} ORDER BY transfer_rejected DESC,due_at,i.id LIMIT 1`, [id, now])).rows[0]
        if (!oldest) return
        if (!(row.snapshot.recurring_minor > 0) && Number(oldest.total_minor) === 0) return
        const grace = oldest.stops_at
        // Nor does another unpaid invoice make the account read-only before that date.
        const held = (await client.query(`SELECT 1 FROM invoices i WHERE i.subscription_id=$1 AND i.status='issued' AND ${invoiceDueSql('i')}>=$2 AND ${transferRejectedSql('i.id')} AND NOT ${topupInvoiceSql('i.id')} LIMIT 1`, [id, now])).rowCount
        const elapsed = !held && new Date(grace).getTime() <= now.getTime()
        const next = ((await billingSettings(client)).auto_suspend || oldest.transfer_rejected) && elapsed ? 'suspended' : 'past_due'
        if (row.state !== next || !row.grace_ends_at || row.grace_ends_at < grace)
          await client.query('UPDATE subscriptions SET state=$2,grace_ends_at=$3,revision=revision+1 WHERE id=$1', [id, next, grace])
        // The notice is queued in the transaction that changes the state, so it cannot be missed; it is sent after the commit.
        if (row.state !== next) {
          const graceEnds = riyadhDate(new Date(grace))
          if (next === 'past_due') await enqueueBillingNotice(client, `overdue:${oldest.id}`,
            { type: 'overdue', subscription_id: id, invoice_id: oldest.id, grace_ends_on: graceEnds })
          else {
            await enqueueBillingNotice(client, `suspended:${id}:${graceEnds}`, { type: 'suspended', subscription_id: id, invoice_id: oldest.id, grace_ends_on: graceEnds })
            await recordSubscriptionState(client, { actor: 'system:billing', subscription: { ...row, id }, to: next, reason: 'payment_overdue', invoice_id: oldest.id })
          }
        }
        await client.query("UPDATE renewals SET status=$2 WHERE subscription_id=$1 AND status IN ('invoiced','charging','past_due')", [id, next])
        return next
      })
      if (state) results.push({ subscription_id: id, state })
    } catch (error) { await recordRenewalFailure(pool, id, error, now) }
  }
  return results
}
