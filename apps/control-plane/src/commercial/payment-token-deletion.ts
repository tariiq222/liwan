import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { paymentTokenKeyring } from '../config.js'
import { transaction } from '../db.js'
import { deferOutbox, enqueueOutbox, leaseOutboxRow } from './outbox.js'
import { PROVIDER_ERROR_TYPES, type PaymentAdapter, type PaymentErrorCode } from './payment-adapter.js'
import { lockPaymentTokenWrites, openTokenDeletion, PaymentTokenKeyUnavailable, PaymentTokenUnreadable, sealTokenDeletion, TOKEN_DELETE_KIND } from './payment-token.js'

/** Give up after this many tries or this long, and leave provider follow-up to the vendor. */
const TOKEN_DELETE_MAX_ATTEMPTS = 12
const TOKEN_DELETE_MAX_AGE_HOURS = 24
const DELETE_PROVIDER_ERRORS = ['provider_error', 'provider_forbidden', 'provider_unreachable', 'timeout', 'not_found', ...PROVIDER_ERROR_TYPES] satisfies PaymentErrorCode[]
export const TOKEN_DELETE_FAILURE_CODES = [...DELETE_PROVIDER_ERRORS, 'payment_token_unreadable', 'token_absent']
export const TOKEN_DELETE_UNMATCHED_ACTION = 'payment_token.delete_adapter_unavailable'
export const TOKEN_DELETE_UNMATCHED_REASON = 'payment_adapter_unavailable'
export const tokenDeleteProviderSql = (alias: string) => `CASE WHEN ${alias}.payload->>'provider' IN ('moyasar','simulator') THEN ${alias}.payload->>'provider' ELSE 'unknown' END`

export type TokenOwner = { customer_id: string; payment_method_id?: string; card?: { brand: string; last_four: string } }
type Job = { id: string; payment_method_id: string | null }
type Cursor = { id: string; created_at_cursor: string }
type Candidate = Job & Cursor & { created_at: Date; attempts: number; token: unknown }
type Claim = Job & { created_at: Date; attempts: number; token: string; lease: string }

/** The caller takes the payment writer fence before row locks. Only the sealed token goes to the database. */
export async function enqueueTokenDeletion(client: PoolClient, source: { provider: string; mode: string }, token: string, aggregateId: string, dedupe: string, owner: TokenOwner) {
  const id = randomUUID()
  const box = sealTokenDeletion(paymentTokenKeyring(process.env), id, token)
  await enqueueOutbox(client, { id, kind: TOKEN_DELETE_KIND, aggregate_id: aggregateId, dedupe_key: dedupe,
    payload: { provider: source.provider, mode: source.mode, token: box, ...owner } })
}

/** Only the current lease owner, or a caller holding a row lock on an unleased job, can finish it. */
async function finish(client: PoolClient, job: Job, error: string | null, lease?: string) {
  const result = await client.query(`UPDATE commercial_outbox SET status=CASE WHEN $2::text IS NULL THEN 'done' ELSE 'failed' END,
    processed_at=now(),payload=(payload-'token') || CASE WHEN $2::text IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('error',$2::text) END
    WHERE id=$1 AND status='pending' AND CASE WHEN $3::timestamptz IS NULL THEN next_attempt_at<=now() ELSE next_attempt_at=$3 END`, [job.id, error, lease ?? null])
  if (result.rowCount && job.payment_method_id && error !== 'token_absent') await client.query(
    "UPDATE payment_methods SET provider_token=NULL,token_fingerprint=NULL WHERE id=$1 AND status='removed'", [job.payment_method_id])
  return Boolean(result.rowCount)
}

