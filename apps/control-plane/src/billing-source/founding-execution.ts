import type { Pool, PoolClient } from 'pg'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import { foundingDigest } from '../shared/founding-payload.js'
import { bindJob, businessKey, payloadDigest } from '../shared/provisioning.js'
import { FOUNDING_EXECUTION_REQUIRED, type SourceClient } from './client.js'
import { reportDelivery, withDeliverySettlementLock } from './writeback.js'
import {
  foundingClosureSchema, foundingExecutionBindingSchema, foundingExecutionGrantSchema, foundingExecutionStateSchema,
  sameExecutionBinding, sameExecutionGrant, validateFoundingExecutionReply,
  type FoundingExecutionBinding, type FoundingExecutionClosure, type FoundingExecutionGrant, type FoundingExecutionProof,
  type FoundingExecutionReply, type FoundingExecutionRequest, type FoundingExecutionState,
} from './founding-execution-wire.js'
export type { FoundingExecutionBinding, FoundingExecutionClosure, FoundingExecutionGrant, FoundingExecutionProof, FoundingExecutionReply, FoundingExecutionRequest, FoundingExecutionState } from './founding-execution-wire.js'
export type FoundingExecutionSource = Pick<SourceClient, 'foundingExecution'>
export type FoundingExecutionAttempt = Readonly<{ binding: FoundingExecutionBinding; grant: FoundingExecutionGrant | null; state: FoundingExecutionState | 'issuing' | 'confirmed_held' }>
export type FoundingExecutionPermit = FoundingExecutionProof & Readonly<{ state: 'consumed' | 'publishing' | 'delivered' | 'confirmed' }>
type Claim = { jobId: string; attemptId: string; fence: number }
type ExecutionRow = Record<string, any>
const permits = new WeakSet<FoundingExecutionPermit>()
const refuse = (code: string): never => { throw Error(`founding_execution_${code}`) }
const proofOf = (attempt: FoundingExecutionAttempt): FoundingExecutionProof => attempt.grant ? Object.freeze({ binding: attempt.binding, grant: attempt.grant }) : refuse('grant_missing')

function fromRow(row: ExecutionRow): FoundingExecutionAttempt {
  const binding = Object.freeze(foundingExecutionBindingSchema.parse({
    subscription_id: Number(row.subscription_id), source_revision: Number(row.source_revision), job_id: row.job_id, request_id: row.request_id,
    control_tenant_id: row.control_tenant_id, attempt_id: row.attempt_id, fence: Number(row.fence), payload_digest: row.payload_digest,
    founding_digest: row.founding_digest, database: row.database_name, filestore: row.filestore, host: row.host,
  }))
  const grant = row.execution_id === null ? null : Object.freeze(foundingExecutionGrantSchema.parse({ execution_id: row.execution_id,
    generation: Number(row.generation), deadline_at: row.deadline_at === null ? null : new Date(row.deadline_at).toISOString().replace('.000Z', 'Z') }))
  const state = row.state === 'issuing' || row.state === 'confirmed_held' ? row.state as 'issuing' | 'confirmed_held' : foundingExecutionStateSchema.parse(row.state)
  return Object.freeze({ binding, grant, state })
}
async function stored(client: Pick<PoolClient, 'query'>, jobId: string, lock = false) {
  const row = (await client.query(`SELECT * FROM billing_source_founding_executions WHERE job_id=$1${lock ? ' FOR UPDATE' : ''}`, [jobId])).rows[0]
  return row ? fromRow(row) : undefined
}
export const readFoundingExecution = (pool: Pick<PoolClient, 'query'>, jobId: string): Promise<FoundingExecutionAttempt | undefined> => stored(pool, jobId)
export async function readTenantFoundingExecution(pool: Pick<PoolClient, 'query'>, controlTenantId: string, lock = false): Promise<FoundingExecutionAttempt | undefined> {
  const row = (await pool.query(`SELECT * FROM billing_source_founding_executions WHERE control_tenant_id=$1${lock ? ' FOR UPDATE' : ''}`, [controlTenantId])).rows[0]
  return row ? fromRow(row) : undefined
}

/** Whether the execution was granted for exactly this provision job. The job's fence may be above the granted one: an expired lease raises it. */
export function executionNamesJob(binding: FoundingExecutionBinding, row: ExecutionRow, host: string): boolean {
  const job = bindJob(row.payload), fence = Number(row.fence)
  return job.operation === 'provision' && row.id === binding.job_id && row.control_tenant_id === binding.control_tenant_id && job.requestId === binding.request_id
    && row.payload_digest === binding.payload_digest && payloadDigest(job) === binding.payload_digest && row.business_key === businessKey(job)
    && job.foundingSha256 === binding.founding_digest && row.attempt_id === binding.attempt_id && Number.isSafeInteger(fence) && fence >= binding.fence
    && job.binding.database === binding.database && job.binding.filestore === binding.filestore && host === binding.host
}

