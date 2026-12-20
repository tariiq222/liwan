import { deletionClockRunningSql } from './tenant-deletion-read.js'
import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { addCadence, riyadhDate, type Quote } from '@liwan/commercial-contracts'
import { computeQuote } from '@liwan/commercial-contracts/server'
import { transaction } from '../db.js'
import { latestPublishedBundlePrices, loadQuoteSources, owesAtRenewal, pricingBaseline, pricingOf, purchasedQuantities } from './quote-sources.js'
import { dateOnly } from './date-only.js'
import { assertPolicyIssuable, policyWire } from './policies.js'
import { issueInvoiceFromQuote } from './invoices.js'
import { clearUnpaidChange, orderView } from './orders.js'
import { CommercialHttpError, digestOf } from './lifecycle.js'
import type { ReturnOrigin } from './return-origin.js'
import { enqueueOutbox } from './outbox.js'
import { enqueueBillingNotice } from './billing-notices.js'
import { recordSubscriptionState } from './process-log.js'
import { invoiceDueSql, invoiceGraceSql, invoiceHeldSql, invoiceOverdueSql, replacesHeldSql, transferRejectedSql } from './invoice-due.js'
import { lockCustomerOf } from './form-payments.js'
import { topupInvoiceSql } from './topup-order.js'
import { recompiledEntitlementOn } from './catalog-entitlements.js'
import { collectsFirstPeriodSql, FIRST_INVOICE_DAYS, LATE_FIRST_INVOICE_DAYS, neverPaidTrialSql } from './first-period.js'
import { enqueueRetentionDelivery } from './delivery-target.js'

const date = (v: any): string => dateOnly(v)

/** The price the current period was billed at: the previous renewal's quote once one exists, otherwise the applied baseline. */
async function billedBundleMinor(client: PoolClient, subscriptionId: string, snapshot: Record<string, any>) {
  const row = (await client.query(`SELECT q.payload FROM renewals r JOIN orders o ON o.id=r.order_id
    JOIN commercial_quotes q ON q.id=o.quote_id WHERE r.subscription_id=$1 AND r.kind='renewal' AND r.status<>'superseded'
    ORDER BY r.period_start DESC, r.created_at DESC LIMIT 1`, [subscriptionId])).rows[0]
  if (!row) return (snapshot.pricing?.bundle_minor ?? {}) as Record<string, number>
  return pricingBaseline(row.payload, { extra_branches: 0, users: 0, storage_mb: 0 }).bundle_minor
}

