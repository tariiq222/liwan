import type { Pool, PoolClient } from 'pg'
import { transaction } from '../db.js'
import { endActivation, insertManualActivation, liveManualActivation } from './activation-records.js'
import { evaluateSubscription } from './evaluate.js'
import { wantedLifecycle } from './lifecycle.js'
import type { BillingSourceContext } from './mapping.js'

const MIN_TEXT = 3
const CALENDAR_DATE = /^\d{4}-\d{2}-\d{2}$/

/** Who did it and why are required and stored: they are the record of an override. */
function requireAudit(actor: string, reason: string): void {
  if (!actor.trim()) throw new Error('activation_actor_required')
  if (reason.trim().length < MIN_TEXT) throw new Error('activation_reason_required')
}

/** The day after which the override lapses: a real calendar date, today or later (UTC). */
function requireFutureDate(validUntil: string, now: Date): void {
  if (!CALENDAR_DATE.test(validUntil) || new Date(`${validUntil}T00:00:00Z`).toISOString().slice(0, 10) !== validUntil) throw new Error('activation_valid_until_invalid')
  if (validUntil < now.toISOString().slice(0, 10)) throw new Error('activation_valid_until_past')
}

async function lockStoredSnapshot(client: PoolClient, subscriptionId: string) {
  const row = (await client.query('SELECT snapshot FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [subscriptionId])).rows[0]
  if (!row) throw new Error('billing_source_subscription_missing')
  return row.snapshot as { status: 'founding' | 'active' | 'suspended' | 'ended' }
}

/**
 * Keeps a `suspended` subscription active until `validUntil`, a later `founding` or `active` snapshot, or `revokeActivation`.
 * It never overrides `ended`, and a subscription the source already keeps active needs none. A live manual activation of the
 * same subscription is superseded. The subscription is evaluated at once.
 */
export async function activateManually(pool: Pool, input: { subscriptionId: string; actor: string; reason: string; validUntil: string }, ctx: BillingSourceContext): Promise<{ activationId: string } | { already: 'active' }> {
  requireAudit(input.actor, input.reason)
  requireFutureDate(input.validUntil, ctx.now())
  return transaction(pool, async client => {
    const snapshot = await lockStoredSnapshot(client, input.subscriptionId)
    if (snapshot.status === 'ended') throw new Error('activation_subscription_ended')
    if (wantedLifecycle(snapshot, false) === 'active') return { already: 'active' as const }
    const live = await liveManualActivation(client, input.subscriptionId)
    if (live) await endActivation(client, live.id, 'superseded', input.actor)
    const activationId = await insertManualActivation(client, input)
    await evaluateSubscription(client, input.subscriptionId, ctx)
    return { activationId }
  })
}

/** Ends a live manual activation; the subscription is evaluated again and is suspended through the gate when the source says so. */
export async function revokeActivation(pool: Pool, input: { activationId: string; actor: string; reason: string }, ctx: BillingSourceContext): Promise<void> {
  requireAudit(input.actor, input.reason)
  await transaction(pool, async client => {
    const found = (await client.query("SELECT subscription_id::text FROM billing_source_activations WHERE id=$1 AND kind='manual'", [input.activationId])).rows[0]
    if (!found) throw new Error('activation_not_found')
    await lockStoredSnapshot(client, found.subscription_id)
    if (!await endActivation(client, input.activationId, 'revoked', input.actor)) throw new Error('activation_not_live')
    await evaluateSubscription(client, found.subscription_id, ctx)
  })
}
