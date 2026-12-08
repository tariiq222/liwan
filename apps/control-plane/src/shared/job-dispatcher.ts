import { actorHoldsSql } from '../admin-auth/grants.js'
import type { Pool } from 'pg'
import { commercialProvisionAuthoritySql } from './commercial-enrollment-authority.js'
import { recoverCommercialSystemJobs } from './commercial-recovery.js'
import { blockingJobSql } from './job-store.js'
import { expireSharedLeases, runSharedJob, type SharedFencedAdapter } from './job-worker.js'

export const NEXT_SHARED_JOB_SQL = `SELECT queued.id FROM shared_jobs queued
    JOIN tenants tenant ON tenant.id=queued.control_tenant_id
    JOIN shared_registry_bindings binding ON binding.control_tenant_id=queued.control_tenant_id
    WHERE queued.state='queued' AND (queued.lease_until IS NULL OR queued.lease_until<=now()) AND tenant.commercial_mode='saas'
    AND tenant.operations_enabled=true AND (binding.enabled=true OR EXISTS (
      SELECT 1 FROM shared_onboardings onboarding WHERE onboarding.control_tenant_id=queued.control_tenant_id
      AND onboarding.job_id=queued.id AND onboarding.job_digest=queued.payload_digest
      AND onboarding.request_id::text=queued.payload->>'requestId' AND onboarding.stage='queued'
      AND queued.payload->>'operation'='provision'
    ))
    AND NOT (queued.payload->>'operation'='restore' AND queued.journal->>'stage'='waiting_commercial_reconcile' AND EXISTS (
      SELECT 1 FROM shared_jobs reconf WHERE reconf.control_tenant_id=queued.control_tenant_id
      AND reconf.payload->>'operation'='reconfigure' AND reconf.state IN ('queued','running')
    ))
    AND ((queued.payload->>'operation' IN ('provision','backup','restore')
    AND queued.payload->'binding'=jsonb_build_object(
      'tenantId',binding.tenant_id,'database',binding.database_name,
      'filestore',binding.filestore,'registryRevision',binding.registry_revision
    )
    AND (${actorHoldsSql('queued.issuer','queued.actor_uid',['vendor.operations.run'])} OR (${commercialProvisionAuthoritySql()}))) OR (queued.payload->>'operation'='reconfigure' AND (queued.payload->'binding'=jsonb_build_object(
      'tenantId',binding.tenant_id,'database',binding.database_name,
      'filestore',binding.filestore,'registryRevision',binding.registry_revision
    ) OR queued.payload->>'restore'='true'))) AND NOT EXISTS (
      SELECT 1 FROM shared_jobs unresolved
      WHERE unresolved.control_tenant_id=queued.control_tenant_id
      AND ${blockingJobSql('unresolved', "queued.payload->'authority'->>'ai_push'='true'")}
    ) ORDER BY queued.created_at,queued.id LIMIT 1`

/** Single scheduler tick. Selecting an ID is not claiming it: runSharedJob owns
 * the row lock, tenant exclusion and current authorization checks. No production
 * adapter is provided here; dedicated worker-main remains unchanged. */
export async function dispatchSharedOnce(pool: Pool, adapter?: SharedFencedAdapter) {
  if (!adapter) throw new Error('shared_adapter_unavailable')
  await expireSharedLeases(pool)
  if (adapter.subscriptionRunner) {
    await recoverCommercialSystemJobs(pool)
    // An expired claim can precede the transaction that records both the
    // start journal and the order's transition to applying. Put that order
    // back through normal dispatch. A failed order can also lack a journal
    // if the worker stopped while recording the refusal, so leave it isolated.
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
  const next = await pool.query(NEXT_SHARED_JOB_SQL)
  if (!next.rows.length) return { state: 'idle' }
  try { return await runSharedJob(pool, next.rows[0].id, adapter) }
  catch (error) {
    // A concurrent dispatcher may have claimed the candidate after selection.
    if (error instanceof Error && ['shared_job_not_claimable','shared_reconciliation_required'].includes(error.message)) return { state: 'contended' }
    throw error
  }
}
