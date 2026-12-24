import type { PoolClient } from 'pg'
import { CommercialHttpError } from './lifecycle.js'
import { trialAuthority } from './fulfillment.js'
import { deliveryTarget, enqueueDelivery } from '../entitlements/delivery.js'
import { bumpCoverageRevision } from '../entitlements/store.js'
import { deliveredEntitlement } from './ai-ledger.js'
import { trialHeld } from './invoice-due.js'

/**
 * The latest order of the applied revision, applied or not, except a replacement nobody has paid and an order reversed or
 * cancelled before it was delivered: none of them delivers anything. While it is not applied (an outstanding renewal) the push waits.
 */
async function newestOrderOfApplied(client: PoolClient, subscription: { id: string; applied_revision_id: string }) {
  return (await client.query(`SELECT fulfillment_state FROM orders WHERE subscription_id=$1 AND target_revision_id=$2
    AND NOT (replaces_order_id IS NOT NULL AND payment_state='awaiting_payment') AND NOT ((payment_state='reversed' OR cancelled) AND fulfillment_state<>'applied')
    ORDER BY created_at DESC,id DESC LIMIT 1`, [subscription.id, subscription.applied_revision_id])).rows[0] as { fulfillment_state: string } | undefined
}

/**
 * Update the tenant's trial deadline, or its older commercial expiry during rollout. No deadline holds while the first transfer of an invoice waits for finance.
 * False when nothing is queued: the subscription runs no revision yet, or an order still being delivered carries the deadline.
 */
export async function pushCommercialExpiry(client: PoolClient, subscriptionId: string, deadline: string | Date | null): Promise<boolean> {
  const value = await trialHeld(client, subscriptionId) ? null : deadline
  const row = (await client.query(`SELECT s.*,r.snapshot FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id
    WHERE s.id=$1`, [subscriptionId])).rows[0] as Record<string, any> | undefined
  if (!row) return false
  const target = row.tenant_id ? await deliveryTarget(client, row.tenant_id) : null
  if (!target?.binding) throw new CommercialHttpError('tenant_binding_unavailable', 409)
  const order = await newestOrderOfApplied(client, row as { id: string; applied_revision_id: string })
  if (order && order.fulfillment_state !== 'applied') return false
  if (!order) throw new CommercialHttpError('trial_order_unavailable', 409)
  const legacy = typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
  const policy = legacy ? {} : value ? await trialAuthority(client, row, row.snapshot, new Date(value)) : { trial_ends_at: null }
  const entitlement = await deliveredEntitlement(client, row.customer_id, { modules: row.snapshot.entitlement.modules,
    features: row.snapshot.entitlement.features, digest: row.snapshot.entitlement.digest, compiler_version: row.snapshot.entitlement.compiler_version })
  // A queued push of a deadline, whichever order authorised it, can be superseded without sending it. A running one remains fenced.
  await client.query(`UPDATE shared_jobs SET state='failed',lease_until=NULL
    WHERE control_tenant_id=$1 AND state='queued' AND payload->>'origin'='trial-end'
    AND payload->'authority'->>'excess_settle' IS DISTINCT FROM 'true'`, [row.tenant_id])
  // The subscription row is locked before the seam's, the order every billing writer takes (its triggers write the seam).
  await client.query('UPDATE subscriptions SET revision=revision+1 WHERE id=$1', [subscriptionId])
  const revision = await bumpCoverageRevision(client, row.tenant_id)
  // Read again now that the tenant's state row is held: a command that closes the route holds that row to its commit, so no push is queued for a route closed since.
  const live = await deliveryTarget(client, row.tenant_id)
  if (!live?.binding) throw new CommercialHttpError('tenant_binding_unavailable', 409)
  await enqueueDelivery(client, { ...target, binding: live.binding }, entitlement,
    { ...policy, commercial_valid_until: legacy ? value : null, commercial_valid_until_revision: revision }, true, false, legacy ? undefined : 'trial-end')
  return true
}
