import { actorHoldsSql } from '../admin-auth/grants.js'
import type { Pool } from 'pg'
import { isConcurrencyAbort } from '../db.js'
import { logCode } from '../log-text.js'
import { commercialProvisionAuthoritySql } from './commercial-enrollment-authority.js'
import { recoverCommercialSystemJobs } from './commercial-recovery.js'
import { releaseSinks } from '../entitlements/providers.js'
import { heavyJobSql, blockingJobSql } from './job-store.js'
import { expireSharedLeases, runSharedJob, type CaptureSlot, type SharedFencedAdapter } from './job-worker.js'

// A queued `capture` is picked whatever its grant, tenant or binding now says: its claim checks them and closes a refused one as failed, so
// it never waits in the queue for a grant that will not come back. Only a running job of its workspace makes it wait: behind one that needs an
// operator, which can take days, it is picked too and closed. One backup runs at a time in all: while one does, the others stay queued and the
// pick goes on to the next job of another kind.
const CAPTURE_PICK_SQL = `(queued.payload->>'operation'='capture' AND NOT EXISTS (
      SELECT 1 FROM shared_jobs capturing WHERE capturing.state='running' AND capturing.payload->>'operation'='capture'))`
const nextSharedJobSql = (captures: boolean) => `SELECT queued.id FROM shared_jobs queued
    JOIN tenants tenant ON tenant.id=queued.control_tenant_id
    JOIN shared_registry_bindings binding ON binding.control_tenant_id=queued.control_tenant_id
    WHERE queued.state='queued' AND (queued.lease_until IS NULL OR queued.lease_until<=now())
    AND (queued.payload->>'operation'='capture' OR NOT EXISTS (
      SELECT 1 FROM shared_jobs heavy WHERE heavy.state='running' AND ${heavyJobSql('heavy')}))
    AND (${captures ? CAPTURE_PICK_SQL : 'false'} OR (tenant.commercial_mode='saas'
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
    ) OR queued.payload->>'restore'='true'))))) AND NOT EXISTS (
      SELECT 1 FROM shared_jobs unresolved
      WHERE unresolved.control_tenant_id=queued.control_tenant_id
      AND ${blockingJobSql('unresolved', "(queued.payload->'authority'->>'ai_push'='true' OR queued.payload->>'operation'='capture')")}
    ) ORDER BY queued.created_at,queued.id LIMIT 1`
export const NEXT_SHARED_JOB_SQL = nextSharedJobSql(true)
/** The same pick for a worker that can start no backup now: none has a place, its own still runs, or it is stopping. */
const NEXT_OTHER_JOB_SQL = nextSharedJobSql(false)

/** Single scheduler tick. Selecting an ID is not claiming it: runSharedJob owns
 * the row lock, tenant exclusion and current authorization checks. No production
 * adapter is provided here; dedicated worker-main remains unchanged. Every job is run to its end here, except an
 * on-demand backup: it is claimed here and then runs in `captures`, beside the jobs that follow. */
export async function dispatchSharedOnce(pool: Pool, adapter?: SharedFencedAdapter, captures?: CaptureSlot) {
  if (!adapter) throw new Error('shared_adapter_unavailable')
  try { return await dispatchNext(pool, adapter, captures) }
  catch (error) {
    // PostgreSQL undid this transaction for a concurrent one, for example a claim that met a pack credit. It must not end the worker of
    // every tenant. A job it caught before its claim is still queued and is picked again. One it caught later already carries its failure
    // (closed or quarantined, as after any other error), or its lease expires into one: this answer hides neither.
    if (!isConcurrencyAbort(error)) throw error
    console.warn('[shared-worker] dispatch gave way to a concurrent transaction: %s', logCode(error))
    return { state: 'contended' }
  }
}
async function dispatchNext(pool: Pool, adapter: SharedFencedAdapter, captures?: CaptureSlot) {
  await expireSharedLeases(pool)
  if (adapter.subscriptionRunner) {
    await recoverCommercialSystemJobs(pool)
    // A claim that expired before anything was recorded goes back through normal dispatch.
    for (const sink of releaseSinks()) await sink.requeueUnstarted?.(pool)
  }
  const next = await pool.query(captures?.free() ? NEXT_SHARED_JOB_SQL : NEXT_OTHER_JOB_SQL)
  if (!next.rows.length) return { state: 'idle' }
  try {
    const result = await runSharedJob(pool, next.rows[0].id, adapter, captures)
    // A job closed as failed is settled and audited. The loop has no such outcome: it only looks for the next job.
    return result.state === 'failed' ? { ...result, state: 'contended' } : result
  }
  catch (error) {
    // A concurrent dispatcher may have claimed the candidate after selection.
    if (error instanceof Error && ['shared_job_not_claimable','shared_reconciliation_required'].includes(error.message)) return { state: 'contended' }
    throw error
  }
}
