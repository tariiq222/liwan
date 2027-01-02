import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { RECOVERABLE_OPERATIONS, type Recovery } from '@liwan/commercial-contracts'
import { sharedObservationSchema } from '@liwan/commercial-contracts/shared'
import { isConcurrencyAbort, isTransientDatabaseError, transaction } from '../db.js'
import { actorLabel } from '../admin-auth/grants.js'
import { lockStoppedDelivery, settleDelivery } from '../billing-source/delivery-settlement.js'
import { executionNamesJob, markFoundingExecutionClosing, readFoundingExecution, type FoundingExecutionProof } from '../billing-source/founding-execution.js'
import { isTenantRetiring } from '../commercial/tenant-deletion-read.js'
import { billingSourceFeedsSql, hasOpenOrder, openEnrollmentOrderSql } from './commercial-enrollment-authority.js'
import { requireJobRequestAuthority } from './job-store.js'
import { recoverSharedJob, requireWorkerAuthority, type ProvisionJob, type SharedFencedAdapter } from './job-worker.js'
import { failureCode, requeueProvision } from './onboarding.js'
import { assertSameBinding, bindJob, businessKey, payloadDigest } from './provisioning.js'
import { resolveRegistryBinding, retireCleanedRoute, type RegistryActor } from './registry-store.js'

/**
 * The operations `recoverSharedJob` reconciles, which it validates through `bindJob`. A `reconfigure` job has its own receipt
 * protocol (`subscription-reconfigure.ts`): a started one is resumed by `recoverInterrupted` on every scheduler tick, and a
 * stopped one of the billing source is settled by what its tenant runs (`billing-source/delivery-settlement.ts`), under the
 * same request. No other source's `reconfigure` is accepted here.
 */
export { RECOVERABLE_OPERATIONS }
export const isRecoverableOperation = (operation: unknown): operation is typeof RECOVERABLE_OPERATIONS[number] =>
  typeof operation === 'string' && (RECOVERABLE_OPERATIONS as readonly string[]).includes(operation)

/** 409 `shared_job_not_recoverable` naming the operation this recovery does not handle, or the code (`refusal`) that stops it for this job now. */
export class UnsupportedRecoveryOperation extends Error {
  readonly detail: string
  constructor(operation: unknown, refusal?: string) {
    super('shared_job_not_recoverable')
    const name = `'${typeof operation === 'string' ? operation : 'unknown'}' operation`
    this.detail = refusal ? `Recovery cannot settle this ${name} now: ${refusal}` : `Recovery does not support the ${name}`
  }
}

/** Recovery requests the worker handles per pass; the rest wait for the next one. */
const RECOVERY_BATCH = 5

/**
 * Operator action: ask for a shared job in `needs_intervention` to be reconciled by observation (never re-executed), a stopped
 * delivery of the billing source included.
 * Authority and the job's state are checked here, so a job that cannot be recovered answers `shared_job_not_recoverable`
 * at once. The observation itself needs the worker's Odoo adapter, so this only records the request for
 * `processJobRecoveries`. Asking again while a request is pending replays it. The one audit row names the actor, or
 * `auditActor` when the caller (the host CLI) names its operator; the stored request keeps the actor either way.
 */
export async function requestSharedJobRecovery(pool: Pool, controlTenantId: string, jobId: string, actor: RegistryActor, reason: string, auditActor?: string, dryRun = false) {
  z.uuid().parse(controlTenantId); z.uuid().parse(jobId); z.string().trim().min(3).max(1000).parse(reason)
  return transaction(pool, async client => {
    await requireJobRequestAuthority(client, controlTenantId, actor)
    const job = await client.query("SELECT state,attempt_id,payload->>'operation' AS operation FROM shared_jobs WHERE id=$1 AND control_tenant_id=$2 FOR UPDATE", [jobId, controlTenantId])
    if (job.rows[0]?.state !== 'needs_intervention') throw new Error('shared_job_not_recoverable')
    if (job.rows[0].operation === 'reconfigure') {
      const delivery = await lockStoppedDelivery(client, jobId)
      if ('refused' in delivery) throw new UnsupportedRecoveryOperation('reconfigure', delivery.refused)
    } else if (!isRecoverableOperation(job.rows[0].operation)) throw new UnsupportedRecoveryOperation(job.rows[0].operation)
    return storeRequest(client, { jobId, actor, reason, auditActor: auditActor ?? actorLabel(actor), attemptId: job.rows[0].attempt_id, cleanUp: false, dryRun })
  })
}