/** Match every original authority in subscription/customer/state/onboarding/job order. A retry marker is never the classifier. */
async function context(client: PoolClient, jobId: string) {
  const identity = (await client.query('SELECT control_tenant_id FROM shared_jobs WHERE id=$1', [jobId])).rows[0]
  if (!identity) return refuse('identity')
  const subscription = (await client.query('SELECT * FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR SHARE', [identity.control_tenant_id])).rows[0]
  const customer = (await client.query('SELECT id,enrollment_request_id FROM customers WHERE tenant_id=$1 FOR SHARE', [identity.control_tenant_id])).rows[0]
  const authority = (await client.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1 FOR SHARE', [identity.control_tenant_id])).rows[0]
  const onboarding = (await client.query('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1 FOR SHARE', [identity.control_tenant_id])).rows[0]
  const row = (await client.query('SELECT * FROM shared_jobs WHERE id=$1 FOR UPDATE', [jobId])).rows[0]
  if (!row) return refuse('identity')
  const job = bindJob(row.payload)
  if (job.operation !== 'provision') return undefined
  const sourceOwned = subscription || authority?.source === 'billing_source'
  if (!sourceOwned && !job.foundingSha256 && !onboarding?.founding_sha256) return undefined
  if (!subscription || authority?.source !== 'billing_source' || !onboarding || !job.foundingSha256 || customer?.enrollment_request_id !== onboarding.request_id) return refuse('identity')
  if (row.control_tenant_id !== identity.control_tenant_id || onboarding.control_tenant_id !== identity.control_tenant_id
    || subscription.control_tenant_id !== identity.control_tenant_id || job.requestId !== onboarding.request_id
    || onboarding.job_id !== row.id || row.business_key !== businessKey(job) || row.payload_digest !== payloadDigest(job)
    || onboarding.job_digest !== row.payload_digest || onboarding.founding_sha256 !== job.foundingSha256
    || row.issuer !== onboarding.issuer || Number(row.actor_uid) !== Number(onboarding.actor_uid)
    || onboarding.database_name !== job.binding.database || onboarding.tenant_slug !== job.binding.tenantId
    || (onboarding.founding ? foundingDigest(onboarding.founding) !== job.foundingSha256 : onboarding.stage !== 'active')) return refuse('identity')
  const target = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE', [identity.control_tenant_id])).rows[0]
  if (!target || target.host !== onboarding.host || target.database_name !== job.binding.database || target.filestore !== job.binding.filestore
    || target.tenant_id !== job.binding.tenantId || target.retired) return refuse('identity')
  const binding = foundingExecutionBindingSchema.parse({ subscription_id: Number(subscription.subscription_id), source_revision: Number(subscription.revision),
    job_id: row.id, request_id: job.requestId, control_tenant_id: row.control_tenant_id, attempt_id: row.attempt_id, fence: Number(row.fence),
    payload_digest: row.payload_digest, founding_digest: job.foundingSha256, database: job.binding.database, filestore: job.binding.filestore, host: onboarding.host })
  return { binding, row, job, subscription, onboarding, target }
}
const databaseNow = async (client: PoolClient): Promise<Date> => (await client.query('SELECT clock_timestamp() AS now')).rows[0].now
function currentSource(current: NonNullable<Awaited<ReturnType<typeof context>>>) {
  if (!['founding', 'active'].includes(current.subscription.status) || current.subscription.pull_seen_revision === null
    || Number(current.subscription.pull_seen_revision) < current.binding.source_revision) return refuse('source_changed')
}

/** Commits the complete immutable identity before a remote issue can happen. There is one physical generation for this founding. */
export async function beginFoundingExecution(pool: Pool, input: Claim): Promise<FoundingExecutionAttempt | undefined> {
  return transaction(pool, async client => {
    const current = await context(client, input.jobId)
    if (!current) return undefined
    currentSource(current)
    const { row, binding } = current
    if (row.state !== 'running' || binding.attempt_id !== input.attemptId || binding.fence !== input.fence
      || !row.lease_until || new Date(row.lease_until) <= await databaseNow(client)) return refuse('identity')
    const old = await stored(client, input.jobId, true)
    if (old) {
      if (!sameExecutionBinding(old.binding, binding)) return refuse('identity')
      if (['closing', 'closed', 'confirmed_held'].includes(old.state)) return refuse('closing')
      return old
    }
    if (current.subscription.snapshot.delivery_state === 'delivered' || current.onboarding.stage === 'active') return refuse('terminal')
    const b = binding
    await client.query(`INSERT INTO billing_source_founding_executions(subscription_id,source_revision,job_id,request_id,control_tenant_id,attempt_id,fence,payload_digest,founding_digest,database_name,filestore,host)
      SELECT subscription_id,source_revision,job_id,request_id,control_tenant_id,attempt_id,fence,payload_digest,founding_digest,database,filestore,host
      FROM jsonb_to_record($1::jsonb) AS b(subscription_id bigint,source_revision bigint,job_id uuid,request_id uuid,control_tenant_id uuid,attempt_id uuid,fence bigint,payload_digest text,founding_digest text,database text,filestore text,host text)`, [b])
    return Object.freeze({ binding: Object.freeze(binding), grant: null, state: 'issuing' as const })
  })
}
export async function assertFoundingExecutionRetryAllowed(client: PoolClient, jobId: string): Promise<void> {
  if (await stored(client, jobId, true)) return refuse('attempt_exists')
}

/** Durable closure intent denies admission without a deadline gate. Publication cleanup may preserve terminal source-success knowledge; it still validates and republishes the registry. */
export async function markFoundingExecutionClosing(pool: Pool, identity: FoundingExecutionProof | { binding: FoundingExecutionBinding }, options: { preserveConfirmed?: boolean; onlyIfUnhealthy?: boolean } = {}): Promise<void> {
  await transaction(pool, async client => {
    // Same lock order as context and source writers; no remote action is performed in this transaction.
    await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [identity.binding.subscription_id])
    await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [identity.binding.job_id])
    const current = await stored(client, identity.binding.job_id, true)
    if (!current || !sameExecutionBinding(current.binding, identity.binding) || ('grant' in identity && current.grant && !sameExecutionGrant(current.grant, identity.grant))) return refuse('identity')
    if (current.state === 'confirmed' || current.state === 'confirmed_held') {
      if (options.preserveConfirmed) return
      return refuse('confirmed')
    }
    if (current.state === 'closed') return
    if (options.onlyIfUnhealthy) {
      const hazard = await client.query(`SELECT 1 FROM shared_jobs j JOIN shared_onboardings o ON o.job_id=j.id
        JOIN billing_source_founding_executions e ON e.job_id=j.id WHERE j.id=$1 AND
        (j.state IN ('needs_intervention','failed') OR o.stage='needs_intervention'
          OR (j.state='running' AND (j.lease_until IS NULL OR j.lease_until<=clock_timestamp()))
          OR e.deadline_at<=clock_timestamp())`, [identity.binding.job_id])
      if (!hazard.rowCount) return
    }
    await client.query("UPDATE billing_source_founding_executions SET state='closing',updated_at=clock_timestamp() WHERE job_id=$1 AND state<>'closed'", [identity.binding.job_id])
    await client.query("UPDATE shared_onboardings SET stage='needs_intervention',error_code='founding_execution_closing' WHERE job_id=$1 AND stage<>'active'", [identity.binding.job_id])
    await client.query("UPDATE tenants SET status='needs_intervention' WHERE id=$1 AND status<>'deleted'", [identity.binding.control_tenant_id])
  })
}