/** A local adapter mismatch is diagnostic only: another deployment may be able to delete the token. */
async function reportUnmatched(pool: Pool, match: string | null, limit: number) {
  await transaction(pool, async client => {
    await lockPaymentTokenWrites(client)
    const { rows } = await client.query<{ id: string; customer_id: string | null; provider: string; has_token: boolean }>(`SELECT ob.id,
        ob.payload->>'customer_id' AS customer_id, ${tokenDeleteProviderSql('ob')} AS provider, ob.payload ? 'token' AS has_token
      FROM commercial_outbox ob WHERE ob.kind=$1 AND ob.status='pending' AND (
        (NOT (ob.payload ? 'token') AND ob.next_attempt_at<=now()) OR
        (ob.payload ? 'token' AND ob.created_at<=now()-make_interval(hours => $2) AND ($3::jsonb IS NULL OR NOT (ob.payload @> $3))
          AND NOT EXISTS (SELECT 1 FROM audit_events a WHERE a.action=$4 AND a.subject=ob.id::text)))
      ORDER BY ob.created_at,ob.id LIMIT $5 FOR UPDATE OF ob SKIP LOCKED`, [TOKEN_DELETE_KIND, TOKEN_DELETE_MAX_AGE_HOURS, match, TOKEN_DELETE_UNMATCHED_ACTION, limit])
    for (const { id, customer_id, provider, has_token } of rows) {
      if (!has_token) { await finish(client, { id, payment_method_id: null }, 'token_absent'); continue }
      await client.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata)
        SELECT $1,'system',$2,$3,$4,$5::jsonb WHERE NOT EXISTS (SELECT 1 FROM audit_events WHERE action=$2 AND subject=$3)`,
      [randomUUID(), TOKEN_DELETE_UNMATCHED_ACTION, id, TOKEN_DELETE_UNMATCHED_REASON, JSON.stringify({ outbox_id: id, customer_id, provider })])
    }
  })
}

/** Inspect boxes before writing any lease. Preserve a missing-key job exactly, including its timestamps and attempts. */
async function claimPage(pool: Pool, match: string, limit: number, after?: Cursor) {
  return transaction(pool, async client => {
    await lockPaymentTokenWrites(client)
    // Keep the cursor's full PostgreSQL timestamp precision; Date truncates it to milliseconds.
    const { rows } = await client.query<Candidate>(`SELECT id,created_at::text AS created_at_cursor,created_at,attempts,
        payload->'token' AS token,payload->>'payment_method_id' AS payment_method_id
      FROM commercial_outbox WHERE kind=$1 AND status='pending' AND next_attempt_at<=now() AND payload @> $2::jsonb
        AND ($3::timestamptz IS NULL OR (created_at,id) > ($3,$4::uuid))
      ORDER BY created_at,id LIMIT $5 FOR UPDATE SKIP LOCKED`, [TOKEN_DELETE_KIND, match, after?.created_at_cursor ?? null, after?.id ?? null, limit])
    const claims: Claim[] = []
    const missingKeys = new Set<string>()
    let malformed = 0
    let failed = 0
    const ring = rows.some(row => row.token !== null) ? paymentTokenKeyring(process.env) : undefined
    for (const row of rows) {
      if (row.token === null) {
        await finish(client, row, 'token_absent')
        failed++
        continue
      }
      let token: string
      try { token = openTokenDeletion(row.id, row.token, ring) } catch (error) {
        if (error instanceof PaymentTokenKeyUnavailable) { missingKeys.add(error.keyId); continue }
        if (!(error instanceof PaymentTokenUnreadable)) throw error
        if (error.keyId === null) { malformed++; continue }
        await finish(client, row, error.code)
        failed++
        continue
      }
      const lease = await leaseOutboxRow(client, row.id)
      if (!lease) throw new Error(`could not lease locked payment token deletion ${row.id}`)
      claims.push({ id: row.id, payment_method_id: row.payment_method_id, attempts: row.attempts, created_at: row.created_at, token, lease })
    }
    const last = rows.length === limit ? rows.at(-1) : undefined
    return { claims, failed, missingKeys, malformed, last: last && { id: last.id, created_at_cursor: last.created_at_cursor } }
  })
}

/** Provider I/O is outside the claim transaction. Failed provider calls use the usual backoff until the retry budget runs out. */
async function deleteClaim(pool: Pool, adapter: PaymentAdapter, claim: Claim): Promise<boolean> {
  let code: string | null = null
  try { await adapter.deleteToken(claim.token) } catch (error) {
    const reported = (error as { code?: unknown } | null)?.code
    code = DELETE_PROVIDER_ERRORS.find(allowed => allowed === reported) ?? 'provider_error'
    console.error(JSON.stringify({ event: 'payment_token_delete_failed', outbox_id: claim.id, code }))
  }
  return transaction(pool, async client => {
    await lockPaymentTokenWrites(client)
    const expired = Date.now() - claim.created_at.getTime() >= TOKEN_DELETE_MAX_AGE_HOURS * 3_600_000
    if (code === null || expired || claim.attempts + 1 >= TOKEN_DELETE_MAX_ATTEMPTS) {
      const updated = await finish(client, claim, code, claim.lease)
      return updated && code === null
    }
    await deferOutbox(client, claim.id, code, claim.lease)
    return false
  })
}

/** The scheduler can scan past missing keys. Settlement processes at most one page and leaves diagnostics to the scheduler. */
export async function processTokenDeletions(pool: Pool, adapter: PaymentAdapter | undefined, options: { limit?: number; settlement?: true } = {}): Promise<number> {
  const { limit = 20, settlement } = options
  const match = adapter ? JSON.stringify({ provider: adapter.provider, mode: adapter.mode }) : null
  if (!settlement) await reportUnmatched(pool, match, limit)
  if (!adapter || !match) return 0
  let deleted = 0
  let remaining = limit
  let after: Cursor | undefined
  const missingKeys = new Set<string>()
  let malformed = 0
  while (remaining > 0) {
    const page = await claimPage(pool, match, remaining, after)
    for (const claim of page.claims) if (await deleteClaim(pool, adapter, claim)) deleted++
    for (const key of page.missingKeys) missingKeys.add(key)
    malformed += page.malformed
    remaining -= page.claims.length + page.failed
    if (settlement || !page.last) break
    after = page.last
  }
  if (!settlement && missingKeys.size) console.error(JSON.stringify({ event: 'payment_token_delete_deferred', code: 'payment_token_key_unavailable', key_ids: [...missingKeys], action: 'restore the named payment token key before retrying' }))
  if (!settlement && malformed) console.error(JSON.stringify({ event: 'payment_token_delete_deferred', code: 'payment_token_box_malformed', count: malformed, action: 'inspect the malformed payment token deletion boxes' }))
  return deleted
}
