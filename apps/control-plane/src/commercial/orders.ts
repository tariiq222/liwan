import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import type { Pool, PoolClient } from 'pg'
import { acceptQuoteRequestSchema, orderSchema, initialOrderStates, quoteSchema, addCadence, type AcceptQuoteRequest, type Principal, type ProcessReason, type Quote } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { moneyExpected, withdrawFirstInvoice } from './renewal-void.js'
import { assertNotUnderReview, replacesHeldSql } from './invoice-due.js'
import { recordInvoiceVoided } from './process-log.js'
import { endDunning } from './renewals.js'
import { collectsFirstPeriodSql } from './first-period.js'
import { enqueueRetentionDelivery } from './delivery-target.js'
import { CommercialHttpError, digestOf, iso } from './lifecycle.js'
import { requireCapability } from './authorization.js'
import { compilePurchasedEntitlement, currentPeriodOn, loadQuoteSources, pricingBaseline, pricingOf, sameIds } from './quote-sources.js'
import { assertPolicyIssuable } from './policies.js'
import { CATALOG_FOLLOW_KEY_PREFIX } from './catalog-entitlements.js'
import { issueInvoiceFromQuote } from './invoices.js'
import { enqueueOutbox } from './outbox.js'
import { lookup } from './payments.js'
import { assertCoveredBranchChange, branchPlaces, reserveBranchesForOrder, restoreBranchesForOrder } from './branches.js'
import type { PaymentAdapter } from './payment-adapter.js'
import { assertDowngradeFitsUsage } from './usage.js'
import { isTopupOrder } from './topup-order.js'

/**
 * A4: a paid first order must leave the customer a way into its workspace. Fulfilment needs a manager to invite; with
 * no bound tenant, no reserved enrollment and no stored admin_login, the order could be paid and then wait forever
 * (`enrollment_admin_missing`), and the refund rule would refuse it once the window closed. Refused before any money
 * is taken, for the order, a bank transfer and a payment attempt alike.
 */
/**
 * A7: one predicate, used by the pre-payment guard and by fulfilment.
 *
 * A paid order can only be provisioned if fulfilment can find (or create) a workspace with a manager to invite. Both
 * sides must therefore answer the same question:
 *   - a stored enrollment request carries the admin login and names the workspace;
 *   - a stored admin login on the customer is enough;
 *   - a shared-registry binding for the customer's tenant is enough;
 *   - in dedicated mode a tenant the subscription already has (or inherits from the customer) is enough: fulfilment
 *     proceeds without a manager there, so refusing it would block a payable order. In shared mode a tenant on its own
 *     proves nothing, because the onboarding that creates the registry binding is where the manager comes from.
 * The guard refuses only when none of those hold, which is the one case fulfilment would fail on
 * `enrollment_admin_missing` after the money was taken.
 */
export function dedicatedTenancy(mode = process.env.LIWAN_TENANCY_MODE): boolean {
  return mode === undefined || mode === '' || mode === 'dedicated'
}

export async function hasReachableManager(client: Pick<PoolClient, 'query'>, customer: Record<string, any>, subscription?: { tenant_id?: string | null }, mode = process.env.LIWAN_TENANCY_MODE) {
  if (customer.enrollment_request_id) return true
  if (customer.admin_login) return true
  // The tenant fulfilment will act on: the subscription's, or (before it exists) the one it will inherit.
  const tenantId = subscription?.tenant_id ?? customer.tenant_id
  if (!tenantId) return false
  if (dedicatedTenancy(mode)) return true
  const bound = await client.query('SELECT 1 FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled', [tenantId])
  return Boolean(bound.rowCount)
}

/** The guard itself: the shared predicate, refused with the code the console already shows. */
export async function requireReachableManager(client: Pick<PoolClient, 'query'>, customer: Record<string, any>, subscription?: { tenant_id?: string | null }) {
  if (await hasReachableManager(client, customer, subscription)) return
  throw new CommercialHttpError('admin_login_required', 409)
}

