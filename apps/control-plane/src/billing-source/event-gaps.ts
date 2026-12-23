import type { Pool } from 'pg'

// The gap alarm (README section 9): the receiver stores the envelope `sequence` of every event that parsed, whatever its outcome.

/** The sender redelivers for 24 hours; a missing sequence between two stored ones is a gap once the later one is older than this. */
export const GAP_AFTER_MS = 25 * 60 * 60 * 1000

/**
 * The persistent gaps in the stored sequences, as inclusive ranges of the missing ones (`from` to `to`, as digits).
 * A lost last event shows only when the next one arrives; a redelivery from the instance's delivery log fills a gap.
 */
export async function findEventGaps(pool: Pool, now: Date): Promise<{ from: string; to: string }[]> {
  const result = await pool.query(`WITH seen AS (SELECT sequence, min(received_at) AS first_at FROM received_events WHERE sequence IS NOT NULL GROUP BY sequence),
    ordered AS (SELECT sequence, first_at, lag(sequence) OVER (ORDER BY sequence) AS previous FROM seen)
    SELECT (previous+1)::text AS "from", (sequence-1)::text AS "to" FROM ordered
    WHERE previous IS NOT NULL AND sequence > previous+1 AND first_at < $1 ORDER BY sequence`, [new Date(now.getTime() - GAP_AFTER_MS)])
  return result.rows
}
