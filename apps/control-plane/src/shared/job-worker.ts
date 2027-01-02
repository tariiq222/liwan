import { commercialEnrollmentActor, commercialProvisionAuthoritySql } from './commercial-enrollment-authority.js'
import type { Config } from '../config.js'
import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { sharedReceiptSchema, type SharedJob } from '@liwan/commercial-contracts/shared'
import type { AuditAction } from '@liwan/commercial-contracts'
import { isTransientDatabaseError, transaction } from '../db.js'
import { resolveProvisionTarget } from './onboarding.js'
import { observeTenantNext } from '../commercial/ai-ledger.js'
import { hasHeavyJobCapacity, findBlockingJob, lockTenantJobs, requireCaptureAuthority, requireJobAuthority, requireJobRequestAuthority } from './job-store.js'
import { resolveRegistryBinding } from './registry-store.js'
import { assertSameBinding, bindJob, businessKey, payloadDigest, reconcileSharedJob, verifiedReceipt } from './provisioning.js'
import { commercialRestoreGate, finalizeVerifiedRestore, readCommercialRestoreSnapshot, revalidateCommercialRestorePublication } from './shared-backup.js'
import { auditQuarantine, logQuarantine, quarantineCode } from './job-quarantine.js'
import { runSubscriptionReconfigure, type SubscriptionAdapter } from './subscription-reconfigure.js'
import { actorLabel } from '../admin-auth/grants.js'
import { FoundingRetryRefused, readFoundingRetryProof, refuseFoundingRetryClaim, requireFoundingRetryProof, type FoundingRetryProof, type FoundingRetryGeneration } from '../billing-source/founding-retry.js'
import type { SourceClient } from '../billing-source/client.js'
import { assertFoundingExecutionCurrent, assertFoundingExecutionRetryAllowed, consumeFoundingExecution, markFoundingExecutionClosing, readFoundingExecution, type FoundingExecutionProof, type FoundingExecutionSource } from '../billing-source/founding-execution.js'

/** The physical adapter must atomically enforce fence validity at each mutation.
 * A caller-provided callback or a preflight lease check alone is NOT sufficient.
 * No production adapter is configured by default. */
export interface SharedFencedAdapter extends SubscriptionAdapter {
  /** The authoritative source read required only by an explicitly retried founding. */
  getFoundingRetryEligibility?: SourceClient['getFoundingRetryEligibility']
  foundingExecution?: FoundingExecutionSource['foundingExecution']
  closeFounding?: (proof: FoundingExecutionProof) => Promise<{ closed: true; receipt_id: string; foundingExecution: FoundingExecutionProof }>
  /** Removes what one failed provision attempt left on its host; a second run finishes an interrupted one. `assertOwned` is asked before the
   * first change and all through it. Rejects with the code of what refused or stopped it. */
  cleanUpProvision?(input: { job: ProvisionJob; attemptId: string; fence: number; controlTenantId: string; host: string; foundingExecution?: FoundingExecutionProof; assertOwned: () => Promise<void> }): Promise<void>
  /** An observation that cannot be made is `unknown`; `onFailure` receives why. */
  observe(job: SharedJob, onFailure?: (error: unknown) => void): Promise<unknown>
  applyFenced(input: { job: SharedJob; jobId?: string; attemptId: string; fence: number; foundingExecution?: FoundingExecutionProof; assertOwned: () => Promise<void> }): Promise<void>
  /** Captures the workspace now and answers when the copy was taken (an ISO instant). Rejects with the code of what stopped it. `stopping`
   * stops it, and its reason is the error that says why. */
  capture?(input: { job: CaptureJob; assertOwned: () => Promise<void>; stopping: AbortSignal }): Promise<{ capturedAt: string }>
}
export type ProvisionJob = Extract<SharedJob, { operation: 'provision' }>
export type CaptureJob = Extract<SharedJob, { operation: 'capture' }>
/** What a claim and every owned step ask of the job's own actor. `enrollment_authority_invalid`: no live order stands behind a commercial job. */
export async function requireWorkerAuthority(client: PoolClient, row: Record<string, any>) {
  const actor = { issuer: row.issuer as string, actorUid: Number(row.actor_uid) }
  if (row.payload?.operation !== 'provision' || !actor.issuer.endsWith(':commercial-fulfillment')) {
    return requireJobAuthority(client, row.control_tenant_id, actor)
  }
  const valid = await client.query(`SELECT queued.id FROM shared_jobs queued WHERE queued.id=$1 AND (${commercialProvisionAuthoritySql()})`, [row.id])
  if (!valid.rowCount) throw Error('enrollment_authority_invalid')
  // Reconstitute an object capability only in this trusted worker. The authority
  // module locks the same paid commercial records before claim/every fenced step.
  const service = commercialEnrollmentActor({ installationId: actor.issuer.slice(0, -':commercial-fulfillment'.length) } as Config, row.payload.requestId)
  try { await requireJobAuthority(client, row.control_tenant_id, service) }
  catch (error) {
    if (error instanceof Error && error.message === 'commercial_enrollment_forbidden') throw Error('enrollment_authority_invalid')
    throw error
  }
}
async function quarantineEnrollment(client: PoolClient, id: string) {
  await client.query("UPDATE shared_jobs SET state='needs_intervention',lease_until=NULL WHERE id=$1", [id])
  await client.query("INSERT INTO audit_events(id,actor,action,subject,reason) VALUES(gen_random_uuid(),'shared-worker','shared_job.enrollment_authority_invalid',$1,'enrollment_authority_invalid')", [id])
  logQuarantine(id, 'enrollment_authority_invalid')
}
function nextSequence(sequence: number): number {
  if (!Number.isSafeInteger(sequence) || sequence < 0 || sequence >= Number.MAX_SAFE_INTEGER) throw new Error('shared_sequence_invalid')
  return sequence + 1
}
// Each sweep is one autocommit statement. Leases that expire after its cutoff are picked up by the next sweep.
export const EXPIRE_SHARED_LEASES_SQL = `WITH expired AS (
    UPDATE shared_jobs SET state=CASE WHEN payload->'authority'->>'ai_push'='true' OR payload->>'operation'='capture' THEN 'failed' ELSE 'needs_intervention' END,fence=fence+1,lease_until=NULL,
      journal=CASE WHEN payload->>'operation'='capture' THEN COALESCE(journal,'{}'::jsonb) || '{"stage":"failed","error_code":"lease_expired"}'::jsonb ELSE journal END
    WHERE state='running' AND lease_until<=now()
    RETURNING id,control_tenant_id,attempt_id,fence,state,payload->>'operation' AS operation
  ), audited AS (
    INSERT INTO audit_events(id,actor,action,subject,reason)
    SELECT gen_random_uuid(),'shared-worker','shared_job.lease_expired',id::text,
      'Lease expired; ' || CASE WHEN operation='capture' THEN 'failed workspace backup' WHEN state='failed' THEN 'failed AI push' ELSE 'quarantined' END || ' attempt ' || attempt_id::text || ' at fence ' || fence::text
    FROM expired RETURNING 1
  ), captures AS (
    INSERT INTO audit_events(id,actor,action,subject,reason)
    SELECT gen_random_uuid(),'shared-worker','workspace_backup.failed',id::text,'lease_expired' FROM expired WHERE operation='capture' RETURNING 1
  ) SELECT id,control_tenant_id,state,operation FROM expired`

