import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { CommercialHttpError } from './http-error.js'
import { cancelRefusal, deliveryInFlight } from './cancellation-rules.js'
import { CANCELLATION_NOTICE_KIND, endSubscriptionOn, type CancellationNoticePayload } from './subscription-end.js'
import { lockCustomerOf } from './form-payments.js'
import { usedPeriodUnpaidSql } from './invoice-due.js'
import { tenantRetiringSql } from './tenant-deletion-read.js'
import { enqueueOutbox } from './outbox.js'
import { getSubscription } from './subscriptions.js'

export type Who = { by: 'customer' | 'vendor'; actor: string; reason: string | null }
type Target = { customer_id: string } | { subscription_id: string }

/** The subscription, locked after its customer as every writer does. */
export async function lockSubscription(client: PoolClient, target: Target) {
  if ('customer_id' in target) await client.query('SELECT id FROM customers WHERE id=$1 FOR UPDATE', [target.customer_id])
  else await lockCustomerOf(client, target.subscription_id)
  const sub = 'customer_id' in target
    ? (await client.query('SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [target.customer_id])).rows[0]
    : (await client.query('SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE id=$1 FOR UPDATE', [target.subscription_id])).rows[0]
  if (!sub) throw new CommercialHttpError('not_found', 404)
  return sub as Record<string, any> & { id: string }
}

async function audited(client: PoolClient, subscriptionId: string, action: string, who: Who, effectiveOn: string) {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), who.actor, action, subscriptionId, who.reason ?? '', JSON.stringify({ by: who.by, effective_on: effectiveOn })])
}

/**
 * Records the request to end the renewal, with the subscription row locked by the caller: who asked and why, the audit row and the
 * "cancelled" notice. It decides nothing: `cancelRenewalOn` judges whether the request is allowed first.
 */
async function recordCancellationRequest(client: PoolClient, sub: Record<string, any> & { id: string }, input: Who & { now: Date; notify?: boolean }) {
  await client.query('UPDATE subscriptions SET cancel_requested_at=$2,cancel_requested_by=$3,cancel_reason=$4,revision=revision+1 WHERE id=$1',
    [sub.id, input.now, input.by, input.reason])
  const on = sub.renewal_on as string
  await audited(client, sub.id, 'subscription.cancel_requested', input, on)
  if (input.notify !== false) await enqueueOutbox(client, { kind: CANCELLATION_NOTICE_KIND, aggregate_id: sub.id, dedupe_key: `cancelled:${sub.id}:${input.now.toISOString()}`,
    payload: { type: 'cancelled', subscription_id: sub.id, effective_on: on } satisfies CancellationNoticePayload })
  // A "renewal upcoming" notice queued before the cancellation is no longer true.
  await client.query(`UPDATE commercial_outbox SET status='done',processed_at=now() WHERE kind='billing.notice' AND aggregate_id=$1
    AND status='pending' AND payload->>'type'='renewal_upcoming'`, [sub.id])
}

/**
 * Cancels the renewal inside the caller's transaction, with the subscription row locked by the caller. The paid period stays; on the
 * renewal date `processCancellations` ends the subscription, and the workspace goes read-only with its data kept. The rules that refuse it
 * are `cancelRefusal`. Asking twice changes nothing. `notify: false` queues no "cancelled" notice, for a caller whose own notice already
 * tells the customer (a confirmed workspace deletion).
 */
export async function cancelRenewalOn(client: PoolClient, sub: Record<string, any> & { id: string }, input: Who & { now: Date; notify?: boolean }) {
  if (sub.cancel_requested_at) return
  const refusal = await cancelRefusal(client, sub)
  if (refusal) throw new CommercialHttpError(refusal, 409)
  await recordCancellationRequest(client, sub, input)
}

/** Cancels the renewal at the period end for a customer or a vendor. Asking twice changes nothing. */
export async function cancelAtPeriodEnd(pool: Pool, input: Target & Who & { now: Date }) {
  const sub = await transaction(pool, async client => {
    const sub = await lockSubscription(client, input)
    await cancelRenewalOn(client, sub, input)
    return sub
  })
  return getSubscription(pool, sub.customer_id)
}

