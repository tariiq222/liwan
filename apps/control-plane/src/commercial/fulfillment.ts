import { unopenedTrialCutoff } from './trial-first-login.js'
import { disableAutoRenewIfPlanForbids } from './auto-renew.js'
import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { transaction } from '../db.js'
import { e164MobileSchema, nextOrderState, riyadhDate, type EffectReceipt } from '@liwan/commercial-contracts'
import { activateBranches, archiveBranches, listBranches } from './branches.js'
import { claimOutbox, completeOutbox, deferOutbox, failOutbox, releaseOutbox, type OutboxRow } from './outbox.js'
import { scheduleFulfillmentRecovery } from './paid-fulfillment-recovery.js'
import { UNRETRYABLE_ENQUEUE_REFUSALS } from './fulfillment-codes.js'
import { recoverableTrialPredecessors } from '../shared/commercial-recovery.js'
import { enqueueReconfigureJob } from '../shared/job-store.js'
import type { Config } from '../config.js'
import type { RegistryActor } from '../shared/registry-store.js'
import { onboardSharedTenant, quarantinedOnboardingSql } from '../shared/onboarding.js'
import { commercialEnrollmentActor } from '../shared/commercial-enrollment-authority.js'
import { enqueueOutbox } from './outbox.js'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { catalogFollowMayDeliver } from './catalog-entitlements.js'
import { keptAtTrialEnd } from './free-base.js'
import { hasReachableManager } from './orders.js'
import { deliveredEntitlement } from './ai-ledger.js'
import { trialEndsAt } from './renewals.js'
import { WORKSPACE_DELAY_MS } from './workspace-delay-notice.js'
import { recordSubscriptionState } from './process-log.js'
import { trialHeld } from './invoice-due.js'
import { logText } from '../log-text.js'

/** The Odoo hard expiry: trial end plus the plan's grace, on the UTC calendar Odoo compares. */
export function commercialExpiryDate(trialEndsAt: string | Date, graceDays: number): string {
  const end = new Date(trialEndsAt)
  end.setUTCDate(end.getUTCDate() + graceDays)
  return end.toISOString().slice(0, 10)
}

export async function commercialValidUntil(client: Pool | PoolClient, order: Record<string, any>): Promise<string | null> {
  // A trial that is still running keeps its cutoff through a plan change; only an order that
  // starts the trial, or pays for the period after it, sets or clears the date.
  if (!order.trial_ends_at || !['new', 'change'].includes(order.kind)) return null
  if (order.kind === 'new' && order.payment_state !== 'not_required') return null
  if (order.kind === 'change' && new Date(order.trial_ends_at).getTime() <= Date.now()) return null
  const plan = await client.query('SELECT grace_days FROM plan_revisions WHERE id=$1', [order.snapshot.plan_revision_id])
  return commercialExpiryDate(order.trial_ends_at, Number(plan.rows[0]?.grace_days ?? 0))
}

/**
 * A trial counts from the day the workspace is delivered. A first activation that waited longer than the delay notice
 * (provisioning was down) restarts the 14 days when its job is built, in the transaction that builds the job, so the
 * authority sent to Odoo and the subscription agree. An on-time delivery keeps the date set at sign-up.
 */
async function startTrialAtDelivery(client: PoolClient, order: Record<string, any>, now: Date): Promise<Date | null> {
  const current = order.trial_ends_at ? new Date(order.trial_ends_at) : null
  const firstTrial = order.kind === 'new' && order.payment_state === 'not_required' && !order.applied_revision_id && order.subscription_state === 'trialing'
  if (!current || !firstTrial || now.getTime() - new Date(order.created_at).getTime() < WORKSPACE_DELAY_MS) return current
  const days = Number((await client.query('SELECT trial_days FROM plan_revisions WHERE id=$1', [order.snapshot.plan_revision_id])).rows[0]?.trial_days ?? 0)
  const restarted = new Date(trialEndsAt(days, now))
  if (restarted <= current) return current
  await client.query('UPDATE subscriptions SET trial_ends_at=$2,revision=revision+1 WHERE id=$1', [order.subscription_id, restarted])
  return restarted
}

