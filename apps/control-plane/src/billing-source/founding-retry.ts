import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { sharedJournalSchema, sharedObservationSchema } from '@liwan/commercial-contracts/shared'
import type { Config } from '../config.js'
import { isTransientDatabaseError, transaction } from '../db.js'
import { isTenantRetiring } from '../commercial/tenant-deletion-read.js'
import { provisioningActor } from '../shared/commercial-enrollment-authority.js'
import { foundingDigest } from '../shared/founding-payload.js'
import { requireJobRequestAuthority } from '../shared/job-store.js'
import { requestSharedJobRecovery } from '../shared/job-recovery.js'
import type { SharedFencedAdapter } from '../shared/job-worker.js'
import { requireOnboardingAuthority, resolveProvisionTarget } from '../shared/onboarding.js'
import { bindJob, businessKey, payloadDigest, reconcileSharedJob } from '../shared/provisioning.js'
import type { RegistryActor } from '../shared/registry-store.js'
import { FOUNDING_RETRY_CLOCK_SKEW_MS, FOUNDING_RETRY_READ_MAX_AGE_MS, SourceError, type FoundingRetryEligibility, type SourceClient } from './client.js'
import { foundingDrift, foundingEnabled, isFoundingPaused } from './founding-state.js'
import { waitForPendingDelivery } from './writeback.js'
import { assertFoundingExecutionRetryAllowed, markFoundingExecutionClosing, readFoundingExecution } from './founding-execution.js'

type Reader = Pick<SourceClient, 'getFoundingRetryEligibility'>
type JobRow = Record<string, any>
type RetryRow = { job_id: string; request_id: string; subscription_id: string; source_revision: string; queued_fence: string; retry_before: Date | null; issuer: string; actor_uid: string; state: string; operator: string; reason: string }
export type FoundingRetryProof = { marker: RetryRow; decision: FoundingRetryEligibility }
export type FoundingRetryGeneration = { requestId: string; queuedFence: number }
type Request = { subscriptionId: string; actor: RegistryActor; operator: string; reason: string; dryRun: boolean }
export class FoundingRetryRefused extends Error {}
const refuse = (code: string): never => { throw new FoundingRetryRefused(`founding_retry_${code}`) }

