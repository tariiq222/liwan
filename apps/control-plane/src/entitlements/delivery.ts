import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { enqueueReconfigureJob } from '../shared/job-store.js'
import type { ReleaseEntitlement, ReleaseSource } from './store.js'

type Queryable = Pick<PoolClient, 'query'>
/** What a re-delivery of the tenant's applied revision needs: the revision and its entitlement, the registry binding and its release. */
export type DeliveryTarget = {
  tenantId: string; appliedRevisionId: string; entitlement: ReleaseEntitlement
  binding: Record<string, any> | undefined; releaseId: string
}

/**
 * The delivery target of the tenant's applied revision, or null before its first delivery. The release is the newest
 * applied release of that revision (a renewal that kept the revision included): a re-delivery is authorised by what the
 * tenant runs, so nothing pending may affect it.
 */
export async function deliveryTarget(client: Queryable, tenantId: string): Promise<DeliveryTarget | null> {
  const applied = (await client.query(`SELECT r.id,r.revision_id,r.entitlement FROM entitlement_state s
    JOIN entitlement_releases a ON a.id=s.applied_release_id
    JOIN LATERAL (SELECT * FROM entitlement_releases l WHERE l.control_tenant_id=s.control_tenant_id AND l.revision_id=a.revision_id
      AND l.applied_at IS NOT NULL ORDER BY l.created_at DESC,l.id DESC LIMIT 1) r ON true
    WHERE s.control_tenant_id=$1`, [tenantId])).rows[0]
  if (!applied) return null
  const binding = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true', [tenantId])).rows[0]
  return { tenantId, appliedRevisionId: applied.revision_id, entitlement: applied.entitlement, binding, releaseId: applied.id }
}

/**
 * Re-delivers the applied revision. `aiPush` marks a job that changes only the derived AI keys. Callers pass the live
 * entitlement (with its AI keys). `unique` gives the job a business key of its own: a ledger state can recur (5, 10, 5),
 * so it must never be swallowed as a replay of an earlier, already verified push.
 */
export async function enqueueDelivery(client: PoolClient, target: DeliveryTarget & { binding: Record<string, any> },
  entitlement: { modules: unknown; features: Record<string, unknown>; digest: string; compiler_version: unknown },
  expiry: Pick<SharedReconfigureJob['authority'], 'commercial_valid_until' | 'commercial_valid_until_revision' |
    'trial_ends_at' | 'post_trial_features' | 'post_trial_modules' | 'post_trial_digest'> | null,
  unique: boolean, aiPush = false, origin?: SharedReconfigureJob['origin']) {
  const { binding } = target
  const operation_id = randomUUID()
  await enqueueReconfigureJob(client, { schemaVersion: 1, operation: 'reconfigure', requestId: operation_id,
    controlTenantId: target.tenantId, ...(origin ? { origin } : {}), host: binding.host,
    binding: { tenantId: binding.tenant_id, database: binding.database_name, filestore: binding.filestore, registryRevision: Number(binding.registry_revision) },
    authority: { order_id: target.releaseId, operation_id, previous_revision_id: target.appliedRevisionId, target_revision_id: target.appliedRevisionId,
      entitlement,
      branches: { apply: [], archive: [] }, ...expiry, ...(aiPush ? { ai_push: true as const } : {}) } }, { unique })
}

/**
 * Queues the delivery of a new release (a revision the tenant does not run yet), where `enqueueDelivery` re-delivers the
 * applied one. The release, its revision and the entitlement the caller computed (live AI keys included) name what the
 * tenant must run; `previousRevisionId` is the revision it runs now (null before the first delivery). The tenant never
 * locks itself on a date: no trial end and no commercial expiry. A job is keyed on the tenant and the target revision,
 * so a release is queued once. `acceptApplicationExcess` lets a limit of an application land below what the tenant uses.
 */
export async function enqueueReleaseDelivery(client: PoolClient, input: { tenantId: string; releaseId: string; revisionId: string; previousRevisionId: string | null
  entitlement: ReleaseEntitlement; binding: Record<string, any>; coverageRevision: number; acceptApplicationExcess?: true }) {
  const { binding } = input
  const operation_id = randomUUID()
  return enqueueReconfigureJob(client, { schemaVersion: 1, operation: 'reconfigure', requestId: operation_id, controlTenantId: input.tenantId, host: binding.host,
    binding: { tenantId: binding.tenant_id, database: binding.database_name, filestore: binding.filestore, registryRevision: Number(binding.registry_revision) },
    authority: { order_id: input.releaseId, operation_id, previous_revision_id: input.previousRevisionId, target_revision_id: input.revisionId,
      entitlement: input.entitlement, branches: { apply: [], archive: [] }, trial_ends_at: null,
      commercial_valid_until: null, commercial_valid_until_revision: input.coverageRevision,
      ...(input.acceptApplicationExcess ? { accept_application_excess: true as const } : {}) } })
}

/**
 * The job must deliver the newest authorized release of its source. The tenant runs one revision at a time and refuses any
 * other predecessor (`stale_target`), so a superseded release is never delivered.
 */
export async function assertNewestAuthorized(client: Queryable, job: SharedReconfigureJob, source: ReleaseSource): Promise<void> {
  const newest = (await client.query(`SELECT id,revision_id FROM entitlement_releases WHERE control_tenant_id=$1 AND source=$2 AND authorized
    ORDER BY created_at DESC,id DESC LIMIT 1`, [job.controlTenantId, source])).rows[0]
  if (!newest || newest.id !== job.authority.order_id || newest.revision_id !== job.authority.target_revision_id) throw Error('stale_target')
}

/**
 * An expired claim can precede the transaction that records the start journal. Put that job back through normal dispatch,
 * for an authorized unapplied release of `source` (a job of a revoked release stays refused).
 */
export async function requeueUnstartedReleases(pool: Pool, source: ReleaseSource): Promise<void> {
  await pool.query(`UPDATE shared_jobs job SET state='queued'
    FROM entitlement_releases rel JOIN tenants tenant ON tenant.id=rel.control_tenant_id
    WHERE rel.id::text=job.payload#>>'{authority,order_id}' AND rel.control_tenant_id=job.control_tenant_id
    AND rel.source=$1 AND rel.authorized AND rel.applied_at IS NULL
    AND tenant.commercial_mode='saas' AND tenant.operations_enabled=true
    AND job.payload->>'operation'='reconfigure'
    AND job.state='needs_intervention' AND job.attempt_id IS NOT NULL AND job.journal IS NULL`, [source])
}
