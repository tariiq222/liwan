import type { PoolClient } from 'pg'
import { AI_ENTITLEMENT_KEYS } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import { releaseSink } from './providers.js'
import { completeRequiredFeatures } from './required-features.js'
import type { Release, ReleaseEntitlement } from './store.js'

type Snapshot = { modules: unknown; features: Record<string, unknown> }
const featuresWithoutAi = (features: Record<string, unknown>) => JSON.stringify(Object.entries(features).filter(([k]) => !AI_ENTITLEMENT_KEYS.includes(k)).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0))
/** The modules and every non-AI feature of the delivered entitlement equal the release's: only the AI keys may differ. */
const sameExceptAi = (release: Snapshot, delivered: Snapshot) =>
  JSON.stringify(release.modules) === JSON.stringify(delivered.modules) && featuresWithoutAi(release.features) === featuresWithoutAi(delivered.features)

/** The job's release and the tenant's seam state, locked against a change of authorization, applied release and status. */
type Authority = Release & { status: string; tenant_source: string; applied_release_id: string | null; applied_revision_id: string | null; applied_entitlement: ReleaseEntitlement | null }

/**
 * Locks the job's release, then the tenant's state row. The source takes its own locks first (`ReleaseSink.lock`): its
 * writers lock their records before the seam's rows, so any other order here can deadlock with one of them. The release
 * is read unlocked only to learn its source, which never changes.
 */
async function lockedRelease(client: PoolClient, job: SharedReconfigureJob): Promise<Authority | undefined> {
  const known = (await client.query('SELECT source FROM entitlement_releases WHERE id=$1 AND control_tenant_id=$2', [job.authority.order_id, job.controlTenantId])).rows[0]
  if (!known) return undefined
  await releaseSink(known.source).lock(client, job)
  const release = (await client.query('SELECT * FROM entitlement_releases WHERE id=$1 AND control_tenant_id=$2 FOR SHARE', [job.authority.order_id, job.controlTenantId])).rows[0]
  const state = release && (await client.query(`SELECT s.status,s.source AS tenant_source,s.applied_release_id,a.revision_id AS applied_revision_id,a.entitlement AS applied_entitlement
    FROM entitlement_state s LEFT JOIN entitlement_releases a ON a.id=s.applied_release_id
    WHERE s.control_tenant_id=$1 FOR SHARE OF s`, [job.controlTenantId])).rows[0]
  return state ? { ...release, ...state } : undefined
}

/** The entitlement of the revision the job targets, when the job's release or the applied release carries it. */
function targetEntitlement(row: Authority, target: string): ReleaseEntitlement | undefined {
  if (row.revision_id === target) return row.entitlement
  if (row.applied_revision_id === target) return row.applied_entitlement ?? undefined
  return undefined
}

/**
 * An AI push changes nothing but the derived AI keys of the applied revision, so a release of that revision authorizes it
 * whatever became of its payment. Everything else the job could carry is refused, so the flag can never apply a revision.
 */
async function assertAiPushRelease(client: PoolClient, job: SharedReconfigureJob) {
  const { authority } = job
  if (job.restore || job.restoreId) throw Error('ai_push_invalid')
  const row = await lockedRelease(client, job)
  if (!row || row.revision_id !== row.applied_revision_id) throw Error('order_not_released')
  if (row.status === 'ended') throw Error('tenant_ended')
  if (row.applied_revision_id !== authority.target_revision_id || authority.previous_revision_id !== authority.target_revision_id) throw Error('stale_target')
  if (row.entitlement.digest !== authority.entitlement.digest) throw Error('observed_mismatch')
  if (!sameExceptAi(row.entitlement, authority.entitlement)) throw Error('ai_push_invalid')
  if (authority.trial_ends_at !== undefined || authority.post_trial_features || authority.post_trial_modules || authority.post_trial_digest || authority.excess_settle || authority.accept_application_excess || authority.branches.apply.length || authority.branches.archive.length || authority.branches.restore?.length || Object.hasOwn(authority, 'commercial_valid_until') || Object.hasOwn(authority, 'commercial_valid_until_revision')) throw Error('ai_push_invalid')
}

/**
 * A restore repair of the applied revision whose map differs from it only in what every delivery adds: the AI keys and the
 * features the latest release requires. Both maps are completed, because the job is checked before and after its completion.
 */
async function isDerivedOnlyRestore(client: PoolClient, job: SharedReconfigureJob, applied: ReleaseEntitlement | undefined): Promise<boolean> {
  const delivered = job.authority.entitlement
  if (!job.restore || !applied || applied.digest !== delivered.digest) return false
  const applications = (await latestPublishedRelease(client))?.applications ?? []
  const completed = (entitlement: Snapshot) => ({ modules: entitlement.modules, features: completeRequiredFeatures(entitlement.features, applications) })
  return sameExceptAi(completed(applied), completed(delivered))
}

/**
 * Whether the job's release may still be delivered, in the caller's transaction. The tenant binding and a restore's
 * approval are the caller's checks. Refusals, in this order: `order_not_released`, `tenant_ended` (any delivery but a
 * restore, to a tenant whose service ended), `stale_target`, `observed_mismatch`, `recovery_predecessor_invalid`,
 * `ai_push_invalid`. The release must come from the source that feeds the tenant, a restore included (`order_not_released`),
 * and that source proves the target with its own record of the pending change (`ReleaseSink.verifyTarget`).
 */
export async function assertReleaseAuthority(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  if (job.authority.ai_push) return assertAiPushRelease(client, job)
  const target = job.authority.target_revision_id
  const row = await lockedRelease(client, job)
  // A restore repair that delivers the applied state (`isDerivedOnlyRestore`) is authorised by the applied revision itself
  // (its release may have been refunded since); every other delivery needs an authorized release.
  const applied = row && row.applied_revision_id === target ? targetEntitlement(row, target) : undefined
  if (row && row.source !== row.tenant_source) throw Error('order_not_released')
  if (!row || (!row.authorized && !await isDerivedOnlyRestore(client, job, applied))) throw Error('order_not_released')
  if (row.status === 'ended' && !job.restore) throw Error('tenant_ended')
  const sink = releaseSink(row.source)
  if (job.restore && row.source !== 'billing') {
    // A pending release never replaces the applied source authority of an isolated restore.
    if (row.id !== row.applied_release_id || !row.applied_at || row.applied_revision_id !== target) throw Error('stale_target')
  }
  await sink.verifyTarget(client, job)
  if (targetEntitlement(row, target)?.digest !== job.authority.entitlement.digest) throw Error('observed_mismatch')
  if (job.authority.recoverable_predecessors) {
    if (!sink.verifyPredecessors) throw Error('recovery_predecessor_invalid')
    await sink.verifyPredecessors(client, job)
  }
}
