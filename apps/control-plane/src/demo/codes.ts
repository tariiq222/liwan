import { randomUUID, timingSafeEqual } from 'node:crypto'
import { setTimeout as sleep } from 'node:timers/promises'
import type { Pool } from 'pg'
import type { MailAdapter } from '../commercial/mail-adapter.js'
import { transaction } from '../db.js'
import { codeDigest, newCode, proofKey, type DemoKeys } from './crypto.js'
import { sendDemoCode } from './mail.js'
import { CODE_MAX_ATTEMPTS, CODE_TTL_MINUTES, INTAKE_WINDOW_HOURS } from './settings.js'
import type { DemoSmsSender } from './sms.js'

const RECIPIENT_LIMIT = { minute: 1, hour: 3, day: 5 }
const ADDRESS_LIMIT = { hour: 10, day: 20 }
const CODE_ANSWER_FLOOR_MS = 2_000
export type CodeChannel = 'email' | 'sms'
export type CodeOutcome = 'sent' | 'quiet' | 'rate_limited' | 'unavailable'
type Spent = { address_hour: number; address_day: number; all_day: number; recipient_minute: number; recipient_hour: number; recipient_day: number }
type Delivery = { id: string; issued_at: string }
type CodeDelivery = { keys: DemoKeys; requestId: string; channel: CodeChannel; recipient: string; recipientKey: Buffer; addressKey: Buffer; dailyLimit: number }
export type CodeRequest = Omit<CodeDelivery, 'channel' | 'recipient' | 'recipientKey'> & { mail: MailAdapter; email: string; emailKey: Buffer }

/** Both channels share the existing network and installation limits. Recipient limits apply to every challenge and resend. */
async function reserveDelivery(pool: Pool, input: CodeDelivery): Promise<Delivery | 'quiet' | 'rate_limited'> {
  return transaction(pool, async client => {
    await client.query("SELECT pg_advisory_xact_lock(hashtextextended('demo-mail-budget',0))")
    const spent = (await client.query<Spent>(`SELECT
        count(*) FILTER (WHERE address_key=$1 AND created_at > now() - interval '1 hour')::int AS address_hour,
        count(*) FILTER (WHERE address_key=$1)::int AS address_day, count(*)::int AS all_day,
        count(*) FILTER (WHERE recipient_key=$2 AND channel=$3 AND created_at > now() - interval '1 minute')::int AS recipient_minute,
        count(*) FILTER (WHERE recipient_key=$2 AND channel=$3 AND created_at > now() - interval '1 hour')::int AS recipient_hour,
        count(*) FILTER (WHERE recipient_key=$2 AND channel=$3)::int AS recipient_day
      FROM demo_deliveries WHERE created_at > now() - interval '1 day'`, [input.addressKey, input.recipientKey, input.channel])).rows[0]!
    if (spent.address_hour >= ADDRESS_LIMIT.hour || spent.address_day >= ADDRESS_LIMIT.day || spent.all_day >= input.dailyLimit) return 'rate_limited'
    if (spent.recipient_minute >= RECIPIENT_LIMIT.minute || spent.recipient_hour >= RECIPIENT_LIMIT.hour || spent.recipient_day >= RECIPIENT_LIMIT.day) return 'quiet'
    return (await client.query<Delivery>(`INSERT INTO demo_deliveries(id,recipient_key,address_key,channel,created_at)
      VALUES($1,$2,$3,$4,clock_timestamp()) RETURNING id,to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS issued_at`, [randomUUID(), input.recipientKey, input.addressKey, input.channel])).rows[0]!
  })
}

export async function codeAnswerFloor(since: number): Promise<void> {
  const early = CODE_ANSWER_FLOOR_MS - (performance.now() - since)
  if (early > 0) await sleep(early)
}