export async function expireSharedLeases(pool: Pool): Promise<number> {
  // The transition and its audit succeed or roll back together. Preserve the
  // last intent journal so read-only recovery can reconcile a crashed effect.
  // An AI balance push carries no order and is re-sent by the periodic sweep, so an expired one is failed (which blocks
  // nothing) instead of quarantined. So is an on-demand backup: it has nothing to reconcile, and asking again is a new job.
  // Everything else goes to needs_intervention.
  const result = await pool.query(EXPIRE_SHARED_LEASES_SQL)
  for (const row of result.rows) if (row.state === 'failed' && row.operation !== 'capture') await observeTenantNext(pool, row.control_tenant_id)
  for (const row of result.rows) if (row.operation === 'capture') logCaptureFailure(row.id, 'lease_expired')
    else if (row.state === 'failed') console.error('[control-plane] AI balance push %s for tenant %s failed: lease expired; the sweep re-sends', row.id, row.control_tenant_id)
    else logQuarantine(row.id, 'lease_expired')
  return result.rows.length
}
export async function recoverSharedJob(pool: Pool, id: string, actor: { issuer: string; actorUid: number }, reason: string, adapter?: SharedFencedAdapter, onVerified?: (client: PoolClient) => Promise<void>) {
  if (!adapter) throw new Error('shared_adapter_unavailable')
  z.uuid().parse(id); z.string().trim().min(3).max(1000).parse(reason)
  const inspect = async (client: PoolClient) => {
    const result = await client.query("SELECT * FROM shared_jobs WHERE id=$1 AND state='needs_intervention' FOR UPDATE", [id])
    if (!result.rowCount) throw new Error('shared_job_not_recoverable')
    const row = result.rows[0]
    await requireJobRequestAuthority(client,row.control_tenant_id,actor)
    const fence = Number(row.fence)
    if (!Number.isSafeInteger(fence) || fence < 0) throw new Error('shared_fence_invalid')
    const job = bindJob(row.payload)
    // Recovery reconciles from observation only: a started journal finalizes
    // exact existing effects and never consumes a second approval.
    if (row.business_key !== businessKey(job) || row.payload_digest !== payloadDigest(job)) throw new Error('shared_job_identity_corrupt')
    if (row.journal && row.journal.attemptId !== row.attempt_id) throw new Error('shared_job_identity_corrupt')
    const target = await resolveProvisionTarget(client,row.control_tenant_id,job)
    reconcileSharedJob(job,target,row.journal,{state:'unknown'})
    return { row, job, target, fence }
  }
  const before = await transaction(pool, inspect)
  const observation = await adapter.observe(before.job)
  const preliminary = reconcileSharedJob(before.job,before.target,before.row.journal,observation,{operatorRecovery:true})
  const fresh = ['record_verified','replay_verified'].includes(preliminary.action)
    ? await adapter.observe(before.job) : observation
  return transaction(pool, async client => {
    const { row, job, target, fence } = await inspect(client)
    if (row.attempt_id !== before.row.attempt_id || fence !== before.fence ||
        JSON.stringify(row.journal) !== JSON.stringify(before.row.journal)) throw new Error('shared_lease_lost')
    // Recovery is the one explicit operator request that may complete a job whose journal is in intervention: only a
    // fresh present, verified observation matching the job's key and digest does, and it never executes an effect.
    const decision = reconcileSharedJob(job,target,row.journal,observation,{operatorRecovery:true})
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(),actorLabel(actor),'shared_job.recovery_observed',id,reason])
    if (!['record_verified','replay_verified'].includes(decision.action)) return { state:'needs_intervention' }
    const journal = { ...row.journal,sequence:nextSequence(row.journal.sequence),stage:'verified' }
    const receipt = verifiedReceipt(job,target,journal,fresh)
    await client.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,$4,$5,$6)', [id,journal.attemptId,fence,journal.sequence,'verified',{observation:fresh,receipt,recoveredBy:actor}])
    // A restore whose effect committed while the authority lost its control
    // transaction is consumed here, exactly once, with the job receipt.
    await finalizeVerifiedRestore(client,job,{ issuer: row.issuer, actorUid: Number(row.actor_uid) })
    const updated = await client.query("UPDATE shared_jobs SET journal=$1,receipt=$2,state='verified',lease_until=NULL WHERE id=$3 AND fence=$4 AND state='needs_intervention' RETURNING id", [journal,receipt,id,fence])
    if (!updated.rowCount) throw new Error('shared_lease_lost')
    // The caller's own record of this recovery commits with the verification, never after it.
    await onVerified?.(client)
    return { state:'verified',receipt }
  })
}

