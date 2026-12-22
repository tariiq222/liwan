import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { enqueueReconfigureJob } from '../shared/job-store.js'
import type { ReleaseEntitlement } from './store.js'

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
