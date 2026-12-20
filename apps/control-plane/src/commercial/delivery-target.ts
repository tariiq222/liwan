import { createHash, randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { transaction } from '../db.js'
import { enqueueReconfigureJob, lockTenantJobs, redeliverySql } from '../shared/job-store.js'
import { neverPaidTrialSql } from './first-period.js'

/**
 * What a delivery to a tenant needs from the subscription's applied revision: the row, the registry binding and the order that actually applied
 * the revision, never a newer unapplied one such as an outstanding renewal: an AI push is authorised by the applied revision, so nothing
 * pending may affect it.
 */
export async function appliedDeliveryTarget(client: Pick<PoolClient, 'query'>, subscription_id: string) {
  const row = (await client.query(`SELECT s.*,r.snapshot
    FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id
    WHERE s.id=$1`, [subscription_id])).rows[0] as Record<string, any> | undefined
  if (!row) return null
  const binding = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true', [row.tenant_id])).rows[0] as Record<string, any> | undefined
  const found = (await client.query(`SELECT id,fulfillment_state FROM orders WHERE subscription_id=$1 AND target_revision_id=$2
    AND fulfillment_state='applied' ORDER BY created_at DESC,id DESC LIMIT 1`, [subscription_id, row.applied_revision_id])).rows[0] as { id: string; fulfillment_state: string } | undefined
  return { row, binding, order: found }
}

/**
 * Re-delivers the derived AI keys of the applied revision (see `pushAiEntitlement`). The job gets a business key of its own: a ledger state can
 * recur (5, 10, 5), so it must never be swallowed as a replay of an earlier, already verified push.
 */
export async function enqueueAiPush(client: PoolClient, target: NonNullable<Awaited<ReturnType<typeof appliedDeliveryTarget>>> & { binding: Record<string, any>; order: { id: string } },
  entitlement: { modules: unknown; features: Record<string, unknown>; digest: string; compiler_version: unknown }) {
  const { row, binding, order } = target
  const operation_id = randomUUID()
  await enqueueReconfigureJob(client, { schemaVersion: 1, operation: 'reconfigure', requestId: operation_id,
    controlTenantId: row.tenant_id, host: binding.host,
    binding: { tenantId: binding.tenant_id, database: binding.database_name, filestore: binding.filestore, registryRevision: Number(binding.registry_revision) },
    authority: { order_id: order.id, operation_id, previous_revision_id: row.applied_revision_id, target_revision_id: row.applied_revision_id,
      entitlement,
      branches: { apply: [], archive: [] }, ai_push: true } }, { unique: true })
}

/** A uuid that depends on `seed` alone, so the same delivery asked for twice is one job. */
const uuidOf = (seed: string) => {
  const hex = createHash('sha256').update(seed).digest('hex')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-8${hex.slice(17, 20)}-${hex.slice(20, 32)}`
}

/**
 * Whether a subscription owes its workspace the retention of what its trial opened (alias `subscription`): it had a trial, has paid a period, has
 * not ended, and no delivery of its applied revision saying `trial: false` has been verified. A state, not an event: whatever was missed (a change in
 * flight at the payment that then failed or was cancelled, a binding disabled at the time, a failed retention) still reads as due.
 */
export const retentionDueSql = (subscription: string) => `(${subscription}.trial_ends_at IS NOT NULL AND NOT ${neverPaidTrialSql(subscription)}
  AND ${subscription}.state<>'cancelled' AND ${subscription}.tenant_id IS NOT NULL AND ${subscription}.applied_revision_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM shared_jobs paid WHERE paid.control_tenant_id=${subscription}.tenant_id AND paid.state='verified'
    AND paid.payload->>'operation'='reconfigure' AND paid.payload->'authority'->>'target_revision_id'=${subscription}.applied_revision_id::text
    AND paid.payload->'authority'->>'trial'='false' AND paid.receipt->>'superseded' IS NULL))`

/** The retention jobs (alias `job`) of the tenant and applied revision the two SQL expressions name: redeliveries that are no AI push. */
const retentionJobsSql = (job: string, tenant: string, revision: string) => `${job}.control_tenant_id=${tenant} AND ${redeliverySql(job)}
  AND ${job}.payload->'authority'->>'ai_push' IS NULL AND ${job}.payload->'authority'->>'target_revision_id'=${revision}`

/** After the n-th failed retention of a revision the next one waits `RETENTION_RETRY_MINUTES[n-1]` minutes; after the last step there is none. */
export const RETENTION_RETRY_MINUTES = [5, 15, 60]

/**
 * The failed retentions (alias `job`) that count against the tenant's revision: those since the workspace last verified a delivery of its own that is no
 * redelivery (a change, a restore repair), which starts the count again.
 */
const countedFailuresSql = (job: string, tenant: string, revision: string) => `${retentionJobsSql(job, tenant, revision)} AND ${job}.state='failed'
  AND ${job}.created_at > COALESCE((SELECT max(v.created_at) FROM shared_jobs v WHERE v.control_tenant_id=${tenant} AND v.state='verified'
    AND v.payload->>'operation'='reconfigure' AND NOT ${redeliverySql('v')}), '-infinity'::timestamptz)`

/**
 * Whether the failed job (alias `job`) is a retention that has used every attempt: no more is queued, and the operator is told (the attention list,
 * and through it one vendor alert) until a later delivery of the workspace starts the count again.
 */
export const retentionGaveUpSql = (job: string) => `(${job}.state='failed' AND ${redeliverySql(job)} AND ${job}.payload->'authority'->>'ai_push' IS NULL
  AND (SELECT count(*) FROM shared_jobs f WHERE ${countedFailuresSql('f', `${job}.control_tenant_id`, `${job}.payload->'authority'->>'target_revision_id'`)})
    > ${RETENTION_RETRY_MINUTES.length})`

/**
 * Queues the retention a subscription is due (`retentionDueSql`): its applied revision delivered again with `trial: false`, so the workspace keeps
 * what the trial opened readable once a later change drops it (a renewal sends the workspace nothing). Asked wherever that state can change (a
 * payment, a completed delivery, a failed or cancelled order, an enabled binding) and by the periodic sweep, so none of them can miss it.
 * Idempotent: one live job per subscription and applied revision. A failed one blocks nothing and is asked for again as a new job after the
 * `RETENTION_RETRY_MINUTES` step its failures have reached, and not at all once they are used up (`retentionGaveUpSql`).
 * Returns whether a job is queued or already was.
 */
export async function enqueueRetentionDelivery(client: PoolClient, subscription_id: string, now = new Date()) {
  const tenant = (await client.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [subscription_id])).rows[0]?.tenant_id as string | undefined
  if (!tenant) return false
  // Decided under the tenant's job lock, so the failed count and the queued job cannot interleave with another request or a failing attempt.
  await lockTenantJobs(client, tenant)
  if (!(await client.query(`SELECT 1 FROM subscriptions s WHERE s.id=$1 AND ${retentionDueSql('s')}`, [subscription_id])).rowCount) return false
  const target = await appliedDeliveryTarget(client, subscription_id)
  if (!target?.binding || !target.order) return false
  const { row, binding, order } = target
  const failed = (await client.query(`SELECT count(*)::int AS n,COALESCE(max(j.created_at) + make_interval(mins => ($3::int[])[count(*)::int]) > $4::timestamptz,false) AS waiting
    FROM shared_jobs j WHERE ${countedFailuresSql('j', '$1', '$2')}`, [row.tenant_id, row.applied_revision_id, RETENTION_RETRY_MINUTES, now])).rows[0]
  if (failed.n > RETENTION_RETRY_MINUTES.length || failed.waiting) return false
  // Each ended attempt (a failed one, or one a data migration could not prove paid) makes room for the next as a job of its own.
  const ended = (await client.query(`SELECT count(*)::int AS n FROM shared_jobs j WHERE ${retentionJobsSql('j', '$1', '$2')} AND j.state IN ('failed','verified')`,
    [row.tenant_id, row.applied_revision_id])).rows[0].n as number
  const operation_id = uuidOf(`retention:${subscription_id}:${row.applied_revision_id}:${ended}`)
  const { modules, features, digest, compiler_version } = row.snapshot.entitlement
  await enqueueReconfigureJob(client, { schemaVersion: 1, operation: 'reconfigure', requestId: operation_id,
    controlTenantId: row.tenant_id, host: binding.host,
    binding: { tenantId: binding.tenant_id, database: binding.database_name, filestore: binding.filestore, registryRevision: Number(binding.registry_revision) },
    authority: { order_id: order.id, operation_id, previous_revision_id: row.applied_revision_id, target_revision_id: row.applied_revision_id,
      // The live AI keys are read when the job runs, as for every delivery.
      entitlement: { modules, features, digest, compiler_version },
      branches: { apply: [], archive: [] }, trial: false } }, { unique: true })
  return true
}

/** The periodic safety net: every subscription that is due a retention and has none queued or running gets one. Returns how many were asked. */
export async function sweepRetentionDeliveries(pool: Pool, now = new Date()) {
  const due = await pool.query(`SELECT s.id FROM subscriptions s WHERE ${retentionDueSql('s')}
    AND NOT EXISTS (SELECT 1 FROM shared_jobs j WHERE ${retentionJobsSql('j', 's.tenant_id', 's.applied_revision_id::text')}
      AND j.state IN ('queued','running','needs_intervention'))
    ORDER BY s.id`)
  let queued = 0
  for (const { id } of due.rows) if (await transaction(pool, client => enqueueRetentionDelivery(client, id, now))) queued++
  return queued
}
