import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import type { ReleaseSink } from './sinks.js'
import { markApplied } from './store.js'

/** A manual release has no record of its own beside the seam's: there is nothing to lock before the engine's rows. */
async function lock(): Promise<void> {}

/**
 * The job must deliver the newest authorized release of the team's own grants, and the tenant must still be fed by the
 * team. The tenant accepts one revision at a time and refuses any other predecessor (`stale_target`), so a superseded
 * release is never delivered.
 */
async function verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const fed = await client.query("SELECT 1 FROM entitlement_state WHERE control_tenant_id=$1 AND source='manual'", [job.controlTenantId])
  if (!fed.rowCount) throw Error('order_not_released')
  const newest = (await client.query(`SELECT id,revision_id FROM entitlement_releases WHERE control_tenant_id=$1 AND source='manual' AND authorized
    ORDER BY created_at DESC,id DESC LIMIT 1`, [job.controlTenantId])).rows[0]
  if (!newest || newest.id !== job.authority.order_id || newest.revision_id !== job.authority.target_revision_id) throw Error('stale_target')
}

/** The tenant confirmed the release: it becomes the applied release (the engine's completing transaction repeats this harmlessly). */
async function applied(pool: Pool, input: { releaseId: string }): Promise<void> {
  await transaction(pool, client => markApplied(client, input.releaseId))
}

/**
 * An expired claim can precede the transaction that records the start journal. Put that job back through normal dispatch,
 * for an authorized unapplied release of this source (a job of a revoked release stays refused).
 */
async function requeueUnstarted(pool: Pool): Promise<void> {
  await pool.query(`UPDATE shared_jobs job SET state='queued'
    FROM entitlement_releases rel JOIN tenants tenant ON tenant.id=rel.control_tenant_id
    WHERE rel.id::text=job.payload#>>'{authority,order_id}' AND rel.control_tenant_id=job.control_tenant_id
    AND rel.source='manual' AND rel.authorized AND rel.applied_at IS NULL
    AND tenant.commercial_mode='saas' AND tenant.operations_enabled=true
    AND job.payload->>'operation'='reconfigure'
    AND job.state='needs_intervention' AND job.attempt_id IS NOT NULL AND job.journal IS NULL`)
}

/**
 * The team's own grants keep no bookkeeping of a delivery: the job row and its journal are the record, and the operator
 * retries or cancels a stuck job (`operation-retry`, `operation-cancel`). This source issues no recoverable predecessors.
 */
export const manualReleaseSink: ReleaseSink = {
  async started() {},
  applied,
  async failed() {},
  async retryAbandoned() {},
  async retryQueued() {},
  lock,
  verifyTarget,
  requeueUnstarted,
}