/** Stores one request for the locked job, or replays the same one while it is pending. An observation and a clean-up, or clean-ups of two
 * attempts, never stand in for each other. The `cleaned` outcome of the job's current attempt is final: the retirement of its route reads it. A
 * dry run makes the same checks and stores nothing. */
async function storeRequest(client: PoolClient, input: { jobId: string; attemptId: string | null; cleanUp: boolean; actor: RegistryActor; reason: string; auditActor: string; dryRun: boolean }) {
  const { jobId, actor } = input, reason = input.reason.trim(), cleanUpAttemptId = input.cleanUp ? input.attemptId : null
  const stored = (await client.query('SELECT state,issuer,actor_uid,clean_up_attempt_id FROM shared_job_recoveries WHERE job_id=$1', [jobId])).rows[0]
  if (stored?.state === 'cleaned' && stored.clean_up_attempt_id === input.attemptId) throw new Error('shared_job_cleaned')
  const pending = stored?.state === 'pending' ? stored : undefined
  if (pending) {
    if (pending.issuer !== actor.issuer || Number(pending.actor_uid) !== actor.actorUid) throw new Error('shared_job_forbidden')
    if (pending.clean_up_attempt_id !== cleanUpAttemptId) throw new Error('shared_job_recovery_pending')
    return { job_id: jobId, state: 'pending' as const, replay: true }
  }
  if (!input.dryRun) {
    await client.query(`INSERT INTO shared_job_recoveries(job_id,issuer,actor_uid,reason,clean_up_attempt_id) VALUES($1,$2,$3,$4,$5)
      ON CONFLICT (job_id) DO UPDATE SET issuer=$2,actor_uid=$3,reason=$4,clean_up_attempt_id=$5,state='pending',error=NULL,requested_at=clock_timestamp(),completed_at=NULL`,
    [jobId, actor.issuer, actor.actorUid, reason, cleanUpAttemptId])
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), input.auditActor, 'shared_job.recovery_requested', jobId, reason, cleanUpAttemptId ? { clean_up_attempt_id: cleanUpAttemptId } : {}])
  }
  return { job_id: jobId, state: 'pending' as const, replay: false }
}

type CleanUpTarget = { job: ProvisionJob; attemptId: string; fence: number; controlTenantId: string; host: string; foundingExecution?: FoundingExecutionProof; outcome: 'requeued' | 'cleaned' }

/** Whether the job can run again. A commercial job ends when nothing can claim it any more: no live order stands behind it and none is open,
 * such as the unpaid replacement of a rejected transfer. What can come back, that payment or a vendor account's missing grant, leaves the job
 * in the queue, where the dispatcher does not pick it until then. */
async function outcomeOf(client: PoolClient, row: Record<string, any>): Promise<'requeued' | 'cleaned'> {
  try { await requireWorkerAuthority(client, row) }
  catch (error) {
    const code = error instanceof Error ? error.message : undefined
    if (code === 'enrollment_authority_invalid') return await hasOpenOrder(client, row.control_tenant_id) ? 'requeued' : 'cleaned'
    if (code !== 'shared_job_forbidden') throw error
  }
  return 'requeued'
}

/**
 * The control side's whole permission to remove what a failed provision left, read under the job's lock: when the clean-up is asked for,
 * before the worker calls the host, at the effect's permit and while it runs, and before the job is queued again. Everything the effect is
 * told comes from here. A workspace that is, or is about to be, in use is refused: an enabled route, an active onboarding. So is a tenant
 * being deleted. A job that a Liwan subscription founded is cleaned under its own execution proof, whose fence is the granted one, and only
 * while that execution never published; `foundingExecution` is there for exactly those jobs, which end `cleaned`. For any other job `outcome` is
 * what its authority allows at this moment.
 */
