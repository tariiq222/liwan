import type { PoolClient } from 'pg'
import { CATALOG_FOLLOW_KEY_PREFIX } from './catalog-entitlements.js'
import { usedPeriodUnpaidSql, USED_PERIOD_UNPAID } from './invoice-due.js'
import { owesAtRenewal } from './quote-sources.js'
import { topupOrderSql } from './topup-order.js'

const paidRenewalSql = (subscriptionId: string) => `SELECT 1 FROM renewals r JOIN orders o ON o.id=r.order_id
  WHERE r.subscription_id=${subscriptionId} AND r.status<>'superseded'
    AND NOT o.cancelled AND o.fulfillment_state<>'applied' AND o.payment_state IN ('paid','not_required') LIMIT 1`

/** A change not delivered yet. An unpaid top-up changes nothing, so it is none. */
const pendingChangeSql = (subscriptionId: string) => `SELECT 1 FROM orders WHERE subscription_id=${subscriptionId}
  AND NOT cancelled AND kind<>'renewal' AND fulfillment_state<>'applied' AND idempotency_key NOT LIKE '${CATALOG_FOLLOW_KEY_PREFIX}%'
  AND NOT (${topupOrderSql('orders')} AND payment_state='awaiting_payment') LIMIT 1`

export const cancellationBlockersSql = (subscriptionId: string) => `
  EXISTS (${pendingChangeSql(subscriptionId)}) AS change_pending,
  EXISTS (${paidRenewalSql(subscriptionId)}) AS paid_renewal,
  ${usedPeriodUnpaidSql(subscriptionId)} AS used_period_unpaid`

/**
 * A renewal that is paid (or owes nothing) and not yet applied: the new period is bought but `renewal_at` has not moved. The rows
 * are locked, so a payment settling at the same time waits for the caller's transaction. Ending now would take from the tenant the
 * period it paid for; once the renewal applies, `renewal_at` moves and a cancellation means "the end of the period just paid".
 */
export async function paidRenewalInFlight(client: Pick<PoolClient, 'query'>, subscriptionId: string, lock = false): Promise<boolean> {
  return (await client.query(`${paidRenewalSql('$1')}${lock ? ' FOR UPDATE OF o' : ''}`, [subscriptionId])).rowCount === 1
}

/** A change still on its way blocks asking for the end of the period. A catalog follow is not one. */
export async function pendingChangeRefusal(client: Pick<PoolClient, 'query'>, sub: Record<string, any>): Promise<'subscription_change_pending' | null> {
  const pending = sub.target_revision_id || (await client.query(pendingChangeSql('$1'), [sub.id])).rowCount
  return pending ? 'subscription_change_pending' : null
}

/**
 * What was bought and is still being delivered, as the refusal code to end the subscription now, or null. An order that is not paid is no
 * reason: the end voids it. A failed delivery has its own credit note, and a catalog follow buys nothing.
 */
export async function deliveryInFlight(client: Pick<PoolClient, 'query'>, subscriptionId: string): Promise<'renewal_in_progress' | 'subscription_change_pending' | null> {
  if (await paidRenewalInFlight(client, subscriptionId, true)) return 'renewal_in_progress'
  const change = await client.query(`SELECT 1 FROM orders WHERE subscription_id=$1 AND NOT cancelled AND kind<>'renewal' AND payment_state IN ('paid','not_required')
    AND fulfillment_state NOT IN ('applied','failed') AND idempotency_key NOT LIKE '${CATALOG_FOLLOW_KEY_PREFIX}%' LIMIT 1 FOR UPDATE`, [subscriptionId])
  return change.rowCount ? 'subscription_change_pending' : null
}

type CancellationFacts = { change_pending: boolean; paid_renewal: boolean; used_period_unpaid: boolean; pricing: Parameters<typeof owesAtRenewal>[0] }

/**
 * Why a subscription cannot be cancelled at the period end now, as the error code the routes answer, or null when it can.
 * A past-due subscription is refused: cancelling would otherwise let an unpaid invoice escape dunning, so the customer pays it
 * or lets dunning run, and so is one that owes money for what it already used. A renewal still waiting for payment does not block: the end voids it.
 */
export function cancelRefusalFromFacts(sub: Record<string, any>, facts: CancellationFacts): string | null {
  if (sub.state === 'cancelled') return 'subscription_cancelled'
  if (sub.manual_suspension || sub.state === 'suspended') return 'subscription_suspended'
  if (!sub.applied_revision_id) return 'subscription_required'
  if (sub.state === 'trialing') return 'cancel_trial_unsupported'
  if (sub.state !== 'active') return 'subscription_past_due'
  if (sub.target_revision_id || facts.change_pending) return 'subscription_change_pending'
  if (facts.paid_renewal) return 'renewal_in_progress'
  if (facts.used_period_unpaid) return USED_PERIOD_UNPAID
  return owesAtRenewal(facts.pricing) ? null : 'nothing_to_cancel'
}

export async function cancelRefusal(client: Pick<PoolClient, 'query'>, sub: Record<string, any>): Promise<string | null> {
  const { rows: [facts] } = await client.query<CancellationFacts>(`SELECT ${cancellationBlockersSql('s.id')}, applied.snapshot->'pricing' AS pricing
    FROM (SELECT $1::uuid AS id) s LEFT JOIN subscription_revisions applied ON applied.id=$2`, [sub.id, sub.applied_revision_id])
  return cancelRefusalFromFacts(sub, facts)
}