async function recordReply(pool: Pool, request: FoundingExecutionRequest, raw: FoundingExecutionReply): Promise<FoundingExecutionAttempt> {
  return transaction(pool, client => recordReplyOnClient(client, request, raw))
}
async function recordReplyOnClient(client: PoolClient, request: FoundingExecutionRequest, raw: FoundingExecutionReply): Promise<FoundingExecutionAttempt> {
  const reply = validateFoundingExecutionReply(request, raw)
  if (!reply.ok) return refuse(reply.reason)
  await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [request.binding.subscription_id])
  await client.query('SELECT id FROM customers WHERE tenant_id=$1 FOR SHARE', [request.binding.control_tenant_id])
  await client.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1 FOR SHARE', [request.binding.control_tenant_id])
  await client.query('SELECT request_id FROM shared_onboardings WHERE request_id=$1 FOR SHARE', [request.binding.request_id])
  await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [request.binding.job_id])
  const current = await stored(client, request.binding.job_id, true)
  if (!current || !sameExecutionBinding(current.binding, reply.binding) || (current.grant && !sameExecutionGrant(current.grant, reply.grant))) return refuse('identity')
  const result = await client.query(`UPDATE billing_source_founding_executions SET execution_id=$2,generation=$3,deadline_at=$4,
    state=CASE WHEN state IN ('closing','closed','confirmed_held') OR array_position(ARRAY['issuing','issued','consumed','publishing','delivered','confirmed'],state)>array_position(ARRAY['issuing','issued','consumed','publishing','delivered','confirmed'],$5) THEN state ELSE $5 END,updated_at=clock_timestamp() WHERE job_id=$1 RETURNING *`,
  [request.binding.job_id, reply.grant.execution_id, reply.grant.generation, reply.grant.deadline_at, reply.state])
  if (request.action === 'confirm' && reply.state === 'confirmed' && current.state !== 'confirmed') {
    const proof = { binding: reply.binding, grant: reply.grant }
    await confirmedReadback(client, proof, true)
    // This exact source-confirmed generation replaces an unsettled generic packet with fresh delivered feedback.
    // Never acknowledge the older pending/failed packet, clear a deadline hold, or mutate it on confirmation replay.
    await client.query(`UPDATE billing_source_writebacks SET body=$2::jsonb,reported_at=clock_timestamp(),
      next_attempt_at=clock_timestamp(),attempts=0,last_error=NULL
      WHERE subscription_id=$1 AND kind='delivery' AND last_error=$3`,
    [proof.binding.subscription_id, JSON.stringify({ state: 'delivered', workspace_url: `https://${proof.binding.host}` }), FOUNDING_EXECUTION_REQUIRED])
    await reportDelivery(client, { subscriptionId: String(proof.binding.subscription_id), state: 'delivered', workspaceUrl: `https://${proof.binding.host}` })
  }
  return fromRow(result.rows[0])
}
async function exchange(pool: Pool, source: FoundingExecutionSource, request: FoundingExecutionRequest): Promise<FoundingExecutionAttempt> {
  try { return await recordReply(pool, request, await source.foundingExecution(request)) }
  catch (error) { await markFoundingExecutionClosing(pool, { binding: request.binding }); throw error }
}
function permit(proof: FoundingExecutionProof, state: FoundingExecutionPermit['state']): FoundingExecutionPermit {
  const value = Object.freeze({ binding: Object.freeze({ ...proof.binding }), grant: Object.freeze({ ...proof.grant }), state })
  permits.add(value)
  return value
}

