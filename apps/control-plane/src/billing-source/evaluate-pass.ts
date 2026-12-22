import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { resolveHeldCredits } from './credits.js'
import { evaluateSubscription } from './evaluate.js'
import type { BillingSourceContext } from './mapping.js'
import { restampDivergentDeliveries } from './writeback.js'

// The periodic evaluation (README section 10): every subscription that is not ended, or still held, is evaluated again from its stored
// snapshot, so a gate that has opened, a closed manual activation or a delivery that finished takes effect without a new event.

export const EVALUATE_BATCH = 50

/** Evaluates the rows evaluated longest ago, each in its own transaction. A row that fails is logged and moved to the back; the others go on. Then the held pack credits are tried again. */
export async function runEvaluatePass(pool: Pool, deps: { ctx: BillingSourceContext; signal?: AbortSignal; log: (message: string, error?: unknown) => void }): Promise<number> {
  await restampDivergentDeliveries(pool)
  const ids = (await pool.query(`SELECT subscription_id::text AS id FROM billing_source_subscriptions WHERE status <> 'ended' OR hold IS NOT NULL
    ORDER BY evaluated_at NULLS FIRST, subscription_id LIMIT $1`, [EVALUATE_BATCH])).rows as { id: string }[]
  for (const { id } of ids) {
    if (deps.signal?.aborted) break
    try {
      await transaction(pool, client => evaluateSubscription(client, id, deps.ctx))
    } catch (error) {
      deps.log(`billing source evaluation of subscription ${id} failed`, error)
      await pool.query('UPDATE billing_source_subscriptions SET evaluated_at=clock_timestamp() WHERE subscription_id=$1', [id])
    }
  }
  await resolveOpenCredits(pool, deps)
  return ids.length
}

/** A held pack credit waits for a customer row, a subscription, a source or a mapping entry: each customer with one is tried again, in its own transaction. */
async function resolveOpenCredits(pool: Pool, deps: { ctx: BillingSourceContext; signal?: AbortSignal; log: (message: string, error?: unknown) => void }): Promise<void> {
  const customers = (await pool.query(`SELECT customer_ref FROM billing_source_pack_credits WHERE state IN ('unmapped','held') AND customer_ref IS NOT NULL
    GROUP BY customer_ref ORDER BY min(created_at), customer_ref`)).rows as { customer_ref: string }[]
  for (const { customer_ref } of customers) {
    if (deps.signal?.aborted) break
    try {
      await transaction(pool, client => resolveHeldCredits(client, customer_ref, deps.ctx))
    } catch (error) {
      deps.log('billing source pack credit resolution failed', error)
    }
  }
}