/** Undoes the cancellation any time before the subscription ends at the period end. Asking twice changes nothing. */
export async function resumeCancelled(pool: Pool, input: Target & Who & { now: Date }) {
  const sub = await transaction(pool, async client => {
    const sub = await lockSubscription(client, input)
    if (sub.state === 'cancelled') throw new CommercialHttpError('cancel_already_effective', 409)
    if (!sub.cancel_requested_at) return sub
    await client.query('UPDATE subscriptions SET cancel_requested_at=NULL,cancel_requested_by=NULL,cancel_reason=NULL,revision=revision+1 WHERE id=$1', [sub.id])
    const on = sub.renewal_on as string
    await audited(client, sub.id, 'subscription.cancel_withdrawn', input, on)
    await enqueueOutbox(client, { kind: CANCELLATION_NOTICE_KIND, aggregate_id: sub.id, dedupe_key: `resumed:${sub.id}:${input.now.toISOString()}`,
      payload: { type: 'resumed', subscription_id: sub.id, effective_on: on } satisfies CancellationNoticePayload })
    return sub
  })
  return getSubscription(pool, sub.customer_id)
}

/**
 * Vendor action: ends the subscription now, whatever state it is in. Refused for one that never started, and while something it paid for is
 * still being delivered. Asking twice changes nothing.
 */
export async function cancelNow(pool: Pool, input: { subscription_id: string; actor: string; reason: string; now: Date }) {
  const sub = await transaction(pool, async client => {
    const sub = await lockSubscription(client, input)
    if (sub.state === 'cancelled') return sub
    if (!sub.applied_revision_id) throw new CommercialHttpError('subscription_required', 409)
    const delivering = await deliveryInFlight(client, sub.id)
    if (delivering) throw new CommercialHttpError(delivering, 409)
    await endSubscriptionOn(client, sub, { cause: 'cancelled_now', by: 'vendor', actor: input.actor, reason: input.reason, now: input.now })
    return sub
  })
  return getSubscription(pool, sub.customer_id)
}

/** What makes the next run end a cancelled subscription instead of this one: a transfer is settled first. */
const END_LATER = ['transfer_review_pending', 'transfer_claimed']

/**
 * Ends every cancelled subscription whose paid period is over (its renewal date is reached), unpaid and vendor-suspended ones included. One whose
 * paid renewal or change is still being delivered waits: the renewal's rows are locked first, so a payment settling at the same moment either
 * lands before (and the end waits) or finds its order cancelled. One that owes money for what it already used waits too, read-only by dunning, until
 * it pays or the vendor ends it. A workspace being deleted is left to its deletion.
 */
export async function processCancellations(pool: Pool, input: { now: Date; subscription_id?: string }) {
  const today = riyadhDate(input.now)
  const due = (await pool.query(`SELECT s.id FROM subscriptions s WHERE s.cancel_requested_at IS NOT NULL AND s.state IN ('active','past_due','suspended')
    AND s.renewal_at <= $1::date AND NOT ${usedPeriodUnpaidSql('s.id')} AND NOT ${tenantRetiringSql('s.customer_id')} AND ($2::uuid IS NULL OR s.id=$2) ORDER BY s.id`, [today, input.subscription_id ?? null])).rows
  const failures: unknown[] = []
  // One subscription that cannot be ended is reported after the others were: it never stops them.
  for (const { id } of due) {
    try {
      await transaction(pool, async client => {
        const sub = await lockSubscription(client, { subscription_id: id })
        if (!sub.cancel_requested_at || sub.renewal_on > today || await deliveryInFlight(client, id)
          || (await client.query(`SELECT ${usedPeriodUnpaidSql('$1::uuid')} AS owed`, [id])).rows[0].owed) return
        await endSubscriptionOn(client, sub, { cause: 'period_end', by: sub.cancel_requested_by, actor: 'system:billing', reason: sub.cancel_reason ?? '', now: input.now })
      })
    } catch (error) { if (!END_LATER.includes((error as { code?: string }).code ?? '')) failures.push(error) }
  }
  if (failures.length) throw failures[0]
  return due.length
}