export async function consumeFoundingExecution(pool: Pool, source: FoundingExecutionSource, input: Claim): Promise<FoundingExecutionPermit | undefined> {
  let attempt = await beginFoundingExecution(pool, input)
  if (!attempt) return undefined
  try {
    if (!attempt.grant) attempt = await exchange(pool, source, { action: 'issue', binding: attempt.binding })
    if (!['issued', 'consumed'].includes(attempt.state)) return refuse('closing')
    const proof = proofOf(attempt)
    // Recheck durable source and lease after issue, before consume, and again before authorizing a host write.
    await transaction(pool, client => assertCurrent(client, proof, 'apply', ['issued', 'consumed']))
    const consumed = await exchange(pool, source, { action: 'consume', ...proof })
    if (consumed.state !== 'consumed') return refuse('closing')
    await transaction(pool, client => assertFoundingExecutionCurrent(client, proof, 'apply'))
    return permit(proof, 'consumed')
  } catch (error) { await markFoundingExecutionClosing(pool, { binding: attempt.binding }); throw error }
}

async function assertCurrent(client: PoolClient, proof: FoundingExecutionProof, phase: 'apply' | 'publish' | 'deliver', states: readonly string[]) {
  const current = await context(client, proof.binding.job_id)
  if (!current || !sameExecutionBinding(current.binding, proof.binding)) return refuse('identity')
  currentSource(current)
  const execution = await stored(client, proof.binding.job_id, true)
  if (!execution || !sameExecutionBinding(execution.binding, proof.binding) || !execution.grant || !sameExecutionGrant(execution.grant, proof.grant)) return refuse('identity')
  if (!states.includes(execution.state)) return refuse('closing')
  const now = await databaseNow(client)
  if (proof.grant.deadline_at && now.getTime() >= Date.parse(proof.grant.deadline_at)) return refuse('expired')
  const { row } = current
  if (phase === 'apply') {
    if (row.state !== 'running' || !row.lease_until || new Date(row.lease_until) <= now) return refuse('identity')
  } else if (row.state !== 'verified' || row.receipt?.status !== 'verified' || row.receipt?.payloadDigest !== proof.binding.payload_digest
    || row.receipt?.attemptId !== proof.binding.attempt_id) return refuse('unverified')
}
export async function assertFoundingExecutionCurrent(client: PoolClient, proof: FoundingExecutionProof, phase: 'apply' | 'publish' | 'deliver'): Promise<void> {
  await assertCurrent(client, proof, phase, phase === 'apply' ? ['consumed'] : phase === 'publish' ? ['consumed', 'publishing'] : ['publishing', 'delivered'])
}