async function requireCleanUpTarget(client: PoolClient, jobId: string, actor: RegistryActor): Promise<CleanUpTarget> {
  const row = (await client.query("SELECT * FROM shared_jobs WHERE id=$1 AND state='needs_intervention' FOR UPDATE", [jobId])).rows[0]
  if (!row) throw new Error('shared_job_not_recoverable')
  await requireJobRequestAuthority(client, row.control_tenant_id, actor)
  if (row.payload?.operation !== 'provision') throw new Error('cleanup_operation_unsupported')
  const job = bindJob(row.payload) as ProvisionJob, fence = Number(row.fence)
  if (row.business_key !== businessKey(job) || row.payload_digest !== payloadDigest(job)) throw new Error('shared_job_identity_corrupt')
  if (!row.attempt_id) throw new Error('cleanup_attempt_missing')
  if (!Number.isSafeInteger(fence) || fence < 0) throw new Error('shared_fence_invalid')
  const { enabled, ...binding } = await resolveRegistryBinding(client, row.control_tenant_id)
  if (enabled) throw new Error('cleanup_route_enabled')
  assertSameBinding(job.binding, binding)
  if (await isTenantRetiring(client, row.control_tenant_id)) throw new Error('tenant_retiring')
  const onboarding = (await client.query(`SELECT host,stage,founding_sha256,${billingSourceFeedsSql('o.control_tenant_id')} AS source_owned FROM shared_onboardings o
    WHERE job_id=$1 AND control_tenant_id=$2 AND request_id=$3 AND job_digest=$4 AND tenant_slug=$5 AND database_name=$6 FOR SHARE OF o`,
  [jobId, row.control_tenant_id, job.requestId, row.payload_digest, job.binding.tenantId, job.binding.database])).rows[0]
  if (!onboarding) throw new Error('shared_job_identity_corrupt')
  if (!['queued', 'verifying', 'needs_intervention'].includes(onboarding.stage)) throw new Error('cleanup_onboarding_active')
  const target = { job, attemptId: row.attempt_id as string, fence, controlTenantId: row.control_tenant_id as string, host: onboarding.host as string }
  const execution = await readFoundingExecution(client, jobId)
  if (!execution && !job.foundingSha256 && !onboarding.founding_sha256 && !onboarding.source_owned) return { ...target, outcome: await outcomeOf(client, row) }
  if (!execution?.grant || !['issued', 'consumed', 'closing', 'closed'].includes(execution.state) || !executionNamesJob(execution.binding, row, onboarding.host)) {
    throw new Error('cleanup_founding_unproven')
  }
  return { ...target, fence: execution.binding.fence, foundingExecution: { binding: execution.binding, grant: execution.grant }, outcome: 'cleaned' }
}

/**
 * Operator action: ask the worker to remove what the last attempt of a failed provision left on its host. The worker then queues the same job
 * again, except one that a Liwan subscription founded (`founded`) or whose order no longer allows it, which is only cleaned. The request holds
 * the attempt it was given for. `outcome` is what would follow now; the worker decides again once the host is clean.
 */
export async function requestProvisionCleanUp(pool: Pool, input: { jobId: string; actor: RegistryActor; reason: string; auditActor: string; dryRun: boolean }) {
  z.uuid().parse(input.jobId); z.string().trim().min(3).max(1000).parse(input.reason)
  return transaction(pool, async client => {
    const target = await requireCleanUpTarget(client, input.jobId, input.actor)
    return { ...await storeRequest(client, { ...input, attemptId: target.attemptId, cleanUp: true }), founded: target.foundingExecution !== undefined, outcome: target.outcome }
  })
}

type Request = { job_id: string; issuer: string; actor_uid: string | number; reason: string; clean_up_attempt_id: string | null; requested_stamp: string }
type Outcome = Exclude<Recovery['state'], 'pending'>

/** What stops this pass and says nothing about the job: the request stays pending for the next one. */
const isInterruption = (error: unknown) => isTransientDatabaseError(error) || isConcurrencyAbort(error) || (error instanceof Error && error.message === 'shared_worker_stopping')

/**
 * Stores a request's outcome and its audit event together. Only the transaction that moves the request out of
 * `pending` writes the audit event, so a replayed pass can never add a second one.
 */