/** One notice per changed add-on and published revision, in the renewal's transaction. A repeat of the same revision inserts nothing. */
async function enqueuePriceChanges(client: PoolClient, input: {
  subscriptionId: string; bundles: { id: string; bundle_id: string; name: string }[]; quote: Quote
  billed: Record<string, number>; latest: Map<string, { id: string }>; invoiceId?: string
}) {
  const charged = pricingBaseline(input.quote, { extra_branches: 0, users: 0, storage_mb: 0 }).bundle_minor
  for (const bundle of input.bundles) {
    if (!input.quote.lines.some(line => line.key === `price_change:${bundle.bundle_id}`)) continue
    const published = input.latest.get(bundle.bundle_id)
    if (!published) continue
    const money = (minor: number) => ({ currency: input.quote.due_now.currency, exponent: input.quote.due_now.exponent, minor })
    await enqueueBillingNotice(client, `price_changed:${input.subscriptionId}:${bundle.bundle_id}:${published.id}`, {
      type: 'price_changed', subscription_id: input.subscriptionId, invoice_id: input.invoiceId,
      price_change: { name: bundle.name, previous: money(input.billed[bundle.id] ?? 0), next: money(charged[bundle.id] ?? 0) },
    })
  }
}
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
  // What the trial opened is bought now: the workspace is told, so it keeps those applications readable if a later change drops them.
  if (renewal.first_period) await enqueueRetentionDelivery(client, renewal.subscription_id)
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
  const next = trialPaid ? undefined : (await client.query(`SELECT i.id,${invoiceGraceSql('i', 's', 'p.grace_days')} AS grace FROM invoices i JOIN subscriptions s ON s.id=i.subscription_id
      JOIN subscription_revisions sr ON sr.id=s.applied_revision_id JOIN plan_revisions p ON p.id=(sr.snapshot->>'plan_revision_id')::uuid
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

/** Issues one period's renewal on the applied revision. The first one after a trial asks the price agreed for it and falls due at the trial's end; a later one reads the published prices. */
export async function buildRenewalOn(client: PoolClient, sub: Record<string, any>, { now, start, firstDueAt }: { now: Date; start: string; firstDueAt?: Date }) {
  const snapshot = (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [sub.applied_revision_id])).rows[0].snapshot
  const end = addCadence(start, snapshot.cadence, 1)
  const renewalId = randomUUID()
  const inserted = await client.query(`INSERT INTO renewals(id,subscription_id,period_start,period_end)
    VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING RETURNING id`, [renewalId,sub.id,start,end])
  if (!inserted.rowCount) return null
  // Never select a newer plan, bundle, policy or terms revision during renewal.
  const sources = await loadQuoteSources(client, sub.customer_id, snapshot, snapshot)
  if (!snapshot.terms_revision_id) sources.terms = null
  const policy = (await client.query('SELECT * FROM pricing_policy_revisions WHERE id=$1', [snapshot.policy_revision_id])).rows[0]
  if (!policy) throw new Error('pinned_policy_missing')
  sources.policy = policyWire(policy)
  assertPolicyIssuable(sources.policy)
  // The purchased quantities: what the customer bought, never what it happens to use.
  const { extra_branches: extraBranches, ...quantities } = purchasedQuantities(sources.plan, snapshot, await pricingOf(client, snapshot))
  // A renewal reads the latest published price of each owned add-on; terms, applied in computeQuote, still win. The owned revision id is not replaced.
  const livePrice = !firstDueAt
  const latest = livePrice ? await latestPublishedBundlePrices(client, sources.bundles.map(b => b.bundle_id), sub.customer_id) : new Map()
  const catalogPrices = livePrice ? Object.fromEntries(sources.bundles.flatMap(b => {
    const published = latest.get(b.bundle_id)
    return published ? [[b.id, published.prices]] : []
  })) : undefined
  const billed = livePrice ? await billedBundleMinor(client, sub.id, snapshot) : undefined
  // A catalog follow delivers a feature change when the release is published; a renewal keeps what is applied and only records a release that no longer fits it.
  await recompiledEntitlementOn(client, sources, quantities, extraBranches, snapshot.entitlement, `subscription ${sub.id}`)
  const quote = computeQuote({ ...sources,kind:'new',cadence:snapshot.cadence,catalog_prices:catalogPrices,billed_bundle_minor:billed,
    requested_extra_branches: extraBranches, requested_users: quantities.users, requested_storage_mb: quantities.storage_mb,
    effective_date:start,period:{start,end},ids:{ id:randomUUID(),customer_id:sub.customer_id,subscription_id:sub.id,expected_subscription_revision:sub.revision },
    expires_at:new Date(now.getTime()+30*60_000).toISOString(),entitlement_digest:snapshot.entitlement.digest })
  await client.query('INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,$5)', [quote.id,sub.customer_id,JSON.stringify(quote),quote.digest,quote.expires_at])
  const row = (await client.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,
    payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
    VALUES($1,$2,$3,'renewal',$4,$5,$5,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING *`,
  [randomUUID(),sub.customer_id,sub.id,quote.id,sub.applied_revision_id,quote.due_now.minor ? 'awaiting_payment':'not_required',
    quote.due_now.minor ? 'not_started':'queued',`${start}T00:00:00+03:00`,`renewal:${sub.id}:${start}:${renewalId}`,digestOf({subscription_id:sub.id,period_start:start,quote_digest:quote.digest}),quote.due_now.minor,quote.due_now.currency,quote.due_now.exponent])).rows[0]
  const order = orderView(row)
  const invoice = await issueInvoiceFromQuote(client, { order, quote, dueAt: firstDueAt })
  await client.query('UPDATE renewals SET order_id=$2,invoice_id=$3 WHERE id=$1', [renewalId,order.id,invoice?.id ?? null])
  if (livePrice) await enqueuePriceChanges(client, { subscriptionId: sub.id, bundles: sources.bundles, quote, billed: billed ?? {}, latest, invoiceId: invoice?.id })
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
  // `owes`: the applied pricing owes something at renewal. A renewal that owes nothing needs no return origin and is never billing-blocked.
  const candidates = (await pool.query(`SELECT c.* FROM (SELECT s.id,s.customer_id,${inTrialSql('s')} AS in_trial,EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id
      AND (${inTrialSql('s')} OR r.period_start=s.renewal_at) AND r.kind='renewal' AND r.status<>'superseded') AS has_renewal,sr.snapshot->'pricing' AS pricing
    FROM subscriptions s JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
    WHERE ${renewalDueSql('s')} AND ($3::uuid IS NULL OR s.id=$3)
    AND s.cancel_requested_at IS NULL AND NOT ${deletionClockRunningSql('s.customer_id')}) c ORDER BY c.id`, [today, now, subscription_id ?? null])).rows
  // A subscription that is no longer a candidate (suspended, cancelled, changed, or already renewed) has nothing left to fail.
  await pool.query(`UPDATE subscriptions SET renewal_failure=NULL,renewal_failed_at=NULL WHERE renewal_failure IS NOT NULL
    AND ($2::uuid IS NULL OR id=$2) AND (NOT (id = ANY($1::uuid[])) OR id = ANY($3::uuid[]))`,
  [candidates.map(c => c.id), subscription_id ?? null, candidates.filter(c => c.has_renewal).map(c => c.id)])
  let unusableOrigins = 0
  const generated: ReturnType<typeof orderView>[] = []
  const failures: unknown[] = []
  for (const candidate of candidates) {
    // One subscription that cannot renew is recorded (log + vendor attention) and never stops the ones after it.
    try {
    const owes = owesAtRenewal(candidate.pricing)
    if (owes) try { await returnOrigin(candidate.customer_id) }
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
        EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id AND r.status<>'superseded') AS has_first FROM subscriptions s WHERE s.id=$3`, [today, now, sub.id])).rows[0]
      if (!due || (in_trial && has_first) || sub.cancel_requested_at || !sub.applied_revision_id) return null
      if (sub.target_revision_id) {
        if (!await clearUnpaidChange(client, sub, now)) return null
        sub = (await client.query('SELECT * FROM subscriptions WHERE id=$1', [sub.id])).rows[0]
      }
      const renewal = in_trial ? await buildFirstRenewalOn(client, sub, now) : await buildRenewalOn(client, sub, { now, start: date(sub.renewal_at) })
      if (!renewal) return null
      // The block ends with the order it was blocking, in the same transaction: a run that fails or finds nothing to
      // generate leaves the flag for the vendor.
      await client.query('UPDATE subscriptions SET billing_blocked_at=NULL,renewal_failure=NULL,renewal_failed_at=NULL WHERE id=$1 AND (billing_blocked_at IS NOT NULL OR renewal_failure IS NOT NULL)', [sub.id])
      return renewal
    })
    if (!result) continue
    generated.push(result.order)
    if (!result.invoice) continue
    // Pricing that owed nothing but produced an invoice anyway is still paid through the card form: resolve the origin now.
    if (!owes) {
      try { await returnOrigin(candidate.customer_id) }
      catch (error) {
        if ((error as { code?: string }).code !== 'return_url_forbidden') throw error
        await pool.query('UPDATE subscriptions SET billing_blocked_at=COALESCE(billing_blocked_at,now()) WHERE id=$1', [candidate.id])
        unusableOrigins++
        continue
      }
    }
    } catch (error) {
      await recordRenewalFailure(pool, candidate.id, error)
      failures.push(error)
    }
  }
  // A candidate that failed is already logged and flagged for the vendor; it must not hide what the others generated or fail the
  // job past the rest of the tick. A caller that asked for one subscription still gets its error.
  if (failures.length && subscription_id) throw failures[0]
  if (unusableOrigins) throw new CommercialHttpError('return_url_forbidden', 422)
  return generated
}

/** Explicit log and a durable mark the vendor attention list shows (`renewal_failed`) until a renewal is generated for the subscription. */
async function recordRenewalFailure(pool: Pool, subscriptionId: string, error: unknown) {
  const code = String((error as { code?: string })?.code ?? (error instanceof Error ? error.message : 'renewal_failed')).slice(0, 200)
  console.error(JSON.stringify({ event: 'commercial_renewal_failed', subscription_id: subscriptionId, error: code }))
  await pool.query('UPDATE subscriptions SET renewal_failure=$2,renewal_failed_at=COALESCE(renewal_failed_at,now()) WHERE id=$1', [subscriptionId, code])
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
        const row = (await client.query(`SELECT s.*,sr.snapshot,p.grace_days,p.auto_suspend FROM subscriptions s
          JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
          JOIN plan_revisions p ON p.id=(sr.snapshot->>'plan_revision_id')::uuid
          WHERE s.id=$1 AND s.state IN ('active','past_due') FOR UPDATE OF s SKIP LOCKED`, [id])).rows[0]
        if (!row) return
        // An invoice whose transfer waits for finance is held alone, read after the lock: every other one still follows its own dates.
        const oldest = (await client.query(`SELECT i.id,${invoiceDueSql('i')} AS due_at,${invoiceGraceSql('i', 's', '$3::int')} AS grace_ends_at,i.total_minor,
            ${transferRejectedSql('i.id')} AS transfer_rejected,
            EXISTS (SELECT 1 FROM invoices h WHERE h.subscription_id=i.subscription_id AND ${invoiceHeldSql('h.id')} AND NOT ${topupInvoiceSql('h.id')}) AS beside_held
          FROM invoices i JOIN subscriptions s ON s.id=i.subscription_id WHERE i.subscription_id=$1 AND ${invoiceOverdueSql('i', '$2')} ORDER BY transfer_rejected DESC,due_at,i.id LIMIT 1`, [id, now, row.grace_days])).rows[0]
        if (!oldest) return
        // The applied snapshot can still price a free plan after a catalog rise. An issued invoice is what is owed.
        if (!owesAtRenewal(row.snapshot.pricing) && Number(oldest.total_minor) === 0) return
        const own = oldest.grace_ends_at
        // A grace already running may be the held invoice's, so beside one the later of the two holds.
        const grace = oldest.transfer_rejected || !row.grace_ends_at || (oldest.beside_held && row.grace_ends_at < own) ? own : row.grace_ends_at
        // Nor does another unpaid invoice make the account read-only before that date.
        const held = (await client.query(`SELECT 1 FROM invoices i WHERE i.subscription_id=$1 AND i.status='issued' AND ${invoiceDueSql('i')}>=$2 AND ${transferRejectedSql('i.id')} AND NOT ${topupInvoiceSql('i.id')} LIMIT 1`, [id, now])).rowCount
        const elapsed = !held && new Date(grace).getTime() <= now.getTime()
        const next = (row.auto_suspend || oldest.transfer_rejected) && elapsed ? 'suspended' : 'past_due'
        if (row.state !== next || !row.grace_ends_at || (grace === own && row.grace_ends_at < own))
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
    } catch (error) { await recordRenewalFailure(pool, id, error) }
  }
  return results
}
