import type { Pool, PoolClient } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { randomUUID } from 'node:crypto'
import { transaction } from '../db.js'
import { billingFedSql } from '../entitlements/billing-fed.js'
import { dateOnly } from './date-only.js'
import { pushCommercialExpiry } from './expiry-push.js'
import { claimUnderReviewSql, trialHeldSql } from './invoice-due.js'
import { CommercialHttpError } from './lifecycle.js'
import { maintenanceOpenSql } from '../shared/workspace-maintenance-read.js'

export const trialCheckoutPrefix = 'trial-checkout:'
export const isTrialCheckout = (order: { idempotency_key: string }) => order.idempotency_key.startsWith(trialCheckoutPrefix)

/** Whether the order collects the first paid period: a trial checkout, or the order that replaced one (it has the same quote). It is not a renewal the customer agreed to have charged. */
export const collectsFirstPeriodSql = (orderId: string) => `EXISTS (SELECT 1 FROM orders o1 JOIN orders o2 ON o2.quote_id=o1.quote_id WHERE o1.id=${orderId} AND o2.idempotency_key LIKE '${trialCheckoutPrefix}%')`

/** A checkout whose invoice keeps its own terms past its day: a transfer of it waits for finance, or was rejected and left the customer days to pay. */
const keepsCheckoutSql = (orderId: string) => `EXISTS (SELECT 1 FROM invoices i WHERE i.order_id=${orderId} AND (
  EXISTS (SELECT 1 FROM invoice_due_extensions x WHERE x.invoice_id=i.id) OR ${claimUnderReviewSql('i.id')}))`

/** Reuse the existing payment lock order. The callers hold the subscription row. */
export async function trialCheckoutOn(client: PoolClient, subscriptionId: string) {
  return (await client.query(`SELECT o.*,r.period_start::text AS checkout_day,${keepsCheckoutSql('o.id')} AS kept FROM orders o
    JOIN renewals r ON r.order_id=o.id JOIN subscriptions s ON s.id=o.subscription_id
    WHERE o.subscription_id=$1 AND o.target_revision_id=s.target_revision_id
      AND o.idempotency_key LIKE $2 AND NOT o.cancelled AND o.payment_state='awaiting_payment'
    FOR UPDATE OF o`, [subscriptionId, trialCheckoutPrefix + '%'])).rows[0]
}

export async function voidTrialCheckoutOn(client: PoolClient, order: { id: string; subscription_id: string; target_revision_id: string }) {
  await client.query("UPDATE orders SET cancelled=true,automatic_refund=true WHERE id=$1", [order.id])
  await client.query("UPDATE invoices SET status='void' WHERE order_id=$1 AND status='issued'", [order.id])
  await client.query("UPDATE renewals SET status='superseded' WHERE order_id=$1", [order.id])
  await client.query('UPDATE subscriptions SET target_revision_id=NULL,revision=revision+1 WHERE id=$1 AND target_revision_id=$2',
    [order.subscription_id, order.target_revision_id])
}

/**
 * An issued invoice describes an immutable calendar period. An abandoned checkout can be reissued the next day.
 * `openedAt` is when the payment was opened: a capture of an attempt opened on the checkout day stays payable after midnight.
 * A checkout with a rejected transfer stays payable until the trial ends, and one whose transfer waits for finance until finance decides.
 */
export async function isTrialCheckoutPayable(client: PoolClient, order: { id: string; subscription_id: string; target_revision_id: string },
  now: Date, openedAt: Date = now) {
  const row = (await client.query(`SELECT s.state,s.trial_ends_at,s.manual_suspension,s.target_revision_id,r.period_start::text AS checkout_day,${keepsCheckoutSql('r.order_id')} AS kept,${claimUnderReviewSql('r.invoice_id')} AS waiting
    FROM subscriptions s JOIN renewals r ON r.subscription_id=s.id AND r.order_id=$2 WHERE s.id=$1`,
  [order.subscription_id, order.id])).rows[0]
  return Boolean(row?.state === 'trialing' && !row.manual_suspension && row.target_revision_id === order.target_revision_id &&
    row.trial_ends_at && (row.waiting || now < new Date(row.trial_ends_at)) && (row.kept || dateOnly(row.checkout_day) === riyadhDate(openedAt)))
}

/**
 * Called after settlement under the same subscription lock, or when the whole first period is already covered. The trial
 * deadline is lifted on the host at once, so a paying customer is never restricted while the paid revision is fulfilled.
 */