async function recordOutcome(client: PoolClient, request: Request, state: Outcome, error: string | null) {
  const done = await client.query("UPDATE shared_job_recoveries SET state=$2,error=$3,completed_at=clock_timestamp() WHERE job_id=$1 AND state='pending' AND issuer=$4 AND actor_uid=$5 AND requested_at=$6::timestamptz RETURNING job_id", [request.job_id, state, error, request.issuer, request.actor_uid, request.requested_stamp])
  if (!done.rowCount) return false
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(), 'shared-worker', 'shared_job.recovery_completed', request.job_id, error ? `${state}: ${error}` : state])
  return true
}

/**
 * True when the job is already `verified` by a recovery made by this request's operator after the request was made:
 * `recoverSharedJob` stamps `recoveredBy` on the job's verified event. A worker that stopped between verifying the job
 * and recording the outcome leaves exactly this behind, and the request is then done, not failed. A job verified any
 * other way (by someone else, before the request) does not match.
 */
async function recoveredByThisRequest(pool: Pool, request: Request) {
  const found = await pool.query(`SELECT 1 FROM shared_jobs j JOIN shared_job_events e ON e.job_id=j.id AND e.stage='verified'
    WHERE j.id=$1 AND j.state='verified' AND e.evidence->'recoveredBy'->>'issuer'=$2 AND e.evidence->'recoveredBy'->>'actorUid'=$3::text
    AND e.created_at>=$4::timestamptz LIMIT 1`, [request.job_id, request.issuer, String(Number(request.actor_uid)), request.requested_stamp])
  return Boolean(found.rowCount)
}

/**
 * The worker's side of a clean-up request. The effect is observed first: one that is present is never cleaned, and the caller reconciles it
 * like any other recovery (null). Otherwise the host removes what the attempt left, and only a fresh `absent` observation lets the job run
 * again. The job's authority is asked once more there. The requeue and the outcome are one transaction, so a worker that stops before it leaves the request pending, and the next pass
 * repeats the clean-up and finds nothing left. A job that ends `cleaned` stays where it is; `retireCleanedRoutes` retires its route.
 */
async function cleanUp(pool: Pool, request: Request, actor: RegistryActor, adapter: SharedFencedAdapter): Promise<Outcome | null> {
  const authorize = async (client: PoolClient) => {
    const target = await requireCleanUpTarget(client, request.job_id, actor)
    if (target.attemptId !== request.clean_up_attempt_id) throw new Error('cleanup_attempt_changed')
    const serving = await client.query(`SELECT 1 FROM shared_job_recoveries WHERE job_id=$1 AND state='pending' AND issuer=$2 AND actor_uid=$3
      AND requested_at=$4::timestamptz AND clean_up_attempt_id=$5`, [request.job_id, request.issuer, request.actor_uid, request.requested_stamp, target.attemptId])
    if (!serving.rowCount) throw new Error('shared_job_request_changed')
    return target
  }
  const { outcome: _asked, ...target } = await transaction(pool, authorize)
  const observe = async () => {
    let failure: unknown
    const observation = sharedObservationSchema.parse(await adapter.observe(target.job, error => { failure = error }))
    if (isInterruption(failure)) throw failure
    return observation.state
  }
  if (await observe() === 'present') return null
  if (!adapter.cleanUpProvision) throw new Error('shared_adapter_unavailable')
  if (target.foundingExecution) await markFoundingExecutionClosing(pool, target.foundingExecution)
  await adapter.cleanUpProvision({ ...target, assertOwned: async () => { await transaction(pool, authorize) } })
  const left = await observe()
  if (left !== 'absent') throw new Error(`effect_not_proven_absent:${left}`)
  return transaction(pool, async client => {
    const { outcome } = await authorize(client)
    if (outcome === 'requeued') await requeueProvision(client, request.job_id)
    if (!await recordOutcome(client, request, outcome, null)) throw new Error('shared_job_request_changed')
    return outcome
  })
}