/** What stops an on-demand backup, beside `QUARANTINE_CODES`: the answers of the gate's backup instance, then the worker's own. */
const CAPTURE_ERROR_CODES: ReadonlySet<string> = new Set([
  'workspace_held', 'backup_in_progress', 'workspace_not_bound', 'workspace_retired', 'provider_unavailable', 'backup_failed',
  'backup_unavailable', 'release_in_progress', 'tenant_retiring', 'tenant_binding_unavailable', 'shared_reconciliation_required',
])
/** The known code of what stopped a backup; any other text is never passed on (`quarantineCode`). */
function captureCode(error: unknown): string {
  return error instanceof Error && CAPTURE_ERROR_CODES.has(error.message) ? error.message : quarantineCode(error)
}
function logCaptureFailure(id: string, code: string) {
  console.error('[shared-worker] workspace backup %s failed: %s', id, code)
}
async function auditCapture(client: PoolClient, action: Extract<AuditAction, `workspace_backup.${string}`>, id: string, reason: string) {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(), 'shared-worker', action, id, reason])
}
/** The backup the row asks for, while its person still holds the grant, its tenant is operable and the binding is the one it was made for. */
async function requireCaptureOwned(client: PoolClient, row: Record<string, any>): Promise<CaptureJob> {
  const job = bindJob(row.payload)
  if (job.operation !== 'capture' || row.business_key !== businessKey(job) || row.payload_digest !== payloadDigest(job)) throw new Error('shared_job_identity_corrupt')
  await requireCaptureAuthority(client, row.control_tenant_id, { issuer: row.issuer, actorUid: Number(row.actor_uid) })
  const { enabled, ...binding } = await resolveRegistryBinding(client, row.control_tenant_id)
  if (!enabled) throw new Error('tenant_unavailable')
  assertSameBinding(job.binding, binding)
  return job
}
/** Closes a backup as failed with its audit row, once: from the queue (`attempt` null) or from the attempt that ran it, whose lease may be over. */
async function failCapture(pool: Pool, id: string, attempt: { attemptId: string; fence: number } | null, error: unknown) {
  const code = captureCode(error)
  const closed = await transaction(pool, async client => {
    const updated = await client.query(`UPDATE shared_jobs SET state='failed',lease_until=NULL,journal=COALESCE(journal,'{}'::jsonb) || jsonb_build_object('stage','failed','error_code',$2::text)
      WHERE id=$1 AND ((state='queued' AND $3::uuid IS NULL) OR (state='running' AND attempt_id=$3::uuid AND fence=$4::bigint)) RETURNING id`, [id, code, attempt?.attemptId ?? null, attempt?.fence ?? null])
    if (updated.rowCount) await auditCapture(client, 'workspace_backup.failed', id, code)
    return Boolean(updated.rowCount)
  })
  if (closed) logCaptureFailure(id, code)
  return { state: 'failed', reason: code }
}
/**
 * The place of the one on-demand backup a worker runs beside its serial jobs. The worker that owns it stops it with the code of what
 * stops the worker and waits for it (`settled`) before it exits.
 */