/** Whether this order is a paid first order: the one case the reachable-manager rule guards. */
export function isPaidFirstOrder(order: { payment_state?: string; kind?: string }, quoteDueNow: number, appliedRevisionId: string | null | undefined) {
  return quoteDueNow > 0 && !appliedRevisionId && order.kind !== 'renewal'
}

/** A missing or short reason reaches `cancelOrder`, which answers 422 `reason_required` for both. */
export const cancelOrderBodySchema = z.strictObject({ reason: z.string().max(1000).default('') })

const LIVE_ATTEMPT = ['created','redirected','pending','unknown']
/**
 * A renewal, and the replacement of what the customer still has, are owed: cancelling them would erase the debt. The replacement of a renewal
 * never delivered can go. A first period returns to its trial, which the vendor's own suspension would stop; any other period is invoiced
 * again by the next renewal run, so only the vendor may cancel it. After the trial's end the next invoice would give new days to pay, so there the
 * vendor decides too.
 */
function assertCancellable(order: Record<string, any>, principal: Principal) {
  const owed = order.replaces_held || (order.kind === 'renewal' && !(order.replaces_order_id && (order.first_period || principal.kind === 'vendor')))
  if (owed || order.cancelled || order.payment_state !== 'awaiting_payment' || order.fulfillment_state !== 'not_started') throw new CommercialHttpError('order_not_cancellable', 409)
  if (!order.replaces_order_id || !order.first_period) return
  if (order.vendor_suspended) throw new CommercialHttpError('subscription_suspended', 409)
  if (principal.kind === 'customer' && order.trial_over) throw new CommercialHttpError('trial_ending', 409)
}

/** Locks the customer, subscription and order in the one order every payment path uses, and re-checks scope and that no transfer of it waits for finance. */
async function lockOrder(client: PoolClient, input: { order_id: string; principal: Principal }) {
  const { principal } = input
  const found = (await client.query('SELECT customer_id,subscription_id FROM orders WHERE id=$1', [input.order_id])).rows[0]
  if (!found) throw new CommercialHttpError('not_found', 404)
  const customer = (await client.query('SELECT * FROM customers WHERE id=$1 FOR UPDATE', [found.customer_id])).rows[0]
  if ((principal.customer_id && principal.customer_id !== found.customer_id)
    || (principal.kind === 'customer' && (principal.customer_id !== found.customer_id || principal.tenant_id !== customer.tenant_id)))
    throw new CommercialHttpError('not_found', 404)
  await client.query('SELECT id FROM subscriptions WHERE id=$1 FOR UPDATE', [found.subscription_id])
  const order = (await client.query(`SELECT o.*,${replacesHeldSql('o')} AS replaces_held,${collectsFirstPeriodSql('o.id')} AS first_period,
      s.manual_suspension AS vendor_suspended,s.trial_ends_at<=now() AS trial_over FROM orders o JOIN subscriptions s ON s.id=o.subscription_id WHERE o.id=$1 FOR UPDATE OF o`, [input.order_id])).rows[0]
  await assertNotUnderReview(client, { order_id: order.id })
  return order
}

/** Who cancels an unpaid order, and the reason code its log step carries. */
type Canceller = { actor: string; decision: ProcessReason; now?: Date }
const cancelledBy = (principal: Principal): Canceller => ({ actor: principal.actor_id, decision: principal.kind === 'customer' ? 'customer_decision' : 'vendor_decision' })

