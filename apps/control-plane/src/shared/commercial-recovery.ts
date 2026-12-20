import type { Pool } from 'pg'

export const PRE_WRITE_REFUSALS = ['stale_target', 'order_not_released', 'tenant_binding_mismatch', 'input_invalid',
  'tenant_upgrade_required', 'commercial_expiry_revision_stale', 'entitlement_invalid', 'features_invalid', 'downgrade_below_usage']

/** Terminal stale effects cannot write again. */
export async function retireStaleJobs(pool: Pool) {
  await pool.query(`UPDATE shared_jobs j SET state='failed',lease_until=NULL
    FROM subscriptions s WHERE j.control_tenant_id=s.tenant_id AND j.payload->>'operation'='reconfigure'
    AND COALESCE(j.payload->>'restore','false')='false'
    AND (j.state='queued' OR (j.state='needs_intervention' AND j.journal->>'error_code'=ANY($1::text[])))
    AND j.payload->'authority'->>'target_revision_id' IS DISTINCT FROM s.target_revision_id::text
    AND j.payload->'authority'->>'target_revision_id' IS DISTINCT FROM s.applied_revision_id::text`, [PRE_WRITE_REFUSALS])
}
