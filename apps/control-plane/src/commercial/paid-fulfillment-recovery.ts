import type { Pool, PoolClient } from 'pg'
import { nextOrderState } from '@liwan/commercial-contracts'
import { sharedReconfigureJobSchema, type SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import { quarantinedOnboardingSql } from '../shared/onboarding.js'
import { PRE_WRITE_REFUSALS } from '../shared/commercial-recovery.js'
import { enqueueOutbox } from './outbox.js'
import { markTopupRefunded } from './ai-ledger.js'
import { recordFulfillmentFailure } from './settlements.js'
import { lockCustomerOf } from './form-payments.js'
import { paymentUnderReviewSql } from './invoice-due.js'
import { CommercialHttpError } from './http-error.js'
import { logText } from '../log-text.js'
import { UNRETRYABLE_ENQUEUE_REFUSALS } from './fulfillment-codes.js'
import { withdrawAgreementOf } from './agreement-records.js'
import { isScheduledStart, releaseScheduled } from './scheduled-agreement.js'
import { CATALOG_FOLLOW_KEY_PREFIX } from './catalog-entitlements.js'
import { releasePeriodsOf, reopensSql } from './customer-return.js'
import { endSubscriptionOn } from './subscription-end.js'
import { OPENING_WINDOW_HOURS, openingEndsSql, refundComesSql } from './opening-window.js'

const RETRY_MINUTES = [5, 15, 60]
/** An opening order keeps retrying after the backoff above is used up, one retry this often, while its window is open. */
export const OPENING_RETRY_MINUTES = 60
/** A paid top-up that would take the customer past the balance cap: the money is refunded, never retried into a delivery without the top-up. */
export const AI_BALANCE_LIMIT_EXCEEDED = 'ai_balance_limit_exceeded'
/** What no waiting sets right: a target that moved, a top-up above the cap, an order already released, a refusal no retry changes. An opening order is not kept for one. */
const UNFIXABLE = ['stale_target', AI_BALANCE_LIMIT_EXCEEDED, 'order_not_released', ...UNRETRYABLE_ENQUEUE_REFUSALS]
const PERMANENT = [...UNFIXABLE, 'provision_needs_intervention']

/** A zero-due `new` order is a first trial, or the one a customer returns with: a workspace was promised and there is no money to refund. */
const isFirstTrial = (order: Record<string, any>) => order.kind === 'new' && order.payment_state === 'not_required'
/** The order that opens a workspace, paid or asking nothing. */
const isOpening = (order: Record<string, any>) => order.kind === 'new' && ['paid', 'not_required'].includes(order.payment_state)

/** Whether an opening order is still kept: inside its window (whose start waits for finance to confirm the payment), and failed for something waiting may set right. `window_ends_at` is read with `openingEndsSql`. */
const kept = (order: Record<string, any>, now: Date) => isOpening(order) && (order.window_ends_at === null || now < new Date(order.window_ends_at)) && !UNFIXABLE.includes(order.fulfillment_failure_code ?? '')

// A paid change whose enqueue retries ran out is released at once. An opening order is retried again with the recovery backoff while it is kept.
const PROVISION_STUCK = 'provision_needs_intervention'

const permanentFailure = (code: string | null, order: Record<string, any>) =>
  Boolean(code && (PERMANENT.includes(code) || (code === 'downgrade_below_usage' && isScheduledStart(order as { idempotency_key: string })) || (code.startsWith('retries_exhausted:') && !isOpening(order))))

/** A known non-retryable refusal releases the target on the next pass. Others retry at 5, 15 and 60 minutes. */
export async function scheduleFulfillmentRecovery(client: PoolClient, order: Record<string, any>, code: string) {
  // An opening order waiting on an operator's repair of its provision job is looked at hourly, like any other retry.
  const { window_ends_at } = (await client.query(`SELECT ${openingEndsSql('o')} AS window_ends_at FROM orders o WHERE o.id=$1`, [order.id])).rows[0]
  const keeping = kept({ ...order, window_ends_at, fulfillment_failure_code: code }, new Date())
  const minutes = permanentFailure(code, order) && !(code === PROVISION_STUCK && keeping) ? 0
    : RETRY_MINUTES[order.fulfillment_retries] ?? (keeping ? OPENING_RETRY_MINUTES : 0)
  // A recovery floor set by queueSameDelivery outlives a failure that would release the order at once, so a fenced job is not retried every tick.
  await client.query(`UPDATE orders SET fulfillment_retry_at=CASE WHEN $2::int>0 THEN now()+make_interval(mins=>$2::int)
    WHEN fulfillment_retry_at>now() THEN fulfillment_retry_at ELSE NULL END,fulfillment_failure_code=$3 WHERE id=$1`,
    [order.id, minutes, code])
}

/** The orders that change what a subscription runs. A branch is sold inside the agreement today; one paid for before agreements may still go back. */
const CHANGE_KINDS = ['change', 'branch_add', 'branch_restore']
export const isSubscriptionChange = (order: { kind: string }) => CHANGE_KINDS.includes(order.kind)

// What owes nothing (a first trial, a change inside a trial or a covered one) recovers like a paid order. A catalog follow is not a purchase: the next release delivers it.
// A change whose payment went back while it was delivered is not delivered again: it is closed.
const recoverable = `(o.payment_state='paid' OR (o.payment_state='refunded' AND o.kind IN (${CHANGE_KINDS.map(kind => `'${kind}'`).join(',')})) OR (o.payment_state='not_required' AND o.idempotency_key NOT LIKE '${CATALOG_FOLLOW_KEY_PREFIX}%'))`

type RecoveryJob = {
  id: string; state: string; control_tenant_id: string; payload: unknown
  journal: { stage?: string; operation_id?: string; error_code?: string; may_have_written?: boolean } | null
}
type EffectLink = { job_id: string | null; operation_id: string }
type RecoveryOrder = Parameters<typeof nextOrderState>[0] & {
  id: string; target_revision_id: string; expected_applied_revision_id: string | null
}
type BoundDelivery = Pick<SharedReconfigureJob, 'binding' | 'host'>

function matchingJob(order: Record<string, any>, subscription: Record<string, any>, effect: EffectLink | undefined, job: RecoveryJob | undefined) {
  if (!job || job.id !== effect?.job_id || job.control_tenant_id !== subscription.tenant_id) return null
  const parsed = sharedReconfigureJobSchema.safeParse(job.payload)
  if (!parsed.success || parsed.data.restore || parsed.data.restoreId || parsed.data.authority.ai_push) return null
  const delivery = parsed.data
  const a = delivery.authority
  return delivery.controlTenantId === subscription.tenant_id && a.order_id === order.id
    && a.operation_id === effect.operation_id && a.target_revision_id === order.target_revision_id
    && a.previous_revision_id === order.expected_applied_revision_id ? delivery : null
}

function provenPreWrite(job: RecoveryJob, delivery: SharedReconfigureJob) {
  const journal = job.journal
  return journal?.may_have_written === false && ['failed', 'needs_intervention'].includes(journal.stage ?? '')
    && journal.operation_id === delivery.authority.operation_id && PRE_WRITE_REFUSALS.includes(journal.error_code ?? '')
}

async function currentBinding(client: PoolClient, tenantId: string): Promise<BoundDelivery | null> {
  const b = (await client.query(`SELECT tenant_id,database_name,filestore,registry_revision,host FROM shared_registry_bindings
    WHERE control_tenant_id=$1 AND enabled FOR SHARE`, [tenantId])).rows[0]
  return b ? { host: b.host, binding: { tenantId: b.tenant_id, database: b.database_name, filestore: b.filestore,
    registryRevision: Number(b.registry_revision) } } : null
}

function sameBinding(a: BoundDelivery, b: BoundDelivery) {
  return a.host === b.host && a.binding.tenantId === b.binding.tenantId && a.binding.database === b.binding.database
    && a.binding.filestore === b.binding.filestore && a.binding.registryRevision === b.binding.registryRevision
}

function deferRecovery(client: PoolClient, orderId: string, now: Date) {
  return client.query('UPDATE orders SET fulfillment_retry_at=$2 WHERE id=$1', [orderId, new Date(now.getTime() + 15 * 60_000)])
}

async function queueSameDelivery(client: PoolClient, order: RecoveryOrder, job: RecoveryJob,
  delivery: SharedReconfigureJob, now: Date, currentTarget: boolean) {
  const binding = currentTarget && await currentBinding(client, job.control_tenant_id)
  if (!binding || !sameBinding(binding, delivery)) {
    await deferRecovery(client, order.id, now)
    return
  }
  // The host will verify the exact old effect before running it again. Its original branch ids and operation id stay fenced.
  const next = nextOrderState(order, { type: 'fulfillment_retry' })
  await client.query("UPDATE shared_jobs SET state='queued',lease_until=NULL WHERE id=$1", [job.id])
  // The same fenced job is not retried again before the slowest backoff step has passed, however it fails.
  await client.query('UPDATE orders SET fulfillment_state=$2,fulfillment_retry_at=$3 WHERE id=$1',
    [order.id, next.fulfillment_state, new Date(now.getTime() + RETRY_MINUTES[RETRY_MINUTES.length - 1] * 60_000)])
}

/** The order's last delivery job and its link. The job is missing while a worker holds it. */
async function deliveryOf(client: PoolClient, orderId: string) {
  const open = (await client.query(`SELECT id,state FROM shared_jobs WHERE payload->>'operation'='reconfigure'
    AND payload->'authority'->>'order_id'=$1 AND state IN ('running','queued','needs_intervention')
    ORDER BY created_at DESC LIMIT 1`, [orderId])).rows[0]
  const effect = (await client.query<EffectLink>('SELECT job_id,operation_id FROM fulfillment_effects WHERE order_id=$1', [orderId])).rows[0]
  const jobId = open?.id ?? effect?.job_id
  const job = jobId ? (await client.query<RecoveryJob>('SELECT id,state,control_tenant_id,payload,journal FROM shared_jobs WHERE id=$1 FOR UPDATE SKIP LOCKED', [jobId])).rows[0] : undefined
  return { effect, jobId, job }
}

/**
 * Ends the delivery of a paid order whose transfer finance rejects, before anything reached the workspace. One that is running, or that may have
 * written, is refused: the rejection is decided when it ends. The caller holds the subscription and the order.
 */
export async function closeUndelivered(client: PoolClient, order: Record<string, any>) {
  const subscription = (await client.query('SELECT * FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0]
  const { effect, jobId, job } = await deliveryOf(client, order.id)
  if (!jobId) return
  const delivery = matchingJob(order, subscription, effect, job)
  if (!job || !delivery || !(provenPreWrite(job, delivery) || (job.state === 'queued' && !job.journal))) throw new CommercialHttpError('fulfillment_pending', 409)
  await client.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id=$1", [job.id])
}

/** The branches an order reserved take no place once it is closed: a new one failed, a restored one is in the archive again. */
const releaseBranches = (client: PoolClient, orderId: string) => client.query(`UPDATE commercial_branches SET state=CASE WHEN odoo_company_id IS NULL THEN 'failed' ELSE 'archived' END,
  archived_at=CASE WHEN odoo_company_id IS NULL THEN NULL ELSE now() END WHERE order_id=$1 AND state='pending'`, [orderId])

/** Closes an order whose whole payment went back before anything was delivered: it buys nothing, and its period is free. The caller holds the customer, the subscription and the order. */
export async function closeReturned(client: PoolClient, order: Record<string, any>) {
  await client.query('UPDATE orders SET cancelled=true,fulfillment_retry_at=NULL WHERE id=$1', [order.id])
  await releasePeriodsOf(client, order.id)
  await client.query('UPDATE subscriptions SET target_revision_id=NULL,revision=revision+1 WHERE id=$1 AND target_revision_id=$2', [order.subscription_id, order.target_revision_id])
  await releaseBranches(client, order.id)
}

/**
 * The same for a change of what a subscription runs: its agreement is withdrawn and the one in force goes on, so the next renewal waits for nobody. False
 * while its delivery runs or may have written: recovery asks again once it ended.
 */
export async function releaseReturnedChange(client: PoolClient, order: Record<string, any>): Promise<boolean> {
  try { await closeUndelivered(client, order) } catch (error) {
    if (error instanceof CommercialHttpError && error.code === 'fulfillment_pending') return false
    throw error
  }
  await closeReturned(client, order)
  await withdrawAgreementOf(client, order.target_revision_id, { actor: 'system:billing', reason: 'recorded', metadata: { order_id: order.id, payment_state: 'refunded' } })
  return true
}

/**
 * Gives back what an undelivered order was paid, once: its job is closed, a credit note is pending, the provider refund is queued, and the order lets go of
 * its period, its target, its agreement and its branches. The caller holds the customer, the subscription and the order, and has made sure nothing was written.
 */
async function refundUndelivered(client: PoolClient, order: Record<string, any>, job: RecoveryJob | undefined, by: { actor: string; reason: string }): Promise<string[]> {
  if (job?.state === 'needs_intervention') await client.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id=$1", [job.id])
  await markTopupRefunded(client, order.id, 'system', 'fulfillment not delivered')
  const notes = await recordFulfillmentFailure(client, { order_id: order.id, reason: by.reason, actor: by.actor })
  if (order.payment_state === 'paid') {
    await client.query("UPDATE orders SET payment_state='refund_pending' WHERE id=$1", [order.id])
    await enqueueOutbox(client, { kind: 'reconcile.refund', aggregate_id: order.id, dedupe_key: 'fulfillment-undelivered',
      payload: { attempt_id: order.paid_attempt_id, automatic: true } })
  }
  // The renewal period this order was to buy is not bought: free it so the next run invoices it again.
  await releasePeriodsOf(client, order.id)
  await client.query("UPDATE orders SET fulfillment_state='failed',cancelled=true,fulfillment_retry_at=NULL WHERE id=$1", [order.id])
  await client.query('UPDATE subscriptions SET target_revision_id=NULL,revision=revision+1 WHERE id=$1 AND target_revision_id=$2', [order.subscription_id, order.target_revision_id])
  await withdrawAgreementOf(client, order.target_revision_id, { actor: by.actor, reason: 'vendor_decision' })
  await releaseBranches(client, order.id)
  return notes
}

/**
 * The vendor refunds an opening order whose setup broke before its window closes: the automatic refund, brought forward. Refused while its delivery runs or
 * may have written (`fulfillment_pending`): that stays with the operator. The caller holds the customer and the subscription. Returns the credit notes.
 */
export async function refundOpeningNow(client: PoolClient, orderId: string, by: { actor: string; reason: string }): Promise<string[]> {
  const order = (await client.query(`SELECT o.* FROM orders o WHERE o.id=$1 AND ${refundComesSql('o')} FOR UPDATE`, [orderId])).rows[0]
  if (!order) throw new CommercialHttpError('fulfillment_pending', 409)
  const subscription = (await client.query('SELECT * FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0]
  const { effect, jobId, job } = await deliveryOf(client, order.id)
  const delivery = matchingJob(order, subscription, effect, job)
  if (jobId && !(job && delivery && provenPreWrite(job, delivery))) throw new CommercialHttpError('fulfillment_pending', 409)
  return refundUndelivered(client, order, job, by)
}

export async function recoverPaidFulfillment(pool: Pool, now = new Date()) {
  const due = (await pool.query(`SELECT id,subscription_id FROM orders o WHERE ${recoverable} AND NOT cancelled
    AND fulfillment_state IN ('failed','needs_intervention') AND COALESCE(fulfillment_retry_at,created_at)<=$1 ORDER BY created_at,id LIMIT 20`, [now])).rows
  for (const candidate of due) {
    try {
      await transaction(pool, async client => {
        if (!await lockCustomerOf(client, candidate.subscription_id, { skip: true })) return
        const subscription = (await client.query('SELECT * FROM subscriptions WHERE id=$1 FOR UPDATE SKIP LOCKED', [candidate.subscription_id])).rows[0]
        if (!subscription) return
        const order = (await client.query(`SELECT o.*,(SELECT ${reopensSql('o', 's')} FROM subscriptions s WHERE s.id=o.subscription_id) AS reopens,${openingEndsSql('o')} AS window_ends_at,${refundComesSql('o')} AS refund_comes FROM orders o WHERE id=$1 AND ${recoverable} AND NOT cancelled
          AND fulfillment_state IN ('failed','needs_intervention') AND COALESCE(fulfillment_retry_at,created_at)<=$2 FOR UPDATE SKIP LOCKED`, [candidate.id, now])).rows[0]
        if (!order) return
        const { effect, jobId, job } = await deliveryOf(client, order.id)
        if (jobId && (!job || ['running','queued','verified'].includes(job.state))) return
        if (order.payment_state === 'refunded') {
          if (!await releaseReturnedChange(client, order)) await deferRecovery(client, order.id, now)
          return
        }
        const delivery = matchingJob(order, subscription, effect, job)
        // Nothing is delivered to a subscription that ended: what it paid for and did not get goes back. A new agreement that opens it again is delivered.
        const ended = subscription.state === 'cancelled' && !order.reopens
        const currentTarget = !ended && (subscription.target_revision_id === order.target_revision_id
          || order.kind === 'renewal' && subscription.applied_revision_id === order.target_revision_id)
        // A return's trial opened the account at its issue, on what the earlier life ran. Never delivered in the window, it ends read-only again and the next pass closes its order.
        // A delivery that may have written stays with the operator: its receipt would be refused once the end let go of it.
        const nothingWritten = !jobId || Boolean(job && delivery && provenPreWrite(job, delivery))
        if (currentTarget && nothingWritten && isFirstTrial(order) && subscription.state === 'trialing' && subscription.restarted_at && now >= new Date(order.window_ends_at)) {
          await endSubscriptionOn(client, subscription as Parameters<typeof endSubscriptionOn>[1], { cause: 'return_undelivered', by: 'system', actor: 'commercial-fulfillment',
            reason: `The returning trial was not delivered within ${OPENING_WINDOW_HOURS} hours`, now, metadata: { order_id: order.id } })
          return
        }
        // The operator repaired the quarantine: a first trial blocked on it rejoins the retries instead of waiting for a re-queue by hand.
        const keeping = !ended && kept(order, now)
        const repaired = currentTarget && keeping && order.fulfillment_failure_code === PROVISION_STUCK
          && (await client.query(`SELECT 1 FROM shared_onboardings o LEFT JOIN shared_jobs j ON j.id=o.job_id
            WHERE o.control_tenant_id=$1 AND ${quarantinedOnboardingSql('o','j')}`, [subscription.tenant_id])).rowCount === 0
        if (currentTarget && (repaired || !permanentFailure(order.fulfillment_failure_code, order)) && (isOpening(order) ? keeping : order.fulfillment_retries < RETRY_MINUTES.length)) {
          const next = nextOrderState(order, { type: 'fulfillment_retry' })
          await client.query(`UPDATE orders SET fulfillment_state=$2,fulfillment_retries=fulfillment_retries+1,fulfillment_retry_at=NULL WHERE id=$1`, [order.id, next.fulfillment_state])
          if (job?.state === 'needs_intervention')
            await client.query("UPDATE shared_jobs SET state='queued',lease_until=NULL WHERE id=$1", [job.id])
          else await enqueueOutbox(client, { kind: 'fulfillment.enqueue', aggregate_id: order.id, dedupe_key: `retry:${order.fulfillment_retries + 1}`,
            payload: { order_id: order.id, subscription_id: subscription.id, target_revision_id: order.target_revision_id } })
          return
        }
        if (isFirstTrial(order) && !ended) {
          // A first trial, like any deal that owes nothing, has no money to refund and nothing to release: once the retry window closes or the code is permanent it stays failed, in the
          // vendor attention list as a stalled activation, instead of being cancelled out of sight.
          await deferRecovery(client, order.id, now)
          return
        }
        if (!ended && job && (!delivery || !provenPreWrite(job, delivery))) {
          if (delivery) await queueSameDelivery(client, order, job, delivery, now, currentTarget)
          else await deferRecovery(client, order.id, now)
          return
        }
        if (keeping) {
          // A paid opening order inside its window waits for the next retry, or for the operator's repair.
          await deferRecovery(client, order.id, now)
          return
        }
        if (!ended && isScheduledStart(order)) {
          // Nothing was written, so the renewal is billed as before and the agreement waits for the next one.
          if (job?.state === 'needs_intervention') await client.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id=$1", [job.id])
          await releaseScheduled(client, subscription, order, order.fulfillment_failure_code ?? 'fulfillment_not_delivered')
          return
        }
        if (order.payment_state !== 'paid' && !ended) {
          // Nothing was paid, so nothing is refunded; the customer was promised the change, so it is not dropped out of sight either.
          await deferRecovery(client, order.id, now)
          return
        }
        // A paid order that opens a workspace goes back only when the one rule says it will, the rule every screen and mail names its day by.
        if (isOpening(order) && order.payment_state === 'paid' && !order.refund_comes) {
          await deferRecovery(client, order.id, now)
          return
        }
        // Money finance has not confirmed is not credited back: its decision releases the order, or a later pass does.
        if ((await client.query(`SELECT 1 FROM invoices i WHERE i.order_id=$1 AND ${paymentUnderReviewSql('i.id')}`, [order.id])).rowCount) {
          await deferRecovery(client, order.id, now)
          return
        }
        await refundUndelivered(client, order, job, { actor: 'commercial-fulfillment', reason: order.fulfillment_failure_code ?? 'fulfillment_not_delivered' })
      })
    } catch (error) {
      console.error('[paid-fulfillment-recovery] order %s: %s', candidate.id, logText(error))
      await pool.query(`UPDATE orders SET fulfillment_retry_at=$2 WHERE id=$1 AND NOT cancelled
        AND fulfillment_state IN ('failed','needs_intervention')`, [candidate.id, new Date(now.getTime()+5*60_000)])
        .catch(recordError => console.error('[paid-fulfillment-recovery] could not defer %s: %s', candidate.id, logText(recordError)))
    }
  }
}
