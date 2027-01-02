import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import type { ReleaseSink } from '../entitlements/sinks.js'
import { assertNewestAuthorized, requeueUnstartedReleases } from '../entitlements/delivery.js'
import { markApplied, releaseOf } from '../entitlements/store.js'
import { foundedStageOf, foundingSkippedOf } from '../shared/onboarding.js'
import { reportFoundingSkipped } from './founding-state.js'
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
 * bound to has nothing that may release anything (`order_not_released`). A restore targets the applied release,
 * checked by assertReleaseAuthority, even when a newer release is pending.
 */
async function verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const bound = await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1', [job.controlTenantId])
  if (!bound.rowCount) throw Error('order_not_released')
  if (!job.restore) await assertNewestAuthorized(client, job, 'billing_source')
}

/**
 * The first delivery to a founded workspace: its administrator is invited, once, and the team hears what Odoo left out of it. A workspace the
 * team handed over has no founded onboarding, and its people already sign in, so nothing is queued.
 */
async function welcomeFounded(client: PoolClient, tenantId: string, subscriptionId: string): Promise<void> {
  if (!await foundedStageOf(client, tenantId)) return
  const first = await enqueueOutbox(client, { kind: 'invitation.issue', aggregate_id: tenantId, dedupe_key: 'first-activation', payload: { tenant_id: tenantId } })
  if (first) await reportFoundingSkipped(client, `subscription:${subscriptionId}:odoo`, await foundingSkippedOf(client, tenantId) ?? [])
}

/**
 * The tenant confirmed the release, in the caller's transaction: the subscription row first, then the release and the state
 * (`markApplied`), then the delivery written back to Liwan (`delivered`, with the workspace URL). The holds a delivery
 * explains are cleared when it was authored for the stored revision; after a change the hold stays for the next evaluation,
 * which is asked for either way. The issue of a failed delivery is left to that evaluation: the job can still stop after this.
 * A founded workspace then invites its administrator.
 */
export async function recordApplied(client: PoolClient, releaseId: string): Promise<void> {
  const release = await releaseOf(client, releaseId)
  if (!release) throw new Error('entitlement_release_missing')
  const row = (await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR UPDATE', [release.control_tenant_id])).rows[0]
  await markApplied(client, releaseId)
  if (!row) return
  const subscriptionId = String(row.subscription_id)
  const binding = (await client.query('SELECT host FROM shared_registry_bindings WHERE control_tenant_id=$1', [release.control_tenant_id])).rows[0]
  await reportDelivery(client, { subscriptionId, state: 'delivered', ...(binding ? { workspaceUrl: `https://${binding.host}` } : {}) })
  await client.query(`UPDATE billing_source_subscriptions SET hold=NULL,held_since=NULL WHERE subscription_id=$1 AND hold IN ('delivery_in_flight','delivery_failed')
    AND delivery_attempts_key LIKE revision::text||':%:'||$2::text`, [subscriptionId, release.entitlement.digest])
  await client.query(`UPDATE billing_source_subscriptions SET delivery_attempts=0,delivery_attempts_key=NULL,evaluated_at=NULL WHERE subscription_id=$1`, [subscriptionId])
  await welcomeFounded(client, release.control_tenant_id, subscriptionId)
}

/** The engine's receipt of a delivery, in a transaction of its own. */
async function applied(pool: Pool, input: { releaseId: string }): Promise<void> {
  await transaction(pool, client => recordApplied(client, input.releaseId))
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