/** What cancelling an unpaid order undoes besides it: the period a replacement held, what its due date did to the account and the trial its payment had ended. A top-up did nothing to it. */
async function releaseUnpaid(client: PoolClient, order: Record<string, any>, invoiceIds: string[], { actor, decision, now }: Canceller) {
  await client.query("UPDATE renewals SET status='superseded' WHERE order_id=$1", [order.id])
  for (const invoice_id of invoiceIds) await recordInvoiceVoided(client, { actor, order, invoice_id, reason: decision })
  if (isTopupOrder(order)) return
  await endDunning(client, order.subscription_id, { now, actor, reason: 'invoice_voided', invoice_id: invoiceIds[0] })
  if (order.first_period) await client.query("UPDATE subscriptions SET state='trialing',revision=revision+1 WHERE id=$1 AND state='active'", [order.subscription_id])
}

/** `system`: the billing run cancels it, so a payment that still lands goes back by itself. */
async function settleCancellation(client: PoolClient, order: Record<string, any>, by: Canceller, reason: string, system = false) {
  const updated = (await client.query('UPDATE orders SET cancelled=true,automatic_refund=automatic_refund OR $2 WHERE id=$1 RETURNING *', [order.id, system])).rows[0]
  // Retain immutable purchase evidence while releasing unfulfilled reservations
  // and preventing dunning from collecting the canceled purchase invoice.
  const released = await client.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE order_id=$1 AND subscription_id=$2 AND kind='extra' AND state='pending' RETURNING id", [order.id,order.subscription_id])
  const voided = await client.query("UPDATE invoices SET status='void' WHERE order_id=$1 AND status='issued' RETURNING id", [order.id])
  await releaseUnpaid(client, order, voided.rows.map(r => r.id), by)
  await client.query('UPDATE subscriptions SET target_revision_id=NULL,revision=revision+1 WHERE id=$1 AND target_revision_id=$2', [order.subscription_id,order.target_revision_id])
  // The change will not carry the paid revision to the workspace: the applied one is retained instead, if it is due.
  await enqueueRetentionDelivery(client, order.subscription_id)
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(),by.actor,'order.cancelled',order.id,reason,JSON.stringify({ customer_id: order.customer_id, target_revision_id: order.target_revision_id, archived_branch_ids: released.rows.map(r => r.id), void_invoice_ids: voided.rows.map(r => r.id) })])
  return orderView(updated)
}

/**
 * Makes way for the invoice that is due now: an order the customer left unpaid is cancelled, so it can never stop one. False when the change in
 * flight has to come first: money for it may still come, it is being delivered, or it is the debt for what the customer already has. The caller holds the subscription.
 */
export async function clearUnpaidChange(client: PoolClient, subscription: Record<string, any>, now: Date): Promise<boolean> {
  if (!subscription.target_revision_id) return true
  const change = (await client.query("SELECT id FROM orders WHERE subscription_id=$1 AND target_revision_id=$2 AND NOT cancelled AND kind<>'renewal'", [subscription.id, subscription.target_revision_id])).rows[0]
  return Boolean(change) && clearUnpaidOrder(client, change.id, now, 'Left unpaid when the next invoice fell due')
}

/** Cancels one unpaid order for the billing run. False when money for it may still come, it was paid or it is a debt. The caller holds the customer and the subscription. */
export async function clearUnpaidOrder(client: PoolClient, orderId: string, now: Date, reason: string): Promise<boolean> {
  const order = (await client.query(`SELECT o.*,${replacesHeldSql('o')} AS replaces_held FROM orders o WHERE o.id=$1 AND NOT o.cancelled FOR UPDATE OF o`, [orderId])).rows[0]
  if (!order || order.replaces_held || order.payment_state !== 'awaiting_payment' || order.fulfillment_state !== 'not_started') return false
  await client.query("SELECT 1 FROM invoices WHERE order_id=$1 FOR UPDATE", [order.id])
  if (await moneyExpected(client, order.id)) return false
  await settleCancellation(client, order, { actor: 'system:billing', decision: 'payment_overdue', now }, reason, true)
  return true
}

