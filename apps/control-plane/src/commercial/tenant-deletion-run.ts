import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { TENANT_DELETION_HOLD_HOURS, TENANT_DELETION_LAST_CALL_HOURS, type TenantDeletionStepName } from '@liwan/commercial-contracts'
import type { Config } from '../config.js'
import { eraseSnapshot } from '../billing-source/founding-state.js'
import { transaction } from '../db.js'
import { publishRegistryMutation } from '../shared/registry-store.js'
import { tenantDeletionActor, type DeletionAuthorityMode } from '../shared/tenant-deletion-authority.js'
import { lockTenantJobs } from '../shared/job-store.js'
import { beginTenantStorageDrop, finishTenantStorageDrop } from '../shared/tenant-storage.js'
import { enqueueOutbox } from './outbox.js'
import { isLocalCapture } from './mail-adapter.js'
import type { PaymentAdapter } from './payment-adapter.js'
import { removePaymentMethod } from './payment-method-removal.js'
import { audited, DELETION_SYSTEM_ACTOR, lockCustomerDeletion, TENANT_DELETION_NOTICE_KIND, type DeletionNoticePayload } from './tenant-deletion.js'
import type { ArmBinding, AssertOwned, DeletionEffects, DropStage } from './tenant-deletion-effects.js'
import { buildDeletionPlan, deletionPrechecks, immediateAlert, noticeKey, noticeKeySql, planDigestOf, type DeletionPlan, type EffectPlan } from './tenant-deletion-plan.js'
import { enqueueTokenDeletion } from './payment-token-deletion.js'
import { lockPaymentTokenWrites, openPaymentToken, PaymentTokenKeyUnavailable, PaymentTokenUnreadable, TOKEN_DELETE_KIND } from './payment-token.js'

/** A runner owns one request for this long, renewed at every permit and heartbeat; a crashed runner's lease runs out and another takes over with a higher fence. */
export const DELETION_LEASE_SECONDS = 120
/** A failed step waits this long after its first, second, third, fourth and later failure. */
export const DELETION_BACKOFF_MINUTES = [1, 5, 30, 120, 360] as const
/** A deferral (a check that is not met yet) is looked at again after this long. */
export const DELETION_DEFER_MINUTES = 15
export const DELETION_STUCK_FAILURES = 5
export const DELETION_STUCK_HOURS = 24
/** A saved card the provider will not delete is retried this many times or this long, then the deletion goes on and the vendor is alerted. */
export const CARD_DELETE_MAX_TRIES = 12
/** The final mail has this long to be sent before the contacts are anonymised anyway (with an alert). */
export const FINAL_MAIL_DAYS = 7
/** A last call is not sent for a hold with less than this left; the preflight then extends the hold so the notice is delivered its full 24 hours before. */
export const LAST_CALL_MIN_REMAINING_HOURS = 2
const OFFSITE_SETTLE_SECONDS = 60
/**
 * How long after access was stopped a backup capture that began before it may still upload: longer than any capture may live (`MAXIMUM_JOB_SECONDS` in
 * `deploy/backup/watch.py`, 24 hours). `deploy/test_backup_deletion_drain.py` compares the two.
 */
const CAPTURE_DRAIN_SECONDS = 25 * 3600
const KILL_SWITCH_OFF = 'kill_switch_off'
const DRY_RUN_EVERY_HOURS = 1
/** Keys of a closed outbox payload or an audit record that name a recipient, a person or a secret code. */
const PERSONAL_KEYS = ['to', 'email', 'recipient', 'admin_login', 'previous_admin_login', 'previous', 'current', 'admin_name', 'login', 'mobile', 'phone', 'code', 'token', 'client_address', 'address_hash', 'error', 'operator_reason']

/** The kill switch: nothing destructive runs unless this is exactly `true`. */
export type TenantDeletionDisabledReason = 'kill_switch_off' | 'mail_host_unset' | 'local_mail_capture'
/**
 * Whether the runner may run destructively, and if not why. Besides the kill switch, the mail host must be a real one: a local capture host (localhost, mailpit)
 * accepts every mail, so "delivered" would prove nothing about the customer having been warned.
 */
export function tenantDeletionMode(env: Record<string, string | undefined>): { enabled: boolean; reason: TenantDeletionDisabledReason | null } {
  if (env.LIWAN_TENANT_DELETION_ENABLED !== 'true') return { enabled: false, reason: 'kill_switch_off' }
  const host = env.LIWAN_MAIL_SMTP_HOST?.trim()
  if (!host) return { enabled: false, reason: 'mail_host_unset' }
  if (isLocalCapture(host)) return { enabled: false, reason: 'local_mail_capture' }
  return { enabled: true, reason: null }
}

export type TenantDeletionDeps = {
  pool: Pool; config: Config; effects: DeletionEffects
  /** The kill switch (`LIWAN_TENANT_DELETION_ENABLED`): while false nothing destructive runs and only "would do" lines are recorded. */
  enabled: boolean
  registryPath: string
  paymentAdapter?: PaymentAdapter
  signal?: AbortSignal
  log?: (message: string, error?: unknown) => void
}
/** `armHandled`: the requests this scheduler pass's arm pass asked the gate about (or found the gate full for); only `advance` sets it. */
type Ctx = TenantDeletionDeps & { id: string; customerId: string; fence: number; armHandled?: ReadonlySet<string> }
type Row = Record<string, any> & { id: string; customer_id: string; due_marked_at: Date }
type Outcome = { evidence?: Record<string, unknown>; keepAlert?: boolean } | { defer: string; alert?: boolean; /** The wait is bounded by its own clock, so the 24 hour stuck rule does not apply. */ bounded?: boolean; evidence?: Record<string, unknown> } | { skip: string; evidence?: Record<string, unknown>; keepAlert?: boolean }
type StepInfo = { attempts: number; failures: number; elapsedHours: number }

class LeaseLost extends Error { constructor() { super('deletion_lease_lost') } }
/** The request moved on (withdrawn, finished by another runner): the run stops quietly and records nothing. */
class StateChanged extends Error { constructor() { super('deletion_state_changed') } }

const STEP_STATES: Record<TenantDeletionStepName, string[]> = {
  preflight: ['due', 'deleting'], stop_access: ['deleting'], unbind_relay: ['deleting'], clean_telephony: ['deleting'], commit: ['deleting'], delete_cards: ['deleting'], remove_storage: ['deleting'],
  drop_database: ['deleting'], remove_filestore: ['deleting'], remove_restore_copies: ['deleting'], purge_local_backups: ['deleting'], purge_offsite: ['deleting'],
  remove_side_files: ['deleting'], clean_registry_rows: ['deleting'], finish: ['deleting', 'deleted'], anonymise_contacts: ['deleted'], reinstate: ['withdrawn'],
}
const codeOf = (error: unknown) => error instanceof Error && /^[a-z0-9_]{1,64}$/.test(error.message) ? error.message : 'step_failed'
const planOf = (row: Row): DeletionPlan => row.plan as DeletionPlan

/**
 * Queues the last-call notice of every request in its hold, once per hold, `TENANT_DELETION_LAST_CALL_HOURS` before the hold ends. A hold with less than
 * LAST_CALL_MIN_REMAINING_HOURS left is not warned (a notice that late is no call at all): the preflight extends such a hold until the notice has been delivered its full time before.
 */
export async function queueLastCalls(pool: Pool): Promise<number> {
  const rows = (await pool.query(`SELECT id,hold_notice_seq FROM tenant_deletion_requests WHERE state='due' AND hold_until > now() + make_interval(hours => $2)
    AND hold_until - make_interval(hours => $1) <= now()`, [TENANT_DELETION_LAST_CALL_HOURS, LAST_CALL_MIN_REMAINING_HOURS])).rows as { id: string; hold_notice_seq: number }[]
  let queued = 0
  for (const { id, hold_notice_seq: seq } of rows) if (await enqueueOutbox(pool, { kind: TENANT_DELETION_NOTICE_KIND, aggregate_id: id, dedupe_key: noticeKey('last_call', id, seq), payload: { type: 'last_call', request_id: id, seq } satisfies DeletionNoticePayload })) queued++
  return queued
}

/** Takes the lease of one request in one of `states`: a higher fence and a lease; null when another runner holds it or the state does not match. */
async function claimLease(pool: Pool, id: string, states: string[]): Promise<{ customerId: string; fence: number } | null> {
  const ref = (await pool.query('SELECT customer_id FROM tenant_deletion_requests WHERE id=$1', [id])).rows[0]
  if (!ref) return null
  return transaction(pool, async client => {
    await lockCustomerDeletion(client, ref.customer_id)
    const claimed = (await client.query(`UPDATE tenant_deletion_requests SET fence=fence+1,lease_until=now() + make_interval(secs => $3) WHERE id=$1 AND state=ANY($2::text[])
      AND (lease_until IS NULL OR lease_until <= now()) RETURNING fence`, [id, states, DELETION_LEASE_SECONDS])).rows[0]
    return claimed ? { customerId: ref.customer_id as string, fence: Number(claimed.fence) } : null
  })
}

/**
 * One short transaction that owns the request: the customer deletion lock, the subscription row, then the tenant's job lock, in that order, then the request row.
 * It checks the lease and the fence, so a runner that lost either writes nothing. Effects never run inside it.
 */
