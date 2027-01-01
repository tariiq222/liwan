import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { AI_ENTITLEMENT_KEYS } from '@liwan/commercial-contracts'
import { sharedReconfigureJobSchema, type SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { actorLabel } from '../admin-auth/grants.js'
import { pushAiIfStale } from '../commercial/ai-ledger.js'
import { QUERY_LIMIT_MS, transaction } from '../db.js'
import { appliedRevision, customerOfTenant } from '../entitlements/store.js'
import { EFFECT_KILL_GRACE_MS } from '../shared/effect-channel.js'
import { reconfigureJobIdentity } from '../shared/job-store.js'
import type { RegistryActor } from '../shared/registry-store.js'
import type { ObserveRunner } from '../shared/subscription-reconcile.js'
import { closeForFreshRelease } from './delivery-recovery.js'
import { recordApplied } from './release-sink.js'

// An operator settles a delivery of this source that stopped in `needs_intervention` (README section 6): the tenant is read, never written, and
// what it runs decides. The mechanism around it (the request, its replay and its outcome) is `shared/job-recovery.ts`.

const SOURCE = 'billing_source'
/** How long the host's side of a stopped attempt can outlive the row that says it ended: the query that let it go on, then the effect's own stop. */
export const DELIVERY_EFFECT_OVER_SECONDS = Math.ceil((QUERY_LIMIT_MS + EFFECT_KILL_GRACE_MS) / 1000)
/** The audit rows that end an attempt: the engine quarantined the job itself, or its lease ran out. */
const ATTEMPT_ENDED = ['operation.tenant.entitle.needs_intervention', 'shared_job.lease_expired']
/** Base features the tenant no longer stores: its effect drops them from the map it is sent (`RETIRED_BASE_FEATURES`, tools/shared_saas_lifecycle/subscription_effect.py). */
export const RETIRED_BASE_FEATURES = ['documents.enabled', 'operations.enabled']
/** What an observation is not compared on: the live AI values belong to the ledger and not to the revision. */
const NOT_COMPARED: ReadonlySet<string> = new Set([...AI_ENTITLEMENT_KEYS, ...RETIRED_BASE_FEATURES])

export type SettlementOutcome = 'verified' | 'not_applied' | 'still_needs_intervention'
type Observation = Awaited<ReturnType<ObserveRunner>>
type JobRow = { id: string; control_tenant_id: string; state: string; payload: unknown; payload_digest: string; attempt_id: string | null; fence: string; journal: { stage?: string } | null }
/** A stopped delivery that may be settled. `applied`: its release is recorded as applied already, only the job is open. */
export type StoppedDelivery = { row: JobRow; job: SharedReconfigureJob; applied: boolean }
/** The receipt of a settled job: what the tenant was seen to run. The attempt's own receipt never arrived, so nothing of it is claimed. */
type SettlementReceipt = {
  settled: true; order_id: string; database: string; target_revision_id: string; observed_entitlement_digest: string; observed_at: string
}

const lockJob = async (client: PoolClient, jobId: string): Promise<JobRow | undefined> =>
  (await client.query('SELECT id,control_tenant_id,state,payload,payload_digest,attempt_id,fence,journal FROM shared_jobs WHERE id=$1 FOR UPDATE', [jobId])).rows[0]

/** Everything an attempt changes on its job: another attempt, or the same one still moving, shows here. */
const attemptOf = (row: JobRow | undefined) => JSON.stringify(row && [row.state, row.attempt_id, row.fence, row.journal])

/**
 * Whether an effect may still be writing in the tenant: the attempt did not record its own end (the scheduler resumes a `started` one), it
 * ended too recently or nothing says when, or another job of the tenant runs. An on-demand backup writes nothing there.
 */
async function effectMayRun(client: PoolClient, row: JobRow): Promise<boolean> {
  if (row.journal && row.journal.stage !== 'needs_intervention') return true
  const { over, other } = (await client.query(`SELECT COALESCE((SELECT max(created_at) FROM audit_events WHERE subject=$1::uuid::text AND action=ANY($2::text[]))
      <= clock_timestamp()-make_interval(secs => $3),false) AS over,
    EXISTS (SELECT 1 FROM shared_jobs WHERE control_tenant_id=$4 AND id<>$1::uuid AND state='running' AND payload->>'operation' IS DISTINCT FROM 'capture') AS other`,
  [row.id, ATTEMPT_ENDED, DELIVERY_EFFECT_OVER_SECONDS, row.control_tenant_id])).rows[0]
  return !over || other
}

/**
 * Locks a stopped delivery of this source and says whether it may be settled now, or why not. The rows are locked in the engine's order: the
 * job, the subscription, the release, the state, the binding. The tenant-jobs lock is not taken: an evaluation waits for it while it holds the subscription.
 */
export async function lockStoppedDelivery(client: PoolClient, jobId: string): Promise<StoppedDelivery | { refused: string }> {
  const notRecoverable = { refused: 'shared_job_not_recoverable' }, corrupt = { refused: 'shared_job_identity_corrupt' }
  const row = await lockJob(client, jobId)
  if (row?.state !== 'needs_intervention') return notRecoverable
  const tenantId = row.control_tenant_id
  // A release's source never changes, so it is read before the rows are locked in their order.
  const owned = (await client.query(`SELECT r.id FROM shared_jobs j JOIN entitlement_releases r ON r.id::text=j.payload#>>'{authority,order_id}' AND r.control_tenant_id=j.control_tenant_id
    WHERE j.id=$1 AND j.payload->>'operation'='reconfigure' AND r.source=$2`, [jobId, SOURCE])).rows[0]
  if (!owned) return notRecoverable
  const parsed = sharedReconfigureJobSchema.safeParse(row.payload)
  if (!parsed.success) return corrupt
  const job = parsed.data, { authority } = job
  if (job.restore || authority.ai_push) return notRecoverable
  if (job.controlTenantId !== tenantId || row.payload_digest !== reconfigureJobIdentity(job).digest) return corrupt
  const bound = await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])
  const release = (await client.query('SELECT id,revision_id,entitlement,applied_at FROM entitlement_releases WHERE id=$1 FOR UPDATE', [owned.id])).rows[0]
  const state = (await client.query('SELECT source,status,applied_release_id FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])).rows[0]
  if (!bound.rowCount || state?.source !== SOURCE) return notRecoverable
  if (release.revision_id !== authority.target_revision_id || release.entitlement.digest !== authority.entitlement.digest) return corrupt
  if (state.status === 'ended') return { refused: 'tenant_ended' }
  if (await effectMayRun(client, row)) return { refused: 'shared_effect_may_still_run' }
  const binding = (await client.query('SELECT tenant_id,database_name,filestore FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled AND NOT retired FOR SHARE', [tenantId])).rows[0]
  if (!binding || binding.tenant_id !== job.binding.tenantId || binding.database_name !== job.binding.database || binding.filestore !== job.binding.filestore) return { refused: 'tenant_binding_mismatch' }
  const applied = release.applied_at !== null
  const baseStands = applied ? state.applied_release_id === release.id : await appliedRevision(client, tenantId) === authority.previous_revision_id
  return baseStands ? { row, job, applied } : { refused: 'stale_target' }
}

type Authority = SharedReconfigureJob['authority']

/** A delivery of this source changes no branch, sets no trial and settles no excess (`enqueueReleaseDelivery`). One that did would need more proof than `runsTarget` asks for. */
const carriesRevisionOnly = ({ trial_ends_at, excess_settle, branches }: Authority) =>
  !trial_ends_at && !excess_settle && !branches.apply.length && !branches.archive.length && !branches.restore?.length

/** The effect sends no expiry to a tenant that cannot store one, when the job sets no date; any other tenant must hold the job's date and its revision. */
function expiryMatches(authority: Authority, observed: Observation): boolean {
  if (observed.commercial_expiry_supported === false) return authority.commercial_valid_until === null
  return observed.commercial_valid_until === authority.commercial_valid_until && observed.commercial_valid_until_revision === authority.commercial_valid_until_revision
}

/**
 * The tenant runs the whole target, by the rules of the effect's own `verify` (subscription_effect.py): its revision and digest, no trial left
 * over, the expiry, every module and every feature the job carries. A value the observation lacks proves nothing.
 */
function runsTarget({ authority }: SharedReconfigureJob, observed: Observation): boolean {
  const { entitlement } = authority, { features, modules } = observed
  return carriesRevisionOnly(authority) && observed.commercial_revision_id === authority.target_revision_id && observed.commercial_digest === entitlement.digest
    && (observed.trial_ends_at ?? null) === null && expiryMatches(authority, observed)
    && modules !== undefined && entitlement.modules.every(name => modules.includes(name))
    && features !== undefined && Object.entries(entitlement.features).every(([key, value]) => NOT_COMPARED.has(key) || (Object.hasOwn(features, key) && features[key] === value))
}

/** What the tenant's own answer makes of the delivery. The revision before is known by its id alone, as the effect itself knows it. */
export function settlementOf({ job, applied }: Pick<StoppedDelivery, 'job' | 'applied'>, observed: Observation): SettlementOutcome {
  if (runsTarget(job, observed)) return 'verified'
  return !applied && observed.commercial_revision_id === job.authority.previous_revision_id ? 'not_applied' : 'still_needs_intervention'
}

/** Closes the job as delivered. One statement: a verified row is immutable. */
async function verifyJob(client: PoolClient, { row, job }: StoppedDelivery, observed: Observation, observedAt: string): Promise<void> {
  const { order_id, operation_id, target_revision_id } = job.authority
  await recordApplied(client, order_id)
  const receipt: SettlementReceipt = { settled: true, order_id, database: job.binding.database, target_revision_id, observed_entitlement_digest: observed.commercial_digest!, observed_at: observedAt }
  await client.query("UPDATE shared_jobs SET state='verified',receipt=$2,lease_until=NULL,journal=$3 WHERE id=$1", [row.id, receipt, { stage: 'verified', operation_id }])
}

async function auditObservation(client: PoolClient, { row, job }: StoppedDelivery, observed: Observation, by: { actor: RegistryActor; reason: string }): Promise<void> {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)', [randomUUID(), actorLabel(by.actor), 'shared_job.recovery_observed', row.id, by.reason, {
    attempt_id: row.attempt_id, fence: Number(row.fence), previous_revision_id: job.authority.previous_revision_id, target_revision_id: job.authority.target_revision_id,
    observed_revision_id: observed.commercial_revision_id, observed_digest: observed.commercial_digest,
  }])
}