async function inspect(client: PoolClient, subscriptionId: string, actor: RegistryActor, config?: Config) {
  const subscription = (await client.query('SELECT * FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [subscriptionId])).rows[0]
  if (!subscription?.control_tenant_id) return refuse('subscription_unbound')
  if (!['founding', 'active'].includes(subscription.status) || subscription.pull_seen_revision < subscription.revision || subscription.pull_seen_revision === null) return refuse('source_changed')
  if (subscription.snapshot.delivery_state === 'delivered') return refuse('already_delivered')
  const tenantId = subscription.control_tenant_id as string
  const original = (await client.query('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1', [tenantId])).rows[0]
  if (!original) return refuse('onboarding_unavailable')
  // The service authority pins subscription, customer and entitlement state in the same order as source writers.
  if (config) await requireOnboardingAuthority(client, provisioningActor(config, original))
  await requireJobRequestAuthority(client, tenantId, actor)
  const state = (await client.query('SELECT source,applied_release_id FROM entitlement_state WHERE control_tenant_id=$1 FOR SHARE', [tenantId])).rows[0]
  if (state?.source !== 'billing_source') return refuse('source_changed')
  if (state.applied_release_id) return refuse('already_delivered')
  if (await isTenantRetiring(client, tenantId)) return refuse('tenant_retiring')
  const onboarding = (await client.query('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1 FOR SHARE', [tenantId])).rows[0]
  if (!onboarding?.job_id || !onboarding.founding || onboarding.stage === 'active') return refuse('onboarding_unavailable')
  const row = (await client.query('SELECT * FROM shared_jobs WHERE id=$1 AND control_tenant_id=$2 FOR UPDATE', [onboarding.job_id, tenantId])).rows[0]
  if (!row) return refuse('job_unavailable')
  let job: ReturnType<typeof bindJob>, rawFoundingDigest: string
  try { job = bindJob(row.payload); rawFoundingDigest = foundingDigest(onboarding.founding) }
  catch { throw new Error('shared_job_identity_corrupt') }
  if (job.operation !== 'provision' || job.requestId !== onboarding.request_id || job.requestId !== tenantId
    || row.issuer !== onboarding.issuer || Number(row.actor_uid) !== Number(onboarding.actor_uid)
    || row.business_key !== businessKey(job) || row.payload_digest !== payloadDigest(job)
    || onboarding.job_digest !== row.payload_digest || job.foundingSha256 !== onboarding.founding_sha256
    || rawFoundingDigest !== onboarding.founding_sha256) throw new Error('shared_job_identity_corrupt')
  if ((await foundingDrift(client, tenantId, subscription.snapshot)).length) return refuse('source_changed')
  const target = await resolveProvisionTarget(client, tenantId, job)
  reconcileSharedJob(job, target, row.journal, { state: 'unknown' })
  if ((await client.query('SELECT enabled FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows[0]?.enabled) return refuse('already_delivered')
  return { subscription, onboarding, row, job }
}

function matchingDecision(decision: FoundingRetryEligibility, subscriptionId: string, revision: number, now: Date) {
  if (!decision.allowed) return refuse(`source_refused:${decision.reason}`)
  if (String(decision.subscription_id) !== subscriptionId || decision.revision !== revision) return refuse('source_changed')
  const checked = Date.parse(decision.checked_at), deadline = Date.parse(decision.retry_before)
  if (!Number.isFinite(checked) || now.getTime() - checked > FOUNDING_RETRY_READ_MAX_AGE_MS || checked - now.getTime() > FOUNDING_RETRY_CLOCK_SKEW_MS) return refuse('source_changed')
  if (!Number.isFinite(deadline) || deadline <= Math.max(now.getTime(), checked)) return refuse('deadline_expired')
}

async function requireUnstarted(client: PoolClient, row: JobRow) {
  const history = (await client.query(`SELECT count(*) FILTER (WHERE stage='started')::int AS started,max(sequence)::float8 AS sequence
    FROM shared_job_events WHERE job_id=$1`, [row.id])).rows[0]
  if (history.started) return refuse('effect_started')
  if (row.receipt) return refuse('already_delivered')
  if (row.journal === null) {
    if (history.sequence !== null) throw new Error('shared_job_identity_corrupt')
    return
  }
  const journal = sharedJournalSchema.parse(row.journal)
  if (!['prepared', 'needs_intervention'].includes(journal.stage)) return refuse('effect_started')
  if (journal.attemptId !== row.attempt_id || journal.sequence !== history.sequence) throw new Error('shared_job_identity_corrupt')
}

const unchanged = (before: JobRow, after: JobRow) => before.id === after.id && before.state === after.state
  && before.attempt_id === after.attempt_id && String(before.fence) === String(after.fence)
  && before.payload_digest === after.payload_digest && JSON.stringify(before.payload) === JSON.stringify(after.payload)
  && JSON.stringify(before.journal) === JSON.stringify(after.journal)

/** The admin records intent only. The private source key and physical adapter remain with the shared worker. */
export async function requestFoundingRetry(pool: Pool, config: Config, input: Request) {
  z.string().regex(/^[1-9][0-9]{0,17}$/).parse(input.subscriptionId)
  z.string().trim().min(3).max(1000).parse(input.reason)
  z.string().regex(/^cli:[A-Za-z0-9._@-]{1,64}$/).parse(input.operator)
  const result = transaction(pool, async client => {
    const current = await inspect(client, input.subscriptionId, input.actor, config)
    await assertFoundingExecutionRetryAllowed(client,current.row.id)
    const old = (await client.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1 FOR UPDATE', [current.row.id])).rows[0]
    if (['pending','checking'].includes(old?.state) || (old?.state === 'approved' && current.row.state === 'queued')) {
      return { state: old.state as 'pending' | 'checking' | 'approved', job_id: current.row.id as string, request_id: old.request_id as string, replay: true }
    }
    if (current.row.state !== 'needs_intervention') return refuse('job_not_retryable')
    const requestId = randomUUID(), fence = Number(current.row.fence)
    if (!Number.isSafeInteger(fence) || fence < 0 || fence >= Number.MAX_SAFE_INTEGER) throw new Error('shared_fence_invalid')
    if (!input.dryRun) {
      await client.query(`INSERT INTO billing_source_founding_retries(job_id,request_id,subscription_id,source_revision,queued_fence,issuer,actor_uid,operator,reason)
        VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT(job_id) DO UPDATE SET request_id=excluded.request_id,
        source_revision=excluded.source_revision,queued_fence=excluded.queued_fence,issuer=excluded.issuer,actor_uid=excluded.actor_uid,
        operator=excluded.operator,reason=excluded.reason,requested_at=clock_timestamp(),state='pending',retry_before=NULL,error=NULL,completed_at=NULL`,
      [current.row.id, requestId, input.subscriptionId, current.subscription.revision, fence, input.actor.issuer, input.actor.actorUid, input.operator, input.reason.trim()])
      await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
        [randomUUID(), input.operator, 'subscription.billing_source_founding_retry_requested', current.row.id, input.reason.trim(), { subscription_id: input.subscriptionId, source_revision: current.subscription.revision, original_fence: fence }])
    }
    return { state: 'pending' as const, job_id: current.row.id as string, request_id: requestId, replay: false }
  })
  if (input.dryRun) return result
  return result.catch(async error=>{
    if(error instanceof Error && error.message.startsWith('founding_execution_')){
      const subscription=(await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1',[input.subscriptionId])).rows[0]
      const onboarding=subscription?(await pool.query('SELECT job_id FROM shared_onboardings WHERE control_tenant_id=$1',[subscription.control_tenant_id])).rows[0]:undefined
      const attempt=onboarding?.job_id?await readFoundingExecution(pool,onboarding.job_id):undefined
      if(attempt)await markFoundingExecutionClosing(pool,{binding:attempt.binding},{onlyIfUnhealthy:true})
    }
    throw error
  })
}

/** Stop only a pending operator request. It changes no job, workspace, clock or refund and cannot stop an approved attempt. */
export async function stopFoundingRetry(pool: Pool, input: Request) {
  z.string().trim().min(3).max(1000).parse(input.reason)
  z.string().regex(/^cli:[A-Za-z0-9._@-]{1,64}$/).parse(input.operator)
  return transaction(pool, async client => {
    const subscription = (await client.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [input.subscriptionId])).rows[0]
    if (!subscription?.control_tenant_id) return refuse('subscription_unbound')
    await requireJobRequestAuthority(client, subscription.control_tenant_id, input.actor)
    const marker = (await client.query('SELECT r.* FROM billing_source_founding_retries r JOIN shared_jobs j ON j.id=r.job_id WHERE r.subscription_id=$1 AND j.control_tenant_id=$2 FOR UPDATE OF r', [input.subscriptionId, subscription.control_tenant_id])).rows[0]
    if (!marker) return refuse('request_missing')
    if (marker.state === 'stopped') return { job_id: marker.job_id as string, replay: true }
    if (marker.state !== 'pending') return refuse('stop_unavailable')
    if (!input.dryRun) {
      await client.query("UPDATE billing_source_founding_retries SET state='stopped',completed_at=clock_timestamp() WHERE job_id=$1", [marker.job_id])
      await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',
        [randomUUID(), input.operator, 'subscription.billing_source_founding_retry_stopped', marker.job_id, input.reason.trim()])
    }
    return { job_id: marker.job_id as string, replay: false }
  })
}

/** Reconciles first; only a proven absent, never-started original founding may be queued again. No effect executes here. */
export async function retryFounding(pool: Pool, config: Config, input: Request & { requestId: string }, deps: { source: Reader; adapter: SharedFencedAdapter }) {
  if (!config.founding) return refuse('paused')
  z.string().regex(/^[1-9][0-9]{0,17}$/).parse(input.subscriptionId)
  z.string().trim().min(3).max(1000).parse(input.reason)
  z.string().min(1).max(100).parse(input.operator)
  if (!await waitForPendingDelivery(pool, input.subscriptionId)) return refuse('feedback_unconfirmed')
  const before = await transaction(pool, async client => {
    const current=await inspect(client, input.subscriptionId, input.actor, config)
    await assertFoundingExecutionRetryAllowed(client,current.row.id)
    return current
  })
  if (!['needs_intervention', 'queued'].includes(before.row.state)) return refuse('job_not_retryable')
  const observation = sharedObservationSchema.parse(await deps.adapter.observe(before.job))
  if (observation.state !== 'absent' && observation.state !== 'present') return refuse('effect_unproven')
  // The planner validates a present observation's original binding and effect identity before anything is requested.
  if (observation.state === 'present') {
    const target = await transaction(pool, client => resolveProvisionTarget(client, before.row.control_tenant_id, before.job))
    const decision = reconcileSharedJob(before.job, target, before.row.journal, observation, { operatorRecovery: true })
    if (!['record_verified', 'replay_verified'].includes(decision.action)) return refuse('effect_unproven')
  }
  const eligibility = await deps.source.getFoundingRetryEligibility(input.subscriptionId)
  const result = await transaction(pool, async client => {
    const current = await inspect(client, input.subscriptionId, input.actor, config)
    await assertFoundingExecutionRetryAllowed(client,current.row.id)
    if (!unchanged(before.row, current.row)) return refuse('job_changed')
    const old = (await client.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1 FOR UPDATE', [current.row.id])).rows[0] as RetryRow | undefined
    if (!old || old.request_id !== input.requestId || !['checking', 'approved'].includes(old.state)) return refuse('request_changed')
    if (String(old.subscription_id) !== input.subscriptionId || Number(old.source_revision) !== current.subscription.revision
      || Number(old.queued_fence) !== Number(current.row.fence)) return refuse('source_changed')
    const now = (await client.query('SELECT clock_timestamp() AS now')).rows[0].now as Date
    matchingDecision(eligibility, input.subscriptionId, current.subscription.revision, now)
    if (!await foundingEnabled(client) || await isFoundingPaused(client)) return refuse('paused')
    if (observation.state === 'present') return { state: 'recovery_requested' as const, job_id: current.row.id as string, replay: false }
    await requireUnstarted(client, current.row)
    const pending = await client.query("SELECT 1 FROM shared_job_recoveries WHERE job_id=$1 AND state='pending'", [current.row.id])
    if (pending.rowCount) return refuse('recovery_pending')
    if (current.row.state === 'queued') {
      if (old.state !== 'approved' || !old.retry_before || now >= old.retry_before) return refuse('job_not_retryable')
      return { state: 'queued' as const, job_id: current.row.id as string, replay: true }
    }
    const fence = Number(current.row.fence)
    if (!Number.isSafeInteger(fence) || fence < 0 || fence >= Number.MAX_SAFE_INTEGER) throw new Error('shared_fence_invalid')
    if (!input.dryRun) {
      await client.query("UPDATE billing_source_founding_retries SET state='approved',retry_before=$2,completed_at=clock_timestamp() WHERE job_id=$1", [current.row.id, eligibility.retry_before])
      // A never-started intervention can be prepared again; the same sequence and immutable event history remain intact.
      await client.query("UPDATE shared_jobs SET state='queued',lease_until=NULL,journal=CASE WHEN journal IS NULL THEN NULL ELSE jsonb_set(journal,'{stage}','\"prepared\"') END WHERE id=$1", [current.row.id])
      await client.query("UPDATE shared_onboardings SET stage='queued',error_code=NULL,recheck_after=NULL WHERE job_id=$1 AND stage<>'active'", [current.row.id])
      await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
        [randomUUID(), 'shared-worker', 'subscription.billing_source_founding_retry_approved', current.row.id, input.reason.trim(), { subscription_id: input.subscriptionId, source_revision: eligibility.revision, original_fence: fence, operator: input.operator }])
    }
    return { state: 'queued' as const, job_id: current.row.id as string, replay: false }
  })
  if (result.state !== 'recovery_requested' || input.dryRun) return result
  // This existing operation can only observe and verify; a race here cannot execute or allocate a workspace.
  const requested = await requestSharedJobRecovery(pool, before.row.control_tenant_id, result.job_id, input.actor, input.reason, input.operator)
  await pool.query("UPDATE billing_source_founding_retries SET state='recovery_requested',completed_at=clock_timestamp() WHERE job_id=$1 AND request_id=$2 AND state='checking'", [result.job_id, input.requestId])
  return { ...result, replay: requested.replay }
}

/** Only the worker consumes pending requests, with its existing private source reader and physical adapter. */
export async function processFoundingRetryRequests(pool: Pool, config: Config, adapter: SharedFencedAdapter): Promise<number> {
  const due = (await pool.query("SELECT * FROM billing_source_founding_retries WHERE state IN ('pending','checking') ORDER BY requested_at,job_id LIMIT 1")).rows as RetryRow[]
  for (const marker of due) {
    try {
      const claimed = await pool.query("UPDATE billing_source_founding_retries SET state='checking' WHERE job_id=$1 AND request_id=$2 AND state IN ('pending','checking') RETURNING job_id", [marker.job_id, marker.request_id])
      if (!claimed.rowCount) continue
      await transaction(pool,client=>assertFoundingExecutionRetryAllowed(client,marker.job_id))
      // A worker may stop after requesting ordinary observation recovery but before recording its outcome here.
      const completed = await pool.query(`SELECT j.payload,j.business_key,j.payload_digest,j.receipt,o.job_digest FROM shared_jobs j
        JOIN shared_onboardings o ON o.job_id=j.id WHERE j.id=$1 AND j.state='verified'`, [marker.job_id])
      if (completed.rowCount) {
        const row = completed.rows[0], job = bindJob(row.payload)
        if (job.operation !== 'provision' || row.payload_digest !== payloadDigest(job) || row.business_key !== businessKey(job)
          || row.job_digest !== row.payload_digest || row.receipt?.payloadDigest !== row.payload_digest || row.receipt?.status !== 'verified') throw new Error('shared_job_identity_corrupt')
        await pool.query("UPDATE billing_source_founding_retries SET state='recovery_requested',completed_at=clock_timestamp() WHERE job_id=$1 AND request_id=$2 AND state='checking'", [marker.job_id, marker.request_id])
        continue
      }
      if (!config.founding) return refuse('paused')
      if (!adapter.getFoundingRetryEligibility) return refuse('source_unavailable')
      await retryFounding(pool, config, { subscriptionId: String(marker.subscription_id), requestId: marker.request_id,
        actor: { issuer: marker.issuer, actorUid: Number(marker.actor_uid) }, operator: marker.operator, reason: marker.reason, dryRun: false },
      { source: { getFoundingRetryEligibility: adapter.getFoundingRetryEligibility }, adapter })
    } catch (error) {
      if (isTransientDatabaseError(error) || (error instanceof Error && error.message === 'shared_worker_stopping')) throw error
      const executionRefused=error instanceof Error && error.message.startsWith('founding_execution_')
      if(executionRefused){
        const attempt=await readFoundingExecution(pool,marker.job_id)
        if(attempt)await markFoundingExecutionClosing(pool,{binding:attempt.binding},{onlyIfUnhealthy:true})
      }
      const known = error instanceof Error && ['shared_job_identity_corrupt', 'tenant_binding_mismatch', 'commercial_enrollment_forbidden', 'shared_job_forbidden', 'tenant_operations_unavailable', 'tenant_unavailable', 'idempotency_conflict', 'effect_identity_mismatch'].includes(error.message)
      if (!(error instanceof FoundingRetryRefused) && !(error instanceof SourceError) && !known && !executionRefused) throw error
      const code = error instanceof SourceError ? 'founding_retry_source_unavailable' : (error as Error).message
      await transaction(pool, async client => {
        const changed = await client.query("UPDATE billing_source_founding_retries SET state='refused',error=$3,completed_at=clock_timestamp() WHERE job_id=$1 AND request_id=$2 AND state IN ('pending','checking') RETURNING job_id", [marker.job_id, marker.request_id, code])
        if (changed.rowCount) await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',
          [randomUUID(), 'shared-worker', 'subscription.billing_source_founding_retry_refused', marker.job_id, code])
      })
    }
  }
  return due.length
}

/** Outside locks: read the explicit restriction and ask its source. A missing reader always refuses a marked retry. */
export async function readFoundingRetryProof(pool: Pool, jobId: string, reader: Reader['getFoundingRetryEligibility'] | undefined, expected: FoundingRetryGeneration): Promise<FoundingRetryProof> {
  const marker = (await pool.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1', [jobId])).rows[0] as RetryRow | undefined
  if (!marker) return refuse('job_changed')
  if (marker.request_id !== expected.requestId || Number(marker.queued_fence) !== expected.queuedFence) return refuse('request_changed')
  if (marker.state !== 'approved' || !marker.retry_before) return refuse('request_changed')
  if (!reader) return refuse('source_unavailable')
  let decision: FoundingRetryEligibility
  try { decision = await reader(String(marker.subscription_id)) }
  catch (error) { if (error instanceof SourceError) return refuse('source_unavailable'); throw error }
  matchingDecision(decision, String(marker.subscription_id), Number(marker.source_revision), new Date())
  return { marker, decision }
}

/** Inside the claim/owned transaction: pin the restriction, original authority/identity, source revision and deadline again. */
export async function requireFoundingRetryProof(client: PoolClient, row: JobRow, proof: FoundingRetryProof | null, phase: 'claim' | 'effect') {
  const marker = (await client.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1 FOR SHARE', [row.id])).rows[0] as RetryRow | undefined
  if (!marker && !proof) return false
  if (marker && marker.state !== 'approved' && proof) return refuse('request_changed')
  if (marker && !proof && phase === 'claim') return { requestId: marker.request_id, queuedFence: Number(marker.queued_fence) }
  if (!marker || !proof || marker.request_id !== proof.marker.request_id) return refuse('job_changed')
  const expected = Number(marker.queued_fence) + (phase === 'effect' ? 1 : 0)
  if (!Number.isSafeInteger(expected) || Number(row.fence) !== expected) return refuse('job_changed')
  const current = await inspect(client, String(marker.subscription_id), { issuer: marker.issuer, actorUid: Number(marker.actor_uid) })
  if (current.row.id !== row.id || current.subscription.revision !== Number(marker.source_revision)) return refuse('source_changed')
  const now = (await client.query('SELECT clock_timestamp() AS now')).rows[0].now as Date
  matchingDecision(proof.decision, String(marker.subscription_id), current.subscription.revision, now)
  if (!marker.retry_before || now >= marker.retry_before) return refuse('deadline_expired')
  if (!await foundingEnabled(client) || await isFoundingPaused(client)) return refuse('paused')
  if (phase === 'claim') await requireUnstarted(client, current.row)
  return false
}

/** A refused preclaim remains quarantined, with the original journal retained and the reason recorded. */
export async function refuseFoundingRetryClaim(pool: Pool, jobId: string, error: unknown, generation: FoundingRetryGeneration, claim?: { attemptId: string; fence: number }) {
  const code = error instanceof Error && /^founding_retry_[a-z_:]+$/.test(error.message) ? error.message : 'founding_retry_source_unavailable'
  const changed = await transaction(pool, async client => {
    // Serialize before reading the generation: an UPDATE waiting on a rewritten job must not use a marker from its
    // older statement snapshot. Request replacement/approval takes this same job lock before changing the marker.
    await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [jobId])
    const marker = (await client.query('SELECT request_id,queued_fence,state FROM billing_source_founding_retries WHERE job_id=$1 FOR SHARE', [jobId])).rows[0]
    if (!marker || marker.request_id !== generation.requestId || Number(marker.queued_fence) !== generation.queuedFence || marker.state !== 'approved') return false
    const changed = await client.query(`UPDATE shared_jobs SET state='needs_intervention',lease_until=NULL WHERE id=$1
      AND ((state='queued' AND $2::uuid IS NULL AND fence=$5) OR (state='running' AND attempt_id=$2 AND fence=$3 AND fence=$5+1))
      AND EXISTS(SELECT 1 FROM billing_source_founding_retries r WHERE r.job_id=shared_jobs.id AND r.request_id=$4
        AND r.queued_fence=$5 AND r.state='approved') RETURNING id`, [jobId, claim?.attemptId ?? null, claim?.fence ?? null, generation.requestId, generation.queuedFence])
    if (changed.rowCount) await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',
      [randomUUID(), 'shared-worker', 'subscription.billing_source_founding_retry_refused', jobId, code])
    return Boolean(changed.rowCount)
  })
  return { state: changed ? 'needs_intervention' as const : 'contended' as const, reason: code }
}
