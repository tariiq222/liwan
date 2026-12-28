import type { Pool, PoolClient } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import type { ReleaseSink } from './sinks.js'
import { assertNewestAuthorized, requeueUnstartedReleases } from './delivery.js'
import { markApplied } from './store.js'

/** A manual release has no record of its own beside the seam's: there is nothing to lock before the engine's rows. */
async function lock(): Promise<void> {}

/** The tenant must still be fed by the team. A restore targets the applied release (checked by assertReleaseAuthority); other jobs deliver the newest authorized release. */
async function verifyTarget(client: PoolClient, job: SharedReconfigureJob): Promise<void> {
  const fed = await client.query("SELECT 1 FROM entitlement_state WHERE control_tenant_id=$1 AND source='manual'", [job.controlTenantId])
  if (!fed.rowCount) throw Error('order_not_released')
  if (!job.restore) await assertNewestAuthorized(client, job, 'manual')
}

/** The tenant confirmed the release: it becomes the applied release (the engine's completing transaction repeats this harmlessly). */
async function applied(pool: Pool, input: { releaseId: string }): Promise<void> {
  await transaction(pool, client => markApplied(client, input.releaseId))
}

/**
 * The team's own grants keep no bookkeeping of a delivery: the job row and its journal are the record, and the operator
 * can requeue an ordinary quarantined manual grant with `entitlement-reconfigure-retry`, preserving its receipt identity.
 * `operation-retry` and `operation-cancel` do not accept this receipt protocol. This source issues no recoverable predecessors.
 */
export const manualReleaseSink: ReleaseSink = {
  async started() {},
  applied,
  async failed() {},
  async retryAbandoned() {},
  async retryQueued() {},
  lock,
  verifyTarget,
  requeueUnstarted: pool => requeueUnstartedReleases(pool, 'manual'),
}
