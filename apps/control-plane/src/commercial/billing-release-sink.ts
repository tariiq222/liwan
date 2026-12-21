import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import type { ReleaseSink } from '../entitlements/sinks.js'
import { applyReceipt, failFulfillmentOn } from './fulfillment.js'
import { catalogFollowMayDeliver } from './catalog-entitlements.js'
import { PRE_WRITE_REFUSALS } from '../shared/commercial-recovery.js'

type TrialPredecessor = { revision_id: string; digest: string }

/** Exact host predecessor identities for the active free-base lock, without transferring any paid entitlement. */
export async function recoverableTrialPredecessors(client: Pick<PoolClient, 'query'>, orderId: string): Promise<TrialPredecessor[]> {
  return (await client.query<TrialPredecessor>(`WITH lock_order AS (
    SELECT current.id,current.subscription_id,current.customer_id,current.expected_applied_revision_id,current.effective_at,
      s.tenant_id,l.trial_ended_at,l.pre_lock_revision_id
    FROM orders current JOIN subscriptions s ON s.id=current.subscription_id
    JOIN free_base_locks l ON l.subscription_id=s.id AND l.state='ordered' AND l.order_id=current.id
    WHERE current.id=$1 AND current.kind='change' AND NOT current.cancelled
      AND current.idempotency_key LIKE 'free-base-lock:'||s.id::text||':%'
      AND s.target_revision_id=current.target_revision_id
  ), abandoned AS (
    SELECT previous.*,lock_order.trial_ended_at,lock_order.pre_lock_revision_id,j.payload,j.journal
    FROM lock_order JOIN orders previous ON previous.subscription_id=lock_order.subscription_id AND previous.id<>lock_order.id
      AND previous.customer_id=lock_order.customer_id AND previous.expected_applied_revision_id=lock_order.expected_applied_revision_id
      AND previous.kind='change' AND previous.cancelled AND previous.fulfillment_state='failed'
    JOIN subscription_revisions r ON r.id=previous.target_revision_id AND r.subscription_id=lock_order.subscription_id
    JOIN fulfillment_effects e ON e.order_id=previous.id
    JOIN shared_jobs j ON j.id=e.job_id AND j.control_tenant_id=lock_order.tenant_id
    WHERE j.state='failed' AND j.payload->>'operation'='reconfigure' AND COALESCE(j.payload->>'restore','false')='false'
      AND NOT (j.payload ? 'restoreId') AND COALESCE(j.payload#>>'{authority,ai_push}','false')='false'
      AND j.payload#>>'{authority,order_id}'=previous.id::text
      AND j.payload#>>'{authority,target_revision_id}'=previous.target_revision_id::text
      AND j.payload#>>'{authority,previous_revision_id}'=lock_order.expected_applied_revision_id::text
      AND j.payload#>>'{authority,operation_id}'=e.operation_id
      AND j.payload#>>'{authority,entitlement,digest}'=r.snapshot#>>'{entitlement,digest}'
  ), proven AS (
    SELECT b.target_revision_id AS revision_id,b.payload#>>'{authority,entitlement,digest}' AS digest
    FROM abandoned b,lock_order
    WHERE b.idempotency_key LIKE 'free-base-lock:'||lock_order.subscription_id::text||':%'
      AND b.effective_at=lock_order.effective_at AND b.payload->>'origin'='trial-end'
      AND (b.journal->>'may_have_written'='true' OR b.journal->>'stage'='started' OR b.journal->>'error_code' <> ALL($2::text[]))
    UNION ALL
    SELECT b.target_revision_id,d.digest FROM abandoned b
    JOIN payment_attempts a ON a.id=b.paid_attempt_id AND a.order_id=b.id AND a.status='succeeded'
    JOIN commercial_outbox refund ON refund.kind='reconcile.refund' AND refund.aggregate_id=b.id::text
      AND refund.dedupe_key='fulfillment-undelivered' AND refund.payload->>'attempt_id'=a.id::text
      AND refund.payload->'automatic'='true'::jsonb
    CROSS JOIN LATERAL (VALUES (b.payload#>>'{authority,entitlement,digest}'), (b.payload#>>'{authority,post_trial_digest}')) d(digest)
    WHERE b.payment_state IN ('refund_pending','refunded') AND b.created_at<b.trial_ended_at
      AND b.expected_applied_revision_id=b.pre_lock_revision_id
      AND b.payload#>>'{authority,trial_ends_at}' IS NOT NULL
      AND b.journal->>'operation_id'=b.payload#>>'{authority,operation_id}'
      AND (b.journal->>'may_have_written'='true' OR b.journal->>'stage'='started')
      AND b.payload#>'{authority,branches,apply}'='[]'::jsonb
      AND b.payload#>'{authority,branches,archive}'='[]'::jsonb
      AND COALESCE(b.payload#>'{authority,branches,restore}','[]'::jsonb)='[]'::jsonb
  )
  SELECT DISTINCT revision_id,digest FROM proven WHERE digest ~ '^[a-f0-9]{64}$' ORDER BY revision_id,digest`,
  [orderId, PRE_WRITE_REFUSALS])).rows
}

