import type { PoolClient } from 'pg'
import { AI_ENTITLEMENT_KEYS } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { releaseSink } from './providers.js'
import type { Release, ReleaseEntitlement } from './store.js'

type Snapshot = { modules: unknown; features: Record<string, unknown> }
const featuresWithoutAi = (features: Record<string, unknown>) => JSON.stringify(Object.entries(features).filter(([k]) => !AI_ENTITLEMENT_KEYS.includes(k)).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0))
/** The modules and every non-AI feature of the delivered entitlement equal the release's: only the AI keys may differ. */
const sameExceptAi = (release: Snapshot, delivered: Snapshot) =>
  JSON.stringify(release.modules) === JSON.stringify(delivered.modules) && featuresWithoutAi(release.features) === featuresWithoutAi(delivered.features)

/** The job's release, locked against a change of its authorization, with the tenant's applied revision and entitlement. */
type Authority = Release & { applied_revision_id: string | null; applied_entitlement: ReleaseEntitlement | null }
async function lockedRelease(client: PoolClient, job: SharedReconfigureJob): Promise<Authority | undefined> {
  const row = (await client.query(`SELECT r.*,a.revision_id AS applied_revision_id,a.entitlement AS applied_entitlement
    FROM entitlement_releases r JOIN entitlement_state s ON s.control_tenant_id=r.control_tenant_id
    LEFT JOIN entitlement_releases a ON a.id=s.applied_release_id
    WHERE r.id=$1 AND r.control_tenant_id=$2 FOR SHARE OF r,s`, [job.authority.order_id, job.controlTenantId])).rows[0]
  return row ? { ...row, seq: Number(row.seq) } : undefined
}

/** The entitlement of the revision the job targets, when the job's release or the applied release carries it. */
function targetEntitlement(row: Authority, target: string): ReleaseEntitlement | undefined {
  if (row.revision_id === target) return row.entitlement
  if (row.applied_revision_id === target) return row.applied_entitlement ?? undefined
  return undefined
}

/** Whether a newer authorized, unapplied release was built on the same applied revision: it supersedes this one. */
async function supersededPending(client: PoolClient, row: Authority): Promise<boolean> {
  return Boolean((await client.query(`SELECT 1 FROM entitlement_releases WHERE control_tenant_id=$1 AND seq>$2 AND authorized
    AND applied_at IS NULL AND base_revision_id IS NOT DISTINCT FROM $3`, [row.control_tenant_id, row.seq, row.applied_revision_id])).rowCount)
}

/**
 * The seam's target rule, for a source that keeps no pending change of its own. A restore, an applied release and a
 * release of the applied revision (a renewal reusing it) re-deliver the applied revision. Otherwise the release must be
 * the newest authorized, unapplied one built on the applied revision, or nothing is valid.
 */
async function authoritativeRevision(client: PoolClient, job: SharedReconfigureJob, row: Authority): Promise<string | null> {
  if (job.restore || row.applied_at || row.revision_id === row.applied_revision_id) return row.applied_revision_id
  const onApplied = (row.base_revision_id ?? null) === (row.applied_revision_id ?? null)
  if (row.authorized && onApplied && !(await supersededPending(client, row))) return row.revision_id
  return null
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
  if (row.applied_revision_id !== authority.target_revision_id || authority.previous_revision_id !== authority.target_revision_id) throw Error('stale_target')
  if (row.entitlement.digest !== authority.entitlement.digest) throw Error('observed_mismatch')
  if (!sameExceptAi(row.entitlement, authority.entitlement)) throw Error('ai_push_invalid')
  if (authority.trial_ends_at !== undefined || authority.post_trial_features || authority.post_trial_modules || authority.post_trial_digest || authority.excess_settle || authority.branches.apply.length || authority.branches.archive.length || authority.branches.restore?.length || Object.hasOwn(authority, 'commercial_valid_until') || Object.hasOwn(authority, 'commercial_valid_until_revision')) throw Error('ai_push_invalid')
}

/**
 * Whether the job's release may still be delivered, in the caller's transaction. The tenant binding and a restore's
 * approval are the caller's checks. Refusals, in this order: `order_not_released`, `stale_target`, `observed_mismatch`,
 * `recovery_predecessor_invalid`, `ai_push_invalid`. A source that tracks its own pending change proves the target itself
 * (`ReleaseSink.verifyTarget`); every other source gets the seam's target rule.
 */
export async function assertReleaseAuthority(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  if (job.authority.ai_push) return assertAiPushRelease(client, job)
  const target = job.authority.target_revision_id
  const row = await lockedRelease(client, job)
  // A restore repair whose only difference from the applied state is the AI keys is authorised by the applied revision
  // itself (its release may have been refunded since); every other delivery needs an authorized release.
  const applied = row && row.applied_revision_id === target ? targetEntitlement(row, target) : undefined
  const aiOnlyRestore = Boolean(job.restore && applied && applied.digest === job.authority.entitlement.digest && sameExceptAi(applied, job.authority.entitlement))
  if (!row || (!aiOnlyRestore && !row.authorized)) throw Error('order_not_released')
  const sink = releaseSink(row.source)
  if (sink.verifyTarget) await sink.verifyTarget(client, job)
  else if (await authoritativeRevision(client, job, row) !== target) throw Error('stale_target')
  if (targetEntitlement(row, target)?.digest !== job.authority.entitlement.digest) throw Error('observed_mismatch')
  if (job.authority.recoverable_predecessors) {
    if (!sink.verifyPredecessors) throw Error('recovery_predecessor_invalid')
    await sink.verifyPredecessors(client, job)
  }
}
