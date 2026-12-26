import type { Pool } from 'pg'
import { SourceError, type DeliveryBody, type SourceClient, type UsageLine } from './client.js'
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

/**
 * Queues the delivery state for the instance. A body that equals the stored one changes nothing; `delivered` never goes back
 * to another state (the tenant has an applied release for good).
 */
export async function reportDelivery(client: Queryable, input: { subscriptionId: string; state: 'pending' | 'delivered' | 'failed'; reason?: WritebackReason; workspaceUrl?: string }): Promise<void> {
  const body: DeliveryBody = { state: input.state, ...(input.reason ? { reason: input.reason } : {}), ...(input.workspaceUrl ? { workspace_url: input.workspaceUrl } : {}) }
  await client.query(`INSERT INTO billing_source_writebacks(subscription_id,kind,body,reported_at,next_attempt_at)
    VALUES ($1,'delivery',$2::jsonb,clock_timestamp(),clock_timestamp())
    ON CONFLICT (subscription_id,kind) DO UPDATE SET body=EXCLUDED.body, reported_at=EXCLUDED.reported_at, next_attempt_at=EXCLUDED.next_attempt_at, attempts=0, last_error=NULL
    WHERE billing_source_writebacks.body IS DISTINCT FROM EXCLUDED.body
      AND NOT (billing_source_writebacks.body->>'state'='delivered' AND EXCLUDED.body->>'state'<>'delivered')`,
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
    ORDER BY w.next_attempt_at, w.subscription_id LIMIT $1`, [deps.limit ?? DEFAULT_SEND_LIMIT])).rows
  let acknowledged = 0
  let failed = 0
  for (const row of due) {
    if (deps.signal?.aborted) break
    try {
      // The instance compares milliseconds; the row is matched again on the exact value.
      const sentAt = `${row.reported_at.slice(0, 23)}Z`
      const applied = row.kind === 'delivery'
        ? await deps.client.putDelivery(row.subscription_id, row.body, sentAt)
        : await deps.client.putUsage(row.subscription_id, { lines: row.body.lines ?? [] }, sentAt)
      await settle(pool, row, applied)
      acknowledged++
    } catch (error) {
      failed++
      const errorClass = error instanceof SourceError ? error.code : 'internal_error'
      deps.log?.(`billing source write-back ${row.kind} failed: ${errorClass}`)
      await pool.query(`UPDATE billing_source_writebacks SET attempts=attempts+1, last_error=$4,
        next_attempt_at=${BACKOFF}
        WHERE subscription_id=$1 AND kind=$2 AND reported_at=$3::timestamptz`, [row.subscription_id, row.kind, row.reported_at, errorClass])
    }
  }
  return { acknowledged, failed }
}

/** `applied`: the row is acknowledged. Not applied: the instance holds a newer `reported_at`; a usage row is closed (a fresher report follows),
 * a delivery row is stamped again and sent again with backoff. */
async function settle(pool: Pool, row: DueRow, applied: boolean): Promise<void> {
  const at = [row.subscription_id, row.kind, row.reported_at]
  if (applied || row.kind === 'usage') {
    await pool.query('UPDATE billing_source_writebacks SET acknowledged_at=reported_at, attempts=0, last_error=NULL WHERE subscription_id=$1 AND kind=$2 AND reported_at=$3::timestamptz', at)
    return
  }
  await pool.query(`UPDATE billing_source_writebacks SET reported_at=clock_timestamp(), last_error=NULL,
    next_attempt_at=${BACKOFF}, attempts=attempts+1
    WHERE subscription_id=$1 AND kind=$2 AND reported_at=$3::timestamptz`, at)
}