async function authorizePublication(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof, action: 'publish' | 'deliver', workspaceUrl?: string) {
  try {
    await transaction(pool, client => assertFoundingExecutionCurrent(client, proof, action === 'publish' ? 'publish' : 'deliver'))
    if (action === 'publish' && (await stored(pool, proof.binding.job_id))?.state === 'publishing') {
      // Delivery may have committed at the source before its reply was lost. Never replay an earlier operation over it.
      const status = { action: 'status' as const, ...proof }
      const reply = validateFoundingExecutionReply(status, await source.foundingExecution(status))
      if (!reply.ok) return refuse(reply.reason)
      if (!['publishing', 'delivered'].includes(reply.state)) return refuse('source_changed')
      await recordReply(pool, status, reply)
      const recovered = permit(proof, reply.state as 'publishing' | 'delivered')
      // Recheck the original identity, verified receipt and deadline after the remote read.
      await transaction(pool, client => requireFoundingExecutionPublication(client, recovered, reply.state === 'delivered'))
      return recovered
    }
    const request: FoundingExecutionRequest = action === 'publish' ? { action, ...proof } : { action, ...proof, workspace_url: workspaceUrl! }
    if (action === 'deliver' && workspaceUrl !== `https://${proof.binding.host}`) return refuse('identity')
    const accepted = await exchange(pool, source, request)
    const state = action === 'publish' ? 'publishing' : 'delivered'
    if (accepted.state !== state) return refuse('closing')
    const confirmation = permit(proof, state)
    await transaction(pool, client => requireFoundingExecutionPublication(client, confirmation, action === 'deliver'))
    return confirmation
  } catch (error) { await markFoundingExecutionClosing(pool, proof); throw error }
}
export async function publishFoundingExecution(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof): Promise<FoundingExecutionPermit> {
  return authorizePublication(pool, source, proof, 'publish')
}
export async function completeFoundingExecution(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof, workspaceUrl: string): Promise<FoundingExecutionPermit> {
  return authorizePublication(pool, source, proof, 'deliver', workspaceUrl)
}
/** Reconstructed JSON is not a current source confirmation. This exact in-process response pins every route transaction to its generation. */
export async function requireFoundingExecutionPublication(client: PoolClient, confirmation: FoundingExecutionPermit, completed = false): Promise<void> {
  if (!permits.has(confirmation) || confirmation.state !== (completed ? 'delivered' : 'publishing')) return refuse('unconfirmed')
  await assertCurrent(client, confirmation, completed ? 'deliver' : 'publish', [completed ? 'delivered' : 'publishing'])
}

/** Exact source success discovered after fencing is terminal knowledge, never an enabling permit.
 * Caller must hold publication serialization through verified disabled-file readback and this action. */
export async function reconcileFoundingConfirmationHeld(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof): Promise<boolean> {
  const request = { action: 'status' as const, ...proof }
  const reply = validateFoundingExecutionReply(request, await source.foundingExecution(request))
  if (!reply.ok) return refuse(reply.reason)
  if (reply.state !== 'confirmed') return false
  return transaction(pool, async client => {
    await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [proof.binding.subscription_id])
    await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [proof.binding.job_id])
    const route = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE', [proof.binding.control_tenant_id])).rows[0]
    const current = await stored(client, proof.binding.job_id, true)
    if (!current || !sameExecutionBinding(current.binding, reply.binding) || !current.grant || !sameExecutionGrant(current.grant, reply.grant)) return refuse('identity')
    if (current.state === 'confirmed_held') return true
    if (current.state !== 'closing') return refuse('closing')
    if (!route || route.enabled || route.host !== proof.binding.host || route.database_name !== proof.binding.database || route.filestore !== proof.binding.filestore) return refuse('route_enabled')
    // Source owns its original acceptance timestamp. No new confirmation, clock reset, financial feedback or host effect is issued.
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)',
      ['worker:founding-closure', 'billing_source.founding_confirmation_reconciled', proof.binding.job_id,
        'Exact source success reconciled with route held for manual admission', { binding: reply.binding, grant: reply.grant, sourceState: reply.state, routeDisabled: true, outcome: 'confirmed_held' }])
    await client.query("UPDATE billing_source_founding_executions SET state='confirmed_held',updated_at=clock_timestamp() WHERE job_id=$1", [proof.binding.job_id])
    return true
  })
}

