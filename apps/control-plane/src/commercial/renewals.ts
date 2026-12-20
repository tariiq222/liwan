import { markTrialCheckoutPaidOn, trialCheckoutPrefix } from './trial-checkout.js'
import { paidTrialLines, trialLedger } from './trial-ledger.js'
import { deletionClockRunningSql } from './tenant-deletion-read.js'
import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { addCadence, riyadhDate, type Quote } from '@liwan/commercial-contracts'
import { computeQuote } from '@liwan/commercial-contracts/server'
import { transaction } from '../db.js'
import { latestPublishedBundlePrices, loadQuoteSources, pricingBaseline, pricingOf } from './quote-sources.js'
import { dateOnly } from './date-only.js'
import { assertPolicyIssuable, policyWire } from './policies.js'
import { issueInvoiceFromQuote } from './invoices.js'
import { orderView } from './orders.js'
import { CommercialHttpError, digestOf } from './lifecycle.js'
import type { ReturnOrigin } from './return-origin.js'
import { enqueueOutbox } from './outbox.js'
import { enqueueBillingNotice } from './billing-notices.js'
import { rearmUnpaidTrialLock } from './free-base-lock.js'
import { recordSubscriptionState } from './process-log.js'
import { invoiceDueSql, invoiceHeldSql, transferRejectedSql } from './invoice-due.js'
import { recompiledEntitlementOn } from './catalog-entitlements.js'
import { holdsFreeBaseLockSql, owesAtRenewal, purchasedQuantities } from './free-base.js'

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

export async function onRenewalPaid(client: PoolClient, order_id: string) {
  const renewal = (await client.query(`SELECT r.* FROM renewals r JOIN orders o ON o.id=r.order_id
    WHERE r.order_id=$1 AND o.payment_state IN ('paid','not_required') AND NOT o.cancelled FOR UPDATE OF r`, [order_id])).rows[0]
  if (!renewal || renewal.status === 'paid') return
  await client.query("UPDATE renewals SET status='paid' WHERE id=$1", [renewal.id])
  // Fulfillment receipt, not payment, advances the applied subscription period.
  await resumePaidSubscription(client, renewal.subscription_id)
}

/** A payment ends what dunning did for it. A suspension the vendor ordered stays until the vendor resumes. */
export async function resumePaidSubscription(client: PoolClient, subscriptionId: string) {
  const before = (await client.query(`SELECT id,customer_id,state FROM subscriptions WHERE id=$1 AND state IN ('active','past_due','suspended')
    AND (state<>'active' OR grace_ends_at IS NOT NULL) AND NOT manual_suspension FOR UPDATE`, [subscriptionId])).rows[0]
  if (!before) return
  await client.query("UPDATE subscriptions SET state='active',grace_ends_at=NULL,revision=revision+1 WHERE id=$1", [subscriptionId])
  if (before.state === 'suspended') await recordSubscriptionState(client, { actor: 'system:billing', subscription: before, to: 'active', reason: 'payment_received' })
}

/**
 * Brings a subscription that dunning moved to `past_due` or `suspended` back to `active` once the voided invoice was the last overdue one.
 * A suspension the vendor ordered stays. The state change is a plain revisioned update: the triggers clear the time it left service and
 * queue the workspace resume, which the status sync delivers exactly as it does for `resumeSubscription`. Returns the state afterwards.
 */
export async function endDunning(client: PoolClient, subscription: Record<string, any>, { now = new Date(), actor, invoice_id }: { now?: Date; actor: string; invoice_id?: string }): Promise<string> {
  if (!['past_due', 'suspended'].includes(subscription.state) || subscription.manual_suspension) return subscription.state
  const stillOverdue = await client.query(`SELECT 1 FROM invoices i WHERE i.subscription_id=$1 AND i.status='issued' AND ${invoiceDueSql('i')} < $2 LIMIT 1`, [subscription.id, now])
  if (stillOverdue.rowCount) return subscription.state
  await client.query("UPDATE subscriptions SET state='active',grace_ends_at=NULL,revision=revision+1 WHERE id=$1", [subscription.id])
  if (subscription.state === 'suspended') await recordSubscriptionState(client, { actor, subscription, to: 'active', reason: 'invoice_voided', invoice_id })
  return 'active'
}