export type FulfillmentAuthority = SharedReconfigureJob['authority']

export async function trialAuthority(client: PoolClient, subscription: Record<string, any>, snapshot: Record<string, any>, cutoff: Date) {
  const lock = await keptAtTrialEnd(client, { subscription, snapshot, cutoff, start: riyadhDate(cutoff) })
  const entitlement = await deliveredEntitlement(client, subscription.customer_id, lock.entitlement)
  return { trial_ends_at: cutoff.toISOString(), post_trial_features: entitlement.features,
    post_trial_modules: entitlement.modules, post_trial_digest: entitlement.digest }
}

export type SubscriptionReceipt = EffectReceipt & { database?: string; modules_installed?: string[]; root_company_id?: number; admin_user_id?: number; archived_branch_ids?: string[]; branch_read_only?: { branch_id: string; read_only: boolean }[]; roles_not_granted?: boolean; roles_not_granted_reason?: 'no_admin_login' | 'admin_not_found' | 'roles_missing' }

/** Needs a human to read Odoo back: no credit note, the operator settles the money. */
const INTERVENTION_CODES = ['stale_target', 'observed_mismatch', 'provision_needs_intervention']
/** Retrying cannot change the outcome: the order fails and a credit note is recorded. */
const PERMANENT_CODES = [...UNRETRYABLE_ENQUEUE_REFUSALS, 'order_not_found']
/** 1 minute doubling to a 60 minute cap: about four hours before a transient error becomes permanent. */
export const FULFILLMENT_MAX_ATTEMPTS = 10

/**
 * Receipt application is atomic with branch activation and the commercial revision. A receipt never ends a trial: while the
 * subscription is `trialing` it only changes what is applied, and the transition out of the trial belongs to `endTrialOn` (lapse
 * or conversion), so an order applying after the end date but before that runs cannot turn the trial into a paid subscription.
 */
