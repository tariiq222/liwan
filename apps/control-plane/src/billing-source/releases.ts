import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { deliveredEntitlement } from '../commercial/ai-ledger.js'
import { enqueueReleaseDelivery } from '../entitlements/delivery.js'
import { appliedRevision, bumpCoverageRevision, customerOfTenant, insertRelease, revokeUnapplied, type ReleaseEntitlement } from '../entitlements/store.js'
import type { Queryable } from './mapping.js'

const SOURCE = 'billing_source'

/** What a tenant's delivery jobs say about a new release: nothing in the way, a job running or queued, or a job needing the operator. */
export type DeliveryBlock = 'delivery_in_flight' | 'delivery_failed'

/**
 * Ends the `queued` reconfigure jobs of these releases as `failed`. A job another transaction holds is skipped: the engine
 * refuses it (its release is revoked) and the next call closes it.
 */
async function failQueuedJobs(client: Queryable, tenantId: string, releaseIds: readonly string[]): Promise<void> {
  if (!releaseIds.length) return
  await client.query(`UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id IN (
    SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND state='queued' AND payload->>'operation'='reconfigure'
      AND payload->'authority'->>'order_id'=ANY($2::text[]) FOR UPDATE SKIP LOCKED)`, [tenantId, releaseIds])
}

/** Revokes this source's unapplied releases of the tenant and ends their queued jobs. */
export async function retireUnapplied(client: Queryable, tenantId: string): Promise<void> {
  await failQueuedJobs(client, tenantId, await revokeUnapplied(client, tenantId, SOURCE))
}

/** The state of the newest reconfigure job (not an AI push) that delivers this release, or undefined when it has none. */
export async function deliveryJobState(client: Queryable, tenantId: string, releaseId: string): Promise<string | undefined> {
  return (await client.query(`SELECT state FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'
    AND COALESCE(payload#>>'{authority,ai_push}','false')='false' AND payload->'authority'->>'order_id'=$2
    ORDER BY created_at DESC,id DESC LIMIT 1`, [tenantId, releaseId])).rows[0]?.state
}

/** How many releases of this source were authored since the tenant's applied release and are still unapplied: the retry count. */
export async function unappliedReleaseCount(client: Queryable, tenantId: string, appliedReleaseId: string | null): Promise<number> {
  return Number((await client.query(`SELECT count(*) AS n FROM entitlement_releases WHERE control_tenant_id=$1 AND source=$2 AND applied_at IS NULL
    AND created_at > COALESCE((SELECT created_at FROM entitlement_releases WHERE id=$3),'-infinity'::timestamptz)`, [tenantId, SOURCE, appliedReleaseId])).rows[0].n)
}

/**
 * Closes the queued jobs of this source's revoked, unapplied releases, then reports what still stands in the way of a new
 * delivery: a non-AI reconfigure job that runs, or one that needs the operator. The tenant accepts one release at a time.
 */
export async function closeRefusedJobs(client: Queryable, tenantId: string): Promise<DeliveryBlock | null> {
  await client.query(`UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id IN (
    SELECT j.id FROM shared_jobs j JOIN entitlement_releases r ON r.id::text=j.payload->'authority'->>'order_id' AND r.control_tenant_id=j.control_tenant_id
    WHERE j.control_tenant_id=$1 AND j.state='queued' AND j.payload->>'operation'='reconfigure'
      AND COALESCE(j.payload#>>'{authority,ai_push}','false')='false'
      AND r.source=$2 AND r.applied_at IS NULL AND NOT r.authorized
    FOR UPDATE OF j SKIP LOCKED)`, [tenantId, SOURCE])
  const blocking = (await client.query(`SELECT state FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'
    AND COALESCE(payload#>>'{authority,ai_push}','false')='false' AND state IN ('running','needs_intervention')
    ORDER BY (state='running') DESC LIMIT 1`, [tenantId])).rows[0]?.state
  if (blocking === 'running') return 'delivery_in_flight'
  return blocking === 'needs_intervention' ? 'delivery_failed' : null
}

/**
 * Authors one release for the tenant and queues its delivery: the unapplied releases are revoked and their queued jobs
 * ended, a release is inserted with a fresh id and a fresh revision id (the job key is tenant plus target revision, so A to B
 * to A must deliver three times), the coverage fence advances, and the delivery job carries the live AI keys.
 */
export async function authorRelease(client: PoolClient, input: { tenantId: string; entitlement: ReleaseEntitlement; binding: Record<string, any> }): Promise<void> {
  const { tenantId, entitlement, binding } = input
  await retireUnapplied(client, tenantId)
  const releaseId = randomUUID()
  const revisionId = randomUUID()
  await insertRelease(client, { id: releaseId, tenantId, source: SOURCE, revisionId, entitlement })
  const coverageRevision = await bumpCoverageRevision(client, tenantId)
  const customer = await customerOfTenant(client, tenantId)
  await enqueueReleaseDelivery(client, {
    tenantId, releaseId, revisionId, previousRevisionId: await appliedRevision(client, tenantId),
    entitlement: customer ? await deliveredEntitlement(client, customer, entitlement) : entitlement, binding, coverageRevision,
  })
}
