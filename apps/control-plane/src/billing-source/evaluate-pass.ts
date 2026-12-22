import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { evaluateSubscription } from './evaluate.js'
import type { BillingSourceContext } from './mapping.js'
import { restampDivergentDeliveries } from './writeback.js'

// The periodic evaluation (README section 10): every subscription that is not ended, or still held, is evaluated again from its stored
// snapshot, so a gate that has opened, a closed manual activation or a delivery that finished takes effect without a new event.

export const EVALUATE_BATCH = 50

/** Evaluates the rows evaluated longest ago, each in its own transaction. A row that fails is logged and moved to the back; the others go on. */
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
  return ids.length
}