export async function applyReceipt(pool: Pool, input: { order_id: string; receipt: SubscriptionReceipt; verifiedDigest?: string }) {
  try { return await transaction(pool, async client => {
    const result = await client.query(`SELECT o.*,s.tenant_id,s.applied_revision_id,s.target_revision_id AS subscription_target,
      s.state AS subscription_state,s.manual_suspension,r.snapshot FROM orders o JOIN subscriptions s ON s.id=o.subscription_id
      JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE o.id=$1 FOR UPDATE OF o,s`, [input.order_id])
    const order = result.rows[0]
    if (!order) throw new Error('order_not_found')
    if (!order.tenant_id) throw new Error('tenant_required')
    const receipt = input.receipt
    if (receipt.order_id !== order.id || receipt.target_revision_id !== order.target_revision_id || receipt.observed_entitlement_digest !== (input.verifiedDigest ?? order.snapshot.entitlement.digest)) throw new Error('observed_mismatch')
    if (order.fulfillment_state === 'applied') return { applied: true, replay: true }
    if (order.subscription_target !== order.target_revision_id && !(order.kind==='renewal' && !order.subscription_target && order.applied_revision_id===order.target_revision_id) && !catalogFollowMayDeliver(order)) throw new Error('stale_target')
    // A recovered receipt may arrive before a worker persisted its started state.
    const started = order.fulfillment_state === 'queued' ? nextOrderState(order, { type: 'fulfillment_started' }) : order
    const next = nextOrderState(started, { type: 'fulfillment_applied', receipt, target_revision_id: order.target_revision_id })
    await client.query('UPDATE orders SET fulfillment_state=$2 WHERE id=$1', [order.id, next.fulfillment_state])
    await client.query(`UPDATE subscriptions SET applied_revision_id=$2,target_revision_id=NULL,
      state=CASE WHEN manual_suspension THEN state WHEN $3='renewal' THEN 'active' WHEN state='trialing' THEN 'trialing' ELSE 'active' END,
      trial_paid_through=CASE WHEN $3='renewal' THEN NULL ELSE trial_paid_through END,
      trial_ends_at=CASE WHEN $3='renewal' THEN NULL ELSE trial_ends_at END,
      renewal_at=CASE WHEN applied_revision_id IS NULL OR $3='renewal' THEN COALESCE((SELECT period_end FROM renewals WHERE order_id=$5),$4::date,renewal_at) ELSE renewal_at END,
      revision=revision+1 WHERE id=$1`, [order.subscription_id, order.target_revision_id, order.kind, order.snapshot.period_end??null, order.id])
    if (order.subscription_state === 'suspended' && !order.manual_suspension) await recordSubscriptionState(client, { to: 'active',
      subscription: { id: order.subscription_id, customer_id: order.customer_id, state: 'suspended' },
      ...(String(order.idempotency_key).startsWith('free-base-lock:') ? { actor: 'system:free-base-lock', reason: 'free_base' } : { actor: 'system:billing', reason: 'payment_received' }) })
    // A plan that does not allow automatic renewal ends it the moment it is applied; the saved card stays.
    await disableAutoRenewIfPlanForbids(client, order.subscription_id)
    if(!order.applied_revision_id){
      // The HQ branch is the tenant's root company; a first activation without it is an incomplete observation.
      if(!Number.isSafeInteger(receipt.root_company_id) || receipt.root_company_id!<1)throw Error('observed_mismatch')
      await client.query(`INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id,order_id,activated_at)
        VALUES($1,$2,$3,'المقر الرئيسي','hq','included','active',$4,$5,now()) ON CONFLICT DO NOTHING`,
        [randomUUID(),order.subscription_id,order.tenant_id,receipt.root_company_id,order.id])
      // A team-created company is invited by email on first activation; a self-signup customer already holds
      // its handoff link and gets no invitation.
      if(!(await client.query('SELECT 1 FROM public_signup_trials WHERE customer_id=$1',[order.customer_id])).rowCount)
        await enqueueOutbox(client,{kind:'invitation.issue',aggregate_id:order.subscription_id,dedupe_key:'first-activation',payload:{subscription_id:order.subscription_id}})
      // The administrator user id provisioning observed binds the trial to its founder's first sign-in
      // (trial-first-login.ts). A receipt without it leaves the trial waiting; there is no second source to guess from.
      const adminUserId = receipt.admin_user_id
      if(typeof adminUserId === 'number' && Number.isSafeInteger(adminUserId) && adminUserId > 1)
        await client.query(`UPDATE public_signup_trials SET first_admin_user_id=$2
          WHERE customer_id=$1 AND requires_first_login AND first_admin_user_id IS NULL`,[order.customer_id,adminUserId])
    }
    await activateBranches(client, { order_id: order.id, bindings: receipt.branch_bindings })
    await archiveBranches(client,{subscription_id:order.subscription_id,ids:order.snapshot.branch_archive_ids??order.snapshot.branches?.archive??[]})
    if (receipt.branch_read_only?.length) await client.query(`UPDATE commercial_branches b SET read_only=v.read_only
      FROM jsonb_to_recordset($2::jsonb) v(branch_id uuid,read_only boolean)
      WHERE b.subscription_id=$1 AND b.id=v.branch_id`, [order.subscription_id, JSON.stringify(receipt.branch_read_only)])
    const effect=await client.query('SELECT operation_id FROM fulfillment_effects WHERE order_id=$1',[order.id])
    if(!effect.rowCount)throw Error('fulfillment_operation_missing')
    await client.query(`INSERT INTO fulfillment_effects(id,order_id,operation_id,receipt,observed_digest,applied_at)
      VALUES($1,$2,$3,$4,$5,now()) ON CONFLICT(order_id) DO UPDATE SET receipt=EXCLUDED.receipt,observed_digest=EXCLUDED.observed_digest,applied_at=EXCLUDED.applied_at`,
    [randomUUID(), order.id, effect.rows[0].operation_id, receipt, receipt.observed_entitlement_digest])
    return { applied: true, replay: false }
  }) } catch(error) {
    if(error instanceof Error && INTERVENTION_CODES.includes(error.message))await failFulfillment(pool,{order_id:input.order_id,code:error.message})
    throw error
  }
}