/** Replays an issuing request only to discover its grant and close it; it never returns admission authority. */
export async function recoverFoundingExecutionForClosure(pool: Pool, source: FoundingExecutionSource, jobId: string): Promise<FoundingExecutionProof> {
  let attempt = await stored(pool, jobId)
  if (!attempt) return refuse('missing')
  await markFoundingExecutionClosing(pool, { binding: attempt.binding })
  if (!attempt.grant) attempt = await exchange(pool, source, { action: 'issue', binding: attempt.binding })
  const proof = proofOf(attempt)
  await exchange(pool, source, { action: 'abort', ...proof })
  return proof
}
export async function closeFoundingExecution(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof, rawClosure: FoundingExecutionClosure): Promise<void> {
  const closure = foundingClosureSchema.parse(rawClosure)
  await markFoundingExecutionClosing(pool, proof)
  // The caller owns registry-file readback and the physical immutable stopped receipt. The row must also show its route disabled.
  await transaction(pool, async client => {
    await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [proof.binding.subscription_id])
    await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [proof.binding.job_id])
    const route = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE', [proof.binding.control_tenant_id])).rows[0]
    if (!route || route.enabled || route.host !== proof.binding.host || route.database_name !== proof.binding.database || route.filestore !== proof.binding.filestore) return refuse('route_enabled')
    const row = (await client.query('SELECT * FROM billing_source_founding_executions WHERE job_id=$1 FOR UPDATE', [proof.binding.job_id])).rows[0]
    if (!row) return refuse('identity')
    const current = fromRow(row)
    if (!sameExecutionBinding(current.binding, proof.binding) || !current.grant || !sameExecutionGrant(current.grant, proof.grant)
      || (row.closure_receipt_id && row.closure_receipt_id !== closure.receipt_id)) return refuse('identity')
    // Pin the exact stopped receipt before requesting source close: a lost close response keeps the same recoverable request.
    await client.query('UPDATE billing_source_founding_executions SET closure_receipt_id=$2,updated_at=clock_timestamp() WHERE job_id=$1', [proof.binding.job_id, closure.receipt_id])
  })
  await exchange(pool, source, { action: 'abort', ...proof })
  await exchange(pool, source, { action: 'close', ...proof, closure })
  const readback = await readbackFoundingExecution(pool, source, proof)
  if (!readback.ok || readback.state !== 'closed') return refuse('closure_unconfirmed')
  await transaction(pool, async client => {
    await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [proof.binding.job_id])
    const current = await stored(client, proof.binding.job_id, true)
    if (!current || !sameExecutionBinding(current.binding, proof.binding) || !current.grant || !sameExecutionGrant(current.grant, proof.grant)) return refuse('identity')
    await client.query("UPDATE billing_source_founding_executions SET state='closed',closure_receipt_id=$2,updated_at=clock_timestamp() WHERE job_id=$1", [proof.binding.job_id, closure.receipt_id])
  })
}


/** Source readback checks this exact binding/generation; a response lost after close retains durable closing + stopped receipt. */
export async function readbackFoundingExecution(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof): Promise<FoundingExecutionReply> {
  const request = { action: 'status' as const, ...proof }
  try {
    const reply = validateFoundingExecutionReply(request, await source.foundingExecution(request))
    await recordReply(pool, request, reply)
    return reply
  } catch (error) { await markFoundingExecutionClosing(pool, proof); throw error }
}