export async function markTrialCheckoutPaidOn(client: PoolClient, order: { id: string; subscription_id: string }, now: Date,
  audit: { actor: string; reason: string }) {
  const converted = await client.query(`UPDATE subscriptions SET state='active',trial_outcome='converted',trial_ended_at=$2,
    grace_ends_at=NULL,revision=revision+1 WHERE id=$1 AND state='trialing'`, [order.subscription_id, now])
  if (!converted.rowCount) return
  await client.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata)
    VALUES($1,$2,'trial.converted',$3,$4,$5)`,
  [randomUUID(), audit.actor, order.subscription_id, audit.reason, JSON.stringify({ order_id: order.id, converted_at: now.toISOString() })])
  await pushTrialExpiryOn(client, order, null)
}

/** A trial that would end before `until` runs until then (the caller pushes the new end to the workspace): a rejected transfer never turns a trial read-only before its invoice falls due. */
export async function extendTrialUntilOn(client: PoolClient, order: { id: string; subscription_id: string }, until: Date, actor: string) {
  const extended = await client.query(`UPDATE subscriptions SET trial_ends_at=$2,revision=revision+1 WHERE id=$1 AND state='trialing' AND trial_ends_at < $2`, [order.subscription_id, until])
  if (!extended.rowCount) return
  await client.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,'trial.extended',$3,$4,$5)`,
    [randomUUID(), actor, order.subscription_id, 'Time to pay after a rejected bank transfer', JSON.stringify({ order_id: order.id, trial_ends_at: until.toISOString() })])
}

/** Sends the running trial's end to the workspace, which enforces it by itself: lifted while a transfer waits for finance, back once it is rejected. */
export async function pushTrialEndOn(client: PoolClient, order: { id: string; subscription_id: string }) {
  const trial = (await client.query("SELECT trial_ends_at FROM subscriptions WHERE id=$1 AND state='trialing' AND trial_ends_at IS NOT NULL", [order.subscription_id])).rows[0]
  if (trial) await pushTrialExpiryOn(client, order, trial.trial_ends_at)
}

/**
 * A delivery ended: when the trial deadline changed while it ran and no push of the new one could be queued then, or the one queued names the
 * configuration the delivery replaced, the deadline is sent again. Any other newer push carries it already.
 */
export async function pushTrialEndIfStale(client: PoolClient, delivered: SharedReconfigureJob['authority']) {
  // The delivery carried a deadline, so none a maintenance kept back is owed any more; one that changed since is sent below.
  if (delivered.trial_ends_at !== undefined) await client.query(`UPDATE workspace_maintenance SET trial_end_unsent=false
    WHERE trial_end_unsent AND control_tenant_id=(SELECT s.tenant_id FROM orders o JOIN subscriptions s ON s.id=o.subscription_id WHERE o.id=$1)`, [delivered.order_id])
  const trial = (await client.query(`SELECT s.id,s.trial_ends_at,${trialHeldSql('s.id')} AS held,EXISTS (SELECT 1 FROM shared_jobs j WHERE j.control_tenant_id=s.tenant_id
      AND j.state IN ('queued','running') AND j.payload->>'origin'='trial-end' AND j.payload->'authority'->>'target_revision_id'=s.applied_revision_id::text) AS pushing
    FROM orders o JOIN subscriptions s ON s.id=o.subscription_id WHERE o.id=$1 AND s.state='trialing' AND s.trial_ends_at IS NOT NULL`, [delivered.order_id])).rows[0]
  if (!trial || trial.pushing || (trial.held ? null : new Date(trial.trial_ends_at).toISOString()) === (delivered.trial_ends_at ?? null)) return
  await pushTrialEndOn(client, { id: delivered.order_id, subscription_id: trial.id })
}

/**
 * A refund of a paid checkout whose revision was never delivered, or the cancellation of the order that replaced it, returns the subscription to the running trial: the
 * checkout is cancelled, its fulfilment is closed and the host gets the original deadline back. The paid invoice is left
 * to the caller, which queues the provider-refund credit note for it. Once a fulfilment job exists nothing is reverted.
 * Returns whether the checkout was reverted.
 */