/**
 * Three steps, so a provider call never holds a database transaction open:
 * 1. reserve: lock, check, and park every live attempt as `unknown` (an order with none cancels right here);
 * 2. call the provider outside any transaction, looking the state up once if a cancel fails;
 * 3. settle: re-lock and re-read, then cancel only what the provider confirmed.
 * A crash between steps leaves `unknown` attempts, which the reconciler resolves.
 */
export async function cancelOrder(pool: Pool, input: { order_id: string; principal: Principal; reason: string; adapter?: PaymentAdapter }) {
  const { principal, reason, adapter } = input
  requireCapability(principal, principal.kind === 'vendor' ? 'vendor.subscriptions.manage' : 'subscription.manage')
  if (reason.trim().length < 3) throw new CommercialHttpError('reason_required', 422)
  const reserved = await transaction(pool, async client => {
    const order = await lockOrder(client, input)
    assertCancellable(order, principal)
    const attempts = (await client.query('SELECT * FROM payment_attempts WHERE order_id=$1 AND status = ANY($2::text[]) FOR UPDATE', [order.id, LIVE_ATTEMPT])).rows
    if (!attempts.length) return { done: await settleCancellation(client, order, cancelledBy(principal), reason) }
    // Preflight every attempt before any provider or local cancellation effect.
    // An unknown outcome must be reconciled before it can be settled as canceled.
    if (!adapter?.cancelAttempt) throw new CommercialHttpError('payment_reconciliation_required', 409)
    for (const attempt of attempts) {
      if (adapter.provider !== attempt.provider || adapter.mode !== attempt.mode) throw new CommercialHttpError('provider_mismatch', 409)
      if (attempt.status === 'unknown' || !attempt.provider_ref) throw new CommercialHttpError('payment_reconciliation_required', 409)
    }
    await client.query("UPDATE payment_attempts SET status='unknown',updated_at=now() WHERE id = ANY($1::uuid[])", [attempts.map(a => a.id)])
    return { attempts }
  })
  if (reserved.done) return reserved.done
  const confirmed = new Set<string>()
  for (const attempt of reserved.attempts!) {
    try { await adapter!.cancelAttempt!(attempt.provider_ref); confirmed.add(attempt.id) }
    catch {
      // Only the provider's own state can say whether the charge is still collectable: a settled
      // lookup moves the attempt out of `unknown`; anything else stays for the reconciler.
      try {
        await lookup(pool, adapter!, attempt)
        // The provider answered and the attempt is still unsettled, so it can still be paid: give the
        // customer their previous status back instead of freezing the order until the invoice expires.
        await pool.query("UPDATE payment_attempts SET status=$2,updated_at=now() WHERE id=$1 AND status='unknown'", [attempt.id, attempt.status])
      } catch { /* unresolved: refused in the settle step and left to the reconciler */ }
    }
  }
  return transaction(pool, async client => {
    const order = await lockOrder(client, input)
    assertCancellable(order, principal)
    const attempts = (await client.query('SELECT * FROM payment_attempts WHERE order_id=$1 FOR UPDATE', [order.id])).rows
    if (attempts.some(a => a.status === 'succeeded')) throw new CommercialHttpError('order_not_cancellable', 409)
    const open = attempts.filter(a => LIVE_ATTEMPT.includes(a.status))
    if (open.some(a => !confirmed.has(a.id))) throw new CommercialHttpError('payment_reconciliation_required', 409)
    if (open.length) await client.query("UPDATE payment_attempts SET status='canceled',updated_at=now() WHERE id = ANY($1::uuid[]) AND status = ANY($2::text[])", [open.map(a => a.id), LIVE_ATTEMPT])
    return settleCancellation(client, order, cancelledBy(principal), reason)
  })
}

