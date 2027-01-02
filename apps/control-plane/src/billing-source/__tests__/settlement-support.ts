import type { Pool } from 'pg'
import type { ObserveRunner } from '../../shared/subscription-reconcile.js'
import { DELIVERY_EFFECT_OVER_SECONDS } from '../delivery-settlement.js'
import type { Workspace } from './delivery-workspace.js'

/** What the host reads of the workspace's Odoo. */
export const observationOf = ({ odoo }: Pick<Workspace, 'odoo'>): Awaited<ReturnType<ObserveRunner>> => ({
  commercial_revision_id: odoo.revision, commercial_digest: odoo.digest, status: 'active', commercial_valid_until: odoo.validUntil, commercial_valid_until_revision: odoo.validUntilRevision,
  commercial_expiry_supported: true, trial_ends_at: null, branches: [], modules: odoo.modules, features: odoo.features,
})

/** Moves the recorded ends of the job's attempts into the past: by default as far as their effects can outlive them. Audit rows are immutable, so their guard is off for this transaction. */
export async function endAttemptsEarlier(pool: Pool, job: string, seconds = DELIVERY_EFFECT_OVER_SECONDS + 1): Promise<void> {
  const client = await pool.connect()
  try {
    await client.query('BEGIN')
    await client.query('ALTER TABLE audit_events DISABLE TRIGGER audit_events_guard')
    await client.query("UPDATE audit_events SET created_at=created_at-make_interval(secs => $2) WHERE subject=$1 AND action IN ('operation.tenant.entitle.needs_intervention','shared_job.lease_expired')", [job, seconds])
    await client.query('ALTER TABLE audit_events ENABLE TRIGGER audit_events_guard')
    await client.query('COMMIT')
  } catch (error) {
    await client.query('ROLLBACK')
    throw error
  } finally { client.release() }
}
