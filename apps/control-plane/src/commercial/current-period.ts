import type { PoolClient } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'
import { inThisLifeSql } from './first-period.js'

/**
 * The period a subscription runs in, as a row of `period_start` and `period_end`: the one the latest delivered renewal of its present life paid for, or the one its
 * applied configuration started with. An ordinary renewal keeps the applied revision, so the snapshot alone goes on naming the first period.
 * `subscriptionId` and `snapshot` are SQL expressions.
 */
export const currentPeriodSql = (subscriptionId: string, snapshot: string) => `(SELECT period_start,period_end FROM (
    SELECT (${snapshot}->>'period_start')::date AS period_start,(${snapshot}->>'period_end')::date AS period_end,false AS renewed
    UNION ALL SELECT r.period_start,r.period_end,true FROM renewals r JOIN orders o ON o.id=r.order_id JOIN subscriptions ls ON ls.id=r.subscription_id
      WHERE r.subscription_id=${subscriptionId} AND o.fulfillment_state='applied' AND ${inThisLifeSql('r.created_at', 'ls')}) periods
  ORDER BY period_start DESC,renewed DESC LIMIT 1)`

type PeriodHolder = { state: string; trial_ends_at: Date | null }
/** A row of `currentPeriodSql` as days. A running trial ends at its own date, which can be extended without a new revision. */
export const currentPeriodOf = ({ state, trial_ends_at }: PeriodHolder, period: { period_start: string; period_end: string }): { start: string; end: string } =>
  ({ start: period.period_start, end: state === 'trialing' && trial_ends_at ? riyadhDate(trial_ends_at) : period.period_end })

/** The same period for one subscription, the one definition that pricing, acceptance, a catalog release and the subscription view use. */
export async function currentPeriodOn(client: Pick<PoolClient, 'query'>, subscription: { id: string } & PeriodHolder, snapshot: Record<string, any>): Promise<{ start: string; end: string }> {
  const { rows: [period] } = await client.query(`SELECT period_start::text,period_end::text FROM ${currentPeriodSql('$1', '$2::jsonb')} period`, [subscription.id, JSON.stringify(snapshot)])
  return currentPeriodOf(subscription, period)
}