async function issueCode(pool: Pool, request: CodeDelivery, send: (code: string, deliveryId: string) => Promise<boolean>): Promise<CodeOutcome> {
  const reserved = await reserveDelivery(pool, request)
  if (typeof reserved === 'string') return reserved
  const code = newCode()
  let accepted = false
  try { accepted = await send(code, reserved.id) } catch { /* The transport may have sent before failing; no error text may expose the recipient. */ }
  if (!accepted) {
    // SMS refusals include uncertain delivery: retain its reservation to bound cost across retries.
    if (request.channel === 'email') await pool.query('DELETE FROM demo_deliveries WHERE id=$1', [reserved.id])
    return 'unavailable'
  }
  const key = proofKey(request.keys, request.requestId, request.channel, request.recipient)
  const stored = await pool.query(`INSERT INTO demo_codes(request_id,channel,recipient_key,code_digest,issued_at,expires_at)
    SELECT id,$2,$3,$4,$5,$5::timestamptz + make_interval(mins => $6) FROM demo_requests
      WHERE id=$1 AND intake_state='received' AND purged_at IS NULL AND verified_at IS NULL
        AND created_at > now() - make_interval(hours => $7)
        AND (($2='email' AND email_verified_at IS NULL) OR ($2='sms' AND email_verified_at IS NOT NULL))
    ON CONFLICT (request_id,channel) DO UPDATE SET recipient_key=excluded.recipient_key,code_digest=excluded.code_digest,
      attempts=0,issued_at=excluded.issued_at,expires_at=excluded.expires_at WHERE demo_codes.issued_at < excluded.issued_at`,
    [request.requestId, request.channel, key, codeDigest(request.keys, key, code), reserved.issued_at, CODE_TTL_MINUTES, INTAKE_WINDOW_HOURS])
  return stored.rowCount ? 'sent' : 'quiet'
}

export const sendCode = (pool: Pool, request: CodeRequest): Promise<CodeOutcome> => issueCode(pool,
  { ...request, channel: 'email', recipient: request.email, recipientKey: request.emailKey },
  (code, deliveryId) => sendDemoCode(request.mail, { to: request.email, deliveryId, code }))
export const sendSmsCode = (pool: Pool, request: Omit<CodeDelivery, 'channel'> & { sms: DemoSmsSender }): Promise<CodeOutcome> =>
  issueCode(pool, { ...request, channel: 'sms' }, code => request.sms(request.recipient, code))

/** Each attempt commits independently of allocation, so a later rollback cannot restore guesses. */
export async function spendAttempt(pool: Pool, keys: DemoKeys, requestId: string, channel: CodeChannel, recipient: string, code: string): Promise<Buffer | null> {
  const key = proofKey(keys, requestId, channel, recipient)
  const held = (await pool.query<{ code_digest: Buffer }>(`UPDATE demo_codes SET attempts=attempts+1
    WHERE request_id=$1 AND channel=$2 AND recipient_key=$3 AND attempts<$4 AND expires_at>now() RETURNING code_digest`,
    [requestId, channel, key, CODE_MAX_ATTEMPTS])).rows[0]
  const digest = codeDigest(keys, key, code)
  return held && timingSafeEqual(held.code_digest, digest) ? digest : null
}

/** Consumes email once and authorizes SMS for exactly this still-open request. */
export async function confirmEmail(pool: Pool, keys: DemoKeys, requestId: string, email: string, digest: Buffer): Promise<boolean> {
  return transaction(pool, async client => {
    const code = await client.query(`DELETE FROM demo_codes WHERE request_id=$1 AND channel='email' AND recipient_key=$2 AND code_digest=$3 AND expires_at>now()`,
      [requestId, proofKey(keys, requestId, 'email', email), digest])
    if (!code.rowCount) return false
    const request = await client.query(`UPDATE demo_requests SET email_verified_at=now() WHERE id=$1 AND email=$2 AND email_verified_at IS NULL
      AND verified_at IS NULL AND purged_at IS NULL AND intake_state='received' AND created_at > now() - make_interval(hours => $3)`,
      [requestId, email, INTAKE_WINDOW_HOURS])
    if (!request.rowCount) return false
    return true
  })
}