export function createCaptureSlot() {
  const halt = new AbortController()
  let running: Promise<void> | null = null
  return {
    stopping: halt.signal,
    /** Whether a backup may start now: none runs here and the worker is not stopping. */
    free: () => running === null && !halt.signal.aborted,
    stop: (code: string) => halt.abort(new Error(code)),
    /** Never rejects: a backup whose end could not be recorded stays `running` until the lease sweep closes it as failed. */
    start(run: () => Promise<unknown>) {
      running = run().then(() => undefined, error => { console.error('[shared-worker] workspace backup not closed, its lease will expire: %s', captureCode(error)) })
        .finally(() => { running = null })
    },
    settled: async () => { await running },
  }
}
export type CaptureSlot = ReturnType<typeof createCaptureSlot>
type CaptureClaim = { job: CaptureJob; attemptId: string; fence: number }

/**
 * Claims an on-demand backup and starts it in `captures`, without waiting for its end. The claim is one short transaction. A running job of
 * the workspace, or a backup of any workspace, is over within hours, so the backup waits for it; a job that needs an operator may stand
 * for days, so behind one the backup is closed instead, as it is when its grant, tenant or binding refuses it.
 */
async function startCaptureJob(pool: Pool, id: string, adapter: SharedFencedAdapter, captures: CaptureSlot) {
  if (!captures.free()) return { state: 'contended', reason: 'capture_running' }
  let claim: CaptureClaim | null
  try {
    claim = await transaction(pool, async client => {
      const found = await client.query("SELECT * FROM shared_jobs WHERE id=$1 AND state='queued' FOR UPDATE", [id])
      if (!found.rowCount) throw new Error('shared_job_not_claimable')
      const row = found.rows[0]
      await lockTenantJobs(client, row.control_tenant_id)
      // Two workers never both see that no backup runs.
      await client.query("SELECT pg_advisory_xact_lock(hashtextextended('workspace-backup-claim',0))")
      if ((await client.query("SELECT 1 FROM shared_jobs WHERE state='running' AND (control_tenant_id=$1 OR payload->>'operation'='capture') LIMIT 1", [row.control_tenant_id])).rowCount) return null
      const job = await requireCaptureOwned(client, row)
      if (await findBlockingJob(client, row.control_tenant_id, { id, aiPush: false })) throw new Error('shared_reconciliation_required')
      const attemptId = randomUUID(), fence = Number(row.fence) + 1
      await client.query("UPDATE shared_jobs SET state='running',attempt_id=$1,fence=$2,lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$3", [attemptId, fence, id])
      await client.query("INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,1,'started','{}')", [id, attemptId, fence])
      await client.query('UPDATE shared_jobs SET journal=$1 WHERE id=$2', [{ schemaVersion: 1, attemptId, sequence: 1, stage: 'started' }, id])
      await auditCapture(client, 'workspace_backup.started', id, 'started')
      return { job, attemptId, fence }
    })
  } catch (error) {
    if ((error instanceof Error && error.message === 'shared_job_not_claimable') || isTransientDatabaseError(error)) throw error
    return failCapture(pool, id, null, error)
  }
  if (!claim) return { state: 'contended', reason: 'shared_job_running' }
  const claimed = claim
  captures.start(() => runClaimedCapture(pool, id, adapter, claimed, captures.stopping))
  return { state: 'contended', reason: 'capture_started' }
}

/** The lease a proof renews. After this long without one a backup stops, and the end of a captured one is no longer tried. */
export const CAPTURE_LEASE_MS = 120_000
const CAPTURE_FINISH_RETRY_MS = 1_000

/**
 * A claimed backup to its end. It is never observed, repeated or quarantined: the gate's answer is the outcome, and whatever stops it ends
 * it as `failed`. The tenant's other jobs run beside it (`blockingJobSql`). No transaction or lock is held while the capture runs. It
 * records nothing in `shared_backups`.
 */
