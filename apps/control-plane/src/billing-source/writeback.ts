import { createHash, randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { DELIVERY_DEADLINE_REACHED, FOUNDING_EXECUTION_REQUIRED, SourceError, type DeliveryBody, type DeliverySettlementRefusal, type DeliveryWriteResult, type SourceClient, type UsageLine } from './client.js'
import type { FoundingHold } from './founding-state.js'
import type { Queryable } from './mapping.js'

// The flow back to the Liwan instance (README sections 6 and 8): an outbox of one coalesced row per subscription and kind, written by
// the evaluation and the sink in their own transaction, sent by the runner. Delivery to a tenant never waits for it.

export type WritebackReason = 'awaiting_workspace' | 'unmapped_product_code' | 'configuration_refused' | 'delivery_failed' | 'founding_failed' | FoundingHold

/** A report of a usage row older than this is sent again even when nothing changed. */
export const USAGE_REPORT_INTERVAL_MS = 60 * 60 * 1000
/** A delivery write the instance acknowledged is sent again when its snapshot, stored this long after, still says another state (a reset there). */
const RESET_GRACE_MINUTES = 5
const DEFAULT_SEND_LIMIT = 20
/** The wait after a failed or refused send: 1, 2, 4 ... minutes, at most 60, by the attempts made so far. */
const BACKOFF = 'clock_timestamp() + make_interval(mins => LEAST(60, (2 ^ LEAST(attempts, 6))::int))'
/** `YYYY-MM-DDTHH:MM:SS.UUUUUUZ` of a row's `reported_at`: exact for matching the row again, cut to milliseconds for the instance. */
const EXACT_TIMESTAMP = `to_char(w.reported_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')`
const retryExists = (subscription: string) => `EXISTS(SELECT 1 FROM billing_source_founding_retries r WHERE r.subscription_id=${subscription})`
const settlementHeld = (error: string) => `${error} IN ('${DELIVERY_DEADLINE_REACHED}','${FOUNDING_EXECUTION_REQUIRED}')`

/** Serialize dispatch and final source confirmation. Dispatch uses no row transaction; final database-only settlement may opt into one. */
export async function withDeliverySettlementLock<T>(pool: Pool, subscriptionId: string, action: (client: PoolClient) => Promise<T>, options: { transaction?: boolean } = {}): Promise<T> {
  const client = await pool.connect(), key = `billing-source-pending-delivery:${subscriptionId}`
  try { await client.query('SELECT pg_advisory_lock(hashtextextended($1,0))', [key]) }
  catch (error) { client.release(true); throw error }
  let failed = false, discard = false
  try {
    if (options.transaction) await client.query('BEGIN')
    const result = await action(client)
    if (options.transaction) await client.query('COMMIT')
    return result
  } catch (error) {
    failed = true
    if (options.transaction) {
      try { await client.query('ROLLBACK') }
      catch { discard = true }
    }
    throw error
  }
  finally {
    try { await client.query('SELECT pg_advisory_unlock(hashtextextended($1,0))', [key]) }
    catch (error) { discard = true; if (!failed) throw error }
    finally { client.release(discard) }
  }
}

/** The request marker is already durable; drain older pending sends, then read source eligibility outside every lock. */
export async function waitForPendingDelivery(pool: Pool, subscriptionId: string): Promise<boolean> {
  return withDeliverySettlementLock(pool, subscriptionId, async client => {
    const uncertain = await client.query(`SELECT 1 FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'
      AND (${settlementHeld('last_error')} OR (
        body->>'state'='pending' AND acknowledged_at IS DISTINCT FROM reported_at AND last_error IS NOT NULL
      ))`, [subscriptionId])
    return !uncertain.rowCount
  })
}

/**
 * Queues the delivery state for the instance. A body that equals the stored one changes nothing; `delivered` never goes back
 * to another state (the tenant has an applied release for good). A founding recovery holds intermediate pending feedback,
 * including a missing or pending local outbox: the failure episode may already exist at the source, and sending pending
 * would bump its revision and invalidate the request. A typed refusal retains its newest packet for audited settlement.
 */
export async function reportDelivery(client: Queryable, input: { subscriptionId: string; state: 'pending' | 'delivered' | 'failed'; reason?: WritebackReason; workspaceUrl?: string }): Promise<void> {
  const body: DeliveryBody = { state: input.state, ...(input.reason ? { reason: input.reason } : {}), ...(input.workspaceUrl ? { workspace_url: input.workspaceUrl } : {}) }
  await client.query(`INSERT INTO billing_source_writebacks(subscription_id,kind,body,reported_at,next_attempt_at)
    SELECT $1,'delivery',$2::jsonb,clock_timestamp(),clock_timestamp()
    WHERE NOT ($2::jsonb->>'state'='pending' AND ${retryExists('$1')})
    ON CONFLICT (subscription_id,kind) DO UPDATE SET body=EXCLUDED.body, reported_at=EXCLUDED.reported_at, next_attempt_at=EXCLUDED.next_attempt_at, attempts=0, last_error=NULL
    WHERE billing_source_writebacks.body IS DISTINCT FROM EXCLUDED.body
      AND NOT COALESCE(${settlementHeld('billing_source_writebacks.last_error')},false)
      AND NOT (billing_source_writebacks.body->>'state'='delivered' AND EXCLUDED.body->>'state'<>'delivered')
      AND NOT (EXCLUDED.body->>'state'='pending' AND ${retryExists('$1')})`,
  [input.subscriptionId, JSON.stringify(body)])
}

/** Queues the usage lines: when they differ from the stored ones, or when the last report is older than the interval. */
export async function reportUsage(client: Queryable, input: { subscriptionId: string; lines: UsageLine[] }, intervalMs = USAGE_REPORT_INTERVAL_MS): Promise<void> {
  await client.query(`INSERT INTO billing_source_writebacks(subscription_id,kind,body,reported_at,next_attempt_at)
    VALUES ($1,'usage',$2::jsonb,clock_timestamp(),clock_timestamp())
    ON CONFLICT (subscription_id,kind) DO UPDATE SET body=EXCLUDED.body, reported_at=EXCLUDED.reported_at, next_attempt_at=EXCLUDED.next_attempt_at, attempts=0, last_error=NULL
    WHERE billing_source_writebacks.body IS DISTINCT FROM EXCLUDED.body
      OR billing_source_writebacks.reported_at < clock_timestamp() - make_interval(secs => $3)`,
  [input.subscriptionId, JSON.stringify({ lines: input.lines }), intervalMs / 1000])
}

/** Stamps again every acknowledged delivery row whose later stored snapshot disagrees with it: the instance was reset. */
export async function restampDivergentDeliveries(client: Queryable): Promise<number> {
  const result = await client.query(`UPDATE billing_source_writebacks w SET reported_at=clock_timestamp(), next_attempt_at=clock_timestamp(), attempts=0, last_error=NULL
    FROM billing_source_subscriptions s
    WHERE w.kind='delivery' AND s.subscription_id=w.subscription_id AND w.acknowledged_at=w.reported_at
      AND NOT COALESCE(${settlementHeld('w.last_error')},false)
      AND w.body->>'state' <> s.snapshot->>'delivery_state'
      AND s.stored_at > w.reported_at + make_interval(mins => ${RESET_GRACE_MINUTES})`)
  return result.rowCount ?? 0
}

type DueRow = { subscription_id: string; kind: 'delivery' | 'usage'; body: DeliveryBody & { lines?: UsageLine[] }; reported_at: string }

/** Sends the due rows of subscriptions that no other source feeds. A failure leaves its row due with a fixed class and a backoff of 1, 2, 4 up to 60 minutes. */
export async function sendDueWritebacks(pool: Pool, deps: { client: SourceClient; limit?: number; signal?: AbortSignal; log?: (message: string) => void }): Promise<{ acknowledged: number; failed: number }> {
  const due = (await pool.query<DueRow>(`SELECT w.subscription_id::text AS subscription_id, w.kind, w.body, ${EXACT_TIMESTAMP} AS reported_at
    FROM billing_source_writebacks w
    JOIN billing_source_subscriptions s ON s.subscription_id=w.subscription_id
    LEFT JOIN entitlement_state e ON e.control_tenant_id=s.control_tenant_id
    WHERE w.acknowledged_at IS DISTINCT FROM w.reported_at AND w.next_attempt_at <= clock_timestamp()
      AND (s.control_tenant_id IS NULL OR e.source='billing_source')
      AND NOT (w.kind='delivery' AND COALESCE(${settlementHeld('w.last_error')},false))
      AND NOT (w.kind='delivery' AND w.body->>'state'='pending' AND ${retryExists('w.subscription_id')})
    ORDER BY w.next_attempt_at, w.subscription_id LIMIT $1`, [deps.limit ?? DEFAULT_SEND_LIMIT])).rows
  let acknowledged = 0
  let failed = 0
  for (const row of due) {
    if (deps.signal?.aborted) break
    let failureRecorded = false
    try {
      // The instance compares milliseconds; the row is matched again on the exact value.
      const sentAt = `${row.reported_at.slice(0, 23)}Z`
      const send = async (database: Queryable) => {
        const applied = row.kind === 'delivery'
          ? await deps.client.putDelivery(row.subscription_id, row.body, sentAt)
          : await deps.client.putUsage(row.subscription_id, { lines: row.body.lines ?? [] }, sentAt)
        return settle(database, row, applied)
      }
      const count = (outcome: 'settled' | 'held' | 'superseded') => {
        if (outcome === 'held') {
          failed++
          deps.log?.('billing source write-back delivery held for settlement')
        } else if (outcome === 'settled') acknowledged++
      }
      if (row.kind === 'delivery') {
        const outcome = await withDeliverySettlementLock(pool, row.subscription_id, async client => {
          const current = await client.query(`SELECT 1 FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'
            AND reported_at=$2::timestamptz AND body=$3::jsonb AND acknowledged_at IS DISTINCT FROM reported_at
            AND NOT COALESCE(${settlementHeld('last_error')},false)
            AND NOT (body->>'state'='pending' AND ${retryExists('$1')})`, [row.subscription_id, row.reported_at, JSON.stringify(row.body)])
          if (!current.rowCount) return null
          try { return await send(client) }
          catch (error) {
            // Record uncertainty before releasing the barrier, so recovery cannot race the failure bookkeeping.
            await recordFailure(client, row, error)
            failureRecorded = true
            throw error
          }
        })
        if (outcome) count(outcome)
      } else count(await send(pool))
    } catch (error) {
      failed++
      const errorClass = error instanceof SourceError ? error.code : 'internal_error'
      deps.log?.(`billing source write-back ${row.kind} failed: ${errorClass}`)
      if (!failureRecorded) await recordFailure(pool, row, error)
    }
  }
  return { acknowledged, failed }
}

async function recordFailure(pool: Queryable, row: DueRow, error: unknown): Promise<void> {
  const code = error instanceof SourceError ? error.code : 'internal_error'
  await pool.query(`UPDATE billing_source_writebacks SET attempts=attempts+1,last_error=$4,next_attempt_at=${BACKOFF}
    WHERE subscription_id=$1 AND kind=$2 AND reported_at=$3::timestamptz
      AND NOT (kind='delivery' AND COALESCE(${settlementHeld('last_error')},false))`, [row.subscription_id, row.kind, row.reported_at, code])
}

/** The source refused this exact request. Keep the newest local packet and the refusal's immutable audit fingerprint together. */
async function holdDelivery(pool: Queryable, row: DueRow, refusal: DeliverySettlementRefusal): Promise<boolean> {
  if (row.kind !== 'delivery' || (refusal.reason === DELIVERY_DEADLINE_REACHED && row.body.state !== 'delivered') || !/^[a-f0-9]{64}$/.test(refusal.sourceFingerprint)) throw new SourceError('invalid_body')
  const requestFingerprint = createHash('sha256').update(JSON.stringify({ subscriptionId: row.subscription_id,
    reportedAt: `${row.reported_at.slice(0, 23)}Z`, body: row.body })).digest('hex')
  const category = refusal.reason === DELIVERY_DEADLINE_REACHED ? 'delivery-deadline' : 'founding-execution'
  const subject = `subscription:${row.subscription_id}:${category}:${refusal.sourceFingerprint}:${requestFingerprint}`
  const detail = { code: refusal.reason, source_sha256: refusal.sourceFingerprint, request_sha256: requestFingerprint, reported_at: row.reported_at }
  const result = await pool.query(`WITH held AS (
    UPDATE billing_source_writebacks SET last_error=$2,next_attempt_at='infinity'::timestamptz,
      attempts=CASE WHEN last_error=$2 THEN attempts ELSE attempts+1 END
    WHERE subscription_id=$1 AND kind='delivery'
      AND (last_error IS DISTINCT FROM '${DELIVERY_DEADLINE_REACHED}' OR $2='${DELIVERY_DEADLINE_REACHED}')
      AND ($2<>'${FOUNDING_EXECUTION_REQUIRED}' OR NOT EXISTS (
        SELECT 1 FROM billing_source_founding_executions e WHERE e.subscription_id=$1 AND e.state='confirmed'
      )) RETURNING 1
  ), issue AS (
    INSERT INTO billing_source_issues(id,kind,subject,detail) VALUES($3,'delivery_failed',$4,$5::jsonb)
    ON CONFLICT (kind,subject) WHERE resolved_at IS NULL DO NOTHING RETURNING id
  ) SELECT EXISTS(SELECT 1 FROM held) AS held`,
  [row.subscription_id, refusal.reason, randomUUID(), subject, JSON.stringify(detail)])
  return result.rows[0].held
}

/** `applied`: the row is acknowledged. Not applied: the instance holds a newer `reported_at`; a usage row is closed (a fresher report follows),
 * a delivery row is stamped again with backoff. A typed terminal refusal holds delivery for settlement without acknowledging it. */
async function settle(pool: Queryable, row: DueRow, applied: DeliveryWriteResult): Promise<'settled' | 'held' | 'superseded'> {
  if (typeof applied !== 'boolean') {
    if (!applied || applied.applied !== false || ![DELIVERY_DEADLINE_REACHED, FOUNDING_EXECUTION_REQUIRED].includes(applied.reason)) throw new SourceError('invalid_body')
    return await holdDelivery(pool, row, applied) ? 'held' : 'superseded'
  }
  const at = [row.subscription_id, row.kind, row.reported_at]
  if (applied || row.kind === 'usage') {
    await pool.query(`UPDATE billing_source_writebacks SET acknowledged_at=reported_at, attempts=0, last_error=NULL
      WHERE subscription_id=$1 AND kind=$2 AND reported_at=$3::timestamptz
        AND NOT (kind='delivery' AND COALESCE(${settlementHeld('last_error')},false))`, at)
    return 'settled'
  }
  await pool.query(`UPDATE billing_source_writebacks SET reported_at=clock_timestamp(), last_error=NULL,
    next_attempt_at=${BACKOFF}, attempts=attempts+1
    WHERE subscription_id=$1 AND kind=$2 AND reported_at=$3::timestamptz
      AND NOT COALESCE(${settlementHeld('last_error')},false)`, at)
  return 'settled'
}
