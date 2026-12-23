import type { Pool, PoolClient } from 'pg'
import { transaction } from '../db.js'
import { assertBillingSettled, BillingUnsettled, parkBillingSubscription } from '../commercial/billing-handover.js'
import { OPEN_DELETION_STATES } from '../commercial/tenant-deletion-read.js'
import { sourceOf, switchSource } from '../entitlements/source.js'
import { customerOfTenant } from '../entitlements/store.js'
import { lockCandidates, resolveHeldCredits } from './credits.js'
import { evaluateSubscription } from './evaluate.js'
import type { BillingSourceContext } from './mapping.js'


const refuse = (reason: string): never => { throw new Error(`billing_source_handover_${reason}`) }

/**
 * Binds a stored Liwan subscription to the tenant it feeds (once; a bound subscription keeps its tenant, and a tenant has
 * one subscription). The binding alone, for a tenant another part provisions. The caller evaluates the subscription.
 */
export async function bindSubscription(client: PoolClient, input: { subscriptionId: string; tenantId: string }): Promise<void> {
  try {
    const bound = await client.query(`UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=clock_timestamp()
      WHERE subscription_id=$1 AND (control_tenant_id IS NULL OR control_tenant_id=$2)`, [input.subscriptionId, input.tenantId])
    if (!bound.rowCount) refuse('subscription_unavailable')
  } catch (error) {
    if ((error as { code?: string }).code === '23505') refuse('tenant_already_bound')
    throw error
  }
}

/**
 * Only the zero-total switch of the first customers is taken from billing, never a tenant with money in the old engine:
 * the settled subscription of `assertBillingSettled` with no order that took or needs payment, a customer row that names the
 * tenant, no open deletion request and a seam that is active. The customer row is locked by the caller; this takes the rest
 * of this writer's order: subscription, orders.
 */
async function assertBillingMayHandOver(client: PoolClient, tenantId: string, customerId: string | undefined): Promise<void> {
  if (!customerId) return refuse('customer_missing')
  const subscription = await assertBillingSettled(client, tenantId, { moneyAllowed: false }).catch(error => {
    if (error instanceof BillingUnsettled) return refuse(error.code)
    throw error
  })
  if (!subscription || subscription.customer_id !== customerId) return refuse('subscription_missing')
  const deletion = await client.query('SELECT 1 FROM tenant_deletion_requests WHERE customer_id=$1 AND state=ANY($2::text[])', [customerId, OPEN_DELETION_STATES])
  if (deletion.rowCount) return refuse('deletion_open')
  const status = (await client.query('SELECT status FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]?.status
  if (status !== 'active') return refuse('tenant_not_active')
}

/**
 * Hands a workspace to this source: the Liwan subscription feeds the tenant from now on. One transaction: the stored
 * snapshot must exist, be unbound or bound to this tenant, and not be ended; from `billing` the zero-total checks pass and
 * billing's renewal is parked; the source switches (audited with actor and reason), the subscription is bound and
 * evaluated, and the pack credits held for its customer are credited. A tenant this source already feeds is only bound and evaluated again.
 */
export async function handOver(pool: Pool, input: { tenantId: string; subscriptionId: string; actor: string; reason: string }, ctx: BillingSourceContext): Promise<void> {
  const { tenantId, subscriptionId, actor, reason } = input
  await transaction(pool, async client => {
    // The first lock of this writer's order is the customer's subscription rows (the pack credits take them too).
    const customerRef: string | null = (await client.query('SELECT customer_ref FROM billing_source_subscriptions WHERE subscription_id=$1', [subscriptionId])).rows[0]?.customer_ref ?? null
    if (customerRef) await lockCandidates(client, customerRef)
    const snapshot = (await client.query('SELECT control_tenant_id,status FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [subscriptionId])).rows[0]
    if (!snapshot) return refuse('snapshot_missing')
    if (snapshot.control_tenant_id !== null && snapshot.control_tenant_id !== tenantId) return refuse('subscription_bound')
    if (snapshot.status === 'ended') return refuse('subscription_ended')
    // The customer row comes before the seam's release and state rows (the order of README section 7); the pack credits take it too, later in this transaction.
    const customerId = await customerOfTenant(client, tenantId)
    if (customerId) await client.query('SELECT 1 FROM customers WHERE id=$1 FOR UPDATE', [customerId])
    const source = await sourceOf(client, tenantId)
    if (!source) return refuse('tenant_unknown')
    if (source === 'billing') {
      await assertBillingMayHandOver(client, tenantId, customerId)
      await parkBillingSubscription(client, tenantId)
    }
    if (source !== 'billing_source') await switchSource(client, { tenantId, to: 'billing_source', actor, reason })
    await bindSubscription(client, { subscriptionId, tenantId })
    await evaluateSubscription(client, subscriptionId, ctx)
    // Packs paid before the workspace existed are held for this customer: the tenant they credit exists now.
    if (customerRef) await resolveHeldCredits(client, customerRef, ctx)
  })
}
