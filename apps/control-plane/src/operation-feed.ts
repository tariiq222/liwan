import { operationStatusesOf, restorePublicationSchema } from '@liwan/commercial-contracts'
import type { Pool } from 'pg'

// This is a read projection only. Never copy shared jobs into the legacy queue.
// Executor reasons/journals may contain paths or credentials, so shared reasons
// are stable operator-facing codes; the vendor UI translates these codes.
const SHARED_FIELDS = `j.id,j.control_tenant_id AS tenant_id,
  CASE WHEN j.payload->>'operation' IN ('provision','backup','capture','restore','reconfigure') THEN j.payload->>'operation' ELSE 'unknown' END AS type,
  j.state AS status,
  CASE WHEN j.state IN ('verified','needs_intervention','queued','failed') THEN j.state ELSE COALESCE(e.stage,j.state) END AS stage,
  (j.payload->>'requestId')::uuid AS request_id,
  CASE j.state WHEN 'needs_intervention' THEN 'shared_execution_needs_attention'
    WHEN 'verified' THEN 'shared_execution_verified'
    WHEN 'failed' THEN CASE WHEN j.payload->>'operation'='capture' THEN 'shared_execution_failed' ELSE 'shared_execution_abandoned' END
    ELSE 'shared_execution_pending' END AS reason,
  NULL::jsonb AS result,j.created_at,NULL::timestamptz AS updated_at,'shared'::text AS source,e.created_at AS last_event_at`
const SHARED_FROM = `shared_jobs j LEFT JOIN LATERAL (
  SELECT stage,created_at FROM shared_job_events WHERE job_id=j.id ORDER BY sequence DESC LIMIT 1
) e ON true`

/** Adds the workspace name and its owning customer (null when none) to operation rows for display. */
export async function withTenantLabels<T extends { tenant_id: string }>(pool: Pool, rows: T[]): Promise<(T & { tenant_name: string | null; customer_id: string | null })[]> {
  if (!rows.length) return []
  const labels = await pool.query('SELECT t.id,t.name,c.id AS customer_id FROM tenants t LEFT JOIN customers c ON c.tenant_id=t.id WHERE t.id=ANY($1::uuid[])', [[...new Set(rows.map(row => row.tenant_id))]])
  const byTenant = new Map(labels.rows.map(row => [row.id, row]))
  return rows.map(row => ({ ...row, tenant_name: byTenant.get(row.tenant_id)?.name ?? null, customer_id: byTenant.get(row.tenant_id)?.customer_id ?? null }))
}

/**
 * The overview counters and the `pending`/`attention` list filters they link to use the same statuses
 * (`operationStatusesOf`), so a counter and its list cannot drift apart. An abandoned shared job is `failed` and stays
 * in `attention` like any other failed operation: nothing in the model marks an operation as acknowledged. The one exception is a failed
 * on-demand backup (`capture`): the list shows it, but it is not counted, as it needs nobody's review and is asked for again when wanted.
 */
export async function allOperationCounts(pool: Pool) {
  const result = await pool.query(`SELECT
    (SELECT count(*)::int FROM tenants) AS tenants,
    (SELECT count(*)::int FROM tenants WHERE status='active') AS active,
    ((SELECT count(*) FROM operations WHERE status=ANY($1)) +
      (SELECT count(*) FROM shared_jobs WHERE state=ANY($1)))::int AS pending_operations,
    ((SELECT count(*) FROM operations WHERE status=ANY($2)) +
      (SELECT count(*) FROM shared_jobs WHERE state=ANY($2) AND payload->>'operation' IS DISTINCT FROM 'capture'))::int AS failed_operations,
    (SELECT max(health_checked_at) FROM tenants) AS last_health_at`, [operationStatusesOf('pending'), operationStatusesOf('attention')])
  return result.rows[0]
}

export const OPERATION_FEED_PAGE_SIZE = 25

export async function allOperations(pool: Pool, tenantId: string, page: number, statuses: string[] | null) {
  // One snapshot covers page and total, including pages beyond the final row.
  const result = await pool.query(`WITH feed AS (
    SELECT id,tenant_id,type,status,stage,request_id,reason,result,created_at,updated_at,
      'legacy'::text AS source,NULL::timestamptz AS last_event_at
    FROM operations WHERE ($1::uuid IS NULL OR tenant_id=$1::uuid) AND ($3::text[] IS NULL OR status=ANY($3))
    UNION ALL
    SELECT ${SHARED_FIELDS} FROM ${SHARED_FROM}
    WHERE ($1::uuid IS NULL OR j.control_tenant_id=$1::uuid) AND ($3::text[] IS NULL OR j.state=ANY($3))
  ), page AS (
    SELECT * FROM feed ORDER BY created_at DESC,source ASC,id DESC LIMIT ${OPERATION_FEED_PAGE_SIZE} OFFSET $2
  ) SELECT totals.total,page.* FROM (SELECT count(*)::int AS total FROM feed) totals
    LEFT JOIN page ON true ORDER BY page.created_at DESC,page.source ASC,page.id DESC`, [tenantId || null, (page - 1) * OPERATION_FEED_PAGE_SIZE, statuses])
  const items = result.rows.filter(row => row.id !== null).map(({ total: _total, ...row }) => row)
  return { items: await withTenantLabels(pool, items), total: result.rows[0].total }
}

export async function sharedOperationDetail(pool: Pool, id: string) {
  const result = await pool.query(`SELECT ${SHARED_FIELDS} FROM ${SHARED_FROM} WHERE j.id=$1`, [id])
  if (!result.rowCount) return null
  const events = await pool.query(`SELECT stage,
    CASE stage WHEN 'prepared' THEN 'running' WHEN 'started' THEN 'running' ELSE stage END AS status,
    created_at AS at FROM shared_job_events WHERE job_id=$1 ORDER BY sequence`, [id])
  const row=result.rows[0]
  const abandoned = await pool.query('SELECT state,error,requested_at FROM shared_job_abandonments WHERE job_id=$1', [id])
  const recovered = await pool.query('SELECT state,error,requested_at FROM shared_job_recoveries WHERE job_id=$1', [id])
  let publication
  if(row.type==='restore' && row.status==='verified'){
    const detail=await pool.query(`SELECT j.payload->>'approvalId' AS "approvalId",COALESCE(p.status,'not_requested') AS status,p.code,p.host
      FROM shared_jobs j LEFT JOIN shared_restore_publications p ON p.approval_id::text=j.payload->>'approvalId'
      AND p.control_tenant_id=j.control_tenant_id WHERE j.id=$1`,[id])
    const parsed=restorePublicationSchema.safeParse(detail.rows[0])
    if(parsed.success)publication=parsed.data
  }
  return { ...(await withTenantLabels(pool, [row]))[0], events: events.rows, abandonment: abandoned.rows[0] ? { ...abandoned.rows[0], requested_at: abandoned.rows[0].requested_at.toISOString() } : null, recovery: recovered.rows[0] ? { ...recovered.rows[0], requested_at: recovered.rows[0].requested_at.toISOString() } : null, ...(publication?{restore_publication:publication}:{}) }
}