export async function buildRenewalOn(client: PoolClient, sub: Record<string, any>,
  { now, start, trialCheckout = false }: { now: Date; start: string; trialCheckout?: boolean }) {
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
  const pricing = await pricingOf(client, snapshot)
  const paidThrough = trialCheckout
    ? trialLedger(await paidTrialLines(client, sub.id, now), pricing, sources.plan, pricing.paid_extra_branches).paid_through
    : sub.trial_paid_through ?? undefined
  const { extra_branches: extraBranches, ...quantities } = purchasedQuantities(sources.plan, snapshot, pricing)
  // A trial checkout still prices the revision it owns. A renewal reads the latest published price of each owned
  // add-on; terms, applied in computeQuote, still win. The owned revision id is not replaced.
  const livePrice = !trialCheckout && !sub.trial_paid_through
  const latest = livePrice ? await latestPublishedBundlePrices(client, sources.bundles.map(b => b.bundle_id), sub.customer_id) : new Map()
  const catalogPrices = livePrice ? Object.fromEntries(sources.bundles.flatMap(b => {
    const published = latest.get(b.bundle_id)
    return published ? [[b.id, published.prices]] : []
  })) : undefined
  const billed = livePrice ? await billedBundleMinor(client, sub.id, snapshot) : undefined
  // A catalog follow delivers a feature change when the release is published. Generating a renewal must not open a
  // target revision: cancel and void treat that as a paid change in flight. A trial checkout still advances, as before.
  const recomputed = await recompiledEntitlementOn(client, sources, quantities, extraBranches, snapshot.entitlement, `subscription ${sub.id}`)
  const entitlement = trialCheckout ? recomputed : snapshot.entitlement
  const quote = computeQuote({ ...sources,kind:'new',cadence:snapshot.cadence,catalog_prices:catalogPrices,billed_bundle_minor:billed,
    requested_extra_branches: extraBranches, requested_users: quantities.users, requested_storage_mb: quantities.storage_mb,
    paid_through: paidThrough,
    effective_date:start,period:{start,end},ids:{ id:randomUUID(),customer_id:sub.customer_id,subscription_id:sub.id,expected_subscription_revision:sub.revision },
    expires_at:new Date(now.getTime()+30*60_000).toISOString(),entitlement_digest:entitlement.digest })
  await client.query('INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,$5)', [quote.id,sub.customer_id,JSON.stringify(quote),quote.digest,quote.expires_at])
  // Odoo may already have materialized the restricted policy for the trial revision. A paid
  // conversion advances the revision, so the host applies the whole purchased policy again.
  // A trial checkout always opens a revision of its own, even when the purchased entitlement equals the trial's: the checkout is payable only while the
  // subscription's target is the order's, and the host applies the whole purchased policy again.
  const targetRevision = trialCheckout ? randomUUID() : sub.applied_revision_id
  if (trialCheckout) {
    const { branch_archive_ids: _archive, branch_restore_ids: _restore, ...applied } = snapshot
    const converted = { ...applied, period_start: start, period_end: end, entitlement, quote_id: quote.id, trial_end: true }
    await client.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)',
      [targetRevision, sub.id, sub.revision + 1, JSON.stringify(converted), quote.id])
    await client.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [sub.id, targetRevision])
  }
  const key = `${trialCheckout ? trialCheckoutPrefix : 'renewal:'}${sub.id}:${start}:${renewalId}`
  const row = (await client.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,
    payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
    VALUES($1,$2,$3,'renewal',$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14) RETURNING *`,
  [randomUUID(),sub.customer_id,sub.id,quote.id,targetRevision,sub.applied_revision_id,quote.due_now.minor ? 'awaiting_payment':'not_required',
    quote.due_now.minor ? 'not_started':'queued',`${start}T00:00:00+03:00`,key,digestOf({subscription_id:sub.id,period_start:start,quote_digest:quote.digest}),quote.due_now.minor,quote.due_now.currency,quote.due_now.exponent])).rows[0]
  const order = orderView(row)
  const immediate = trialCheckout
    || (await client.query("SELECT 1 FROM free_base_locks WHERE subscription_id=$1 AND state='done' AND period_start=$2", [sub.id, start])).rowCount
  const invoice = await issueInvoiceFromQuote(client, { order, quote, dueDays: immediate ? 0 : undefined })
  await client.query('UPDATE renewals SET order_id=$2,invoice_id=$3 WHERE id=$1', [renewalId,order.id,invoice?.id ?? null])
  if (livePrice) await enqueuePriceChanges(client, { subscriptionId: sub.id, bundles: sources.bundles, quote, billed: billed ?? {}, latest, invoiceId: invoice?.id })
  if (!invoice) {
    if (trialCheckout) await markTrialCheckoutPaidOn(client, row, now,
      { actor: `customer:${sub.customer_id}`, reason: 'First paid period already covered; nothing was charged' })
    await onRenewalPaid(client, order.id)
    await enqueueOutbox(client,{kind:'fulfillment.enqueue',aggregate_id:order.id,dedupe_key:order.target_revision_id,
      payload:{order_id:order.id,subscription_id:sub.id,target_revision_id:order.target_revision_id}})
  }
  return { order, invoice }
}

/**
 * Generates every due renewal. Each customer's return origin is resolved before anything is invoiced, so a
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
  const candidates = (await pool.query(`SELECT s.id,s.customer_id,EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id
      AND r.period_start=s.renewal_at AND r.kind='renewal' AND r.status<>'superseded') AS has_renewal,sr.snapshot->'pricing' AS pricing
    FROM subscriptions s JOIN subscription_revisions sr ON sr.id=s.applied_revision_id WHERE s.state IN ('active','past_due') AND NOT s.manual_suspension
    AND s.applied_revision_id IS NOT NULL AND s.renewal_at <= $1::date AND ($2::uuid IS NULL OR s.id=$2)
    AND NOT ${holdsFreeBaseLockSql('s')} AND s.cancel_requested_at IS NULL AND NOT ${deletionClockRunningSql('s.customer_id')} ORDER BY s.id`, [today, subscription_id ?? null])).rows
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
    if (candidate.has_renewal) {
      // A usable origin and an existing renewal: nothing is blocked any more, whatever an earlier outage flagged.
      await pool.query('UPDATE subscriptions SET billing_blocked_at=NULL WHERE id=$1 AND billing_blocked_at IS NOT NULL', [candidate.id])
      continue
    }
    const result = await transaction(pool, async client => {
      const sub = (await client.query('SELECT * FROM subscriptions WHERE id=$1 FOR UPDATE', [candidate.id])).rows[0]
      if ((await client.query(`SELECT ${deletionClockRunningSql('$1')} AS running`, [sub.customer_id])).rows[0].running) return null
      if (sub.manual_suspension || sub.cancel_requested_at || sub.target_revision_id || !['active','past_due'].includes(sub.state) || !sub.applied_revision_id || !sub.renewal_at || date(sub.renewal_at)>today) return null
      // An armed free-base lock still holds the paid snapshot until the lock applies: its renewal is the free base's, and that is
      // generated once the lock is applied. The locked configuration is never invoiced.
      if ((await client.query(`SELECT ${holdsFreeBaseLockSql('s')} AS held FROM subscriptions s WHERE s.id=$1`, [sub.id])).rows[0].held) return null
      const renewal = await buildRenewalOn(client, sub, { now, start: date(sub.renewal_at) })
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
    AND NOT s.manual_suspension AND NOT ${holdsFreeBaseLockSql('s')}
    AND EXISTS (SELECT 1 FROM invoices i WHERE i.subscription_id=s.id AND i.status='issued' AND ${invoiceDueSql('i')} < $1 AND NOT ${invoiceHeldSql('i.id')})
    ORDER BY s.id`, [now])).rows
  const results: { subscription_id: string; state: string }[] = []
  for (const { id } of due) {
    try {
      const state = await transaction(pool, async client => {
        const row = (await client.query(`SELECT s.*,sr.snapshot,p.grace_days,p.auto_suspend FROM subscriptions s
          JOIN subscription_revisions sr ON sr.id=s.applied_revision_id
          JOIN plan_revisions p ON p.id=(sr.snapshot->>'plan_revision_id')::uuid
          WHERE s.id=$1 AND s.state IN ('active','past_due') AND NOT s.manual_suspension
          AND NOT ${holdsFreeBaseLockSql('s')} FOR UPDATE OF s SKIP LOCKED`, [id])).rows[0]
        if (!row) return
        // An invoice whose transfer waits for finance is held alone, read after the lock: every other one still follows its own dates.
        const oldest = (await client.query(`SELECT i.id,${invoiceDueSql('i')} AS due_at,i.total_minor,
            ${transferRejectedSql('i.id')} AS transfer_rejected,
            EXISTS (SELECT 1 FROM invoices h WHERE h.subscription_id=i.subscription_id AND ${invoiceHeldSql('h.id')}) AS beside_held
          FROM invoices i WHERE i.subscription_id=$1 AND i.status='issued' AND ${invoiceDueSql('i')}<$2 AND NOT ${invoiceHeldSql('i.id')} ORDER BY transfer_rejected DESC,due_at,i.id LIMIT 1`, [id, now])).rows[0]
        if (!oldest) return
        // The applied snapshot can still price a free plan after a catalog rise. An issued invoice is what is owed.
        if (!owesAtRenewal(row.snapshot.pricing) && Number(oldest.total_minor) === 0) return
        const due = oldest.due_at
        // After a rejected transfer the due date (of the invoice, or of the one that replaced it) is already the one grace its customer gets.
        const own = new Date(new Date(due).getTime() + Number(row.grace_days) * 86_400_000)
        // A grace already running may be the held invoice's, so beside one the later of the two holds.
        const grace = oldest.transfer_rejected ? due : !row.grace_ends_at || (oldest.beside_held && row.grace_ends_at < own) ? own : row.grace_ends_at
        // Nor does another unpaid invoice make the account read-only before that date.
        const held = (await client.query(`SELECT 1 FROM invoices i WHERE i.subscription_id=$1 AND i.status='issued' AND ${invoiceDueSql('i')}>=$2 AND ${transferRejectedSql('i.id')} LIMIT 1`, [id, now])).rowCount
        const elapsed = !held && new Date(grace).getTime() <= now.getTime()
        if (elapsed && row.snapshot.pricing?.base_minor === 0 && await rearmUnpaidTrialLock(client, id, now)) return row.state as string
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