/** The registry's classifier and final gate; an existing healthy delivered workspace has its ordinary service lifecycle. */
export async function requireFoundingRegistryPublication(client: PoolClient, controlTenantId: string, confirmation?: FoundingExecutionPermit): Promise<boolean> {
  const subscription = (await client.query('SELECT * FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR SHARE', [controlTenantId])).rows[0]
  await client.query('SELECT id FROM customers WHERE tenant_id=$1 FOR SHARE', [controlTenantId])
  const state = (await client.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1 FOR SHARE', [controlTenantId])).rows[0]
  const onboarding = (await client.query('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1 FOR SHARE', [controlTenantId])).rows[0]
  if (!onboarding?.job_id) {
    if (state?.source === 'billing_source' && onboarding) return refuse('identity')
    return false
  }
  const row = (await client.query('SELECT * FROM shared_jobs WHERE id=$1 FOR UPDATE', [onboarding.job_id])).rows[0]
  const execution = await readTenantFoundingExecution(client, controlTenantId)
  if (execution && ['closing','closed','confirmed_held'].includes(execution.state)) return refuse('closing')
  const protectedSource = subscription || state?.source === 'billing_source' || onboarding.founding_sha256 || execution
  if (!protectedSource) return false
  const verified = row?.state === 'verified' && row.payload_digest === onboarding.job_digest && row.receipt?.status === 'verified'
    && row.receipt?.payloadDigest === row.payload_digest
  if (onboarding.stage === 'active' && verified && (execution?.state === 'confirmed' || (!execution && subscription?.snapshot.delivery_state === 'delivered'))) return false
  if (!execution) return refuse('missing')
  if (!confirmation || confirmation.binding.control_tenant_id !== controlTenantId) return refuse('unconfirmed')
  await requireFoundingExecutionPublication(client, confirmation, true)
  return true
}

/** Only abandoned/uncertain generations and expired unsettled publication enter automatic closure; verified early delivery stays ordinary. */
const closureDue = `(e.state='closing' OR (e.state IN ('issuing','issued','consumed') AND (j.state NOT IN ('running','verified')
  OR (j.state='running' AND (j.lease_until IS NULL OR j.lease_until<=clock_timestamp()))))
  OR (e.state IN ('publishing','delivered') AND e.deadline_at IS NOT NULL AND e.deadline_at<=clock_timestamp()))`
export async function pendingFoundingExecutionClosures(pool: Pool, limit = 20): Promise<FoundingExecutionAttempt[]> {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100) return refuse('limit')
  const rows = (await pool.query(`SELECT e.* FROM billing_source_founding_executions e JOIN shared_jobs j ON j.id=e.job_id JOIN shared_onboardings o ON o.request_id=e.request_id
    WHERE ${closureDue}
    ORDER BY e.updated_at,e.created_at,e.job_id LIMIT $1`, [limit])).rows
  return rows.map(fromRow)
}

/** Claim one still-eligible generation under the normal lock order, rotating its durable queue turn before any fallible closure work. */
export async function claimFoundingExecutionClosure(pool: Pool, attempt: FoundingExecutionAttempt): Promise<boolean> {
  return transaction(pool, async client => {
    await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [attempt.binding.subscription_id])
    await client.query('SELECT id FROM shared_jobs WHERE id=$1 FOR UPDATE', [attempt.binding.job_id])
    const current = await stored(client, attempt.binding.job_id, true)
    if (!current || !sameExecutionBinding(current.binding, attempt.binding) || (attempt.grant && (!current.grant || !sameExecutionGrant(current.grant, attempt.grant)))) return false
    const due = await client.query(`SELECT 1 FROM billing_source_founding_executions e JOIN shared_jobs j ON j.id=e.job_id
      WHERE e.job_id=$1 AND ${closureDue}`, [attempt.binding.job_id])
    if (!due.rowCount) return false
    await client.query("UPDATE billing_source_founding_executions SET state='closing',updated_at=clock_timestamp() WHERE job_id=$1", [attempt.binding.job_id])
    return true
  })
}


/** Readback of the exact physical generation and its now-active durable route. Actual registry file readback is the trusted caller's prerequisite. */
async function confirmedReadback(client: PoolClient, proof: FoundingExecutionProof, confirmed: boolean): Promise<void> {
  await client.query('SELECT subscription_id FROM billing_source_subscriptions WHERE subscription_id=$1 FOR SHARE', [proof.binding.subscription_id])
  await client.query('SELECT id FROM customers WHERE tenant_id=$1 FOR SHARE', [proof.binding.control_tenant_id])
  await client.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1 FOR SHARE', [proof.binding.control_tenant_id])
  const onboarding = (await client.query('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1 FOR SHARE', [proof.binding.control_tenant_id])).rows[0]
  const row = (await client.query('SELECT * FROM shared_jobs WHERE id=$1 FOR UPDATE', [proof.binding.job_id])).rows[0]
  const target = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 FOR SHARE', [proof.binding.control_tenant_id])).rows[0]
  const tenant = (await client.query('SELECT status FROM tenants WHERE id=$1 FOR SHARE', [proof.binding.control_tenant_id])).rows[0]
  const execution = await stored(client, proof.binding.job_id, true)
  if (!execution || !sameExecutionBinding(execution.binding, proof.binding) || !execution.grant || !sameExecutionGrant(execution.grant, proof.grant)) return refuse('identity')
  if (execution.state !== 'confirmed' && (confirmed || execution.state !== 'delivered')) return refuse('closing')
  if (!onboarding || onboarding.stage !== 'active' || onboarding.job_id !== proof.binding.job_id || onboarding.request_id !== proof.binding.request_id
    || onboarding.control_tenant_id !== proof.binding.control_tenant_id || onboarding.job_digest !== proof.binding.payload_digest
    || onboarding.founding_sha256 !== proof.binding.founding_digest || tenant?.status !== 'active'
    || !row || row.state !== 'verified' || row.control_tenant_id !== proof.binding.control_tenant_id || row.attempt_id !== proof.binding.attempt_id
    || Number(row.fence) !== proof.binding.fence || row.payload_digest !== proof.binding.payload_digest || row.receipt?.status !== 'verified'
    || row.receipt?.payloadDigest !== proof.binding.payload_digest || row.receipt?.attemptId !== proof.binding.attempt_id
    || !target?.enabled || target.retired || target.host !== proof.binding.host || target.database_name !== proof.binding.database || target.filestore !== proof.binding.filestore) return refuse('unverified')
  const job = bindJob(row.payload)
  if (job.operation !== 'provision' || job.requestId !== proof.binding.request_id || job.foundingSha256 !== proof.binding.founding_digest
    || row.business_key !== businessKey(job) || payloadDigest(job) !== proof.binding.payload_digest || job.binding.tenantId !== target.tenant_id
    || Number(target.registry_revision) !== job.binding.registryRevision + 1) return refuse('identity')
}

