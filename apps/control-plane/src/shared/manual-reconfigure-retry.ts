import type { Pool } from 'pg'
import { sharedReconfigureJobSchema, type SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { recordCliAudit } from '../admin-cli/audit.js'
import { operatorName, reason, uuid } from '../admin-cli/args.js'
import { lockCustomerDeletion } from '../commercial/tenant-deletion.js'
import { OPEN_DELETION_STATES } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { onSharedRuntime } from '../entitlements/source.js'
import { lockTenantJobs, reconfigureJobIdentity } from './job-store.js'
import { assertReconfigureAuthority } from './subscription-reconfigure.js'
import { maintenanceOpenSql } from './workspace-maintenance-read.js'

export type ManualReconfigureRetry = {
  tenantId: string; jobId: string; attemptId: string; fence: number; payloadDigest: string
  operator: string; reason: string; dryRun: boolean
}
const ACTION = 'entitlement.manual_reconfigure_retry_requested'

/** Only enqueueReleaseDelivery's ordinary permanent grant uses this shape. No recovery of a different receipt protocol is inferred. */
function ordinaryJob(payload: unknown): SharedReconfigureJob {
  const parsed = sharedReconfigureJobSchema.safeParse(payload)
  if (!parsed.success) throw Error('manual_reconfigure_unsupported_job')
  const job = parsed.data, a = job.authority
  if (job.restore || job.restoreId || job.origin || a.ai_push || a.ai_expected_post_trial_digest || a.recoverable_predecessors
    || a.excess_settle || a.post_trial_digest || a.post_trial_features || a.post_trial_modules
    || a.trial_ends_at !== null || a.commercial_valid_until !== null || a.commercial_valid_until_revision === undefined
    || a.branches.apply.length || a.branches.archive.length || a.branches.restore !== undefined || job.requestId !== a.operation_id)
    throw Error('manual_reconfigure_unsupported_job')
  return job
}

/**
 * Host-only request, with the quarantine attempt explicitly confirmed. Changes only the SAME job's queue state and appends
 * the audit in one transaction. In particular it preserves may_have_written, journal, receipt, fence and operation_id:
 * the normal worker observes before resuming that operation's idempotent receipt protocol and rechecks authority itself.
 * A busy writer makes this request fail closed; the command never takes over a running or expired-but-unquarantined claim.
 */
export async function retryManualReconfigure(pool: Pool, input: ManualReconfigureRetry): Promise<'queued' | 'already_queued' | 'would_queue'> {
  uuid(input.tenantId); uuid(input.jobId); uuid(input.attemptId)
  if (!Number.isSafeInteger(input.fence) || input.fence < 1 || !/^[a-f0-9]{64}$/.test(input.payloadDigest)) throw Error('manual_reconfigure_confirmation_invalid')
  if (!input.operator.startsWith('cli:') || operatorName(input.operator.slice(4)) !== input.operator) throw Error('named host operator required')
  reason(input.reason)
  try {
    return await transaction(pool, async client => {
      // Other source writers and maintenance take some of these locks in a different order. A collision is a refusal,
      // never an unbounded wait or a partially recorded request.
      await client.query("SET LOCAL lock_timeout='2s'")
      const row = (await client.query('SELECT * FROM shared_jobs WHERE id=$1 AND control_tenant_id=$2 FOR UPDATE', [input.jobId, input.tenantId])).rows[0]
      if (!row) throw Error('manual_reconfigure_job_not_found')
      if (row.attempt_id !== input.attemptId || Number(row.fence) !== input.fence || row.payload_digest !== input.payloadDigest)
        throw Error('manual_reconfigure_confirmation_stale')
      const job = ordinaryJob(row.payload)
      const identity = reconfigureJobIdentity(job)
      if (job.controlTenantId !== row.control_tenant_id || row.payload_digest !== identity.digest) throw Error('shared_job_identity_corrupt')
      if (row.business_key !== identity.key || row.issuer !== 'commercial-fulfillment' || Number(row.actor_uid) !== 1) throw Error('shared_job_identity_corrupt')
      if (!['needs_intervention', 'queued'].includes(row.state)) throw Error('manual_reconfigure_not_quarantined')
      if (row.lease_until !== null || row.receipt !== null || !row.journal || !['started', 'needs_intervention'].includes(row.journal.stage)
        || row.journal.operation_id !== job.authority.operation_id
        || (row.journal.may_have_written !== undefined && typeof row.journal.may_have_written !== 'boolean')
        || row.journal.error_code === 'journal_conflict'
        || (row.journal.attemptId !== undefined && row.journal.attemptId !== row.attempt_id)) throw Error('manual_reconfigure_receipt_unsafe')

      const tenant = (await client.query('SELECT commercial_mode,hosting_model,status,operations_enabled FROM tenants WHERE id=$1 FOR SHARE', [input.tenantId])).rows[0]
      if (!tenant || tenant.commercial_mode !== 'saas' || tenant.status !== 'active') throw Error('tenant_not_active')
      if (!onSharedRuntime(tenant.hosting_model)) throw Error('tenant_hosted_elsewhere')
      if (!tenant.operations_enabled) throw Error('tenant_operations_unavailable')
      const customers = await client.query('SELECT id FROM customers WHERE tenant_id=$1 ORDER BY id', [input.tenantId])
      for (const customer of customers.rows) await lockCustomerDeletion(client, customer.id)
      await lockTenantJobs(client, input.tenantId)
      const source = (await client.query('SELECT source FROM entitlement_releases WHERE id=$1 AND control_tenant_id=$2', [job.authority.order_id, input.tenantId])).rows[0]
      if (source?.source !== 'manual') throw Error('manual_reconfigure_source_not_manual')
      await assertReconfigureAuthority(client, job)
      const state = (await client.query(`SELECT s.source,s.status,s.coverage_revision,r.revision_id AS applied_revision_id
        FROM entitlement_state s LEFT JOIN entitlement_releases r ON r.id=s.applied_release_id WHERE s.control_tenant_id=$1`, [input.tenantId])).rows[0]
      if (state?.source !== 'manual') throw Error('manual_reconfigure_source_not_manual')
      if (state.status !== 'active') throw Error('tenant_not_active')
      if (Number(state.coverage_revision) !== job.authority.commercial_valid_until_revision
        || ![job.authority.previous_revision_id, job.authority.target_revision_id].includes(state.applied_revision_id)) throw Error('stale_target')
      const binding = (await client.query('SELECT filestore,retired FROM shared_registry_bindings WHERE control_tenant_id=$1', [input.tenantId])).rows[0]
      if (binding.retired || binding.filestore !== job.binding.filestore) throw Error('tenant_binding_mismatch')
      if ((await client.query(`SELECT 1 WHERE ${maintenanceOpenSql('$1')}`, [input.tenantId])).rowCount) throw Error('workspace_maintenance_open')
      if ((await client.query(`SELECT 1 FROM customers c JOIN tenant_deletion_requests d ON d.customer_id=c.id
        WHERE c.tenant_id=$1 AND d.state=ANY($2::text[])`, [input.tenantId, OPEN_DELETION_STATES])).rowCount) throw Error('workspace_deletion_open')
      if ((await client.query(`SELECT 1 FROM shared_jobs WHERE control_tenant_id=$1 AND id<>$2 AND state IN ('queued','running','needs_intervention')
        AND payload->>'operation' IS DISTINCT FROM 'capture'`, [input.tenantId, input.jobId])).rowCount) throw Error('shared_reconciliation_required')
      const metadata = { tenant_id: input.tenantId, payload_digest: input.payloadDigest, attempt_id: input.attemptId, fence: input.fence, operation_id: job.authority.operation_id }
      if (row.state === 'queued') {
        const previous = await client.query('SELECT 1 FROM audit_events WHERE subject=$1 AND action=$2 AND metadata @> $3::jsonb', [input.jobId, ACTION, metadata])
        if (!previous.rowCount) throw Error('manual_reconfigure_not_quarantined')
        return 'already_queued'
      }
      if (input.dryRun) return 'would_queue'
      await client.query("UPDATE shared_jobs SET state='queued' WHERE id=$1", [input.jobId])
      await recordCliAudit(client, input, { action: ACTION, subject: input.jobId, metadata })
      return 'queued'
    })
  } catch (error) {
    if (['55P03', '40P01'].includes((error as { code?: string }).code ?? '')) throw Error('tenant_busy')
    throw error
  }
}