/**
 * The shared worker's side: runs every pending recovery request through `recoverSharedJob` with the worker's adapter, or
 * through `settleDelivery` when its job is a delivery. A clean-up request goes through `cleanUp` first. The outcome is stored on the request and in the audit trail, never swallowed: an effect the observation cannot
 * confirm leaves the job in `needs_intervention` (`still_needs_intervention`), and a request that cannot run
 * (authority lost, job already resolved) is `failed` with its error. A change of the job and its request's outcome are one
 * transaction. A transient database error, a deadlock or a stopping worker leaves the request pending for the next pass.
 */
export async function processJobRecoveries(pool: Pool, adapter: SharedFencedAdapter, input: { log?: (message: string, error?: unknown) => void } = {}): Promise<number> {
  const due = (await pool.query(`SELECT r.job_id,r.issuer,r.actor_uid,r.reason,r.clean_up_attempt_id,r.requested_at::text AS requested_stamp,j.payload->>'operation' AS operation FROM shared_job_recoveries r
    JOIN shared_jobs j ON j.id=r.job_id WHERE r.state='pending' ORDER BY r.requested_at,r.job_id LIMIT $1`, [RECOVERY_BATCH])).rows
  for (const row of due) {
    const actor = { issuer: row.issuer as string, actorUid: Number(row.actor_uid) }
    const settled = async (client: PoolClient, outcome: Outcome) => { if (!await recordOutcome(client, row, outcome, null)) throw new Error('shared_job_request_changed') }
    let state: Outcome, error: string | null = null
    try {
      if (row.operation === 'reconfigure') {
        state = await settleDelivery(pool, row.job_id, { observe: adapter.observeSubscription, actor, reason: row.reason,
          authorize: (client, tenantId) => requireJobRequestAuthority(client, tenantId, actor), onSettled: settled })
      } else if (!isRecoverableOperation(row.operation)) throw new Error(`operation_unsupported:${row.operation ?? 'unknown'}`)
      else if (await recoveredByThisRequest(pool, row)) state = 'verified'
      else {
        const cleaned = row.clean_up_attempt_id ? await cleanUp(pool, row, actor, adapter) : null
        if (cleaned) state = cleaned
        else {
          const result = await recoverSharedJob(pool, row.job_id, actor, row.reason, adapter, client => settled(client, 'verified'))
          state = result.state === 'verified' ? 'verified' : 'still_needs_intervention'
        }
      }
    } catch (e) {
      if (isInterruption(e)) throw e
      state = 'failed'
      error = (e instanceof Error ? e.message : 'recovery_failed').slice(0, 200)
      input.log?.(`shared job recovery ${row.job_id} failed`, e)
    }
    await transaction(pool, client => recordOutcome(client, row, state, error))
  }
  return due.length
}

/**
 * The worker's pass over the jobs that ended `cleaned` and whose route is still listed. Two kinds wait without an error: a founded job whose
 * execution is not closed yet, whichever came first, and a job whose customer has an open order again. `retireCleanedRoute` decides. A route it
 * refuses stays as it is and never holds back the others: each one is tried in every pass, and the pass ends with one error for all of them.
 */
export async function retireCleanedRoutes(pool: Pool, path: string): Promise<void> {
  const cleaned = (await pool.query(`SELECT r.job_id,j.control_tenant_id FROM shared_job_recoveries r JOIN shared_jobs j ON j.id=r.job_id
    JOIN shared_registry_bindings b ON b.control_tenant_id=j.control_tenant_id LEFT JOIN billing_source_founding_executions e ON e.job_id=r.job_id
    WHERE r.state='cleaned' AND NOT b.retired AND (e.job_id IS NULL OR e.state='closed') AND NOT ${openEnrollmentOrderSql('j.control_tenant_id')}
    ORDER BY r.completed_at,r.job_id`)).rows
  const refused: { jobId: string; error: unknown }[] = []
  for (const row of cleaned) {
    try { await retireCleanedRoute(pool, path, row.control_tenant_id) }
    catch (error) { refused.push({ jobId: row.job_id, error }) }
  }
  if (refused.length) {
    throw new AggregateError(refused.map(({ error }) => error), `cleaned_routes_not_retired: ${refused.map(({ jobId, error }) => `${jobId} ${failureCode(error)}`).join(', ')}`)
  }
}