async function withTx<T>(ctx: Ctx, action: (client: PoolClient, row: Row, tenantId: string | null) => Promise<T>, options?: { paymentTokenWrite: true }): Promise<T> {
  return transaction(ctx.pool, async client => {
    if (options?.paymentTokenWrite) await lockPaymentTokenWrites(client)
    await lockCustomerDeletion(client, ctx.customerId)
    const tenantId: string | null = (await client.query('SELECT tenant_id FROM customers WHERE id=$1', [ctx.customerId])).rows[0]?.tenant_id ?? null
    await client.query('SELECT id FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [ctx.customerId])
    if (tenantId) await lockTenantJobs(client, tenantId)
    const row = (await client.query('SELECT *,(lease_until > now()) AS leased FROM tenant_deletion_requests WHERE id=$1 FOR UPDATE', [ctx.id])).rows[0]
    if (!row || Number(row.fence) !== ctx.fence || row.leased !== true) throw new LeaseLost()
    return action(client, row, tenantId)
  })
}

/**
 * The check an effect makes before its first change and on every heartbeat: the lease is renewed only while this runner still holds the fence and the request is
 * `deleting` with the plan digest that was frozen (and, after the point of no return, committed). Anything else stops the effect.
 */
function ownership(ctx: Ctx, digest: string, committed: boolean): AssertOwned {
  return async () => {
    const renewed = await ctx.pool.query(`UPDATE tenant_deletion_requests SET lease_until=now() + make_interval(secs => $4) WHERE id=$1 AND fence=$2 AND lease_until > now()
      AND state='deleting' AND plan_digest=$3 AND ($5::boolean IS FALSE OR committed_at IS NOT NULL)`, [ctx.id, ctx.fence, digest, DELETION_LEASE_SECONDS, committed])
    if (!renewed.rowCount) throw new LeaseLost()
  }
}

async function markStuck(client: PoolClient, row: Row, step: string, code: string) {
  const stuck = `${step}:${code}`
  if (row.stuck_code === stuck) return
  await client.query('UPDATE tenant_deletion_requests SET stuck_at=now(),stuck_code=$2 WHERE id=$1', [row.id, stuck])
  await audited(client, { actor: DELETION_SYSTEM_ACTOR, client_address: null }, 'tenant_deletion.stuck', row.customer_id, '', { request_id: row.id, step, code })
}

/**
 * Runs one step of the ledger: it is recorded `running` with its intent, the body observes and acts, and the step is recorded `done` with its evidence, so a crash
 * resumes at the step without repeating a finished one. A deferral is not a failure; a failure backs off and, after DELETION_STUCK_FAILURES in a row or
 * DELETION_STUCK_HOURS in one step, flags the request stuck for the vendor.
 */
async function runStep(ctx: Ctx, name: TenantDeletionStepName, intent: string, body: (info: StepInfo) => Promise<Outcome>): Promise<'done' | 'wait' | 'abort'> {
  const start = await withTx(ctx, async (client, row) => {
    if (!STEP_STATES[name].includes(row.state)) return { status: 'abort' as const }
    if (row.plan && planDigestOf(row.plan) !== row.plan_digest) { await markStuck(client, row, name, 'plan_digest_mismatch'); return { status: 'abort' as const } }
    const prev = (await client.query('SELECT *,(next_attempt_at > now()) AS waiting,extract(epoch FROM (now() - started_at)) / 3600 AS hours FROM tenant_deletion_steps WHERE request_id=$1 AND step=$2 FOR UPDATE', [ctx.id, name])).rows[0]
    if (prev && (prev.state === 'done' || (prev.state === 'skipped' && prev.error_code !== KILL_SWITCH_OFF))) return { status: 'done' as const }
    if (prev?.waiting) return { status: 'wait' as const }
    const fresh = !prev || prev.error_code === KILL_SWITCH_OFF
    const upserted = (await client.query(`INSERT INTO tenant_deletion_steps(request_id,step,state,intent,attempts,started_at) VALUES($1,$2,'running',$3,1,now())
      ON CONFLICT (request_id,step) DO UPDATE SET state='running',intent=$3,attempts=tenant_deletion_steps.attempts+1,finished_at=NULL,error_code=NULL,next_attempt_at=NULL,
        started_at=CASE WHEN $4::boolean THEN now() ELSE COALESCE(tenant_deletion_steps.started_at,now()) END,
        failures=CASE WHEN $4::boolean THEN 0 ELSE tenant_deletion_steps.failures END
      RETURNING attempts,failures`, [ctx.id, name, intent, fresh])).rows[0]
    return { status: 'run' as const, info: { attempts: upserted.attempts, failures: upserted.failures, elapsedHours: fresh ? 0 : Number(prev.hours ?? 0) } }
  })
  if (start.status !== 'run') return start.status
  let outcome: Outcome
  try { outcome = await body(start.info) }
  catch (error) {
    if (error instanceof LeaseLost) throw error
    if (error instanceof StateChanged) return 'abort'
    const code = codeOf(error)
    ctx.log?.(`tenant deletion step ${name} failed with ${code}`, error)
    await withTx(ctx, async (client, row) => {
      const failures = start.info.failures + 1
      // The gate refuses an unarmed deletion the same way when it has no seat for it: the code that says why stays.
      const shown = code === 'deletion_unarmed' && String(row.stuck_code ?? '').endsWith(`:${ARM_LIMIT}`) ? ARM_LIMIT : code
      await client.query(`UPDATE tenant_deletion_steps SET state='failed',failures=$3,error_code=$4,next_attempt_at=now() + make_interval(mins => $5) WHERE request_id=$1 AND step=$2`,
        [ctx.id, name, failures, shown, DELETION_BACKOFF_MINUTES[Math.min(failures, DELETION_BACKOFF_MINUTES.length) - 1]])
      if (failures >= DELETION_STUCK_FAILURES || start.info.elapsedHours >= DELETION_STUCK_HOURS) await markStuck(client, row, name, shown)
    })
    return 'wait'
  }
  return withTx(ctx, async (client, row) => {
    if ('defer' in outcome) {
      // A bounded wait does not count towards DELETION_STUCK_HOURS: it clears the step's clock, which starts again at the next attempt.
      await client.query(`UPDATE tenant_deletion_steps SET state='pending',error_code=$3,next_attempt_at=now() + make_interval(mins => $4),evidence=$5::jsonb,
        started_at=CASE WHEN $6::boolean THEN NULL ELSE started_at END WHERE request_id=$1 AND step=$2`,
        [ctx.id, name, outcome.defer, DELETION_DEFER_MINUTES, JSON.stringify(outcome.evidence ?? {}), outcome.bounded === true])
      if (outcome.alert || immediateAlert(outcome.defer) || (!outcome.bounded && start.info.elapsedHours >= DELETION_STUCK_HOURS)) await markStuck(client, row, name, outcome.defer)
      return 'wait' as const
    }
    const skipReason = 'skip' in outcome ? outcome.skip : null
    await client.query(`UPDATE tenant_deletion_steps SET state=$3,error_code=$4,finished_at=now(),next_attempt_at=NULL,evidence=$5::jsonb WHERE request_id=$1 AND step=$2`,
      [ctx.id, name, skipReason ? 'skipped' : 'done', skipReason, JSON.stringify(outcome.evidence ?? {})])
    if (!('keepAlert' in outcome && outcome.keepAlert)) await client.query(`UPDATE tenant_deletion_requests SET stuck_at=NULL,stuck_code=NULL WHERE id=$1 AND stuck_code LIKE $2`, [ctx.id, `${name}:%`])
    return 'done' as const
  })
}

const dueNotice = (type: DeletionNoticePayload['type'], id: string, seq = 1, reason?: 'restore') => ({ kind: TENANT_DELETION_NOTICE_KIND, aggregate_id: id, dedupe_key: noticeKey(type, id, seq), payload: { type, request_id: id, seq, ...(reason ? { reason } : {}) } satisfies DeletionNoticePayload })
const SYSTEM = { actor: DELETION_SYSTEM_ACTOR, client_address: null }
const DESTRUCTIVE_STAGES = ['drop_database', 'remove_filestore', 'remove_restore_copies', 'purge_local_backups', 'remove_side_files'] as const
const LEASE_CODES = ['deletion_lease_lost', 'deletion_worker_stopping']

/** The check an effect makes before its first change while the request is not yet `deleting` (the identity gate of the preflight): the lease and the fence only. */
function leaseOwned(ctx: Ctx, states: string[]): AssertOwned {
  return async () => {
    const renewed = await ctx.pool.query(`UPDATE tenant_deletion_requests SET lease_until=now() + make_interval(secs => $3) WHERE id=$1 AND fence=$2 AND lease_until > now() AND state=ANY($4::text[])`,
      [ctx.id, ctx.fence, DELETION_LEASE_SECONDS, states])
    if (!renewed.rowCount) throw new LeaseLost()
  }
}

type Gate = { defer: string; alert: boolean; bounded?: boolean; evidence?: Record<string, unknown> } | { evidence: Record<string, unknown> }

const ARM_LIMIT = 'deletion_arm_limit'
/** Matches the stuck code of any step while the gate has no free seat for the request (`<step>:deletion_arm_limit`). */
const ARM_LIMIT_STUCK = `%:${ARM_LIMIT}`
/** How long past its `matureAt` the gate may still answer `maturing` before that is worth an alert (a skewed or stopped gate clock). */
const ARM_MATURE_MARGIN_SECONDS = 3600

/** The keys the gate's deletion ledger binds this deletion to: the same plan the effects receive, so a ledger entry names exactly what the runner will delete. */
const armBindingOf = (plan: DeletionPlan): ArmBinding =>
  ({ tenantId: plan.effect.tenantId, requestId: plan.effect.requestId, controlTenantId: plan.effect.controlTenantId, database: plan.effect.database, offsitePrefix: plan.offsite.prefix })

/**
 * Asks the gate whether it would let this deletion's destructive effects run, before anything is stopped or committed (and before the first real `stamp_marker`, which
 * the gate counts as destructive). An entry whose delay has not passed defers quietly and is looked at again, for as long as the gate's own `matureAt` (plus a margin) allows:
 * it is not the 24 hour rule that ends such a wait. No entry is `deletion_arm_limit` when the arm pass found the gate full; for a request this pass's arm pass did not ask about
 * (it was blocked a moment ago, or over the per-pass cap) it defers quietly, and the next pass arms it. Not armed after the arm pass asked, or armed for something else, alerts.
 */
async function armDeferral(ctx: Ctx, plan: DeletionPlan): Promise<Extract<Gate, { defer: string }> | null> {
  const status = await ctx.effects.status(armBindingOf(plan))
  if (status.state === 'armed') return null
  if (status.state === 'maturing') {
    const overdue = Date.now() / 1000 > status.matureAt + ARM_MATURE_MARGIN_SECONDS
    return { defer: 'deletion_arm_maturing', alert: overdue, bounded: !overdue, evidence: { arm: status } }
  }
  if (status.state === 'unarmed') {
    const full = (await ctx.pool.query('SELECT 1 FROM tenant_deletion_requests WHERE id=$1 AND stuck_code LIKE $2', [ctx.id, ARM_LIMIT_STUCK])).rowCount
    if (full) return { defer: ARM_LIMIT, alert: true, evidence: { arm: status } }
    return { defer: 'deletion_unarmed', alert: ctx.armHandled?.has(ctx.id) === true, evidence: { arm: status } }
  }
  return { defer: 'deletion_binding_mismatch', alert: true, evidence: { arm: status } }
}

/**
 * The gate that proves, before anything is stopped or committed, that the plan names this tenant's database and that every destructive stage would pass:
 * `verify` must answer `ok`, then a dry run of every destructive stage and of the two purges that run later through the network effect gate (off-site and telephony),
 * so a missing network gate, a missing key or a refused scope stops the deletion here and not after the commit. Any refusal defers with its code and alerts the vendor; the request stays withdrawable.
 * `absent` is not acceptable here: a database already gone is expected only after the commit.
 *
 * A tenant with no marker is stamped only when it was created before the marker requirement (`control_plane_state.marker_required_since`, written by the migration that
 * introduced it) and only after a clean dry run of the stamp; the real stamp is audited with the database, the plan digest and the effect's own checks, and returned
 * as evidence for the step ledger. A newer tenant with no marker is a refusal for an operator, and nothing is written.
 *
 * The gate's deletion ledger comes first: the real stamp and every later destructive effect need a matured entry, so a deletion that is not armed (or still maturing) defers here.
 */
async function verifyIdentity(ctx: Ctx, plan: DeletionPlan, assertOwned: AssertOwned): Promise<Gate> {
  const effect = plan.effect
  const digest = planDigestOf(effect)
  // The heartbeat of an effect is slower than most dry runs, so ownership is proven before each one too: a request withdrawn meanwhile starts no other effect in the workspace.
  const call = async (stage: DropStage, dryRun: boolean) => { await assertOwned(); return ctx.effects.stage({ stage, plan: effect, planDigest: digest, dryRun, assertOwned }) }
  const evidence: Record<string, unknown> = {}
  try {
    const unarmed = await armDeferral(ctx, plan)
    if (unarmed) return unarmed
    let verdict = await call('verify', true)
    if (verdict.verdict === 'refused' && verdict.code === 'identity_marker_missing') {
      const eligible = (await ctx.pool.query('SELECT t.created_at < s.marker_required_since AS old FROM tenants t, control_plane_state s WHERE t.id=$1', [effect.controlTenantId])).rows[0]?.old === true
      if (!eligible) return { defer: 'marker_missing_needs_operator', alert: true, evidence: { verdict: 'refused', code: 'identity_marker_missing' } }
      await call('stamp_marker', true)
      const stamped = await call('stamp_marker', false)
      await transaction(ctx.pool, client => audited(client, SYSTEM, 'tenant_deletion.marker_stamped', ctx.customerId, '', { request_id: ctx.id, database: effect.database, plan_digest: digest, state: stamped.state ?? null, checks: stamped.checks ?? null }))
      evidence.stamped = { state: stamped.state ?? null, checks: stamped.checks ?? null }
      verdict = await call('verify', true)
    }
    if (verdict.verdict !== 'ok') return { defer: verdict.verdict === 'absent' ? 'database_absent' : codeOf(Error(String(verdict.code))), alert: true, evidence: { verdict: verdict.verdict, checks: verdict.checks ?? null } }
    for (const stage of DESTRUCTIVE_STAGES) await call(stage, true)
    await assertOwned()
    await ctx.effects.purgeOffsite({ tenantId: plan.offsite.prefix, requestId: effect.requestId, settleSeconds: OFFSITE_SETTLE_SECONDS, dryRun: true, assertOwned })
    await assertOwned()
    await ctx.effects.cleanTelephony({ tenantId: effect.tenantId, requestId: effect.requestId, database: effect.database, dryRun: true, assertOwned })
  } catch (error) {
    if (error instanceof LeaseLost || (error instanceof Error && LEASE_CODES.includes(error.message))) throw new LeaseLost()
    return { defer: codeOf(error), alert: true }
  }
  return { evidence }
}

/** Whether the customer has had the time: the due notice of this hold delivered at least the full hold ago and its last call at least 24 hours ago (both really delivered, never closed as stale). */
async function noticeService(client: Pick<PoolClient, 'query'>, id: string): Promise<{ due: boolean; last_call: boolean; needed_at: Date | null; served: boolean }> {
  const row = (await client.query(`SELECT d.id IS NOT NULL AS due, l.id IS NOT NULL AS last_call,
      GREATEST(d.processed_at + make_interval(hours => $2), l.processed_at + make_interval(hours => $3)) AS needed_at
    FROM tenant_deletion_requests r
    LEFT JOIN commercial_outbox d ON d.kind=$4 AND d.aggregate_id=r.id::text AND d.dedupe_key=${noticeKeySql('due', 'r')} AND d.status='done' AND d.payload->>'delivered'='true'
    LEFT JOIN commercial_outbox l ON l.kind=$4 AND l.aggregate_id=r.id::text AND l.dedupe_key=${noticeKeySql('last_call', 'r')} AND l.status='done' AND l.payload->>'delivered'='true'
    WHERE r.id=$1`, [id, TENANT_DELETION_HOLD_HOURS, TENANT_DELETION_LAST_CALL_HOURS, TENANT_DELETION_NOTICE_KIND])).rows[0]
  const neededAt: Date | null = row.needed_at
  const now = (await client.query('SELECT now() AS now')).rows[0].now as Date
  return { due: row.due, last_call: row.last_call, needed_at: neededAt, served: row.due && row.last_call && neededAt !== null && neededAt <= now }
}

/**
 * S1: still due and withdrawable, every precondition met, the identity proven and every destructive stage dry-run, the notices served; then the plan is frozen and the
 * request becomes `deleting`. Deferring, never failing. A notice that arrived late extends the hold to its full length and tells the customer the new time.
 */
async function preflight(ctx: Ctx): Promise<Outcome> {
  const peek = await currentRow(ctx)
  if (peek.state === 'deleting') return { evidence: { resumed: true, plan_digest: peek.plan_digest } }
  if (peek.state !== 'due' || peek.withdrawn_at) throw new StateChanged()
  const tenantId: string | null = (await ctx.pool.query('SELECT tenant_id FROM customers WHERE id=$1', [ctx.customerId])).rows[0]?.tenant_id ?? null
  // The cheap database checks first: nothing is asked of the effects while a payment, a job or a notice still defers the request.
  const early = await deletionPrechecks(ctx.pool, peek, tenantId)
  if (early.blocked_by) return { defer: early.blocked_by, evidence: { checks: early.checks } }
  let candidate: DeletionPlan
  try { candidate = await buildDeletionPlan(ctx.pool, peek) } catch { return { defer: 'binding_found' } }
  const gate = await verifyIdentity(ctx, candidate, leaseOwned(ctx, ['due']))
  if ('defer' in gate) return gate
  return withTx(ctx, async (client, row, tenantId) => {
    if (row.state === 'deleting') return { evidence: { resumed: true, plan_digest: row.plan_digest } }
    if (row.state !== 'due' || row.withdrawn_at) throw new StateChanged()
    const pre = await deletionPrechecks(client, row, tenantId)
    if (pre.blocked_by) return { defer: pre.blocked_by, evidence: { checks: pre.checks } }
    const service = await noticeService(client, ctx.id)
    if (!service.last_call) {
      // No delivered last call yet: make sure one is queued for this hold; it is judged when it has gone out.
      await enqueueOutbox(client, dueNotice('last_call', ctx.id, row.hold_notice_seq))
      return { defer: 'last_call_delivered' }
    }
    if (!service.served) {
      const extended = (await client.query(`UPDATE tenant_deletion_requests SET hold_until=GREATEST(hold_until,$2),revision=revision+1 WHERE id=$1 AND hold_until < $2 RETURNING hold_until`, [ctx.id, service.needed_at])).rows[0]
      if (extended) {
        await enqueueOutbox(client, { kind: TENANT_DELETION_NOTICE_KIND, aggregate_id: ctx.id, dedupe_key: `hold_extended:${ctx.id}:${Math.floor(extended.hold_until.getTime() / 1000)}`, payload: { type: 'hold_extended', request_id: ctx.id } satisfies DeletionNoticePayload })
        await audited(client, SYSTEM, 'tenant_deletion.hold_extended', row.customer_id, '', { request_id: ctx.id, hold_until: extended.hold_until.toISOString() })
      }
      return { defer: 'hold_not_served' }
    }
    const plan = await buildDeletionPlan(client, row)
    if (planDigestOf(plan.effect) !== planDigestOf(candidate.effect)) return { defer: 'plan_changed' }
    const digest = planDigestOf(plan)
    await client.query("UPDATE tenant_deletion_requests SET state='deleting',deleting_at=now(),plan=$2::jsonb,plan_digest=$3,stuck_at=NULL,stuck_code=NULL,revision=revision+1 WHERE id=$1", [ctx.id, JSON.stringify(plan), digest])
    await audited(client, SYSTEM, 'tenant_deletion.deleting', row.customer_id, '', { request_id: ctx.id, plan_digest: digest })
    await enqueueOutbox(client, dueNotice('deleting', ctx.id))
    return { evidence: { plan_digest: digest, backups: plan.effect.backupIds.length, restore_copies: plan.effect.restoreCopies.length, cards: plan.cardIds.length, ...gate.evidence } }
  })
}

/**
 * The kill switch was off when this hold ended (or the switch was turned on after it): the hold has not been served by anyone able to act on it. The first enabled
 * pass re-arms a full hold with a new due notice instead of deleting a backlog at once.
 */
async function rearmUnserved(ctx: Ctx): Promise<boolean> {
  if (await holdAfterRestore(ctx)) return true
  return withTx(ctx, async (client, row) => {
    if (row.state !== 'due') return false
    const unserved = (await client.query('SELECT (hold_until < deletion_enabled_since) AS unserved FROM tenant_deletion_requests, control_plane_state WHERE id=$1', [ctx.id])).rows[0]?.unserved
    if (unserved !== true) return false
    const seq = (await client.query(`UPDATE tenant_deletion_requests SET hold_until=now() + make_interval(hours => $2),hold_notice_seq=hold_notice_seq+1,stuck_at=NULL,stuck_code=NULL,revision=revision+1 WHERE id=$1 RETURNING hold_notice_seq,hold_until`, [ctx.id, TENANT_DELETION_HOLD_HOURS])).rows[0]
    await client.query("UPDATE tenant_deletion_steps SET state='pending',error_code=NULL,next_attempt_at=NULL WHERE request_id=$1 AND step='preflight' AND state<>'done'", [ctx.id])
    await enqueueOutbox(client, dueNotice('due', ctx.id, seq.hold_notice_seq))
    await audited(client, SYSTEM, 'tenant_deletion.hold_rearmed', row.customer_id, '', { request_id: ctx.id, hold_until: seq.hold_until.toISOString() })
    return true
  })
}

/**
 * A control plane restored from a backup may have lost a withdrawal the customer made in the lost interval. Until `restored_at` plus the hold has passed, no request
 * leaves `due` (it keeps working and stays withdrawable): a `due` request whose hold would end sooner gets a fresh hold to that moment and a notice that says why.
 * A request already `deleting` and not committed when the backup was taken is returned to `due` the same way: it is withdrawn by the system (the reinstate pass restores
 * the workspace) and replaced by a fresh `due` request with the same facts and the fresh hold. Returns true when it acted.
 */
async function holdAfterRestore(ctx: Ctx): Promise<boolean> {
  return withTx(ctx, async (client, row) => {
    const restore = (await client.query(`SELECT restored_at, restored_at + make_interval(hours => $1) AS until FROM control_plane_state WHERE singleton=true AND restored_at + make_interval(hours => $1) > now()`, [TENANT_DELETION_HOLD_HOURS])).rows[0]
    if (!restore) return false
    if (row.state === 'due') {
      if (row.hold_until >= restore.until) return false
      const seq = (await client.query('UPDATE tenant_deletion_requests SET hold_until=$2,hold_notice_seq=hold_notice_seq+1,stuck_at=NULL,stuck_code=NULL,revision=revision+1 WHERE id=$1 RETURNING hold_notice_seq', [ctx.id, restore.until])).rows[0].hold_notice_seq
      await client.query("UPDATE tenant_deletion_steps SET state='pending',error_code=NULL,next_attempt_at=NULL WHERE request_id=$1 AND step='preflight' AND state<>'done'", [ctx.id])
      await enqueueOutbox(client, dueNotice('due', ctx.id, seq, 'restore'))
      await audited(client, SYSTEM, 'tenant_deletion.hold_rearmed_after_restore', row.customer_id, '', { request_id: ctx.id, hold_until: restore.until.toISOString() })
      return true
    }
    if (row.state !== 'deleting' || row.committed_at || !(row.deleting_at < restore.restored_at)) return false
    const fresh = randomUUID()
    await client.query("UPDATE tenant_deletion_requests SET state='withdrawn',withdrawn_at=now(),withdrawn_by='vendor',withdrawn_actor=$2,withdraw_reason='The control plane was restored: the request returns to its final hold',revision=revision+1 WHERE id=$1", [ctx.id, DELETION_SYSTEM_ACTOR])
    await client.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,requested_from,confirmed_at,confirmed_by,confirmed_from,due_at,due_marked_at,hold_until,renewal_outcome,renewal_refusal)
      SELECT $2,customer_id,'due',requested_at,requested_by,requested_from,confirmed_at,confirmed_by,confirmed_from,due_at,now(),$3,renewal_outcome,renewal_refusal FROM tenant_deletion_requests WHERE id=$1`, [ctx.id, fresh, restore.until])
    await enqueueOutbox(client, dueNotice('due', fresh, 1, 'restore'))
    await audited(client, SYSTEM, 'tenant_deletion.returned_to_hold_after_restore', row.customer_id, '', { request_id: ctx.id, new_request_id: fresh, hold_until: restore.until.toISOString() })
    return true
  })
}

const registryReason = (mode: DeletionAuthorityMode) => mode === 'retire' ? 'Tenant deletion: stop access' : 'Tenant deletion withdrawn: reinstate access'
/**
 * Publishes the registry target for this deletion through its authority (the registry publisher checks the persisted predicate), unless the binding already is what
 * the mode wants: `retire` is disabled and retired; `reinstate` is un-retired with the `enabled` the target had before access was stopped.
 */
async function publishBinding(ctx: Ctx, row: Row, tenantId: string, mode: DeletionAuthorityMode, enabledAfter = true): Promise<boolean> {
  const binding = (await ctx.pool.query('SELECT host,tenant_id,database_name,filestore,enabled,retired,registry_revision::float8 AS revision FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows[0]
  if (!binding) throw Error('tenant_binding_unavailable')
  const retire = mode === 'retire'
  if (binding.retired === retire && binding.enabled === (retire ? false : enabledAfter)) return false
  const state = (await ctx.pool.query('SELECT revision::float8 AS revision FROM shared_registry_state WHERE singleton=true')).rows[0]
  await publishRegistryMutation(ctx.pool, ctx.registryPath, tenantDeletionActor(ctx.config, { requestId: ctx.id, planDigest: row.plan_digest, mode, enabled: retire ? false : enabledAfter }), {
    controlTenantId: tenantId, expectedSnapshotRevision: state.revision, reason: registryReason(mode),
    target: { host: binding.host, tenantId: binding.tenant_id, database: binding.database_name, filestore: binding.filestore, enabled: retire ? false : enabledAfter, retired: retire, registryRevision: binding.revision + 1 } })
  return true
}

type Prior = { registry_enabled: boolean; operations_enabled: boolean; tenant_status: string }
/** What the tenant was before access was stopped, recorded in the step's evidence before anything changes so a resume or a reinstatement restores exactly it. */
async function recordPrior(ctx: Ctx, tenantId: string): Promise<Prior> {
  return withTx(ctx, async client => {
    const existing = (await client.query("SELECT evidence->'prior' AS prior FROM tenant_deletion_steps WHERE request_id=$1 AND step='stop_access'", [ctx.id])).rows[0]?.prior
    if (existing) return existing as Prior
    const tenant = (await client.query('SELECT t.status,t.operations_enabled,b.enabled FROM tenants t JOIN shared_registry_bindings b ON b.control_tenant_id=t.id WHERE t.id=$1', [tenantId])).rows[0]
    const prior: Prior = { registry_enabled: tenant.enabled, operations_enabled: tenant.operations_enabled, tenant_status: tenant.status }
    await client.query("UPDATE tenant_deletion_steps SET evidence = evidence || jsonb_build_object('prior', $2::jsonb) WHERE request_id=$1 AND step='stop_access'", [ctx.id, JSON.stringify(prior)])
    return prior
  })
}

/** Throws `StateChanged` unless the request is still `deleting` and not withdrawn (a withdrawal can land between an effect and the write that follows it). */
const stillDeleting = (ctx: Ctx) => withTx(ctx, async (_client, row) => { if (row.state !== 'deleting' || row.withdrawn_at) throw new StateChanged() })

/** S2: the registry target is published disabled and retired, then the tenant's operations are switched off. Reversible until the commit. */
async function stopAccess(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx)
  const tenantId = (await ctx.pool.query('SELECT tenant_id FROM customers WHERE id=$1', [ctx.customerId])).rows[0].tenant_id as string
  const unarmed = await armDeferral(ctx, planOf(row))
  if (unarmed) return unarmed
  const prior = await recordPrior(ctx, tenantId)
  const published = await publishBinding(ctx, row, tenantId, 'retire')
  await withTx(ctx, async (client, locked) => {
    if (locked.state !== 'deleting' || locked.withdrawn_at) throw new StateChanged()
    await client.query("UPDATE tenants SET operations_enabled=false,status='deleting' WHERE id=$1", [tenantId])
  })
  const after = (await ctx.pool.query('SELECT enabled,retired FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows[0]
  if (after.enabled || !after.retired) throw Error('access_not_stopped')
  return { evidence: { published, enabled: false, retired: true, prior } }
}

async function currentRow(ctx: Ctx): Promise<Row> {
  const row = (await ctx.pool.query('SELECT * FROM tenant_deletion_requests WHERE id=$1', [ctx.id])).rows[0]
  if (!row || Number(row.fence) !== ctx.fence) throw new LeaseLost()
  return row
}

/** S3: the relay refuses a disabled tenant, so its bindings go through the relay's purge route; without the relay address and token the step is skipped and says why. */
async function unbindRelay(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx)
  const result = await ctx.effects.unbindRelay({ tenantId: planOf(row).relay.tenantId, assertOwned: ownership(ctx, row.plan_digest, false) })
  await stillDeleting(ctx)
  return result.state === 'not_configured' ? { skip: 'relay_not_configured' } : { evidence: { state: result.state } }
}

/** Purges the deleted tenant's state from the configured telephony cell (`pbx-agent`: cell-db, sessions, queue, local recordings); skips with clear evidence when telephony is not configured. */
async function cleanTelephony(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx)
  const effect = planOf(row).effect
  const result = await ctx.effects.cleanTelephony({
    tenantId: effect.tenantId,
    requestId: effect.requestId,
    database: effect.database,
    dryRun: false,
    assertOwned: ownership(ctx, row.plan_digest, true),
  })
  if (result.state === 'not_configured') return { skip: 'telephony_not_configured' }
  return {
    evidence: {
      state: result.state,
      cell_rows_deleted: result.cell_rows_deleted ?? 0,
      queue_rows_deleted: result.queue_rows_deleted ?? 0,
      sessions_deleted: result.sessions_deleted ?? 0,
      recordings_deleted: result.recordings_deleted ?? 0,
    },
  }
}

/**
 * Whether `fresh` differs from `frozen` only in what the plan lists: a card, backup or restore copy that appeared (added) or went (a card the customer removed, a
 * backup already purged, a copy already gone) is an explainable difference. Anything else (a database, host, tenant id, name) is not.
 */
function onlyListsDiffer(frozen: DeletionPlan, fresh: DeletionPlan): boolean {
  const { restoreCopies: _rc, backupIds: _b, ...frozenEffect } = frozen.effect
  const { restoreCopies: _rc2, backupIds: _b2, ...freshEffect } = fresh.effect
  return planDigestOf(frozenEffect) === planDigestOf(freshEffect) && planDigestOf(frozen.relay) === planDigestOf(fresh.relay) && planDigestOf(frozen.offsite) === planDigestOf(fresh.offsite)
}

/**
 * The first half of the commit: what exists now is compared with what was frozen. A card, backup or restore copy created or gone since is accounted for (the plan and its digest are
 * frozen again); any other difference defers. Every payment and order pre-check runs again; any failure defers with its code (money alerts at once).
 */
async function refreshPlan(ctx: Ctx): Promise<{ row: Row } | { defer: string; alert?: boolean }> {
  return withTx(ctx, async (client, row, tenantId) => {
    if (row.state !== 'deleting' || row.withdrawn_at) throw new StateChanged()
    const fresh = await buildDeletionPlan(client, row)
    if (planDigestOf(fresh) !== row.plan_digest) {
      if (!onlyListsDiffer(planOf(row), fresh)) return { defer: 'plan_changed', alert: true }
      const digest = planDigestOf(fresh)
      await client.query('UPDATE tenant_deletion_requests SET plan=$2::jsonb,plan_digest=$3,revision=revision+1 WHERE id=$1', [ctx.id, JSON.stringify(fresh), digest])
      await audited(client, SYSTEM, 'tenant_deletion.plan_refrozen', row.customer_id, '', { request_id: ctx.id, plan_digest: digest, cards: fresh.cardIds.length, backups: fresh.effect.backupIds.length })
    }
    const pre = await deletionPrechecks(client, row, tenantId)
    if (pre.blocked_by) return { defer: pre.blocked_by, alert: immediateAlert(pre.blocked_by) }
    return { row: (await client.query('SELECT * FROM tenant_deletion_requests WHERE id=$1', [ctx.id])).rows[0] }
  })
}

/**
 * S4: the point of no return, as late as possible. Outside the transaction the plan is refreshed and the identity is proven again for its digest (`verify`, and a dry run
 * of every destructive stage); inside it everything is checked once more against that digest. A refusal defers and the request stays withdrawable. A commit already
 * recorded is never moved.
 */
async function commit(ctx: Ctx): Promise<Outcome> {
  if ((await currentRow(ctx)).committed_at) return { evidence: { resumed: true } }
  const refreshed = await refreshPlan(ctx)
  if ('defer' in refreshed) return refreshed
  const gate = await verifyIdentity(ctx, planOf(refreshed.row), ownership(ctx, refreshed.row.plan_digest, false))
  if ('defer' in gate) return gate
  return withTx(ctx, async (client, row, tenantId) => {
    if (row.state !== 'deleting' || row.withdrawn_at) throw new StateChanged()
    if (row.committed_at) return { evidence: { resumed: true } }
    const plan = planOf(row)
    if (row.plan_digest !== refreshed.row.plan_digest || planDigestOf(await buildDeletionPlan(client, row)) !== row.plan_digest) return { defer: 'plan_changed' }
    const pre = await deletionPrechecks(client, row, tenantId)
    if (pre.blocked_by) return { defer: pre.blocked_by, alert: immediateAlert(pre.blocked_by) }
    if (!(await noticeService(client, ctx.id)).served) return { defer: 'hold_not_served' }
    const binding = (await client.query('SELECT host,tenant_id,database_name,filestore,enabled,retired FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows[0]
    if (!binding || binding.enabled || !binding.retired || binding.tenant_id !== plan.effect.tenantId || binding.database_name !== plan.effect.database
      || binding.filestore !== plan.effect.filestore || binding.host !== plan.effect.host) throw Error('binding_changed')
    const restored = (await client.query(`SELECT (restored_at + make_interval(hours => $1) > now()) AS held FROM control_plane_state WHERE singleton=true`, [TENANT_DELETION_HOLD_HOURS])).rows[0]
    if (restored?.held === true) return { defer: 'control_plane_restored' }
    await client.query('UPDATE tenant_deletion_requests SET committed_at=COALESCE(committed_at,now()),revision=revision+1 WHERE id=$1', [ctx.id])
    await audited(client, SYSTEM, 'tenant_deletion.committed', row.customer_id, '', { request_id: ctx.id, plan_digest: row.plan_digest })
    return { evidence: { committed: true, plan_digest: row.plan_digest, ...gate.evidence } }
  })
}

/**
 * S5: each saved card is deleted at the provider first, then marked removed. A card the provider will not delete is retried; after 24 hours or 12 tries the deletion
 * goes on: the card is marked removed (it can no longer be charged), its token goes to the token-deletion outbox job that keeps retrying, and the vendor item stays
 * until that job has deleted the token (`clearResolvedCardAlerts`). A box that fails authentication stays inactive and available for
 * operator recovery, while the remaining erasure steps continue.
 */
async function deleteCards(ctx: Ctx, info: StepInfo): Promise<Outcome> {
  const row = await currentRow(ctx)
  const failed: string[] = []
  const missingKey = (error: PaymentTokenKeyUnavailable): Outcome => ({ defer: error.code, alert: true,
    evidence: { payment_method_id: error.rowId, key_id: error.keyId } })
  for (const id of planOf(row).cardIds) {
    const card = (await ctx.pool.query('SELECT status FROM payment_methods WHERE id=$1', [id])).rows[0]
    if (!card || card.status === 'removed') continue
    try {
      if (!ctx.paymentAdapter) throw Error('payment_adapter_unavailable')
      await removePaymentMethod(ctx.pool, ctx.paymentAdapter, { by: 'vendor', actor: DELETION_SYSTEM_ACTOR, reason: 'Workspace deleted', customer_id: ctx.customerId, payment_method_id: id })
    } catch (error) {
      if (error instanceof PaymentTokenKeyUnavailable) return missingKey(error)
      failed.push(id)
    }
  }
  if (!failed.length) return { evidence: { cards: planOf(row).cardIds.length, unremoved: 0 } }
  if (info.failures + 1 < CARD_DELETE_MAX_TRIES && info.elapsedHours < DELETION_STUCK_HOURS) throw Error('card_delete_failed')
  const operatorCards: { payment_method_id: string; key_id: string | null }[] = []
  try {
    await withTx(ctx, async (client, locked) => {
      for (const id of failed) {
        const card = (await client.query(`SELECT id,brand,last_four,provider,mode,provider_token FROM payment_methods
          WHERE id=$1 AND customer_id=$2 AND status<>'removed' FOR UPDATE`, [id, ctx.customerId])).rows[0]
        if (!card) continue
        let token: string
        try { token = openPaymentToken(card.id, card.provider_token) } catch (error) {
          if (!(error instanceof PaymentTokenUnreadable)) throw error
          // A bad key and a damaged box both fail authentication. Preserve the box for an operator to recover.
          await client.query("UPDATE payment_methods SET status='inactive',is_default=false WHERE id=$1", [card.id])
          operatorCards.push({ payment_method_id: card.id, key_id: error.keyId })
          continue
        }
        await client.query("UPDATE payment_methods SET status='removed',is_default=false,removed_at=now(),removed_by='vendor' WHERE id=$1", [card.id])
        await enqueueTokenDeletion(client, card, token, card.id, 'tenant-deletion',
          { customer_id: ctx.customerId, payment_method_id: card.id, card: { brand: card.brand, last_four: card.last_four } })
        await audited(client, SYSTEM, 'tenant_deletion.card_not_deleted', locked.customer_id, '', { request_id: ctx.id, brand: card.brand, last_four: card.last_four })
      }
      if (operatorCards.length !== failed.length) await markStuck(client, locked, 'delete_cards', 'card_not_deleted')
    }, { paymentTokenWrite: true })
  } catch (error) {
    if (error instanceof PaymentTokenKeyUnavailable) return missingKey(error)
    throw error
  }
  if (operatorCards.length) return { skip: 'payment_token_operator_required', keepAlert: operatorCards.length !== failed.length, evidence: {
    unremoved: failed.length, cards: operatorCards, action: 'Restore the correct payment key and retry vendor card removal, or accept that the provider token cannot be deleted and clear it manually.',
  } }
  return { evidence: { unremoved: failed.length }, keepAlert: true }
}

/** Clears the "card not deleted" item of a request once the token-deletion job has deleted every one of its customer's tokens. */
async function clearResolvedCardAlerts(pool: Pool): Promise<void> {
  await pool.query(`UPDATE tenant_deletion_requests r SET stuck_at=NULL,stuck_code=NULL WHERE r.stuck_code='delete_cards:card_not_deleted'
    AND NOT EXISTS (SELECT 1 FROM commercial_outbox o JOIN payment_methods m ON m.id::text=o.aggregate_id WHERE o.kind=$1 AND m.customer_id=r.customer_id AND o.status IN ('pending','failed'))`, [TOKEN_DELETE_KIND])
}

/** The effect stages: one call each, by observation, with the ownership re-checked at every permit. */
async function dropStage(ctx: Ctx, stage: Exclude<DropStage, 'verify'>): Promise<Outcome> {
  const row = await currentRow(ctx)
  const effect = planOf(row).effect
  return { evidence: await ctx.effects.stage({ stage, plan: effect, planDigest: planDigestOf(effect), dryRun: false, assertOwned: ownership(ctx, row.plan_digest, true) }) }
}

/**
 * The tenant's own object storage goes before its database: every object of its bucket, then the bucket, the keys and the IAM user. The storage row is marked
 * `drop` first, so the storage loop can never `ensure` what this step removes; the shared policy and group of the fixed policy mode serve other tenants and
 * stay. A bucket too large for one run answers `emptying` and the next pass continues.
 *
 * The row decides whether there is anything to remove, not the deployment flag: a tenant given object storage while the loop was on keeps its bucket after
 * `LIWAN_TENANT_STORAGE_ENABLED` is switched off, and leaving that bucket behind would be a silent leftover. A tenant without a row never had one and is
 * recorded as skipped.
 */
async function removeStorage(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx), effect = planOf(row).effect
  const stored = await ctx.pool.query('SELECT 1 FROM tenant_storage WHERE control_tenant_id=$1', [effect.controlTenantId])
  if (!stored.rowCount) return { skip: 'storage_not_configured' }
  const claim = await beginTenantStorageDrop(ctx.pool, effect.controlTenantId)
  const answer = await ctx.effects.removeStorage({ tenantId: effect.tenantId, database: effect.database, requestId: claim.requestId,
    assertOwned: ownership(ctx, row.plan_digest, true) })
  if (answer.requestId !== claim.requestId || answer.tenantId !== effect.tenantId) throw Error('script_failed')
  // A row that moved on (an operator request, another runner) is not recorded over: the step fails and the request pauses for its backoff.
  if (!(await finishTenantStorageDrop(ctx.pool, claim, effect.controlTenantId, answer))) throw Error('deletion_state_changed')
  return answer.state === 'emptying' ? { defer: 'storage_emptying', evidence: { objects_deleted: answer.objectsDeleted } }
    : { evidence: { objects_deleted: answer.objectsDeleted, keys_deleted: answer.keysDeleted } }
}

/** S9: the local backups named by the plan and the control plane's own artifact files go, then the backup records are stamped purged. */
async function purgeLocalBackups(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx)
  const plan = planOf(row)
  // Only this tenant's own rows: a row is named by the plan AND belongs to the plan's control tenant.
  const artifacts = (await ctx.pool.query('SELECT id,artifact_path FROM shared_backups WHERE id=ANY($1::uuid[]) AND control_tenant_id=$2 AND artifact_path IS NOT NULL', [plan.effect.backupIds, plan.effect.controlTenantId])).rows.map(r => ({ id: r.id as string, path: r.artifact_path as string }))
  const staged = (await dropStage(ctx, 'purge_local_backups') as { evidence: Record<string, unknown> }).evidence
  const files = await ctx.effects.removeBackupArtifacts(artifacts)
  const purged = await withTx(ctx, async client => (await client.query(`UPDATE shared_backups SET purged_at=now(),artifact_path=NULL,snapshot='{}'::jsonb WHERE id=ANY($1::uuid[]) AND control_tenant_id=$2 AND purged_at IS NULL`, [plan.effect.backupIds, plan.effect.controlTenantId])).rowCount ?? 0)
  return { evidence: { ...staged, artifacts: files.removed, records_purged: purged } }
}

/**
 * S10: the off-site prefix is purged and proven empty, but not before every capture that could have started before access was stopped is over. A capture reads
 * `retired` once, before its dump, and uploads much later: a purge that ran earlier could answer `empty` and the upload land after it, where nothing looks again.
 * The wait runs on the database clock from the end of `stop_access`, so neither a restart nor a retry shortens it.
 */
async function purgeOffsite(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx)
  const drain = (await ctx.pool.query(`SELECT until,(now() >= until) AS over FROM (SELECT finished_at + make_interval(secs => $2) AS until
    FROM tenant_deletion_steps WHERE request_id=$1 AND step='stop_access') stopped`, [ctx.id, CAPTURE_DRAIN_SECONDS])).rows[0]
  // No recorded end of `stop_access`: nothing says since when captures are refused, so nothing is purged.
  if (!drain?.until) throw Error('access_not_stopped')
  if (!drain.over) return { defer: 'captures_draining', bounded: true, evidence: { until: drain.until.toISOString() } }
  return { evidence: await ctx.effects.purgeOffsite({ tenantId: planOf(row).offsite.prefix, requestId: planOf(row).effect.requestId, settleSeconds: OFFSITE_SETTLE_SECONDS, dryRun: false, assertOwned: ownership(ctx, row.plan_digest, true) }) }
}

/** S12: the registry keeps what the design says (invoices, credit notes, payments, the audit trail, this request, the trial-used mark on the customer, the legal name) and drops the operational rows. */
async function cleanRegistryRows(ctx: Ctx): Promise<Outcome> {
  return withTx(ctx, async (client, row, tenantId) => {
    if (!tenantId) throw Error('tenant_binding_unavailable')
    const removed = async (sql: string, params: unknown[]) => (await client.query(sql, params)).rowCount ?? 0
    const evidence = {
      slugs_retired: await removed("UPDATE workspace_slugs SET state='retired',retired_at=now() WHERE customer_id=$1 AND state<>'retired'", [row.customer_id]),
      usage_snapshots: await removed('DELETE FROM usage_snapshots WHERE tenant_id=$1', [tenantId]),
      usage_attempts: await removed('DELETE FROM usage_collection_attempts WHERE tenant_id=$1', [tenantId]),
      invitations: await removed('DELETE FROM admin_invitations WHERE tenant_id=$1', [tenantId]),
      outbox_closed: await removed(`UPDATE commercial_outbox SET status='failed',processed_at=now(),payload=payload || '{"error":"workspace_deleted"}'::jsonb
        WHERE status='pending' AND kind <> $2 AND kind <> $4 AND (aggregate_id=ANY($1::text[]) OR payload->>'customer_id'=$3)`, [await ownedIds(client, row.customer_id), TENANT_DELETION_NOTICE_KIND, row.customer_id, TOKEN_DELETE_KIND]),
      subscriptions: await removed(`UPDATE subscriptions SET state='cancelled',auto_renew_enabled=false,cancel_requested_at=NULL,cancel_requested_by=NULL,cancel_reason=NULL,revision=revision+1
        WHERE customer_id=$1 AND (state<>'cancelled' OR cancel_requested_at IS NOT NULL)`, [row.customer_id]),
      tenants: await removed("UPDATE tenants SET status='deleted',operations_enabled=false WHERE id=$1", [tenantId]),
    }
    return { evidence }
  })
}

/** Every id that can be the aggregate of an outbox row or the subject of an audit row for this customer, its tenant, its onboarding and its jobs and payments. */
async function ownedIds(client: Pick<PoolClient, 'query'>, customerId: string): Promise<string[]> {
  const rows = (await client.query(`SELECT id::text AS id FROM customers WHERE id=$1 UNION SELECT tenant_id::text FROM customers WHERE id=$1 AND tenant_id IS NOT NULL
    UNION SELECT id::text FROM subscriptions WHERE customer_id=$1 UNION SELECT id::text FROM orders WHERE customer_id=$1
    UNION SELECT a.id::text FROM payment_attempts a JOIN orders o ON o.id=a.order_id WHERE o.customer_id=$1
    UNION SELECT id::text FROM invoices WHERE customer_id=$1 UNION SELECT id::text FROM invoice_adjustments WHERE customer_id=$1
    UNION SELECT id::text FROM payment_methods WHERE customer_id=$1 UNION SELECT id::text FROM tenant_deletion_requests WHERE customer_id=$1
    UNION SELECT o.request_id::text FROM shared_onboardings o JOIN customers c ON c.tenant_id=o.control_tenant_id WHERE c.id=$1
    UNION SELECT j.id::text FROM shared_jobs j JOIN customers c ON c.tenant_id=j.control_tenant_id WHERE c.id=$1`, [customerId])).rows
  return rows.map(r => r.id as string)
}

/** Database-copy words from the effect's `verify`, including the proof-only prepared restore copy. Other nonempty words still defer finish. */
const DATABASE_COPY_WORDS = ['release_snapshot', 'workspace_restore_database']
const isWordList = (value: unknown): value is string[] => Array.isArray(value) && value.every(word => typeof word === 'string')

/**
 * Asks the drop effect whether the host still holds a copy of the workspace, without changing recovery artifacts (the probe may create its lifecycle lock). Null only when the database is gone and the list of copies is empty; anything
 * else is a deferral with the effect's answer. An answer without the list comes from a tool that did not look for copies.
 */
async function remainingCopies(ctx: Ctx, row: Row): Promise<Extract<Outcome, { defer: string }> | null> {
  const effect = planOf(row).effect
  const answer = await ctx.effects.stage({ stage: 'verify', plan: effect, planDigest: planDigestOf(effect), dryRun: true, assertOwned: ownership(ctx, row.plan_digest, true) })
  const waiting = (defer: string) => ({ defer, alert: true, evidence: answer })
  if (answer.verdict !== 'absent') return waiting('database_still_present')
  if (!isWordList(answer.remaining)) return waiting('operation_unavailable')
  if (answer.remaining.some(word => DATABASE_COPY_WORDS.includes(word))) return waiting('database_still_present')
  return answer.remaining.length ? waiting('files_still_present') : null
}

/** S13: once none of the kinds of copy that the drop effect looks for is left on the host, the request is `deleted`, the proof is the audit event, and the confirmation mail is queued for the address on record. */
async function finish(ctx: Ctx): Promise<Outcome> {
  const seen = await currentRow(ctx)
  if (seen.state === 'deleted') return { evidence: { resumed: true } }
  if (!seen.committed_at) throw Error('not_committed')
  const left = await remainingCopies(ctx, seen)
  if (left) return left
  return withTx(ctx, async (client, row) => {
    if (row.state !== 'deleting') throw new StateChanged()
    await client.query("UPDATE tenant_deletion_requests SET state='deleted',deleted_at=now(),revision=revision+1 WHERE id=$1", [ctx.id])
    await audited(client, { actor: DELETION_SYSTEM_ACTOR, client_address: null }, 'tenant_deletion.deleted', row.customer_id, '', { request_id: ctx.id, plan_digest: row.plan_digest })
    await enqueueOutbox(client, dueNotice('deleted', ctx.id))
    return { evidence: { state: 'deleted', verdict: 'absent', remaining: [] } }
  })
}

/**
 * S14: once the final mail has really been delivered (a mail closed as stale, failed or never sent does not count; after FINAL_MAIL_DAYS or when it can no longer be
 * sent the contacts go anyway, with an alert) the administrator's name and login are removed, every pending mail of the customer is closed, and recipients, codes,
 * addresses and error texts are scrubbed from the closed outbox rows and audit records, and the receipt files go (their digests stay). What stays is listed in the runbook.
 *
 * The snapshot of the Liwan subscription that fed the workspace is erased first, in a transaction of its own: its row comes before every lock `withTx` takes
 * (README section 7 of `billing-source`). Both halves can be repeated, so a crash between them is finished by the next run of the step.
 */
async function anonymiseContacts(ctx: Ctx): Promise<Outcome> {
  await transaction(ctx.pool, async client => {
    const tenantId: string | null = (await client.query('SELECT tenant_id FROM customers WHERE id=$1', [ctx.customerId])).rows[0]?.tenant_id ?? null
    if (tenantId) await eraseSnapshot(client, tenantId)
  })
  return withTx(ctx, async (client, row, tenantId) => {
    const mail = (await client.query(`SELECT status,(payload->>'delivered'='true') AS delivered,(created_at < now() - make_interval(days => $2)) AS overdue FROM commercial_outbox WHERE kind=$3 AND dedupe_key=$1`,
      [noticeKey('deleted', ctx.id, 1), FINAL_MAIL_DAYS, TENANT_DELETION_NOTICE_KIND])).rows[0]
    const delivered = mail?.status === 'done' && mail.delivered === true
    if (!delivered && mail?.status === 'pending' && !mail.overdue) return { defer: 'final_mail_pending' }
    const ids = await ownedIds(client, row.customer_id)
    const evidence = {
      closed: (await client.query(`UPDATE commercial_outbox SET status='failed',processed_at=now(),payload=payload || '{"error":"workspace_deleted"}'::jsonb WHERE status='pending' AND kind <> $3 AND kind <> $4
        AND (aggregate_id=ANY($1::text[]) OR payload->>'customer_id'=$2)`, [ids, row.customer_id, TENANT_DELETION_NOTICE_KIND, TOKEN_DELETE_KIND])).rowCount,
      customers: (await client.query('UPDATE customers SET admin_name=NULL,admin_login=NULL WHERE id=$1', [row.customer_id])).rowCount,
      onboardings: (await client.query('UPDATE shared_onboardings SET admin_name=NULL,admin_login=NULL,founding=NULL,founding_sha256=NULL WHERE control_tenant_id=$1', [tenantId])).rowCount,
      invitations: (await client.query('UPDATE admin_invitations SET admin_login=NULL WHERE tenant_id=$1', [tenantId])).rowCount,
      outbox: (await client.query(`UPDATE commercial_outbox SET payload = jsonb_strip_keys(payload, $3::text[]) WHERE status IN ('done','failed') AND (aggregate_id=ANY($1::text[]) OR payload->>'customer_id'=$2)`, [ids, row.customer_id, PERSONAL_KEYS])).rowCount,
      audit: (await client.query(`UPDATE audit_events SET metadata = jsonb_strip_keys(metadata, $3::text[]) WHERE subject=ANY($1::text[]) OR metadata->>'customer_id'=$2 OR customer_id::text=$2`, [ids, row.customer_id, PERSONAL_KEYS])).rowCount,
      receipts: (await client.query('UPDATE payment_receipts SET content=NULL,content_deleted_at=now() WHERE customer_id=$1 AND content IS NOT NULL', [row.customer_id])).rowCount,
    }
    if (!delivered) await markStuck(client, row, 'anonymise_contacts', 'final_mail_unsent')
    return { evidence: { ...evidence, final_mail_delivered: delivered }, keepAlert: !delivered }
  })
}

/**
 * Reinstates a request withdrawn after its access was stopped but before the point of no return: the registry target goes back to the `enabled` it had, and the tenant's
 * operations flag and status go back to exactly what the `stop_access` step recorded before it changed them (a tenant the vendor had disabled stays disabled).
 */
async function reinstate(ctx: Ctx): Promise<Outcome> {
  const row = await currentRow(ctx)
  if (row.committed_at) throw new StateChanged()
  const prior = (await ctx.pool.query("SELECT evidence->'prior' AS prior FROM tenant_deletion_steps WHERE request_id=$1 AND step='stop_access'", [ctx.id])).rows[0]?.prior as Prior | undefined
  if (!prior) return { evidence: { nothing_to_reinstate: true } }
  const tenantId = (await ctx.pool.query('SELECT tenant_id FROM customers WHERE id=$1', [ctx.customerId])).rows[0].tenant_id as string
  const published = await publishBinding(ctx, row, tenantId, 'reinstate', prior.registry_enabled)
  await withTx(ctx, async client => { await client.query("UPDATE tenants SET operations_enabled=$2,status=$3 WHERE id=$1 AND status='deleting'", [tenantId, prior.operations_enabled, prior.tenant_status]) })
  return { evidence: { published, restored: prior } }
}

/** Most gate calls one pass makes: a due request that is blocked costs only database checks. */
const ARMS_PER_PASS = 20

/** SQL: the request is `deleting` with only `finish` left ($n: STEPS_BEFORE_FINISH). Nothing after that asks the gate for a destructive effect: `finish` only looks. */
const onlyFinishLeft = (request: string, param: string) => `(${request}.state='deleting' AND (SELECT count(*) FROM tenant_deletion_steps done
  WHERE done.request_id=${request}.id AND done.step=ANY(${param}::text[]) AND done.state IN ('done','skipped')) = cardinality(${param}::text[]))`

/**
 * Arms the gate's deletion ledger for the requests that can run: a `deleting` request (it passed its checks to get there, and its entry may only have died unused) and a `due`
 * request once every pre-check of the preflight passes. A request blocked by a payment, a job or an undelivered notice takes none of the gate's few seats (`MAX_ARMED`), so a
 * stalled request never keeps a deletable one from arming. The 72 hour delay then starts when the request is clear, in the scheduler pass that follows its `due` mark for an
 * ordinary deletion, and ends with its hold; one that was blocked starts its delay when the block clears. The gate answers `already_armed` to a request that is armed and keeps its
 * clock; the arm is audited once per entry (`recordArm`). A request the gate has no seat for is marked stuck as `deletion_arm_limit` (a `due` one at the preflight, a `deleting` one at its
 * next step) until a seat frees, and the pass goes on to the rest, because a request that already holds an entry still answers `already_armed`. Any other refusal is logged and tried
 * again next pass, and the preflight reports the request as `deletion_unarmed`. A request held at `finish` is not armed: it needs no entry, and its seat was given back (`disarmSettled`). Never runs while the kill switch is off. Returns the requests it asked the gate about.
 */
async function armDeletions(deps: TenantDeletionDeps): Promise<Set<string>> {
  const rows = (await deps.pool.query(`SELECT * FROM tenant_deletion_requests r WHERE state IN ('due','deleting') AND withdrawn_at IS NULL AND NOT ${onlyFinishLeft('r', '$1')} ORDER BY (state='due'),due_marked_at,id`, [STEPS_BEFORE_FINISH])).rows as Row[]
  const handled = new Set<string>()
  for (const row of rows) {
    if (deps.signal?.aborted || handled.size >= ARMS_PER_PASS) break
    try {
      const tenantId: string | null = (await deps.pool.query('SELECT tenant_id FROM customers WHERE id=$1', [row.customer_id])).rows[0]?.tenant_id ?? null
      if (row.state === 'due' && (await deletionPrechecks(deps.pool, row, tenantId)).blocked_by) continue
      const plan = await buildDeletionPlan(deps.pool, row).catch(() => null)
      // No binding yet: the preflight defers with `binding_found`, and the next pass arms it once there is one.
      if (!plan) continue
      handled.add(row.id)
      const armed = await deps.effects.arm(armBindingOf(plan))
      await recordArm(deps, row, plan, armed)
    } catch (error) {
      try { deps.log?.(`tenant deletion ${row.id} arm failed`, error) } catch { /* never throw */ }
      if (error instanceof Error && error.message === ARM_LIMIT) await markArmLimit(deps, row)
    }
  }
  return handled
}

/** Writes the `tenant_deletion.armed` event of an entry unless the same entry (request and gate time) already has one, and clears the full-gate stuck mark. A first write that failed after the gate wrote the entry is repaired by the next pass, because the gate then answers `already_armed`. */
async function recordArm(deps: TenantDeletionDeps, row: Row, plan: DeletionPlan, armed: { armedAt: number; matureAt: number; expiresAt: number }): Promise<void> {
  await transaction(deps.pool, async client => {
    await lockCustomerDeletion(client, row.customer_id)
    const recorded = (await client.query(`SELECT 1 FROM audit_events WHERE action='tenant_deletion.armed' AND subject=$1 AND metadata->>'request_id'=$2 AND metadata->>'armed_at'=$3`,
      [row.customer_id, row.id, String(armed.armedAt)])).rowCount
    if (!recorded) await audited(client, SYSTEM, 'tenant_deletion.armed', row.customer_id, '', { request_id: row.id, tenant_id: plan.effect.tenantId, database: plan.effect.database,
      armed_at: armed.armedAt, mature_at: armed.matureAt, expires_at: armed.expiresAt })
    await client.query('UPDATE tenant_deletion_requests SET stuck_at=NULL,stuck_code=NULL WHERE id=$1 AND stuck_code LIKE $2', [row.id, ARM_LIMIT_STUCK])
  })
}

/** The step a request is at: the first one of the ledger that is neither done nor skipped. */
async function nextStep(client: Pick<PoolClient, 'query'>, requestId: string): Promise<TenantDeletionStepName> {
  const finished = new Set((await client.query("SELECT step FROM tenant_deletion_steps WHERE request_id=$1 AND state IN ('done','skipped')", [requestId])).rows.map(r => r.step as string))
  return STEPS_IN_ORDER.find(name => !finished.has(name)) ?? 'preflight'
}

/** A request the gate has no seat for is stuck as `<step>:deletion_arm_limit`, the step being the one it is waiting at: an operator sees why it waits instead of a `deletion_unarmed` that looks like tampering. */
async function markArmLimit(deps: TenantDeletionDeps, row: Row): Promise<void> {
  try {
    await transaction(deps.pool, async client => {
      await lockCustomerDeletion(client, row.customer_id)
      const locked = (await client.query(`SELECT * FROM tenant_deletion_requests WHERE id=$1 AND state IN ('due','deleting') AND withdrawn_at IS NULL FOR UPDATE`, [row.id])).rows[0]
      if (locked) await markStuck(client, locked, locked.state === 'due' ? 'preflight' : await nextStep(client, row.id), ARM_LIMIT)
    })
  } catch (error) { try { deps.log?.(`tenant deletion ${row.id} arm limit mark failed`, error) } catch { /* never throw */ } }
}

/**
 * Removes the gate's entry of every request that asks nothing destructive of it any more: withdrawn (before or after access was stopped), `deleted`, or held at `finish`, which can wait
 * long for an operator to remove a copy. Without it a withdrawn request's entry would
 * stay live until its TTL and the finished ones would fill the gate's arm limit. The tenant's registry id comes from the `tenant_deletion.armed` event, so it needs no binding that
 * may be gone. The gate removes the entry only when it belongs to this request, and one `tenant_deletion.disarmed` event answers
 * one arm: a request armed again after it gets another turn here.
 */
async function disarmSettled(deps: TenantDeletionDeps): Promise<void> {
  const rows = (await deps.pool.query(`SELECT DISTINCT ON (r.id) r.id,r.customer_id,a.metadata->>'tenant_id' AS tenant_id
    FROM audit_events a JOIN tenant_deletion_requests r ON r.id::text=a.metadata->>'request_id'
    WHERE a.action='tenant_deletion.armed' AND (r.state IN ('withdrawn','deleted') OR ${onlyFinishLeft('r', '$1')})
      AND NOT EXISTS (SELECT 1 FROM audit_events d WHERE d.action='tenant_deletion.disarmed' AND d.metadata->>'request_id'=r.id::text AND d.created_at >= a.created_at)
    ORDER BY r.id,a.created_at DESC LIMIT 5`, [STEPS_BEFORE_FINISH])).rows as { id: string; customer_id: string; tenant_id: string }[]
  for (const row of rows) {
    if (deps.signal?.aborted) break
    try {
      const disarmed = await deps.effects.disarm({ tenantId: row.tenant_id, requestId: row.id })
      await transaction(deps.pool, async client => {
        await lockCustomerDeletion(client, row.customer_id)
        await audited(client, SYSTEM, 'tenant_deletion.disarmed', row.customer_id, '', { request_id: row.id, tenant_id: row.tenant_id, state: disarmed.state })
      })
    } catch (error) { try { deps.log?.(`tenant deletion ${row.id} disarm failed`, error) } catch { /* never throw */ } }
  }
}

/** The kill switch is off: the checks and the dry-run stages are recorded as "would do" lines, once an hour, and nothing destructive runs. */
async function recordDryRun(ctx: Ctx): Promise<void> {
  const row = await currentRow(ctx)
  const recent = (await ctx.pool.query(`SELECT 1 FROM tenant_deletion_steps WHERE request_id=$1 AND step='preflight' AND error_code=$2 AND finished_at > now() - make_interval(hours => $3)`, [ctx.id, KILL_SWITCH_OFF, DRY_RUN_EVERY_HOURS])).rowCount
  if (recent) return
  const tenantId = (await ctx.pool.query('SELECT tenant_id FROM customers WHERE id=$1', [ctx.customerId])).rows[0]?.tenant_id ?? null
  const pre = await deletionPrechecks(ctx.pool, row, tenantId)
  const lines: string[] = pre.blocked_by ? [`would defer: ${pre.blocked_by}`] : []
  let digest: string | null = null
  if (!pre.blocked_by) {
    const plan = await buildDeletionPlan(ctx.pool, row)
    digest = planDigestOf(plan)
    lines.push(`would freeze plan ${digest.slice(0, 12)}: ${plan.effect.backupIds.length} backups, ${plan.effect.restoreCopies.length} restore copies, ${plan.cardIds.length} cards`, 'would stop access and publish the registry target retired')
    const noCheck: AssertOwned = async () => {}
    for (const stage of ['verify', 'drop_database', 'remove_filestore', 'remove_restore_copies', 'purge_local_backups', 'remove_side_files'] as const) {
      try { lines.push(`would ${stage}: ${JSON.stringify(await ctx.effects.stage({ stage, plan: plan.effect, planDigest: planDigestOf(plan.effect), dryRun: true, assertOwned: noCheck }))}`) }
      catch (error) { lines.push(`${stage} refused: ${codeOf(error)}`) }
    }
    lines.push(`would purge the off-site prefix ${plan.offsite.prefix}`)
  }
  await withTx(ctx, async client => {
    await client.query(`INSERT INTO tenant_deletion_steps(request_id,step,state,intent,attempts,started_at,finished_at,error_code,evidence) VALUES($1,'preflight','skipped','dry run',1,now(),now(),$2,$3::jsonb)
      ON CONFLICT (request_id,step) DO UPDATE SET state='skipped',intent='dry run',finished_at=now(),error_code=$2,evidence=$3::jsonb`, [ctx.id, KILL_SWITCH_OFF, JSON.stringify({ would_do: lines, plan_digest: digest, checks: pre.checks })])
  })
}

const BEFORE_COMMIT: [TenantDeletionStepName, string, (ctx: Ctx, info: StepInfo) => Promise<Outcome>][] = [
  ['stop_access', 'publish the registry target disabled and retired, switch operations off', stopAccess],
  ['commit', 'cross the point of no return', commit],
]
// Everything irreversible comes after the commit. The relay purge goes first (access is stopped, the relay ignores a disabled tenant); the tenant's object
// storage is removed, then the database is dropped, with its own identity gate, BEFORE the provider cards are deleted: a refusal inside `drop_database` must
// never find the cards already gone.
const AFTER_COMMIT: [TenantDeletionStepName, string, (ctx: Ctx, info: StepInfo) => Promise<Outcome>][] = [
  ['unbind_relay', 'remove the tenant bindings from the shared relay', unbindRelay],
  ['clean_telephony', 'purge the tenant state from the telephony cell', cleanTelephony],
  ['remove_storage', 'empty and remove the tenant object storage', removeStorage],
  ['drop_database', 'drop the tenant database', ctx => dropStage(ctx, 'drop_database')],
  ['delete_cards', 'delete the saved cards at the provider, then mark them removed', deleteCards],
  ['remove_filestore', 'remove the tenant filestore', ctx => dropStage(ctx, 'remove_filestore')],
  ['remove_restore_copies', 'remove the restore copies named by the plan', ctx => dropStage(ctx, 'remove_restore_copies')],
  ['purge_local_backups', 'remove the local backups named by the plan', purgeLocalBackups],
  ['purge_offsite', 'purge the off-site prefix and verify it is empty', purgeOffsite],
  ['remove_side_files', 'remove the tenant side files', ctx => dropStage(ctx, 'remove_side_files')],
  ['clean_registry_rows', 'remove the operational rows of the tenant', cleanRegistryRows],
  ['finish', 'prove that no copy of the kinds the drop effect looks for is left, mark the request deleted and queue the final mail', finish],
  ['anonymise_contacts', 'remove the administrator contact from the records', anonymiseContacts],
]

const STEPS_IN_ORDER: TenantDeletionStepName[] = ['preflight', ...BEFORE_COMMIT.map(([name]) => name), ...AFTER_COMMIT.map(([name]) => name)]
const STEPS_BEFORE_FINISH = STEPS_IN_ORDER.slice(0, STEPS_IN_ORDER.indexOf('finish'))

async function runSteps(ctx: Ctx, steps: typeof BEFORE_COMMIT): Promise<boolean> {
  for (const [name, intent, body] of steps) if (await runStep(ctx, name, intent, info => body(ctx, info)) !== 'done') return false
  return true
}

/** Carries one request as far as it can go in this pass. Returns quietly when the lease is lost, the request is withdrawn, or a step must wait. */
async function advance(deps: TenantDeletionDeps, id: string, armHandled: ReadonlySet<string>): Promise<void> {
  const claim = await claimLease(deps.pool, id, ['due', 'deleting'])
  if (!claim) return
  const ctx: Ctx = { ...deps, id, ...claim, armHandled }
  try {
    if (!deps.enabled) { await recordDryRun(ctx); return }
    if (await rearmUnserved(ctx)) return
    if (await runStep(ctx, 'preflight', 'check every precondition, freeze the plan', () => preflight(ctx)) !== 'done') return
    if (!await runSteps(ctx, BEFORE_COMMIT)) return
    await runSteps(ctx, AFTER_COMMIT)
  } catch (error) {
    if (!(error instanceof LeaseLost)) throw error
  } finally {
    await deps.pool.query('UPDATE tenant_deletion_requests SET lease_until=NULL WHERE id=$1 AND fence=$2', [id, claim.fence])
  }
}

/** Undoes the access stop of every request withdrawn before the point of no return. */
async function reinstateWithdrawn(deps: TenantDeletionDeps): Promise<void> {
  const ids = (await deps.pool.query(`SELECT r.id FROM tenant_deletion_requests r WHERE r.state='withdrawn' AND r.plan IS NOT NULL AND r.committed_at IS NULL
    AND NOT EXISTS (SELECT 1 FROM tenant_deletion_steps s WHERE s.request_id=r.id AND s.step='reinstate' AND s.state='done') ORDER BY r.id LIMIT 5`)).rows
  for (const { id } of ids) {
    const claim = await claimLease(deps.pool, id, ['withdrawn'])
    if (!claim) continue
    const ctx: Ctx = { ...deps, id, ...claim }
    try { await runStep(ctx, 'reinstate', 'publish the registry target enabled again, switch operations on', () => reinstate(ctx)) }
    catch (error) { if (!(error instanceof LeaseLost)) throw error }
    finally { await deps.pool.query('UPDATE tenant_deletion_requests SET lease_until=NULL WHERE id=$1 AND fence=$2', [id, claim.fence]) }
  }
}

/** One scheduler pass: reinstates withdrawn requests, then carries every request whose hold has ended (or that is already `deleting` or `deleted` with work left) a step further. Returns the requests touched. */
export async function runTenantDeletions(deps: TenantDeletionDeps, options: { limit?: number } = {}): Promise<number> {
  // The switch's history: a hold that ended before it was first seen on was not served by a runner able to act (see rearmUnserved).
  await deps.pool.query(deps.enabled ? 'UPDATE control_plane_state SET deletion_enabled_since=COALESCE(deletion_enabled_since,now())' : 'UPDATE control_plane_state SET deletion_enabled_since=NULL WHERE deletion_enabled_since IS NOT NULL')
  await clearResolvedCardAlerts(deps.pool)
  await reinstateWithdrawn(deps)
  await disarmSettled(deps)
  const armHandled = deps.enabled ? await armDeletions(deps) : new Set<string>()
  const ids = (await deps.pool.query(`SELECT id FROM tenant_deletion_requests WHERE ((state='due' AND hold_until <= now()) OR state='deleting'
    OR (state='deleted' AND NOT EXISTS (SELECT 1 FROM tenant_deletion_steps s WHERE s.request_id=tenant_deletion_requests.id AND s.step='anonymise_contacts' AND s.state='done')))
    -- A request waiting out a backoff or a deferral is not looked at again before its time, so a stuck one never takes the places of the others.
    AND NOT EXISTS (SELECT 1 FROM tenant_deletion_steps w WHERE w.request_id=tenant_deletion_requests.id AND w.next_attempt_at > now())
    ORDER BY (state = 'deleted'),(stuck_at IS NOT NULL),hold_until,id LIMIT $1`, [options.limit ?? 10])).rows
  let touched = 0
  for (const { id } of ids) {
    if (deps.signal?.aborted) break
    try { await advanceAny(deps, id, armHandled); touched++ } catch (error) { try { deps.log?.(`tenant deletion ${id} failed`, error) } catch { /* never throw */ } }
  }
  return touched
}

/** A `deleted` request only has the anonymisation left. */
async function advanceAny(deps: TenantDeletionDeps, id: string, armHandled: ReadonlySet<string>): Promise<void> {
  const state = (await deps.pool.query('SELECT state FROM tenant_deletion_requests WHERE id=$1', [id])).rows[0]?.state
  if (state !== 'deleted') return advance(deps, id, armHandled)
  const claim = await claimLease(deps.pool, id, ['deleted'])
  if (!claim) return
  const ctx: Ctx = { ...deps, id, ...claim }
  try { await runStep(ctx, 'anonymise_contacts', 'remove the administrator contact from the records', () => anonymiseContacts(ctx)) }
  catch (error) { if (!(error instanceof LeaseLost)) throw error }
  finally { await deps.pool.query('UPDATE tenant_deletion_requests SET lease_until=NULL WHERE id=$1 AND fence=$2', [id, claim.fence]) }
}