/**
 * Share-locks the subscription, then the job's order: billing's lock order is customer, subscription, order, and the
 * writers take the subscription before the order (`lockSettlement`, `FOR UPDATE OF s,o` in fulfillment.ts; PostgreSQL
 * takes the locks in the OF-list order). The caller then locks the release and the tenant's state: customer, subscription,
 * order, release, state, which is the order of a writer whose trigger reaches the seam.
 */
async function lock(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  await client.query(`SELECT 1 FROM subscriptions s JOIN orders o ON o.subscription_id=s.id
    WHERE s.tenant_id=$1 AND o.id=$2 FOR SHARE OF s,o`, [job.controlTenantId, job.authority.order_id])
}

/**
 * The subscription's own record of what it may move to, read under the locks `lock` took: the order must belong
 * to the tenant's subscription and target one of its revisions. A rejected transfer reversed the order after it was
 * applied: it still authorises the configuration the workspace keeps (the applied revision) until its replacement is due,
 * and nothing else. A restore, an applied order and a renewal reusing the applied revision re-deliver that revision; a
 * catalog follow its own computed one; every other order only the subscription's target.
 */
async function verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const target = job.authority.target_revision_id
  const row = (await client.query(`SELECT s.applied_revision_id,s.target_revision_id,o.payment_state,o.fulfillment_state,
      o.idempotency_key,o.expected_applied_revision_id
    FROM subscriptions s JOIN orders o ON o.subscription_id=s.id JOIN subscription_revisions r ON r.id=$3
    WHERE s.tenant_id=$1 AND o.id=$2 AND r.subscription_id=s.id`, [job.controlTenantId, job.authority.order_id, target])).rows[0]
  if (!row || (row.payment_state === 'reversed' && row.applied_revision_id !== target)) throw Error('order_not_released')
  // A paid trial renewal legitimately reuses the applied revision while the order is still
  // queued, so accepting only `target_revision_id` would mark it stale before the effect runs.
  const renewalOfApplied = row.target_revision_id === null && row.applied_revision_id === target
  const catalogFollow = catalogFollowMayDeliver({ ...row, subscription_target: row.target_revision_id })
  const authoritative = job.restore || row.fulfillment_state === 'applied' || renewalOfApplied ? row.applied_revision_id
    : catalogFollow ? target : row.target_revision_id
  if (authoritative !== target) throw Error('stale_target')
}

/**
 * Proves the recoverable predecessors of a free-base lock delivery. While its order is applied, only the exact persisted
 * authority and receipt can finish a replay (the receipt may have been committed before the job's last journal write);
 * otherwise every predecessor must be one the lock may recover.
 */
