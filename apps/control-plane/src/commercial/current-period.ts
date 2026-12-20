import type { PoolClient } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'

/**
 * The period a subscription runs in, as a row of `period_start` and `period_end`: the one its latest delivered renewal paid for, or the one its
 * applied configuration started with. An ordinary renewal keeps the applied revision, so the snapshot alone goes on naming the first period.
 * `subscriptionId` and `snapshot` are SQL expressions.
 */
export const currentPeriodSql = (subscriptionId: string, snapshot: string) => `(SELECT period_start,period_end FROM (
    SELECT (${snapshot}->>'period_start')::date AS period_start,(${snapshot}->>'period_end')::date AS period_end,false AS renewed
    UNION ALL SELECT r.period_start,r.period_end,true FROM renewals r JOIN orders o ON o.id=r.order_id
      WHERE r.subscription_id=${subscriptionId} AND o.fulfillment_state='applied') periods
  ORDER BY period_start DESC,renewed DESC LIMIT 1)`

/** The same period for one subscription, the one definition that pricing, acceptance and a catalog release use. A running trial ends at its own date, which can be extended without a new revision. */
export async function currentPeriodOn(client: Pick<PoolClient, 'query'>, subscription: { id: string; state: string; trial_ends_at: Date | null }, snapshot: Record<string, any>): Promise<{ start: string; end: string }> {
  const { rows: [period] } = await client.query(`SELECT period_start::text AS start,period_end::text AS "end" FROM ${currentPeriodSql('$1', '$2::jsonb')} period`, [subscription.id, JSON.stringify(snapshot)])
  return { start: period.start, end: subscription.state === 'trialing' && subscription.trial_ends_at ? riyadhDate(subscription.trial_ends_at) : period.end }
}