export function orderView(row: Record<string, any>) {
  return orderSchema.parse({ id: row.id, customer_id: row.customer_id, subscription_id: row.subscription_id, kind: row.kind,
    quote_id: row.quote_id, target_revision_id: row.target_revision_id, expected_applied_revision_id: row.expected_applied_revision_id,
    payment_state: row.payment_state, fulfillment_state: row.fulfillment_state, effective_at: iso(row.effective_at),
    idempotency_key: row.idempotency_key, request_digest: row.request_digest,
    due_now: { minor: Number(row.due_now_minor), currency: row.currency, exponent: row.exponent }, created_at: iso(row.created_at) })
}

/** The orders a customer cancels itself while they are unpaid: its first one, and a top-up. */
export const customerMayCancel = (order: Record<string, any>): boolean => order.kind === 'new' || isTopupOrder(order)

/** What the customer's order-status page needs: states, amount and whether the customer may cancel it (a transfer under review still refuses), never the idempotency key, digest or payment data. */
export function customerOrderStatusView(row: Record<string, any>) {
  const { id, kind, payment_state, fulfillment_state, due_now, created_at } = orderView(row)
  const customer_cancellable = customerMayCancel(row) && !row.cancelled && !row.replaces_held && payment_state === 'awaiting_payment' && fulfillment_state === 'not_started'
  return { id, kind, payment_state, fulfillment_state, cancelled: Boolean(row.cancelled), customer_cancellable, due_now, created_at }
}

async function findReplay(client: Pick<Pool, 'query'> | PoolClient, quote: Quote, input: AcceptQuoteRequest, digest: string) {
  const r = await client.query('SELECT * FROM orders WHERE customer_id=$1 AND idempotency_key=$2', [quote.customer_id, input.idempotency_key])
  if (!r.rowCount) return null
  if (r.rows[0].request_digest !== digest) throw new CommercialHttpError('idempotency_conflict', 409)
  return { order: orderView(r.rows[0]), replay: true }
}

/**
 * Whether the quote buys an AI balance and nothing else: what the subscription runs and renews stays as it is, so the order is no change in flight. It
 * targets the applied revision, stops no invoice, and paying it delivers the balance through the ledger.
 */
async function topsUpOnly(client: PoolClient, quote: Quote, applied: Record<string, any>): Promise<boolean> {
  if (!quote.lines.some(line => line.kind === 'ai_topup') || quote.lines.some(line => line.timing === 'now' && !['ai_topup', 'tax'].includes(line.kind) && line.amount.minor !== 0)) return false
  if (quote.plan_revision_id !== applied.plan_revision_id || (quote.terms_revision_id ?? null) !== (applied.terms_revision_id ?? null)
    || !sameIds(quote.bundle_revision_ids, applied.bundle_revision_ids) || JSON.stringify(quote.cadence) !== JSON.stringify(applied.cadence)) return false
  const plan = (await client.query('SELECT included_users AS users,included_storage_mb AS storage_mb FROM plan_revisions WHERE id=$1', [applied.plan_revision_id])).rows[0]
  const asked = pricingBaseline(quote, { ...plan, extra_branches: Number(applied.included_extra_branches) }), bought = await pricingOf(client, applied)
  return asked.paid_users === bought.paid_users && asked.paid_storage_gb === bought.paid_storage_gb && asked.paid_extra_branches === bought.paid_extra_branches
}