async function runClaimedCapture(pool: Pool, id: string, adapter: SharedFencedAdapter, { job, attemptId, fence }: CaptureClaim, stopping: AbortSignal) {
  const owned = <T>(action: (client: PoolClient) => Promise<T>) => transaction(pool, async client => {
    const current = await client.query("SELECT * FROM shared_jobs WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' AND lease_until>clock_timestamp() FOR UPDATE", [id, attemptId, fence])
    if (!current.rowCount) throw new Error('shared_lease_lost')
    await requireCaptureOwned(client, current.rows[0])
    return action(client)
  })
  const assertOwned = () => owned(async client => {
    await client.query("UPDATE shared_jobs SET lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1", [id])
  })
  const finish = (capturedAt: string) => owned(async client => {
    const receipt = sharedReceiptSchema.parse({ schemaVersion: 1, operation: job.operation, binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), attemptId, sequence: 2, status: 'verified' })
    await client.query("INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,2,'verified',$4)", [id, attemptId, fence, { capturedAt }])
    await auditCapture(client, 'workspace_backup.finished', id, 'captured')
    await client.query("UPDATE shared_jobs SET state='verified',lease_until=NULL,receipt=$1,journal=$2 WHERE id=$3", [receipt, { schemaVersion: 1, attemptId, sequence: 2, stage: 'verified', captured_at: capturedAt }, id])
  })
  try {
    if (!adapter.capture) throw new Error('backup_unavailable')
    const { capturedAt } = await adapter.capture({ job, assertOwned, stopping })
    // The copy is made: a database that is briefly away must not turn it into a failure.
    for (const deadline = Date.now() + CAPTURE_LEASE_MS; ;) {
      try { return await finish(capturedAt) }
      catch (error) {
        if (!isTransientDatabaseError(error) || Date.now() >= deadline) throw error
        await new Promise(resolve => setTimeout(resolve, CAPTURE_FINISH_RETRY_MS))
      }
    }
  } catch (error) {
    await failCapture(pool, id, { attemptId, fence }, error)
  }
}
const MAX_WRITER_RETRIES = 20
const LEASE_RENEWAL_MS = 15_000
/** Runs one job to its end; an on-demand backup is only started, in `captures`, and is claimable by nobody who brings no place for it. */
export async function runSharedJob(pool: Pool, id: string, adapter?: SharedFencedAdapter, captures?: CaptureSlot) {
  if (!adapter) throw new Error('shared_adapter_unavailable')
  z.uuid().parse(id)
  let retryProof: FoundingRetryProof | null = null
  let retryGeneration: FoundingRetryGeneration | undefined
  // Preflight only on the subscription-capable path; legacy adapters (no
  // subscriptionRunner/observeSubscription) never see this extra query.
  const subscriptionCapable=Boolean(adapter.subscriptionRunner || adapter.observeSubscription || adapter.observeRestoreSubscription)
  const kind=subscriptionCapable?await pool.query("SELECT payload->>'operation' AS operation,* FROM shared_jobs WHERE id=$1",[id]):{rows:[] as any[]}
  if(kind.rows[0]?.operation==='reconfigure')return runSubscriptionReconfigure(pool,id,adapter.subscriptionRunner)
  const finishCommercialRestore = async (job: Extract<SharedJob, { operation: 'restore' }>, row: {control_tenant_id:string;receipt:unknown}) => {
    const queued = "id=$1 AND state='queued' AND journal->>'stage'='waiting_commercial_reconcile' AND receipt=$2::jsonb"
    const identity = [id,JSON.stringify(row.receipt)]
    const defer = async () => {
      await pool.query(`UPDATE shared_jobs SET lease_until=clock_timestamp()+interval '30 seconds' WHERE ${queued}`,identity)
      return {state:'waiting_commercial_reconcile'}
    }
    const quarantine = async (code: string) => {
      const quarantined = await transaction(pool, async client => {
        const updated = await client.query(`UPDATE shared_jobs SET state='needs_intervention',
          journal=jsonb_set(journal,'{stage}','"needs_intervention"'),lease_until=NULL WHERE ${queued}`,identity)
        if (updated.rowCount) await auditQuarantine(client,id,job.operation,code)
        return Boolean(updated.rowCount)
      })
      if (quarantined) logQuarantine(id,code)
      return quarantined ? {state:'needs_intervention',reason:'commercial_reconcile_failed'} : {state:'contended'}
    }
    try {
      const target = await pool.query(`SELECT a.target_database FROM shared_restore_approvals a
        WHERE a.id=$1 AND a.control_tenant_id=$2 AND a.consumed_at IS NOT NULL`,[job.approvalId,row.control_tenant_id])
      const authority = target.rows[0]
      if (!authority) return quarantine('shared_restore_approval_unavailable')
      const database = authority.target_database
      const snapshot = await readCommercialRestoreSnapshot(pool,row.control_tenant_id)
      const gate = await commercialRestoreGate(pool,{tenant_id:row.control_tenant_id,restore_id:job.approvalId,target:{database,filestore:database,host:job.binding.tenantId+'.restore'},runner:adapter.observeRestoreSubscription})
      if (gate.reason && ['commercial_reconcile_failed','tenant_binding_mismatch','applied_order_missing','tenant_ended','commercial_lifecycle_authority_unavailable'].includes(gate.reason)) return quarantine(gate.reason)
      if (!gate.ready) return gate.job_id ? {state:'waiting_commercial_reconcile'} : defer()
      // Revalidate the durable receipt, operator, source binding and lifecycle after readback.
      const completed = await transaction(pool, async client => {
        const current = await client.query(`SELECT * FROM shared_jobs WHERE ${queued} FOR UPDATE`,identity)
        if (!current.rowCount) throw Error('shared_job_not_claimable')
        await requireWorkerAuthority(client,current.rows[0])
        const binding = await resolveProvisionTarget(client,row.control_tenant_id,job)
        reconcileSharedJob(job,binding,{...current.rows[0].journal,stage:'verified'},{state:'unknown'})
        if (!await revalidateCommercialRestorePublication(client,row.control_tenant_id,snapshot)) return false
        await client.query("UPDATE shared_jobs SET state='verified',journal=jsonb_set(journal,'{stage}','\"verified\"'),lease_until=NULL WHERE id=$1",[id])
        return true
      })
      return completed ? {state:'verified',receipt:row.receipt} : defer()
    } catch (error) {
      if (isTransientDatabaseError(error)) throw error
      const code = error instanceof Error ? error.message : ''
      if (code==='shared_job_not_claimable') return {state:'contended'}
      if (['commercial_authority_changed','shared_worker_stopping','observe_aborted'].includes(code)) return defer()
      return quarantine(quarantineCode(error))
    }
  }
  if(kind.rows[0]?.journal?.stage==='waiting_commercial_reconcile'){
    const row=kind.rows[0],job=bindJob(row.payload)
    if(job.operation!=='restore' || row.state!=='queued' || !row.receipt)throw Error('shared_job_not_claimable')
    return finishCommercialRestore(job,row)
  }
  const claimOnce = () => transaction(pool, async client => {
    const result = await client.query("SELECT * FROM shared_jobs WHERE id=$1 AND state='queued' AND (lease_until IS NULL OR lease_until<=clock_timestamp()) FOR UPDATE", [id])
    if (!result.rowCount) throw new Error('shared_job_not_claimable')
    const row = result.rows[0]
    if (row.payload?.operation === 'capture') return 'capture' as const
    await lockTenantJobs(client, row.control_tenant_id)
    if (!await hasHeavyJobCapacity(client, id)) return 'capacity' as const
    if (await findBlockingJob(client, row.control_tenant_id, { id, aiPush: false })) throw new Error('shared_reconciliation_required')
    try { await requireWorkerAuthority(client, row) }
    catch (error) {
      if (!(error instanceof Error) || error.message !== 'enrollment_authority_invalid') throw error
      await quarantineEnrollment(client, id)
      return null
    }
    if (row.payload?.operation === 'provision') {
      await assertFoundingExecutionRetryAllowed(client, id)
      const generation = await requireFoundingRetryProof(client, row, retryProof, 'claim')
      if (generation) return { retryPreflight: generation }
    }
    const job = bindJob(row.payload)
    if (row.business_key !== businessKey(job) || row.payload_digest !== payloadDigest(job)) throw new Error('shared_job_identity_corrupt')
    const target = await resolveProvisionTarget(client,row.control_tenant_id,job)
    reconcileSharedJob(job,target,row.journal ?? null,{ state:'unknown' })
    const previousFence = Number(row.fence)
    if (!Number.isSafeInteger(previousFence) || previousFence < 0 || previousFence >= Number.MAX_SAFE_INTEGER) throw new Error('shared_fence_invalid')
    const attemptId = randomUUID(), fence = previousFence + 1
    await client.query("UPDATE shared_jobs SET state='running',attempt_id=$1,fence=$2,lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$3", [attemptId,fence,id])
    return { row,job,attemptId,fence }
  })
  let result: Awaited<ReturnType<typeof claimOnce>>
  try {
    result = await claimOnce()
    if (result && typeof result === 'object' && 'retryPreflight' in result) {
      retryGeneration = result.retryPreflight
      // Only an explicit provision retry takes this path. Its first pass changes nothing and releases every lock.
      retryProof = await readFoundingRetryProof(pool, id, adapter.getFoundingRetryEligibility, retryGeneration!)
      result = await claimOnce()
    }
  } catch (error) {
    if (error instanceof Error && error.message.startsWith('founding_execution_')) {
      const attempt = await readFoundingExecution(pool, id)
      if (attempt) await markFoundingExecutionClosing(pool, { binding: attempt.binding })
    }
    if (error instanceof FoundingRetryRefused && retryGeneration) return refuseFoundingRetryClaim(pool, id, error, retryGeneration)
    throw error
  }
  if (result && typeof result === 'object' && 'retryPreflight' in result) throw new Error('founding_retry_job_changed')
  if (result === 'capacity') return { state: 'contended', reason: 'one_off_capacity' }
  const claim = result
  if (claim === 'capture') {
    if (!captures) throw new Error('shared_job_not_claimable')
    return startCaptureJob(pool, id, adapter, captures)
  }
  if (!claim) return { state: 'needs_intervention', reason: 'enrollment_authority_invalid' }
  let foundingExecution: FoundingExecutionProof | undefined
  const owned = async <T>(action: (client: PoolClient, row: Record<string, any>) => Promise<T>, quarantining = false) => transaction(pool, async client => {
    const current = await client.query("SELECT * FROM shared_jobs WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' AND lease_until>clock_timestamp() FOR UPDATE", [id,claim.attemptId,claim.fence])
    if (!current.rowCount) throw new Error('shared_lease_lost')
    await requireWorkerAuthority(client, current.rows[0])
    if (current.rows[0].payload?.operation === 'provision') await requireFoundingRetryProof(client, current.rows[0], retryProof, 'effect')
    // A closing execution denies every enabling step. Recording quarantine only closes the
    // still-owned job; requiring an apply permit here would prevent that closure itself.
    if (foundingExecution && !quarantining) await assertFoundingExecutionCurrent(client, foundingExecution, 'apply')
    const target = await resolveProvisionTarget(client,claim.row.control_tenant_id,claim.job)
    reconcileSharedJob(claim.job,target,current.rows[0].journal,{state:'unknown'})
    return action(client,current.rows[0])
  })
  const assertOwned = async () => {
    if (retryProof) retryProof = await readFoundingRetryProof(pool, id, adapter.getFoundingRetryEligibility, retryGeneration!)
    return owned(async client => {
      await client.query("UPDATE shared_jobs SET lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' AND lease_until>clock_timestamp()", [id,claim.attemptId,claim.fence])
    })
  }
  // `code` names what stopped the job and belongs to the needs_intervention stage only: it is audited with the transition.
  const append = async (stage: 'prepared'|'started'|'needs_intervention', observation: unknown, code?: string) => {
    const appended = await owned(async (client,row) => {
      const journal = { schemaVersion:1,job:claim.job,attemptId:claim.attemptId,sequence:nextSequence(row.journal?.sequence ?? 0),stage }
      await client.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,$4,$5,$6)', [id,claim.attemptId,claim.fence,journal.sequence,stage,{observation}])
      const updated = await client.query("UPDATE shared_jobs SET journal=$1 WHERE id=$2 AND attempt_id=$3 AND fence=$4 AND state='running' AND lease_until>clock_timestamp() RETURNING id", [journal,id,claim.attemptId,claim.fence])
      if (!updated.rowCount) throw new Error('shared_lease_lost')
      if (code) {
        await client.query("UPDATE shared_jobs SET state='needs_intervention',lease_until=NULL WHERE id=$1", [id])
        await auditQuarantine(client,id,claim.job.operation,code)
      }
      return journal
    }, stage === 'needs_intervention')
    if (code) logQuarantine(id,code)
    return appended
  }
  // Why the last observation could not be made; an observation that was made clears it.
  let observeFailure: unknown
  // Reading back a large workspace outlasts the lease, so it is renewed all the while. A renewal that fails is not handled
  // here: the owned step after every observation finds the lease lost and reports it.
  const observe = async () => {
    observeFailure = undefined
    const renewal = setInterval(() => { assertOwned().catch(() => undefined) }, LEASE_RENEWAL_MS)
    try { return await adapter.observe(claim.job,error => { observeFailure = error }) }
    finally { clearInterval(renewal) }
  }
  let journal = claim.row.journal ?? null
  // Set only when adapter.applyFenced itself refused before the runtime gate: no effect ran.
  let fencedRefusal = null as { observation: unknown } | null
  try {
    await assertOwned()
    let observation = await observe()
    const target = await transaction(pool, client => resolveProvisionTarget(client,claim.row.control_tenant_id,claim.job))
    let decision = reconcileSharedJob(claim.job,target,journal,observation)
    if (decision.action === 'persist_intent') {
      journal = await append('prepared',observation)
      decision = reconcileSharedJob(claim.job,target,journal,observation)
    }
    if (decision.action === 'execute') {
      if (retryProof) {
        // Remote source reads stay outside control transactions; the owned step pins the returned deadline again.
        await assertOwned()
      }
      journal = await append('started',observation)
      await assertOwned()
      try {
        if (claim.job.operation === 'provision') {
          const admission = await consumeFoundingExecution(pool, { foundingExecution: adapter.foundingExecution ?? (async () => { throw Error('founding_execution_unavailable') }) }, { jobId: id, attemptId: claim.attemptId, fence: claim.fence })
          if (admission) foundingExecution = { binding: admission.binding, grant: admission.grant }
        }
        await adapter.applyFenced({job:claim.job,attemptId:claim.attemptId,fence:claim.fence,assertOwned,...(claim.job.operation==='provision'?{jobId:id}:{}),...(foundingExecution?{foundingExecution}:{})})
      }
      catch (applyError) {
        if (applyError instanceof Error && applyError.message === 'runtime_writer_present') fencedRefusal = { observation }
        throw applyError
      }
      await assertOwned()
      observation = await observe()
      const freshTarget = await transaction(pool, client => resolveProvisionTarget(client,claim.row.control_tenant_id,claim.job))
      decision = reconcileSharedJob(claim.job,freshTarget,journal,observation)
    }
    if (decision.action !== 'record_verified' && decision.action !== 'replay_verified') {
      await append('needs_intervention',observation,quarantineCode(observeFailure ?? `observed_${(observation as { state: string }).state}`))
      return { state:'needs_intervention' }
    }
    // External readback must not hold control-plane locks. Revalidate current
    // ownership, authority and binding in the short final transaction below.
    await assertOwned()
    observation = await observe()
    const actor = { issuer: claim.row.issuer, actorUid: Number(claim.row.actor_uid) }
    if (subscriptionCapable && claim.job.operation === 'restore') {
      const restore = claim.job
      // Make physical completion durable before any isolated commercial read or
      // repair. A retry can resume from this receipt without repeating the restore.
      const physical = await owned(async (client,row) => {
        const verified = { schemaVersion:1,job:restore,attemptId:claim.attemptId,sequence:nextSequence(row.journal?.sequence ?? 0),stage:'verified' }
        const currentTarget = await resolveProvisionTarget(client,claim.row.control_tenant_id,restore)
        const receipt = verifiedReceipt(restore,currentTarget,verified,observation)
        await finalizeVerifiedRestore(client,restore,actor)
        await client.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,$4,$5,$6)', [id,claim.attemptId,claim.fence,verified.sequence,'verified',{observation,receipt}])
        const updated = await client.query("UPDATE shared_jobs SET state='queued',journal=$1,receipt=$2,lease_until=NULL WHERE id=$3 AND attempt_id=$4 AND fence=$5 AND state='running' AND lease_until>clock_timestamp() RETURNING control_tenant_id,receipt",[{...verified,stage:'waiting_commercial_reconcile'},receipt,id,claim.attemptId,claim.fence])
        if (!updated.rowCount) throw new Error('shared_lease_lost')
        return updated.rows[0]
      })
      return finishCommercialRestore(restore,physical)
    }
    return await owned(async (client,row) => {
      const verified = { schemaVersion:1,job:claim.job,attemptId:claim.attemptId,sequence:nextSequence(row.journal?.sequence ?? 0),stage:'verified' }
      const currentTarget = await resolveProvisionTarget(client,claim.row.control_tenant_id,claim.job)
      const receipt = verifiedReceipt(claim.job,currentTarget,verified,observation)
      await client.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,$4,$5,$6)', [id,claim.attemptId,claim.fence,verified.sequence,'verified',{observation,receipt}])
      await finalizeVerifiedRestore(client,claim.job,actor)
      const updated = await client.query("UPDATE shared_jobs SET journal=$1,receipt=$2,state='verified',lease_until=NULL WHERE id=$3 AND attempt_id=$4 AND fence=$5 AND state='running' AND lease_until>clock_timestamp() RETURNING id", [verified,receipt,id,claim.attemptId,claim.fence])
      if (!updated.rowCount) throw new Error('shared_lease_lost')
      return { state:'verified',receipt }
    })
  } catch (error) {
    if (claim.job.operation === 'provision') {
      const attempt = await readFoundingExecution(pool, id)
      if (attempt) await markFoundingExecutionClosing(pool, { binding: attempt.binding })
    }
    if (retryProof && error instanceof FoundingRetryRefused) {
      return refuseFoundingRetryClaim(pool, id, error, retryGeneration!, { attemptId: claim.attemptId, fence: claim.fence })
    }
    if (error instanceof Error && error.message === 'enrollment_authority_invalid') {
      await transaction(pool, async client => {
        const current = await client.query("SELECT id FROM shared_jobs WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' FOR UPDATE", [id, claim.attemptId, claim.fence])
        if (current.rowCount) await quarantineEnrollment(client, id)
      })
      return { state: 'needs_intervention', reason: 'enrollment_authority_invalid' }
    }
    // runtime_writer_present from applyFenced is refused before the runtime gate is taken, so no
    // effect ran. A non-source job may return to queued with bounded backoff. An approved founding retry
    // cannot authorize another physical generation: retain its original marker and quarantine under ownership.
    // The same code from any other call (observe, finalize) takes the normal path below.
    if (fencedRefusal && error instanceof Error) {
      try {
        if (retryProof || foundingExecution) {
          await append('needs_intervention',fencedRefusal.observation,'runtime_writer_contended')
          return { state:'needs_intervention', reason:'runtime_writer_contended' }
        }
        const retries = Number((await transaction(pool, client => client.query("SELECT count(*) AS n FROM shared_job_events WHERE job_id=$1 AND evidence->>'retry'='runtime_writer_present'", [id]))).rows[0]?.n ?? 0)
        if (retries >= MAX_WRITER_RETRIES) {
          await append('needs_intervention',fencedRefusal.observation,'runtime_writer_contended')
          return { state:'needs_intervention', reason:'runtime_writer_contended' }
        }
        await owned(async (client,row) => {
          const requeued = { schemaVersion:1,job:claim.job,attemptId:claim.attemptId,sequence:nextSequence(row.journal?.sequence ?? 0),stage:'prepared' }
          await client.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,$3,$4,$5,$6)', [id,claim.attemptId,claim.fence,requeued.sequence,'prepared',{observation:fencedRefusal!.observation,retry:'runtime_writer_present'}])
          const updated = await client.query("UPDATE shared_jobs SET state='queued',journal=$1,lease_until=clock_timestamp()+interval '30 seconds' WHERE id=$2 AND attempt_id=$3 AND fence=$4 AND state='running' AND lease_until>clock_timestamp() RETURNING id", [requeued,id,claim.attemptId,claim.fence])
          if (!updated.rowCount) throw new Error('shared_lease_lost')
        })
        console.warn('[shared-worker] job %s requeued (%d/%d): runtime_writer_present', id, retries + 1, MAX_WRITER_RETRIES)
        return { state:'contended', reason:'runtime_writer_present' }
      } catch { /* could not requeue: fall through and quarantine */ }
    }
    // Never repeat an effect on error. Losing the lease prevents all writes;
    // the expiry/reconciliation operator must quarantine that persisted intent.
    try { await append('needs_intervention',{state:'unknown'},quarantineCode(observeFailure ?? error)) } catch { /* retain original error and persisted intent */ }
    throw error
  }
}
