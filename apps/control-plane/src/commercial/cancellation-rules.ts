import type { PoolClient } from 'pg'
import { CATALOG_FOLLOW_KEY_PREFIX } from './catalog-entitlements.js'
import { holdsFreeBaseLockSql, owesAtRenewal } from './free-base.js'

const paidRenewalSql = (subscriptionId: string) => `SELECT 1 FROM renewals r JOIN orders o ON o.id=r.order_id
  WHERE r.subscription_id=${subscriptionId} AND r.status<>'superseded'
    AND NOT o.cancelled AND o.fulfillment_state<>'applied' AND o.payment_state IN ('paid','not_required') LIMIT 1`

const pendingChangeSql = (subscriptionId: string) => `SELECT 1 FROM orders WHERE subscription_id=${subscriptionId}
  AND NOT cancelled AND kind<>'renewal' AND fulfillment_state<>'applied' AND idempotency_key NOT LIKE '${CATALOG_FOLLOW_KEY_PREFIX}%' LIMIT 1`

export const cancellationBlockersSql = (subscriptionId: string) => `
  EXISTS (${pendingChangeSql(subscriptionId)}) AS change_pending,
  EXISTS (${paidRenewalSql(subscriptionId)}) AS paid_renewal`

/**
 * A renewal that is paid (or owes nothing) and not yet applied: the new period is bought but `renewal_at` has not moved. The rows
 * are locked, so a payment settling at the same time waits for the caller's transaction. Cancelling or dropping now would take the
 * tenant to the free base after it paid for the period; once the renewal applies, `renewal_at` moves and a cancellation means "the
 * end of the period just paid".
 */
export async function paidRenewalInFlight(client: Pick<PoolClient, 'query'>, subscriptionId: string, lock = false): Promise<boolean> {
  return (await client.query(`${paidRenewalSql('$1')}${lock ? ' FOR UPDATE OF o' : ''}`, [subscriptionId])).rowCount === 1
}

/** A paid change still on its way blocks ending the subscription: the lock cannot replace a configuration that is about to change. A catalog follow is not one. */
export async function pendingChangeRefusal(client: Pick<PoolClient, 'query'>, sub: Record<string, any>): Promise<'subscription_change_pending' | null> {
  const pending = sub.target_revision_id || (await client.query(pendingChangeSql('$1'), [sub.id])).rowCount
  return pending ? 'subscription_change_pending' : null
}

type CancellationFacts = { lock_pending: boolean; change_pending: boolean; paid_renewal: boolean; pricing: Parameters<typeof owesAtRenewal>[0] }

/**
 * Why a subscription cannot be cancelled at the period end now, as the error code the routes answer, or null when it can.
 * A past-due subscription is refused: cancelling would otherwise let an unpaid invoice escape dunning, so the customer pays it
 * or lets dunning run. A renewal still waiting for payment does not block: arming the drop voids it.
 */
export function cancelRefusalFromFacts(sub: Record<string, any>, facts: CancellationFacts): string | null {
  if (sub.manual_suspension || sub.state === 'suspended') return 'subscription_suspended'
  if (!sub.applied_revision_id) return 'subscription_required'
  if (sub.state === 'trialing') return 'cancel_trial_unsupported'
  if (facts.lock_pending) return 'lock_pending'
  if (sub.state !== 'active') return 'subscription_past_due'
  if (sub.target_revision_id || facts.change_pending) return 'subscription_change_pending'
  if (facts.paid_renewal) return 'renewal_in_progress'
  // A parked subscription (another source feeds the tenant) renews on no date, so there is no period end to cancel at.
  if (!sub.renewal_at) return 'nothing_to_cancel'
  return owesAtRenewal(facts.pricing) ? null : 'nothing_to_cancel'
}

export async function cancelRefusal(client: Pick<PoolClient, 'query'>, sub: Record<string, any>): Promise<string | null> {
  const { rows: [facts] } = await client.query<CancellationFacts>(`SELECT ${holdsFreeBaseLockSql('s')} AS lock_pending,
    ${cancellationBlockersSql('s.id')}, applied.snapshot->'pricing' AS pricing
    FROM (SELECT $1::uuid AS id) s LEFT JOIN subscription_revisions applied ON applied.id=$2`, [sub.id, sub.applied_revision_id])
  return cancelRefusalFromFacts(sub, facts)
}