async function verifyPredecessors(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const a = job.authority
  const predecessors = a.recoverable_predecessors
  if (!predecessors) return
  if (job.origin !== 'trial-end' || job.restore || a.excess_settle !== true || a.trial_ends_at !== null)
    throw Error('recovery_predecessor_invalid')
  const order = (await client.query('SELECT fulfillment_state FROM orders WHERE id=$1', [a.order_id])).rows[0]
  if (order?.fulfillment_state === 'applied') {
    const replay = await client.query(`SELECT 1 FROM fulfillment_effects e JOIN shared_jobs j ON j.id=e.job_id
      WHERE e.order_id=$1 AND e.operation_id=$2 AND e.observed_digest=$3 AND e.applied_at IS NOT NULL
        AND e.receipt->>'order_id'=$1::text AND e.receipt->>'database'=$4 AND e.receipt->>'target_revision_id'=$5
        AND e.receipt->>'observed_entitlement_digest'=$3
        AND j.control_tenant_id=$6 AND j.payload#>>'{authority,order_id}'=$1::text
        AND j.payload#>>'{authority,operation_id}'=$2 AND j.payload#>>'{authority,target_revision_id}'=$5
        AND j.payload#>>'{authority,entitlement,digest}'=$3
        AND j.payload#>'{authority,recoverable_predecessors}'=$7::jsonb`,
    [a.order_id, a.operation_id, a.entitlement.digest, job.binding.database, a.target_revision_id,
      job.controlTenantId, JSON.stringify(predecessors)])
    if (!replay.rowCount) throw Error('recovery_predecessor_invalid')
    return
  }
  const allowed = await recoverableTrialPredecessors(client, a.order_id)
  if (!predecessors.every(v => allowed.some(p => p.revision_id === v.revision_id && p.digest === v.digest)))
    throw Error('recovery_predecessor_invalid')
}

/**
 * An expired claim can precede the transaction that records both the start journal and the order's transition to
 * applying. Put that order's job back through normal dispatch. A failed order can also lack a journal if the worker
 * stopped while recording the refusal, so it stays isolated.
 */
async function requeueUnstarted(pool: Pool): Promise<void> {
  await pool.query(`UPDATE shared_jobs job SET state='queued'
    FROM fulfillment_effects effect
    JOIN orders purchase ON purchase.id=effect.order_id
    JOIN subscriptions subscription ON subscription.id=purchase.subscription_id
    JOIN tenants tenant ON tenant.id=subscription.tenant_id
    WHERE effect.job_id=job.id AND tenant.id=job.control_tenant_id
    AND tenant.commercial_mode='saas' AND tenant.operations_enabled=true
    AND job.payload->>'operation'='reconfigure'
    AND job.state='needs_intervention' AND job.attempt_id IS NOT NULL AND job.journal IS NULL
    AND purchase.fulfillment_state='queued' AND purchase.payment_state IN ('paid','not_required')
    AND NOT purchase.cancelled`)
}

/** Billing's bookkeeping for a release it issued: the release id is the order id. */
export const billingReleaseSink: ReleaseSink = {
  async started(client, releaseId) {
    await client.query("UPDATE orders SET fulfillment_state='applying' WHERE id=$1 AND fulfillment_state='queued'", [releaseId])
  },
  async applied(pool, input) {
    await applyReceipt(pool, { order_id: input.releaseId, receipt: input.receipt, verifiedDigest: input.verifiedDigest })
  },
  async failed(client, input) {
    await failFulfillmentOn(client, { order_id: input.releaseId, code: input.code })
  },
  async retryAbandoned(client, releaseId) {
    // Only a free-base lock's order ends with its delivery; any other order keeps its state for the operator.
    await client.query(`UPDATE orders SET fulfillment_state='failed' WHERE id=$1 AND fulfillment_state<>'applied'
      AND idempotency_key LIKE 'free-base-lock:%'`, [releaseId])
  },
  async retryQueued(client, releaseId) {
    await client.query("UPDATE orders SET fulfillment_state='queued' WHERE id=$1 AND NOT cancelled AND fulfillment_state IN ('failed','needs_intervention')", [releaseId])
  },
  lock,
  verifyTarget,
  verifyPredecessors,
  requeueUnstarted,
}