export async function failFulfillment(pool: Pool, input: { order_id: string; code: string }) {
  return transaction(pool, client => failFulfillmentOn(client, input))
}

/** Caller owns the transaction. Idempotent: a finished order is left as it is, a credit note is recorded once. */
export async function failFulfillmentOn(client: PoolClient, input: { order_id: string; code: string }) {
  const found = await client.query('SELECT * FROM orders WHERE id=$1 FOR UPDATE', [input.order_id])
  const order = found.rows[0]
  if (!order) throw new Error('order_not_found')
  if (['applied', 'needs_intervention'].includes(order.fulfillment_state)) return
  const started = order.fulfillment_state === 'queued' ? nextOrderState(order, { type: 'fulfillment_started' }) : order
  const type = INTERVENTION_CODES.includes(input.code) ? 'fulfillment_needs_intervention' : 'fulfillment_failed'
  const next = nextOrderState(started, { type })
  await client.query('UPDATE orders SET fulfillment_state=$2 WHERE id=$1', [order.id, next.fulfillment_state])
  if (order.payment_state === 'paid' || (order.payment_state === 'not_required' && order.kind === 'new') || /^trial-(reopen|bootstrap):/.test(order.idempotency_key))
    await scheduleFulfillmentRecovery(client, order, input.code)
}

/** The verified sign-up number, only when it is already E.164; any other shape leaves the first-login gate in place. */
export function signupAdminMobile(mobile: string | null | undefined): string | undefined {
  return e164MobileSchema.safeParse(mobile).data
}

/** Worker-only runtime configuration; omit actor to use paid-subscription service authority.
 * An explicit actor retains the shared onboarding vendor grant/replay checks.
 * Provisioning runs outside commercial row locks because it owns its own transactions.
 */
