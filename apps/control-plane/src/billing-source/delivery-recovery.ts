import type { Pool, PoolClient } from 'pg'
import { transaction } from '../db.js'
import { PRE_WRITE_REFUSALS } from '../shared/commercial-recovery.js'
import { openIssue, resolveIssue } from './issues.js'
import { deliveryErrorCode } from './releases.js'
import { reportDelivery } from './writeback.js'

/** Minutes to wait before the first, second and third retry of the same job: after the third the operator decides. */
const RETRY_MINUTES = [5, 15, 60]
const BATCH = 20
/** `recovery_at` of a job whose retries ended and whose failure was reported: the scan skips it from then on. */
const REPORTED = 'infinity'
/** The effect refuses with this code only after it observed that the tenant still runs the revision before: no earlier attempt applied the target. */
const NOT_APPLIED = 'downgrade_below_usage'

type FailedDelivery = { id: string; control_tenant_id: string; journal: { error_code?: string; may_have_written?: boolean } | null; recovery_attempts: number; recovery_at: Date | null; authorized: boolean; ended: boolean }

/**
 * The jobs of this source's releases that stopped in `needs_intervention` and are due, oldest first. The release may be revoked, or
 * applied already when the engine stopped between the receipt and the job's own completion. One refused as `NOT_APPLIED` waits for
 * no retry. Of an ended workspace every open delivery that does not run: the engine refuses them all, and one left open would hold back its deletion.
 */
const DUE_JOBS_SQL = `SELECT j.id FROM shared_jobs j
  JOIN entitlement_releases r ON r.id::text=j.payload#>>'{authority,order_id}' AND r.control_tenant_id=j.control_tenant_id
  JOIN entitlement_state st ON st.control_tenant_id=j.control_tenant_id
  WHERE j.state IN ('queued','needs_intervention') AND j.payload->>'operation'='reconfigure' AND COALESCE(j.payload->>'restore','false')='false'
    AND COALESCE(j.payload#>>'{authority,ai_push}','false')='false'
    AND r.source='billing_source' AND st.source='billing_source'
    AND (st.status='ended' OR (j.state='needs_intervention'
      AND (j.recovery_at IS NULL OR j.recovery_at<=$1 OR j.journal->>'error_code'='${NOT_APPLIED}')))
  ORDER BY j.created_at,j.id LIMIT ${BATCH}`

/** The subscription this source feeds the tenant from; the job's failure is reported against it. */
async function subscriptionOf(client: PoolClient, tenantId: string): Promise<string | undefined> {
  const row = (await client.query('SELECT subscription_id::text AS id FROM billing_source_subscriptions WHERE control_tenant_id=$1', [tenantId])).rows[0]
  return row?.id
}

/**
 * Closes a job whose revision the tenant does not run, or whose workspace has ended, as `failed`, so it no longer blocks the
 * tenant, and asks for the next evaluation of its subscription: step 6 of `evaluateSubscription` then authors a fresh revision
 * under its own backoff.
 */
export async function closeForFreshRelease(client: PoolClient, job: { id: string; control_tenant_id: string }): Promise<void> {
  await client.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id=$1", [job.id])
  await client.query('UPDATE billing_source_subscriptions SET evaluated_at=NULL WHERE control_tenant_id=$1', [job.control_tenant_id])
}

/** Nobody waits for the delivery of an ended workspace any more, so its issue goes with its job. */
async function closeJob(client: PoolClient, job: FailedDelivery): Promise<void> {
  await closeForFreshRelease(client, job)
  const subscriptionId = job.ended ? await subscriptionOf(client, job.control_tenant_id) : undefined
  if (subscriptionId) await resolveIssue(client, 'delivery_failed', `subscription:${subscriptionId}`)
}

/**
 * The retries ended, or the release is revoked and cannot be delivered again: the job stays in `needs_intervention` for the
 * operator (it may have written, so the tenant's revision is unknown). The failure opens an issue; `failed` reaches Liwan only before the workspace's first delivery.
 */
async function reportExhausted(client: PoolClient, job: FailedDelivery): Promise<void> {
  const subscriptionId = await subscriptionOf(client, job.control_tenant_id)
  if (subscriptionId) {
    await openIssue(client, { kind: 'delivery_failed', subject: `subscription:${subscriptionId}`, detail: { code: deliveryErrorCode(job.journal?.error_code) } })
    const delivered = (await client.query('SELECT applied_release_id FROM entitlement_state WHERE control_tenant_id=$1', [job.control_tenant_id])).rows[0]?.applied_release_id
    if (!delivered) await reportDelivery(client, { subscriptionId, state: 'failed', reason: 'delivery_failed' })
  }
  await client.query(`UPDATE shared_jobs SET recovery_at='${REPORTED}' WHERE id=$1`, [job.id])
}

async function recoverOne(client: PoolClient, id: string, now: Date): Promise<void> {
  const job = (await client.query(`SELECT j.id,j.control_tenant_id,j.journal,j.recovery_attempts,j.recovery_at,r.authorized,st.status='ended' AS ended
    FROM shared_jobs j JOIN entitlement_releases r ON r.id::text=j.payload#>>'{authority,order_id}' JOIN entitlement_state st ON st.control_tenant_id=j.control_tenant_id
    WHERE j.id=$1 AND (j.state='needs_intervention' OR (j.state='queued' AND st.status='ended')) FOR UPDATE OF j SKIP LOCKED`, [id])).rows[0] as FailedDelivery | undefined
  if (!job) return
  const code = job.journal?.error_code ?? ''
  if (job.ended || code === NOT_APPLIED) return closeJob(client, job)
  if (job.recovery_at && job.recovery_at > now) return
  if (job.journal?.may_have_written === false && PRE_WRITE_REFUSALS.includes(code)) return closeJob(client, job)
  if (!job.authorized || job.recovery_attempts >= RETRY_MINUTES.length) return reportExhausted(client, job)
  if (!job.recovery_at) {
    await client.query('UPDATE shared_jobs SET recovery_at=$2 WHERE id=$1', [id, new Date(now.getTime() + RETRY_MINUTES[job.recovery_attempts]! * 60_000)])
    return
  }
  // The same job runs again with its own operation id: the tenant observes first and returns the receipt it already has.
  await client.query("UPDATE shared_jobs SET state='queued',recovery_attempts=recovery_attempts+1,recovery_at=NULL,lease_until=NULL WHERE id=$1", [id])
}

/**
 * The retry schedule of this source's failed deliveries, which billing's orders do not cover (`needs_intervention` blocks
 * the tenant and no operator action is queued for it). Each job gets 5, 15 and 60 minutes; a job refused before any write
 * is closed and replaced by a fresh release; after the third retry the failure is reported once. An ended workspace's are closed.
 */
export async function recoverDeliveries(pool: Pool, now: Date): Promise<void> {
  const due = (await pool.query(DUE_JOBS_SQL, [now])).rows as { id: string }[]
  for (const { id } of due) await transaction(pool, client => recoverOne(client, id, now))
}
