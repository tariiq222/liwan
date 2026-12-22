import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import type { ReleaseSink } from '../entitlements/sinks.js'
import { appliedRevision, markApplied, releaseOf } from '../entitlements/store.js'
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
 * The job must deliver the newest authorized release of this source; a restore re-delivers the applied revision. The
 * tenant runs one revision at a time and refuses any other predecessor (`stale_target`), so a superseded release must
 * never be delivered. A tenant no subscription is bound to has nothing that may release anything (`order_not_released`).
 */
async function verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const bound = await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1', [job.controlTenantId])
  if (!bound.rowCount) throw Error('order_not_released')
  const target = job.authority.target_revision_id
  if (job.restore) {
    if (await appliedRevision(client, job.controlTenantId) !== target) throw Error('stale_target')
    return
  }
  const newest = (await client.query(`SELECT id,revision_id FROM entitlement_releases WHERE control_tenant_id=$1 AND source='billing_source' AND authorized
    ORDER BY created_at DESC,id DESC LIMIT 1`, [job.controlTenantId])).rows[0]
  if (!newest || newest.id !== job.authority.order_id || newest.revision_id !== target) throw Error('stale_target')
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
    await client.query(`UPDATE billing_source_subscriptions SET hold=NULL,held_since=NULL WHERE subscription_id=$1 AND hold IN ('delivery_in_flight','delivery_failed')`, [subscriptionId])
  })
}

/**
 * An expired claim can precede the transaction that records the start journal. Put that job back through normal
 * dispatch, for an authorized unapplied release of this source (a job of a revoked release stays refused).
 */
async function requeueUnstarted(pool: Pool): Promise<void> {
  await pool.query(`UPDATE shared_jobs job SET state='queued'
    FROM entitlement_releases rel JOIN tenants tenant ON tenant.id=rel.control_tenant_id
    WHERE rel.id::text=job.payload#>>'{authority,order_id}' AND rel.control_tenant_id=job.control_tenant_id
    AND rel.source='billing_source' AND rel.authorized AND rel.applied_at IS NULL
    AND tenant.commercial_mode='saas' AND tenant.operations_enabled=true
    AND job.payload->>'operation'='reconfigure'
    AND job.state='needs_intervention' AND job.attempt_id IS NOT NULL AND job.journal IS NULL`)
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
  requeueUnstarted,
}