/**
 * Settles one stopped delivery by what its tenant runs. Nothing is locked while the tenant is read; the job is then locked again and must be
 * exactly as it was (`shared_lease_lost`), under the same conditions. The release, the job, the audit and the caller's own record (`onSettled`)
 * commit together. `authorize` is the caller's check of its actor, made in both transactions. Any refusal throws its code and leaves no write.
 */
export async function settleDelivery(pool: Pool, jobId: string, deps: {
  observe?: ObserveRunner; actor: RegistryActor; reason: string
  authorize(client: PoolClient, tenantId: string): Promise<void>; onSettled(client: PoolClient, outcome: 'verified' | 'not_applied'): Promise<void>
}): Promise<SettlementOutcome> {
  const { observe } = deps
  if (!observe) throw new Error('shared_adapter_unavailable')
  const lock = async (client: PoolClient, before?: StoppedDelivery) => {
    const row = await lockJob(client, jobId)
    if (!row) throw new Error('shared_job_not_recoverable')
    await deps.authorize(client, row.control_tenant_id)
    if (before && attemptOf(row) !== attemptOf(before.row)) throw new Error('shared_lease_lost')
    const delivery = await lockStoppedDelivery(client, jobId)
    if ('refused' in delivery) throw new Error(delivery.refused)
    return delivery
  }
  const before = await transaction(pool, client => lock(client))
  const observed = await observe({ tenant_id: before.row.control_tenant_id, database: before.job.binding.database, quiet: true })
  const observedAt = new Date().toISOString()
  return transaction(pool, async client => {
    const delivery = await lock(client, before), outcome = settlementOf(delivery, observed)
    await auditObservation(client, delivery, observed, deps)
    if (outcome === 'still_needs_intervention') return outcome
    if (outcome === 'verified') await verifyJob(client, delivery, observed, observedAt)
    else await closeForFreshRelease(client, delivery.row)
    await deps.onSettled(client, outcome)
    // Last, as an evaluation does it: this takes the tenant-jobs lock. The tenant may hold older AI values than the ledger's.
    const customer = outcome === 'verified' ? await customerOfTenant(client, before.row.control_tenant_id) : undefined
    if (customer) await pushAiIfStale(client, customer, observed.features ?? {})
    return outcome
  })
}
