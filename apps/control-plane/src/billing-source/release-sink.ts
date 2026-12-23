import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import type { ReleaseSink } from '../entitlements/sinks.js'
import { assertNewestAuthorized, requeueUnstartedReleases } from '../entitlements/delivery.js'
import { markApplied, releaseOf } from '../entitlements/store.js'
import { resolveIssue } from './issues.js'
import { reportDelivery } from './writeback.js'

/**
 * Takes the source's own row before the seam's rows (the engine's lock order): this source's writers lock their
 * subscription row first and the release and the state after it.
 */
async function lock(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR SHARE', [job.controlTenantId])
}

/**
 * The job must deliver the newest authorized release of this source (`assertNewestAuthorized`). A tenant no subscription is
 * bound to has nothing that may release anything (`order_not_released`).
 */
async function verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const bound = await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1', [job.controlTenantId])
  if (!bound.rowCount) throw Error('order_not_released')
  await assertNewestAuthorized(client, job, 'billing_source')
}

/**
 * The tenant confirmed the release: in one transaction, the subscription row first, then the release and the state
 * (`markApplied`), then the delivery written back to Liwan (`delivered`, with the workspace URL) and the holds a delivery
 * explains are cleared.
 */
async function applied(pool: Pool, input: { releaseId: string }): Promise<void> {
  await transaction(pool, async client => {
    const release = await releaseOf(client, input.releaseId)
    if (!release) throw new Error('entitlement_release_missing')
    const row = (await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR UPDATE', [release.control_tenant_id])).rows[0]
    await markApplied(client, input.releaseId)
    if (!row) return
    const subscriptionId = String(row.subscription_id)
    const binding = (await client.query('SELECT host FROM shared_registry_bindings WHERE control_tenant_id=$1', [release.control_tenant_id])).rows[0]
    await reportDelivery(client, { subscriptionId, state: 'delivered', ...(binding ? { workspaceUrl: `https://${binding.host}` } : {}) })
    await resolveIssue(client, 'delivery_failed', `subscription:${subscriptionId}`)
    await client.query(`UPDATE billing_source_subscriptions SET delivery_attempts=0,delivery_attempts_key=NULL WHERE subscription_id=$1`, [subscriptionId])
    await client.query(`UPDATE billing_source_subscriptions SET hold=NULL,held_since=NULL WHERE subscription_id=$1 AND hold IN ('delivery_in_flight','delivery_failed')`, [subscriptionId])
  })
}

/**
 * This source's bookkeeping for a release it issued. A failed or abandoned delivery records nothing here: the job row
 * and its journal are the record, and `recoverDeliveries` reads them. This source issues no recoverable predecessors.
 */
export const billingSourceReleaseSink: ReleaseSink = {
  async started() {},
  applied,
  async failed() {},
  async retryAbandoned() {},
  async retryQueued() {},
  lock,
  verifyTarget,
  requeueUnstarted: pool => requeueUnstartedReleases(pool, 'billing_source'),
}
