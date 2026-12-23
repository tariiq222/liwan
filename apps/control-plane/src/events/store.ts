import type { Pool, PoolClient } from 'pg'

// received_events (schema_097): the outcome of each envelope id, never its body.
export type EventStatus = 'handled' | 'ignored' | 'rejected'
/** `sequence` is the envelope's, for the gap alarm; null for an envelope that did not parse. */
export type EventRecord = { id: string; type: string; status: EventStatus; reason: string | null; sequence: number | null }

/** Rows are kept longer than the 30 days in which the sender can redeliver (the contract asks for at least 31). */
const RETENTION = '35 days'

/** Serializes the deliveries of one id until the transaction ends, so two concurrent ones never both run the handler. */
export async function lockEvent(client: PoolClient, id: string): Promise<void> {
  await client.query("SELECT pg_advisory_xact_lock(hashtextextended('liwan-event:' || $1, 0))", [id])
}

export async function storedStatus(client: PoolClient, id: string): Promise<EventStatus | null> {
  const result = await client.query<{ status: EventStatus }>('SELECT status FROM received_events WHERE id=$1', [id])
  return result.rows[0]?.status ?? null
}

/** Records the outcome; a `handled` row is never overwritten. */
export async function recordEvent(client: PoolClient, event: EventRecord): Promise<void> {
  await client.query(`INSERT INTO received_events(id,type,status,reason,sequence) VALUES($1,$2,$3,$4,$5)
    ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status, reason=EXCLUDED.reason, type=EXCLUDED.type, sequence=EXCLUDED.sequence, updated_at=now()
    WHERE received_events.status <> 'handled'`, [event.id, event.type, event.status, event.reason, event.sequence])
}

export async function pruneReceivedEvents(pool: Pool): Promise<void> {
  await pool.query(`DELETE FROM received_events WHERE received_at < now() - interval '${RETENTION}'`)
}
