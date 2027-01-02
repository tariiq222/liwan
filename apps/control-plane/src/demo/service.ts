import { randomBytes, randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { DemoQuote } from '@liwan/commercial-contracts'
import { newToken } from '../admin-auth/crypto.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import { transaction } from '../db.js'
import { enterTokenHash, exactEmailKey, proofKey, openCredentials, openEnterToken, statusDigest, type DemoKeys, type EntryCredentials } from './crypto.js'
import { demoCrmReady } from './crm-readiness.js'
import { INTAKE_WINDOW_HOURS, SESSION_HOURS, STATUS_TTL_MINUTES, type DemoSettings } from './settings.js'
import { DEMO_QUOTE_KIND, endSession, lockAllocation, setReference } from './transitions.js'

// What the API asks the engine for: a demo, its state, its credentials once, and a callback. The API only writes intents; the worker runs them.

const SLUG_ID_BYTES = 6

export type VerifyOutcome = { outcome: 'preparing'; sessionId: string; statusSecret: string } | { outcome: 'cooldown' } | { outcome: 'busy' } | { outcome: 'invalid_code' } | { outcome: 'unavailable' }
type Granted = Exclude<VerifyOutcome, { outcome: 'invalid_code' }>
type AllocationContext = { keys: DemoKeys; settings: DemoSettings; domainSuffix: string }
/** The exact submitted email and normalized mobile, after email confirmation; `emailKey` is the person the demo counts for. */
type AllocationInput = { requestId: string; email: string; emailKey: Buffer; mobile: string; codeDigest: Buffer }

/** The request went away between the route's check and the allocation, or has had its demo; thrown so that nothing of the transaction stays. */
class RequestUnusable extends Error {}
class CrmUnavailable extends Error {}

/** Turns a right SMS code paired with email proof into a demo, a re-entry, or the reason there is none. One transaction: a failed one leaves the code usable. */
export async function allocate(pool: Pool, ctx: AllocationContext, input: AllocationInput): Promise<VerifyOutcome> {
  try {
    return await transaction(pool, async (client): Promise<VerifyOutcome> => {
      await lockAllocation(client)
      const code = await client.query(`DELETE FROM demo_codes WHERE request_id=$1 AND channel='sms' AND recipient_key=$2 AND code_digest=$3 AND expires_at > now()
        AND EXISTS (SELECT 1 FROM demo_requests r WHERE r.id=$1 AND r.email=$4 AND r.mobile=$5 AND r.email_verified_at IS NOT NULL AND r.verified_at IS NULL)`,
        [input.requestId, proofKey(ctx.keys, input.requestId, 'sms', input.mobile), input.codeDigest, input.email, input.mobile])
      if (!code.rowCount) return { outcome: 'invalid_code' }
      const granted = await grant(client, ctx, input)
      const request = await client.query(
        `UPDATE demo_requests SET verified_at=now() WHERE id=$1 AND email_key=$2 AND intake_state='received' AND purged_at IS NULL
         AND created_at > now() - make_interval(hours => $3)`, [input.requestId, input.emailKey, INTAKE_WINDOW_HOURS])
      if (!request.rowCount) throw new RequestUnusable()
      if (granted.outcome === 'busy') await setReference(client, input.requestId, 'refused')
      return granted
    })
  } catch (error) {
    if (error instanceof CrmUnavailable) return { outcome: 'unavailable' }
    if (error instanceof RequestUnusable) return { outcome: 'invalid_code' }
    throw error
  }
}

/** Runs under the allocation lock: a slot is only ever freed outside it, so the count can be too high and never too low. */
async function grant(client: PoolClient, ctx: AllocationContext, input: AllocationInput): Promise<Granted> {
  const session = (await client.query<{ id: string; running: boolean; email: string; mobile: string }>(
    `SELECT s.id, s.expires_at > now() AS running, r.email, r.mobile FROM demo_sessions s JOIN demo_requests r ON r.id = s.request_id
      WHERE s.email_key=$1 AND s.state IN ('provisioning', 'active') FOR UPDATE OF s`, [input.emailKey])).rows[0]
  if (session?.running) {
    // Reentry proves both original recipients: another mobile or +tag must never receive this demo's access.
    if (session.mobile !== input.mobile || !exactEmailKey(ctx.keys, session.email).equals(exactEmailKey(ctx.keys, input.email))) return { outcome: 'cooldown' }
    return addHandoff(client, ctx.keys, { sessionId: session.id, requestId: input.requestId, purpose: 'reenter' })
  }
  if (!await demoCrmReady(client, ctx.settings)) throw new CrmUnavailable()
  if (session) await endSession(client, session.id, { reason: 'expired', revokeClaim: false })

  await client.query('DELETE FROM demo_claims WHERE email_key=$1 AND cooldown_until <= now()', [input.emailKey])
  if ((await client.query('SELECT 1 FROM demo_claims WHERE email_key=$1 AND revoked_at IS NULL', [input.emailKey])).rowCount) return { outcome: 'cooldown' }

  // A request makes one demo at most: this one's has ended, and a new form is needed for another.
  if ((await client.query('SELECT 1 FROM demo_sessions WHERE request_id=$1', [input.requestId])).rowCount) throw new RequestUnusable()

  const held = (await client.query<{ slots: number }>('SELECT count(*)::int AS slots FROM demo_sessions WHERE dropped_at IS NULL')).rows[0]!.slots
  if (held >= ctx.settings.maxConcurrent) return { outcome: 'busy' }

  const sessionId = randomUUID()
  const slug = `demo-${randomBytes(SLUG_ID_BYTES).toString('hex')}`
  await client.query(
    `INSERT INTO demo_sessions(id, request_id, email_key, slug, host, expires_at)
     VALUES($1, $2, $3, $4, $5, date_trunc('second', now()) + make_interval(hours => $6))`,
    [sessionId, input.requestId, input.emailKey, slug, `${slug}.${ctx.domainSuffix}`, SESSION_HOURS])
  const granted = await addHandoff(client, ctx.keys, { sessionId, requestId: input.requestId, purpose: 'initial' })
  await client.query('INSERT INTO demo_claims(session_id, email_key, cooldown_until) VALUES($1, $2, now() + make_interval(days => $3))',
    [sessionId, input.emailKey, ctx.settings.cooldownDays])
  return granted
}

async function addHandoff(client: PoolClient, keys: DemoKeys, input: { sessionId: string; requestId: string; purpose: 'initial' | 'reenter' }): Promise<Granted> {
  const statusSecret = newToken()
  await client.query(
    `INSERT INTO demo_handoffs(id, session_id, request_id, purpose, status_digest, status_expires_at)
     VALUES($1, $2, $3, $4, $5, now() + make_interval(mins => $6))`,
    [randomUUID(), input.sessionId, input.requestId, input.purpose, statusDigest(keys, statusSecret), STATUS_TTL_MINUTES])
  return { outcome: 'preparing', sessionId: input.sessionId, statusSecret }
}

export type DemoStatus = { status: 'preparing' | 'failed' | 'expired' } | { status: 'ready'; enterUrl: string }

/** The state of one entry link, for whoever holds its status secret. An unknown pair and an old one give the same answer. */
export async function demoStatus(pool: Pool, keys: DemoKeys, input: { sessionId: string; statusSecret: string }): Promise<DemoStatus> {
  const handoff = (await pool.query<{ id: string; state: string; enter_token_box: Buffer | null; host: string }>(
    `SELECT h.id, h.enter_token_box, s.host,
            CASE WHEN h.state='ready' AND h.expires_at <= now() THEN 'expired'
                 WHEN h.state IN ('pending', 'sealed') AND h.status_expires_at <= now() THEN 'expired' ELSE h.state END AS state
       FROM demo_handoffs h JOIN demo_sessions s ON s.id = h.session_id WHERE h.session_id=$1 AND h.status_digest=$2`,
    [input.sessionId, statusDigest(keys, input.statusSecret)])).rows[0]
  switch (handoff?.state) {
    case 'ready': return { status: 'ready', enterUrl: `https://${handoff.host}/demo/enter#token=${openEnterToken(keys, handoff.id, handoff.enter_token_box!)}` }
    case 'pending': case 'sealed': return { status: 'preparing' }
    case 'failed': return { status: 'failed' }
    default: return { status: 'expired' }
  }
}

export type DemoCredentials = EntryCredentials & { expiresAt: string }

/** Gives the credentials to the demo's own host once; both boxes are gone before the answer leaves. Null: no such usable link. */
export async function redeem(pool: Pool, keys: DemoKeys, input: { token: string; tenantId: string }): Promise<DemoCredentials | null> {
  return transaction(pool, async client => {
    const handoff = (await client.query<{ id: string; credentials_box: Buffer; session_expires_at: Date }>(
      `SELECT h.id, h.credentials_box, s.expires_at AS session_expires_at FROM demo_handoffs h JOIN demo_sessions s ON s.id = h.session_id
        WHERE h.token_hash=$1 AND s.tenant_id=$2 AND h.state='ready' AND h.expires_at > now()
          AND s.state='active' AND s.registry_published AND s.expires_at > now() FOR UPDATE OF h`,
      [enterTokenHash(input.token), input.tenantId])).rows[0]
    if (!handoff) return null
    const credentials = openCredentials(keys, handoff.id, handoff.credentials_box)
    await client.query("UPDATE demo_handoffs SET state='redeemed', consumed_at=now(), credentials_box=NULL, enter_token_box=NULL WHERE id=$1", [handoff.id])
    return { ...credentials, expiresAt: handoff.session_expires_at.toISOString() }
  })
}

/** Queues one explicit sales request inside a live demo; repeat submissions never replace the original details. */
export async function requestQuote(pool: Pool, input: { tenantId: string; quote: DemoQuote }): Promise<'received' | 'already_received' | 'rate_limited' | 'not_found'> {
  return transaction(pool, async client => {
    const session = (await client.query<{ request_id: string }>(
      `SELECT s.request_id FROM demo_sessions s JOIN demo_requests r ON r.id=s.request_id
        WHERE s.tenant_id=$1 AND s.state='active' AND s.expires_at > now() AND s.registry_published
          AND s.database_verified_at IS NOT NULL AND s.dropped_at IS NULL
          AND r.intake_state='received' AND r.purged_at IS NULL AND r.name IS NOT NULL AND r.company IS NOT NULL
          AND r.email IS NOT NULL AND r.mobile IS NOT NULL FOR UPDATE OF s`, [input.tenantId])).rows[0]
    if (!session) return 'not_found'
    const requestId = session.request_id
    const existing = (await client.query<{ requested: boolean; quotes: number }>(
      `SELECT count(*)::int AS quotes, COALESCE(bool_or(q.sent_at IS NOT NULL OR EXISTS (
         SELECT 1 FROM commercial_outbox o WHERE o.kind=$2 AND o.aggregate_id=q.request_id::text
           AND o.dedupe_key=q.id::text AND o.status='pending')), false) AS requested
       FROM demo_quotes q WHERE q.request_id=$1 AND q.structured`, [requestId, DEMO_QUOTE_KIND])).rows[0]!
    if (existing.requested) return 'already_received'
    if (existing.quotes) return 'rate_limited'
    const quoteId = randomUUID()
    const quote = input.quote
    await client.query('INSERT INTO demo_quotes(id,request_id,company,activity,contact,contact_name,contact_mobile,structured) VALUES($1,$2,$3,$4,$5,$6,$7,true)',
      [quoteId, requestId, quote.company, quote.activity, quote.contact, quote.contact === 'alternate' ? quote.contact_name : null, quote.contact === 'alternate' ? quote.contact_mobile : null])
    await enqueueOutbox(client, { kind: DEMO_QUOTE_KIND, aggregate_id: requestId, dedupe_key: quoteId, payload: { request_id: requestId } })
    return 'received'
  })
}