/** The transaction half of acceptance, shared with a trial order so both paths build one snapshot shape. */
export async function acceptQuoteOn(client: PoolClient, input: AcceptQuoteRequest, digest: string, quote: Quote, principal: Principal, now = new Date()) {
  // Lock the existing customer first: it serializes first-subscription creation too.
  const customerResult = await client.query('SELECT * FROM customers WHERE id=$1 FOR UPDATE', [quote.customer_id])
  if (!customerResult.rowCount) throw new CommercialHttpError('not_found', 404)
  const customer = customerResult.rows[0]
  if (principal.kind === 'customer' && customer.tenant_id !== principal.tenant_id) throw new CommercialHttpError('not_found', 404)
  const existing = await findReplay(client, quote, input, digest)
  if (existing) return existing
  let subscription = (await client.query('SELECT * FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [quote.customer_id])).rows[0]
  // A4: a paid first order needs a manager the fulfilment can invite. Shared mode used to stand in for this rule with
  // trial_required_first, which also refused orders that could have been fulfilled.
  if (isPaidFirstOrder({ kind: quote.subscription_id && subscription?.applied_revision_id ? 'change' : 'new' }, quote.due_now.minor, subscription?.applied_revision_id))
    await requireReachableManager(client, customer, subscription)
  // A vendor may place a paid first order for a customer with no tenant binding yet (release 1, owner decision
  // 2026-11-06): the order carries the control tenant its fulfilment provisions. Issue #143's invariant is kept where
  // it belongs, in fulfilment: an order with no tenant is never applied, its fulfilment is released with
  // `tenant_required` instead of stranding the payment.
  if (!subscription) {
    if (quote.subscription_id || input.expected_subscription_revision !== 0) throw new CommercialHttpError('revision_conflict', 409)
    subscription = (await client.query('INSERT INTO subscriptions(id,customer_id,tenant_id) VALUES($1,$2,$3) RETURNING *', [randomUUID(), customer.id, customer.tenant_id])).rows[0]
  }
  if (subscription.manual_suspension) throw new CommercialHttpError('subscription_suspended', 409)
  // A stopped account buys nothing new: an unpaid one settles its invoice first, and a cancelled one has no period to change.
  if (['suspended', 'cancelled'].includes(subscription.state)) throw new CommercialHttpError(`subscription_${subscription.state}`, 409)
  // A cancelled subscription takes no paid change: it would be prorated for a period the customer is leaving and dropped, unrefunded, at the
  // period end. Refusing keeps the customer from paying for something that ends; resuming the subscription reopens changes.
  if (subscription.cancel_requested_at) throw new CommercialHttpError('subscription_cancelling', 409)
  if (subscription.state === 'trialing' && subscription.trial_ends_at && subscription.applied_revision_id && new Date(subscription.trial_ends_at).getTime() <= now.getTime()) throw new CommercialHttpError('trial_ending', 409)
  if (subscription.revision !== input.expected_subscription_revision || quote.expected_subscription_revision !== subscription.revision || (quote.subscription_id && quote.subscription_id !== subscription.id)) throw new CommercialHttpError('revision_conflict', 409)
  const previous = subscription.applied_revision_id ? (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [subscription.applied_revision_id])).rows[0]?.snapshot : null
  const branchRequest = (await client.query('SELECT * FROM branch_quote_requests WHERE quote_id=$1', [quote.id])).rows[0]
  const topup = Boolean(previous) && !branchRequest && await topsUpOnly(client, quote, previous)
  // A top-up leaves the subscription's revision alone, so the revision does not tell that its quote was already ordered.
  if (topup && (await client.query('SELECT 1 FROM orders WHERE quote_id=$1', [quote.id])).rowCount) throw new CommercialHttpError('revision_conflict', 409)
  // What changes in a trial is charged in its first invoice, so one already issued is taken back and issued again once the change is delivered.
  if (subscription.state === 'trialing' && !topup) await withdrawFirstInvoice(client, subscription.id)
  // A hosted attempt may settle later. Keep its accepted target authoritative
  // until the prior order is applied or explicitly cancelled. An unpaid renewal does not hold a top-up.
  const pending = await client.query(`SELECT 1 FROM orders WHERE subscription_id=$1 AND NOT cancelled AND fulfillment_state<>'applied' AND idempotency_key NOT LIKE $2
    AND NOT ($3 AND kind='renewal' AND payment_state='awaiting_payment') LIMIT 1`, [subscription.id, `${CATALOG_FOLLOW_KEY_PREFIX}%`, topup])
  if (subscription.target_revision_id || pending.rowCount) throw new CommercialHttpError('subscription_change_pending', 409)
  if (new Date(quote.expires_at).getTime() <= now.getTime()) throw new CommercialHttpError('quote_expired', 422)
  const kind = branchRequest ? (branchRequest.adds.length ? 'branch_add' : branchRequest.restore.length ? 'branch_restore' : 'branch_archive') : quote.subscription_id && subscription.applied_revision_id ? 'change' : 'new'
  // Only a new sale needs every revision sellable; a change keeps the revisions the subscription already applied.
  const sources = await loadQuoteSources(client, customer.id, quote, kind === 'new' ? null : previous)
  assertPolicyIssuable(sources.policy)
  // Null terms in a persisted quote means no terms, not the newest later revision.
  if (!quote.terms_revision_id) sources.terms = null
  const entitlement = compilePurchasedEntitlement({ ...sources, quantities: { users: quote.requested_users, storage_mb: quote.requested_storage_mb },
    extraBranches: Math.max(quote.requested_extra_branches, sources.terms?.included_extra_branches ?? sources.plan.included_extra_branches) })
  if (entitlement.digest !== quote.entitlement_digest) throw new CommercialHttpError('revision_conflict', 409)
  const revisionId = topup ? subscription.applied_revision_id as string : randomUUID()
  if (previous) await assertDowngradeFitsUsage(client, {
    tenant_id: customer.tenant_id, subscription_id: subscription.id,
    previous: previous.entitlement?.features ?? {}, target: entitlement.features, branchArchiveIds: branchRequest?.archive, now,
    keepBranchLimit: principal.kind === 'customer' && branchRequest !== undefined,
  })
  // A customer places only a branch change or a top-up that leaves the configuration as applied (the same purchased number, nothing to pay, the same terms), whoever made
  // the quote: checked here, under the subscription lock, against what is applied now, so a stale or foreign quote cannot move the purchased number or the price.
  const customerPlaces = principal.kind === 'customer' && previous && (branchRequest || quote.lines.some(line => line.kind === 'ai_topup')) ? previous : null
  if (customerPlaces) {
    assertCoveredBranchChange(customerPlaces, { extra_branches: quote.requested_extra_branches, due_now_minor: branchRequest ? quote.due_now.minor : 0 })
    if ((quote.terms_revision_id ?? null) !== (customerPlaces.terms_revision_id ?? null)) throw new CommercialHttpError('self_change_disabled', 403)
  }
  const period = previous ? await currentPeriodOn(client, subscription, previous) : null
  const periodStart = period ? period.start : quote.effective_date
  const periodEnd = period ? period.end : quote.next_renewal_at
  const included = sources.terms?.included_extra_branches ?? sources.plan.included_extra_branches
  const snapshot = {
    customer_id: customer.id, tenant_id: customer.tenant_id ?? customer.id,
    plan_revision_id: quote.plan_revision_id, bundle_revision_ids: quote.bundle_revision_ids, terms_revision_id: quote.terms_revision_id,
    policy_revision_id: quote.policy_revision_id, cadence: quote.cadence,
    term_start: previous?.term_start ?? periodStart,
    term_end: previous?.term_end ?? addCadence(periodStart, { unit: 'month', count: sources.terms?.term_months ?? sources.plan.term_months }, 1),
    period_start: periodStart, period_end: periodEnd, included_extra_branches: included, extra_branch_count: quote.requested_extra_branches,
    entitlement, quote_id: quote.id,
    pricing: pricingBaseline(quote, { extra_branches: included, users: sources.plan.included_users, storage_mb: sources.plan.included_storage_mb }),
    ...(branchRequest ? { branch_archive_ids: branchRequest.archive, ...(branchRequest.restore.length ? { branch_restore_ids: branchRequest.restore } : {}) } : {}),
  }
  if (!topup) {
    await client.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)', [revisionId, subscription.id, subscription.revision + 1, JSON.stringify(snapshot), quote.id])
    const updated = await client.query('UPDATE subscriptions SET target_revision_id=$1,revision=revision+1 WHERE id=$2 RETURNING *', [revisionId, subscription.id])
    subscription = updated.rows[0]
  }
  const states = initialOrderStates(quote.due_now)
  const inserted = await client.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
    VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15) RETURNING *`, [randomUUID(), customer.id, subscription.id, kind, quote.id, revisionId, subscription.applied_revision_id, states.payment_state, states.fulfillment_state, `${quote.effective_date}T00:00:00+03:00`, input.idempotency_key, digest, quote.due_now.minor, quote.due_now.currency, quote.due_now.exponent])
  const order = orderView(inserted.rows[0])
  await issueInvoiceFromQuote(client, { order, quote })
  if (kind === 'new' && !branchRequest && quote.requested_extra_branches > 0) {
    await reserveBranchesForOrder(client, { order_id: order.id, subscription_id: subscription.id, tenant_id: subscription.tenant_id,
      adds: Array.from({length:quote.requested_extra_branches}, (_, i) => ({name:`Branch ${i+1}`})),
      quoted_paid: Math.max(0,quote.requested_extra_branches-included), operation_id: order.id })
  }
  if (branchRequest?.adds.length) {
    if (!subscription.tenant_id) throw new CommercialHttpError('tenant_required', 409)
    if (branchRequest.archive.length) throw new CommercialHttpError('mixed_branch_change_unsupported', 422)
    await reserveBranchesForOrder(client, { order_id: order.id, subscription_id: subscription.id, tenant_id: subscription.tenant_id,
      adds: branchRequest.adds, quoted_paid: branchRequest.quoted_paid, operation_id: order.id, ...(customerPlaces ? { places: branchPlaces(customerPlaces) } : {}) })
  }
  if (branchRequest?.restore.length) {
    if (!subscription.tenant_id) throw new CommercialHttpError('tenant_required', 409)
    await restoreBranchesForOrder(client, { order_id: order.id, subscription_id: subscription.id, ids: branchRequest.restore, quoted_paid: branchRequest.quoted_paid, operation_id: order.id, ...(customerPlaces ? { places: branchPlaces(customerPlaces) } : {}) })
  }
  if (states.payment_state === 'not_required') await enqueueOutbox(client, {kind:'fulfillment.enqueue',aggregate_id:order.id,dedupe_key:revisionId,payload:{ order_id: order.id, subscription_id: subscription.id, target_revision_id: revisionId }})
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)', [randomUUID(), principal.actor_id, 'order.accepted', order.id, 'Customer accepted immutable quote', JSON.stringify({ quote_id: quote.id, customer_id: customer.id, target_revision_id: revisionId })])
  return { order, replay: false }
}

export async function acceptQuote(pool: Pool, value: unknown, principal: Principal) {
  requireCapability(principal, principal.kind === 'vendor' ? 'vendor.subscriptions.manage' : 'subscription.manage')
  const input = acceptQuoteRequestSchema.parse(value)
  const digest = digestOf(input)
  const quoteResult = await pool.query('SELECT payload FROM commercial_quotes WHERE id=$1', [input.quote_id])
  if (!quoteResult.rowCount) throw new CommercialHttpError('not_found', 404)
  const quote = quoteSchema.parse(quoteResult.rows[0].payload)
  if (principal.kind === 'customer' && quote.customer_id !== principal.customer_id) throw new CommercialHttpError('not_found', 404)
  if (principal.kind === 'vendor' && principal.customer_id && quote.customer_id !== principal.customer_id) throw new CommercialHttpError('not_found', 404)
  try {
    return await transaction(pool, client => acceptQuoteOn(client, input, digest, quote, principal))
  } catch (e) {
    if ((e as { code?: string }).code !== '23505') throw e
    const existing = await findReplay(pool, quote, input, digest)
    if (existing) return existing
    throw new CommercialHttpError('revision_conflict', 409)
  }
}
