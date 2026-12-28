import type { PoolClient } from 'pg'
import { enqueueOutbox } from '../commercial/outbox.js'

// The shared steps of a demo's life. Every function runs inside a caller's transaction and takes its rows in the engine's one lock order:
// allocation lock, demo_registry_state, demo_codes, demo_sessions, demo_handoffs, demo_claims, demo_requests, commercial_outbox.

type Db = Pick<PoolClient, 'query'>

export const DEMO_INTAKE_KIND = 'demo.intake'
export const DEMO_REFERENCE_KIND = 'demo.reference'
export const DEMO_QUOTE_KIND = 'demo.quote'

export type ReferenceState = 'pending' | 'active' | 'ended' | 'failed' | 'refused'
export type EndReason = 'expired' | 'operator' | 'drained' | 'database_missing'
export type CloneFailure = 'clone_failed' | 'clone_timeout'

/** Serializes who gets a slot, and the purge of visitors' fields against it. */
export async function lockAllocation(client: Db): Promise<void> {
  await client.query("SELECT pg_advisory_xact_lock(hashtextextended('demo-allocation', 0))")
}

/** What the lead is to be told now. The sender reads the state from the row, so a queued row never carries an old one. */
export async function setReference(client: Db, requestId: string, state: ReferenceState): Promise<void> {
  const { rows } = await client.query<{ since: string }>(
    `UPDATE demo_requests SET reference_state=$2, reference_at=clock_timestamp() WHERE id=$1 AND lead_id IS NOT NULL
     RETURNING to_char(reference_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS since`, [requestId, state])
  if (!rows[0]) return
  await enqueueOutbox(client, { kind: DEMO_REFERENCE_KIND, aggregate_id: requestId, dedupe_key: `${state}:${rows[0].since}`, payload: { request_id: requestId } })
}

/**
 * The end of a demo is news for its lead unless another request of that lead says something newer than this demo: with a demo made after this
 * one, or, without a demo, with a state from after this one was made. The age of a form says nothing, because an older form can get the newer
 * demo. What this demo itself reported later is on the lead now, so only a newer demo that is still running outweighs that.
 */
export async function endReference(client: Db, requestId: string): Promise<void> {
  const { rows } = await client.query<{ superseded: boolean }>(
    `SELECT EXISTS (SELECT 1 FROM demo_requests o LEFT JOIN demo_sessions n ON n.request_id = o.id
              WHERE o.lead_id = r.lead_id AND o.id <> r.id AND o.reference_state IS NOT NULL
                AND (n.id IS NULL OR n.created_at > s.created_at)
                AND (n.state IN ('provisioning', 'active') OR o.reference_at > greatest(s.created_at, r.reference_at))) AS superseded
       FROM demo_requests r JOIN demo_sessions s ON s.request_id = r.id WHERE r.id = $1`, [requestId])
  if (!rows[0]!.superseded) await setReference(client, requestId, 'ended')
}

/** `pending` must not cover what a live demo, a cooldown or a newer form of the same address already says about the lead. */
export async function pendingReferenceAllowed(client: Db, requestId: string): Promise<boolean> {
  const { rows } = await client.query<{ allowed: boolean }>(
    `SELECT NOT EXISTS (SELECT 1 FROM demo_sessions s WHERE s.email_key = r.email_key AND s.state IN ('provisioning', 'active'))
        AND NOT EXISTS (SELECT 1 FROM demo_claims c WHERE c.email_key = r.email_key AND c.revoked_at IS NULL AND c.cooldown_until > now())
        AND NOT EXISTS (SELECT 1 FROM demo_requests n WHERE n.email_key = r.email_key AND (n.created_at, n.id) > (r.created_at, r.id)) AS allowed
       FROM demo_requests r WHERE r.id = $1`, [requestId])
  return rows[0]?.allowed ?? false
}

/** Closes the entry links of a session that can no longer be entered through them, and wipes their boxes. */
async function closeHandoffs(client: Db, sessionId: string, state: 'expired' | 'failed'): Promise<void> {
  await client.query(
    `UPDATE demo_handoffs SET state=$2, credentials_box=NULL, enter_token_box=NULL WHERE session_id=$1 AND state IN ('pending', 'sealed', 'ready')`, [sessionId, state])
}

const revokeClaimOf = (client: Db, sessionId: string) =>
  client.query('UPDATE demo_claims SET revoked_at=now() WHERE session_id=$1 AND revoked_at IS NULL', [sessionId])

/** Ends a live demo; the worker then takes its host away and drops its database. False: it was not live. */
export async function endSession(client: Db, sessionId: string, input: { reason: EndReason; revokeClaim: boolean }): Promise<boolean> {
  const { rowCount } = await client.query(
    `UPDATE demo_sessions SET state='dropping', end_reason=$2, ended_at=now(), failures=0, next_attempt_at=now(), last_error=NULL
     WHERE id=$1 AND state IN ('provisioning', 'active')`, [sessionId, input.reason])
  if (!rowCount) return false
  await closeHandoffs(client, sessionId, 'expired')
  if (input.revokeClaim) await revokeClaimOf(client, sessionId)
  return true
}

/** Gives up a demo that never came up: the visitor may start again at once, and the slot stays held until the cleanup drop. */
export async function failSession(client: Db, session: { id: string; requestId: string }, reason: CloneFailure): Promise<boolean> {
  const { rowCount } = await client.query(
    `UPDATE demo_sessions SET state='failed', end_reason=$2, ended_at=now(), failures=0, next_attempt_at=now() WHERE id=$1 AND state='provisioning'`, [session.id, reason])
  if (!rowCount) return false
  await closeHandoffs(client, session.id, 'failed')
  await revokeClaimOf(client, session.id)
  await setReference(client, session.requestId, 'failed')
  await clearVisitorOf(client, session.id)
  return true
}

/** Removes what the visitor typed. The HMAC of the address, the lead id and the times stay. */
export async function clearVisitor(client: Db, requestIds: readonly string[]): Promise<void> {
  await client.query('DELETE FROM demo_codes WHERE request_id = ANY($1::uuid[])', [requestIds])
  await client.query(
    `UPDATE demo_requests SET name=NULL, company=NULL, email=NULL, mobile=NULL, lang=NULL, page_url=NULL, purged_at=now()
     WHERE id = ANY($1::uuid[]) AND purged_at IS NULL`, [requestIds])
  await client.query('UPDATE demo_quotes SET message=NULL WHERE request_id = ANY($1::uuid[]) AND message IS NOT NULL', [requestIds])
}

/** True for a request (`r`) that an unfinished demo was made from or re-entered with. */
export const HELD_BY_UNFINISHED_DEMO = `EXISTS (SELECT 1 FROM demo_sessions u WHERE u.state IN ('provisioning', 'active', 'dropping')
  AND (u.request_id = r.id OR EXISTS (SELECT 1 FROM demo_handoffs h WHERE h.session_id = u.id AND h.request_id = r.id)))`

/** Clears every form that led to this ended demo, except one that another unfinished demo still needs. */
export async function clearVisitorOf(client: Db, sessionId: string): Promise<void> {
  const { rows } = await client.query<{ id: string }>(
    `SELECT r.id FROM demo_requests r WHERE r.purged_at IS NULL
        AND (r.id = (SELECT request_id FROM demo_sessions WHERE id = $1) OR r.id IN (SELECT request_id FROM demo_handoffs WHERE session_id = $1))
        AND NOT ${HELD_BY_UNFINISHED_DEMO} ORDER BY r.id`, [sessionId])
  await clearVisitor(client, rows.map(row => row.id))
}