export async function revertTrialCheckoutOn(client: PoolClient, order: { id: string; subscription_id: string; target_revision_id: string; fulfillment_state: string }, reason: string) {
  if (order.fulfillment_state === 'applied') return false
  if ((await client.query('SELECT 1 FROM fulfillment_effects WHERE order_id=$1 AND job_id IS NOT NULL', [order.id])).rowCount) return false
  const reverted = (await client.query(`UPDATE subscriptions SET state='trialing',trial_outcome=NULL,trial_ended_at=NULL,revision=revision+1
    WHERE id=$1 AND state='active' AND trial_outcome='converted' AND trial_ends_at IS NOT NULL AND target_revision_id=$2
    RETURNING trial_ends_at`, [order.subscription_id, order.target_revision_id])).rows[0]
  if (!reverted) return false
  await voidTrialCheckoutOn(client, order)
  await client.query(`UPDATE commercial_outbox SET status='failed',processed_at=now(),payload=payload||jsonb_build_object('error','trial_checkout_refunded')
    WHERE kind='fulfillment.enqueue' AND aggregate_id=$1 AND status='pending'`, [order.id])
  await client.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata)
    VALUES($1,'system:payment','trial.conversion_reverted',$2,$4,$3)`,
  [randomUUID(), order.subscription_id, JSON.stringify({ order_id: order.id, trial_ends_at: new Date(reverted.trial_ends_at).toISOString() }), reason])
  await pushTrialExpiryOn(client, order, new Date(reverted.trial_ends_at))
  return true
}

/** A refused push or a database error the push itself caused; a deadlock or serialization failure retries the whole settlement. */
function operationalPushFailure(error: unknown) {
  if (error instanceof CommercialHttpError) return true
  const code = (error as { code?: unknown })?.code
  return typeof code === 'string' && /^[0-9A-Z]{5}$/.test(code) && code !== '40P01' && code !== '40001'
}

/** What became of a trial deadline: queued, left to the order whose delivery carries it, or refused and recorded. */
type TrialEndPush = 'sent' | 'with_order' | 'failed'
/** The same for one a maintenance kept back; `closed_again` when it failed because the workspace is closed for another maintenance by now, whose end sends it. */
export type MissedTrialEnd = TrialEndPush | 'closed_again'

const TENANT_OF = '(SELECT tenant_id FROM subscriptions WHERE id=$1)'

/** The host deadline follows settlement but an operational push failure never blocks it: the push is rolled back alone and recorded. */
async function pushTrialExpiryOn(client: PoolClient, order: { id: string | null; subscription_id: string }, value: Date | null): Promise<TrialEndPush> {
  const closed = (await client.query(`SELECT id FROM workspace_maintenance WHERE control_tenant_id=${TENANT_OF} AND closed_at IS NULL`, [order.subscription_id])).rows[0]?.id ?? null
  await client.query('SAVEPOINT trial_expiry_push')
  try {
    const queued = await pushCommercialExpiry(client, order.subscription_id, value)
    await client.query('RELEASE SAVEPOINT trial_expiry_push')
    // An order still being delivered carries the deadline: it is owed until that delivery ends (`pushTrialEndIfStale`), and stays so when the order never delivers.
    if (!queued) return 'with_order'
    await client.query(`UPDATE workspace_maintenance SET trial_end_unsent=false WHERE control_tenant_id=${TENANT_OF} AND trial_end_unsent`, [order.subscription_id])
    return 'sent'
  } catch (error) {
    await client.query('ROLLBACK TO SAVEPOINT trial_expiry_push')
    await client.query('RELEASE SAVEPOINT trial_expiry_push')
    if (!operationalPushFailure(error)) throw error
    const code = String((error as { code?: string })?.code ?? (error instanceof Error ? error.message : 'expiry_push_failed')).slice(0, 200)
    console.error('[payments] the trial deadline of subscription %s could not be pushed (%s)', order.subscription_id, code)
    await client.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata)
      VALUES($1,'system:payment','trial.expiry_push_failed',$2,$3,$4)`,
    [randomUUID(), order.subscription_id, code, JSON.stringify({ order_id: order.id, trial_ends_at: value?.toISOString() ?? null })])
    // Closed for maintenance when the push began, or since: `workspace-maintenance --off` sends the deadline, also when it has closed the row by now.
    await client.query(`UPDATE workspace_maintenance SET trial_end_unsent=true WHERE control_tenant_id=${TENANT_OF} AND (id=$2 OR closed_at IS NULL OR closed_at>=now())`, [order.subscription_id, closed])
    return 'failed'
  }
}

const orClosedAgain = async (client: PoolClient, tenantId: string, push: TrialEndPush): Promise<MissedTrialEnd> =>
  push === 'failed' && (await client.query(`SELECT 1 WHERE ${maintenanceOpenSql('$1')}`, [tenantId])).rowCount ? 'closed_again' : push

/**
 * Sends the trial deadline that a maintenance of the workspace kept back, as it stands now, whichever of its maintenances that was; null when none did. The
 * subscription's lock comes first: a push that is failing holds it until its mark is written. A workspace another source feeds by now is left alone: its trial,
 * though still written on the subscription, is not enforced there any more.
 */
export async function sendMissedTrialEnd(pool: Pool, tenantId: string): Promise<MissedTrialEnd | null> {
  return transaction(pool, async client => {
    const subscription = (await client.query(`SELECT s.id,s.trial_ends_at,s.trial_outcome,COALESCE(s.suspended_from,s.state) AS state FROM subscriptions s
      WHERE s.tenant_id=$1 AND ${billingFedSql('s')} ORDER BY s.created_at DESC,s.id DESC LIMIT 1 FOR UPDATE OF s`, [tenantId])).rows[0]
    if (!subscription || !(await client.query('SELECT 1 FROM workspace_maintenance WHERE control_tenant_id=$1 AND trial_end_unsent', [tenantId])).rowCount) return null
    const failed = (await client.query(`SELECT metadata->>'order_id' AS order_id FROM audit_events WHERE action='trial.expiry_push_failed' AND subject=$1
      ORDER BY created_at DESC,id LIMIT 1`, [subscription.id])).rows[0]
    const order = { id: (failed?.order_id ?? null) as string | null, subscription_id: subscription.id as string }
    if (subscription.state === 'trialing' && subscription.trial_ends_at) return orClosedAgain(client, tenantId, await pushTrialExpiryOn(client, order, subscription.trial_ends_at))
    if (subscription.trial_outcome === 'converted') return orClosedAgain(client, tenantId, await pushTrialExpiryOn(client, order, null))
    // The trial ended some other way since, and the order that ended it carries its own policy.
    await client.query('UPDATE workspace_maintenance SET trial_end_unsent=false WHERE control_tenant_id=$1 AND trial_end_unsent', [tenantId])
    return null
  })
}