export type EnrollmentRuntime = { config: Config; actor?: RegistryActor }
async function enrollNewOrder(pool: Pool, orderId: string, runtime?: EnrollmentRuntime) {
  const reservation = await transaction(pool, async client => {
    const customerId = (await client.query('SELECT customer_id FROM orders WHERE id=$1', [orderId])).rows[0]?.customer_id
    if (!customerId) throw Error('order_not_found')
    // Same customer -> subscription -> order lock ordering as quote acceptance.
    const customer = (await client.query('SELECT * FROM customers WHERE id=$1 FOR UPDATE', [customerId])).rows[0]
    const sub = (await client.query('SELECT * FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [customerId])).rows[0]
    const order = (await client.query('SELECT * FROM orders WHERE id=$1 FOR UPDATE', [orderId])).rows[0]
    if (!['paid','not_required'].includes(order.payment_state) || order.cancelled) throw Error('order_not_released')
    if (['failed','needs_intervention'].includes(order.fulfillment_state)) return null
    if (order.kind !== 'new') return null
    if (sub.tenant_id) {
      const incomplete=await client.query('SELECT 1 FROM shared_onboardings WHERE request_id=$1 AND job_id IS NULL',[customer.enrollment_request_id])
      if(!incomplete.rowCount)return null
    }
    if (sub.target_revision_id !== order.target_revision_id) throw Error('stale_target')
    // A reserved onboarding replays from its own stored row: a vendor edit of the customer in between
    // must not change the digest the first attempt registered.
    const stored = customer.enrollment_request_id ? (await client.query(`SELECT o.host,o.admin_name,o.admin_login,o.admin_mobile,t.name,t.catalog_version,t.catalog_tier
      FROM shared_onboardings o JOIN tenants t ON t.id=o.control_tenant_id WHERE o.request_id=$1`, [customer.enrollment_request_id])).rows[0] : undefined
    // A7: the one predicate the pre-payment guard uses, so the two sides cannot disagree. A subscription with a tenant
    // (dedicated mode) proceeds without a manager; the guard now allows that order too.
    if (!stored && !(await hasReachableManager(client, customer, sub))) return { reason: 'enrollment_admin_missing' } as const
    if (!runtime) return { reason: 'enrollment_runtime_missing' } as const
    if (stored) return { input: { request_id: customer.enrollment_request_id as string, name: stored.name, admin_name: stored.admin_name, admin_login: stored.admin_login, ...(stored.admin_mobile ? { admin_mobile: stored.admin_mobile } : {}), slug: stored.host.split('.')[0],
      catalog_version: stored.catalog_version, catalog_tier: stored.catalog_tier, reason: `Enroll paid subscription ${sub.id}` }, customerId, subscriptionId: sub.id }
    const snapshot = (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot
    const catalog = (await client.query(`SELECT r.catalog_version,e.solution FROM catalog_releases r JOIN catalog_entries e ON e.version=r.catalog_version
      WHERE r.id=$1 AND e.status='published' FOR SHARE OF r,e`, [snapshot.entitlement.catalog_release_id])).rows[0]
    if (!catalog || !catalog.solution.tiers.some((t: {id:string}) => t.id==='core')) throw Error('enrollment_base_catalog_missing')
    const requestId = customer.enrollment_request_id ?? randomUUID()
    await client.query('UPDATE customers SET enrollment_request_id=$2 WHERE id=$1', [customer.id,requestId])
    // Onboarding does not accept an arbitrary commercial policy. Pin the base
    // catalog to the immutable subscription entitlement. The core tier includes
    // mandatory applications; reconfigure applies the purchased entitlement later.
    // A self sign-up customer carries the mobile its SMS code verified; the administrator then skips the first-login gate.
    const adminMobile = signupAdminMobile((await client.query('SELECT mobile FROM public_signup_trials WHERE customer_id=$1', [customer.id])).rows[0]?.mobile)
    // The host label: the slug a self sign-up chose, or a label derived from the request for a company created by the team.
    const held = (await client.query("SELECT slug FROM workspace_slugs WHERE customer_id=$1 AND state IN ('held','active')", [customer.id])).rows[0]?.slug as string | undefined
    return { input: { request_id: requestId, name: customer.name, admin_name: customer.admin_name ?? customer.name.slice(0,120), admin_login: customer.admin_login,
      ...(adminMobile ? { admin_mobile: adminMobile } : {}), slug: held ?? `w${requestId.replaceAll('-','').slice(0,12)}`,
      catalog_version: catalog.catalog_version, catalog_tier: 'core', reason: `Enroll paid subscription ${sub.id}` }, customerId, subscriptionId: sub.id }
  })
  if (!reservation || 'reason' in reservation) return reservation
  const actor = runtime!.actor ?? commercialEnrollmentActor(runtime!.config,reservation.input.request_id)
  const tenant = await onboardSharedTenant(pool,runtime!.config,actor,reservation.input)
  await transaction(pool,async client => {
    await client.query('SELECT id FROM customers WHERE id=$1 FOR UPDATE',[reservation.customerId])
    const sub=(await client.query('SELECT tenant_id,target_revision_id FROM subscriptions WHERE id=$1 FOR UPDATE',[reservation.subscriptionId])).rows[0]
    const order=(await client.query('SELECT payment_state,cancelled,target_revision_id FROM orders WHERE id=$1 FOR UPDATE',[orderId])).rows[0]
    if (!['paid','not_required'].includes(order.payment_state) || order.cancelled) throw Error('order_not_released')
    if (sub.target_revision_id!==order.target_revision_id) throw Error('stale_target')
    if (sub.tenant_id && sub.tenant_id!==tenant.tenant_id) throw Error('enrollment_link_conflict')
    await client.query('UPDATE customers SET tenant_id=$2 WHERE id=$1 AND (tenant_id IS NULL OR tenant_id=$2)',[reservation.customerId,tenant.tenant_id])
    if(!sub.tenant_id)await client.query('UPDATE subscriptions SET tenant_id=$2,revision=revision+1 WHERE id=$1',[reservation.subscriptionId,tenant.tenant_id])
    await client.query('UPDATE commercial_branches SET tenant_id=$2 WHERE subscription_id=$1 AND tenant_id IS NULL',[reservation.subscriptionId,tenant.tenant_id])
  })
  return null
}
/** Terminal step in one transaction: outbox row, then order (the main path's lock order), then the row is marked failed. */
export async function failEnqueueTerminally(pool: Pool, row: OutboxRow, code: string) {
  await transaction(pool,async client=>{
    const pending=await client.query("SELECT id FROM commercial_outbox WHERE id=$1 AND status='pending' FOR UPDATE",[row.id])
    if(!pending.rowCount)return
    if(code!=='order_not_found')await failFulfillmentOn(client,{order_id:row.aggregate_id,code})
    await failOutbox(client,row.id,code)
  })
}

async function handleEnqueueFailure(pool: Pool, row: OutboxRow, code: string) {
  const result={order_id:row.aggregate_id,reason:code}
  if(code==='order_not_released'){
    // Refunded or cancelled: refund_pending owns the money, the order is left alone.
    await failOutbox(pool,row.id,code)
    return result
  }
  if(INTERVENTION_CODES.includes(code)||PERMANENT_CODES.includes(code)){
    await failEnqueueTerminally(pool,row,code)
    return result
  }
  if(row.attempts+1>=FULFILLMENT_MAX_ATTEMPTS){
    await failEnqueueTerminally(pool,row,`retries_exhausted: ${code}`)
    return result
  }
  await deferOutbox(pool,row.id,code)
  return result
}

export async function processFulfillmentOutbox(pool: Pool, options: { limit?: number; enrollment?: EnrollmentRuntime; signal?: AbortSignal } = {}) {
  const limit=options.limit??20
  if (!Number.isSafeInteger(limit) || limit<1 || limit>1000) throw Error('limit_invalid')
  const rows=await claimOutbox(pool,['fulfillment.enqueue'],limit)
  const results: {order_id:string;job_id?:string;reason?:string}[]=[]
  for (const row of rows) {
    // Worker shutdown: the order in flight finishes; every other claimed row gives its lease back.
    if (options.signal?.aborted) { await releaseOutbox(pool,row.id); continue }
    try {
      const enrollment=await enrollNewOrder(pool,row.aggregate_id,options.enrollment)
      const result=await transaction(pool,async client=>{
        // claimOutbox releases selection locks; reacquire to serialize consumers.
        const pending=await client.query("SELECT id FROM commercial_outbox WHERE id=$1 AND status='pending' FOR UPDATE",[row.id])
        if(!pending.rowCount)return null
        const found=await client.query(`SELECT o.*,s.tenant_id,s.applied_revision_id,s.target_revision_id AS subscription_target,
          s.trial_ends_at,EXISTS (SELECT 1 FROM public_signup_trials t
            WHERE t.customer_id=s.customer_id AND t.requires_first_login) AS starts_on_login,s.state AS subscription_state,s.suspended_from,s.revision,s.commercial_expiry_revision,r.snapshot,
          (SELECT trial_ended_at FROM free_base_locks WHERE subscription_id=s.id AND state='pending' AND cause IN ('trial_end','first_invoice_unpaid')) AS trial_lock_cutoff
          FROM orders o JOIN subscriptions s ON s.id=o.subscription_id JOIN subscription_revisions r ON r.id=o.target_revision_id
          WHERE o.id=$1 FOR UPDATE OF o,s`,[row.aggregate_id])
        const order=found.rows[0]
        if(!order)throw Error('order_not_found')
        if(['failed','needs_intervention'].includes(order.fulfillment_state)){
          // Finished orders get no more work.
          await failOutbox(client,row.id,`order_${order.fulfillment_state}`)
          return {order_id:order.id as string,reason:`order_${order.fulfillment_state}`}
        }
        if(!order.tenant_id){
          const reason=enrollment?.reason??'tenant_required'
          await client.query("UPDATE commercial_outbox SET payload=payload||jsonb_build_object('reason','tenant_required','enrollment_reason',$2::text) WHERE id=$1",[row.id,reason])
          await releaseOutbox(client,row.id)
          return {order_id:order.id as string,reason}
        }
        // A quarantined onboarding never becomes ready by itself: the job's state or the onboarding's own stage parks it.
        const stuck=await client.query(`SELECT 1 FROM shared_onboardings o LEFT JOIN shared_jobs j ON j.id=o.job_id
          WHERE o.control_tenant_id=$1 AND ${quarantinedOnboardingSql('o','j')}`,[order.tenant_id])
        if(stuck.rowCount)throw Error('provision_needs_intervention')
        const readiness=await client.query(`SELECT 1 FROM shared_onboardings o JOIN tenants t ON t.id=o.control_tenant_id
          LEFT JOIN shared_jobs j ON j.id=o.job_id WHERE o.control_tenant_id=$1
          AND (t.status<>'active' OR o.stage<>'active' OR j.state IS DISTINCT FROM 'verified'
          OR j.payload_digest IS DISTINCT FROM o.job_digest OR j.receipt->>'payloadDigest' IS DISTINCT FROM o.job_digest)`,[order.tenant_id])
        if(readiness.rowCount){
          await client.query("UPDATE commercial_outbox SET payload=payload||jsonb_build_object('reason','enrollment_pending') WHERE id=$1",[row.id])
          await releaseOutbox(client,row.id)
          return {order_id:order.id as string,reason:'enrollment_pending'}
        }
        if(!['paid','not_required'].includes(order.payment_state) || order.cancelled)throw Error('order_not_released')
        if(order.fulfillment_state==='applied'){await completeOutbox(client,row.id);return {order_id:order.id as string}}
        const renewalFastPath=order.kind==='renewal' && !order.subscription_target && order.applied_revision_id===order.target_revision_id && !order.trial_ends_at
        if(renewalFastPath){
          // A normal renewal retains the already-applied immutable policy: no Odoo effect
          // or reconfigure business-key replay is needed, only paid period rollover.
          const renewal=await client.query('SELECT period_end FROM renewals WHERE order_id=$1 FOR UPDATE',[order.id])
          if(!renewal.rowCount)throw Error('renewal_missing')
          await client.query('UPDATE subscriptions SET renewal_at=GREATEST(renewal_at,$2::date),trial_paid_through=NULL,revision=revision+1 WHERE id=$1',[order.subscription_id,renewal.rows[0].period_end])
          await client.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1",[order.id])
          await completeOutbox(client,row.id)
          return {order_id:order.id as string}
        }
        const renewalFromTrial=order.kind==='renewal' && !order.subscription_target && order.applied_revision_id===order.target_revision_id
        if(order.subscription_target!==order.target_revision_id && !renewalFromTrial && !catalogFollowMayDeliver(order))throw Error('stale_target')
        const binding=await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true FOR SHARE',[order.tenant_id])
        if(!binding.rowCount)throw Error('tenant_unavailable')
        const b=binding.rows[0]
        const operation=randomUUID()
        const effect=await client.query(`INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,$3)
          ON CONFLICT(order_id) DO UPDATE SET order_id=EXCLUDED.order_id RETURNING operation_id`,[randomUUID(),order.id,operation])
        const branches=await listBranches(client,order.subscription_id)
        // A pending branch that already has an Odoo company is a restore: its company is reactivated, not created.
        const ordered=branches.items.filter(x=>x.order_id===order.id && x.state==='pending')
        const expiryRevision = Number(order.commercial_expiry_revision) + 1
        await client.query('UPDATE subscriptions SET commercial_expiry_revision=$2,revision=revision+1 WHERE id=$1', [order.subscription_id, expiryRevision])
        order.trial_ends_at=await startTrialAtDelivery(client,order,new Date())
        const lock = String(order.idempotency_key).startsWith('free-base-lock:')
        const deliveredCutoff = order.trial_lock_cutoff ?? order.trial_ends_at ?? (order.starts_on_login ? unopenedTrialCutoff : null)
        // The trial's own deadline stays lifted while a transfer waits for finance; a rejection sends it back.
        const lifted = !order.trial_lock_cutoff && await trialHeld(client, order.subscription_id)
        const trialCutoff = deliveredCutoff && !lifted && order.kind !== 'renewal' && !lock && (order.subscription_state === 'trialing' || order.suspended_from === 'trialing' || order.trial_lock_cutoff)
          ? new Date(deliveredCutoff) : null
        const trialPolicy = trialCutoff ? await trialAuthority(client, { ...order, id: order.subscription_id }, order.snapshot, trialCutoff)
          : { trial_ends_at: null, ...(lock ? { excess_settle: true as const } : {}) }
        const predecessors = lock ? await recoverableTrialPredecessors(client, order.id) : []
        const authority:FulfillmentAuthority={order_id:order.id,operation_id:effect.rows[0].operation_id,previous_revision_id:order.applied_revision_id,
          target_revision_id:order.target_revision_id,entitlement:await deliveredEntitlement(client,order.customer_id,{modules:order.snapshot.entitlement.modules,features:order.snapshot.entitlement.features,
            digest:order.snapshot.entitlement.digest,compiler_version:order.snapshot.entitlement.compiler_version}),
          branches:{apply:ordered.filter(x=>x.odoo_company_id===null).map(x=>({branch_id:x.id,name:x.name})),archive:order.snapshot.branch_archive_ids??order.snapshot.branches?.archive??[],
            ...(ordered.some(x=>x.odoo_company_id!==null)?{restore:ordered.filter(x=>x.odoo_company_id!==null).map(x=>x.id)}:{})},
          ...trialPolicy, ...(predecessors.length ? { recoverable_predecessors: predecessors } : {}), commercial_valid_until: null,
          commercial_valid_until_revision: expiryRevision}
        const job=await enqueueReconfigureJob(client,{schemaVersion:1,operation:'reconfigure',requestId:authority.operation_id,controlTenantId:order.tenant_id,
          ...(lock ? { origin: 'trial-end' as const } : {}), host:b.host,binding:{tenantId:b.tenant_id,database:b.database_name,filestore:b.filestore,registryRevision:Number(b.registry_revision)},authority})
        await client.query('UPDATE fulfillment_effects SET job_id=$2 WHERE order_id=$1',[order.id,job.id])
        await client.query("UPDATE orders SET fulfillment_state='queued' WHERE id=$1 AND fulfillment_state='not_started'",[order.id])
        await completeOutbox(client,row.id)
        return {order_id:order.id as string,job_id:job.id}
      })
      if(result)results.push(result)
    }catch(error){
      const code=error instanceof Error?error.message:'fulfillment_enqueue_failed'
      try{results.push(await handleEnqueueFailure(pool,row,code))}
      catch(handlingError){
        // One bad row must not stop the batch; its lease expires and it is claimed again.
        // The cause is logged and kept on the row so the operator can read it.
        const detail=`${code}; ${handlingError instanceof Error?`${handlingError.name}: ${handlingError.message}`:String(handlingError)}`.slice(0,300)
        console.error('[control-plane] fulfillment failure handling failed for outbox %s: %s',row.id,logText(detail))
        await pool.query("UPDATE commercial_outbox SET payload=payload||jsonb_build_object('error',$2::text) WHERE id=$1 AND status='pending'",[row.id,`failure_handling_failed: ${detail}`])
          .catch(e=>console.error('[control-plane] could not record failure cause for outbox %s: %s',row.id,logText(e)))
        results.push({order_id:row.aggregate_id,reason:'failure_handling_failed'})
      }
    }
  }
  return results
}