/** Read-only recovery after cleanup validates the original physical generation without restoring personal data. */
export async function requireCleanedFoundingObservation(client: PoolClient, jobId: string, job: SharedJob): Promise<FoundingExecutionProof> {
  const current = await context(client, jobId)
  const execution = await stored(client, jobId, true)
  if (!current || !execution?.grant || !['delivered', 'confirmed'].includes(execution.state)
    || current.onboarding.stage !== 'active' || current.onboarding.founding !== null
    || job.operation !== 'provision' || job.foundingSha256 !== execution.binding.founding_digest
    || payloadDigest(job) !== execution.binding.payload_digest
    // A later source revision grants no new physical identity or admission.
    || !sameExecutionBinding({ ...current.binding, source_revision: execution.binding.source_revision }, execution.binding)) return refuse('identity')
  const proof = { binding: execution.binding, grant: execution.grant }
  await confirmedReadback(client, proof, execution.state === 'confirmed')
  return proof
}

/** A source-confirmed replay remains ordinary service even if its original deadline has passed; the source owns the acceptance timestamp. */
export async function requireFoundingExecutionConfirmation(client: PoolClient, confirmation: FoundingExecutionPermit): Promise<void> {
  if (!permits.has(confirmation) || confirmation.state !== 'confirmed') return refuse('unconfirmed')
  await confirmedReadback(client, confirmation, true)
}

/** Confirm only after exact enabled-file readback and the local active transaction. A lost response is resolved with one read-only status call. */
export async function confirmFoundingExecution(pool: Pool, source: FoundingExecutionSource, proof: FoundingExecutionProof): Promise<FoundingExecutionPermit> {
  try {
    await transaction(pool, client => confirmedReadback(client, proof, false))
    // First discover a confirmation whose response was lost. Its source-owned acceptance may precede later snapshot/deadline changes.
    const status = { action: 'status' as const, ...proof }
    let reply = validateFoundingExecutionReply(status, await source.foundingExecution(status))
    if (!reply.ok) return refuse(reply.reason)
    if (reply.state !== 'confirmed') {
      if (reply.state !== 'delivered') return refuse('source_changed')
      await transaction(pool, async client => {
        await assertCurrent(client, proof, 'deliver', ['delivered'])
        await confirmedReadback(client, proof, false)
      })
      const request = { action: 'confirm' as const, ...proof }
      try { reply = validateFoundingExecutionReply(request, await source.foundingExecution(request)) }
      catch { reply = validateFoundingExecutionReply(status, await source.foundingExecution(status)) }
    }
    if (!reply.ok) return refuse(reply.reason)
    if (reply.state !== 'confirmed') return refuse('expired')
    const accepted = await withDeliverySettlementLock(pool, String(proof.binding.subscription_id),
      client => recordReplyOnClient(client, { action: 'confirm', ...proof }, reply), { transaction: true })
    if (accepted.state !== 'confirmed') return refuse('closing')
    const confirmation = permit(proof, 'confirmed')
    await transaction(pool, client => requireFoundingExecutionConfirmation(client, confirmation))
    return confirmation
  } catch (error) {
    const current = await readFoundingExecution(pool, proof.binding.job_id)
    if (current?.state !== 'confirmed') await markFoundingExecutionClosing(pool, proof)
    throw error
  }
}
