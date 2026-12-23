import { randomUUID, timingSafeEqual } from 'node:crypto'
import { setTimeout as sleep } from 'node:timers/promises'
import type { Pool } from 'pg'
import type { MailAdapter } from '../commercial/mail-adapter.js'
import { transaction } from '../db.js'
import { codeDigest, exactEmailKey, newCode, type DemoKeys } from './crypto.js'
import { sendDemoCode } from './mail.js'
import { CODE_MAX_ATTEMPTS, CODE_TTL_MINUTES } from './settings.js'

// The emailed code (design 1.3, C1 to C4). It belongs to the exact address, not to the request: a new form leaves the earlier code valid until
// another one is mailed, and never adds attempts. The mail budget counts per person. C5, the consumption, is the first statement of the allocation.

const EMAIL_LIMIT = { minute: 1, hour: 3, day: 5 }
const ADDRESS_LIMIT = { hour: 10, day: 20 }
/** A mailed and a withheld code answer alike, and neither sooner than this after the intake answered. */
const CODE_ANSWER_FLOOR_MS = 2_000

/** `quiet`: the email asked too often, so nothing is sent and the visitor is answered as if it were. */
export type CodeOutcome = 'sent' | 'quiet' | 'rate_limited' | 'unavailable'

type Spent = { address_hour: number; address_day: number; all_day: number; email_minute: number; email_hour: number; email_day: number }

/** C1: one delivery row is one mail of the budget. The address and global limits are read first, so their answer never depends on the email. */
async function reserveDelivery(pool: Pool, input: { emailKey: Buffer; addressKey: Buffer; dailyLimit: number }): Promise<{ id: string } | 'quiet' | 'rate_limited'> {
  return transaction(pool, async client => {
    await client.query("SELECT pg_advisory_xact_lock(hashtextextended('demo-mail-budget',0))")
    const spent = (await client.query<Spent>(`SELECT
        count(*) FILTER (WHERE address_key=$1 AND created_at > now() - interval '1 hour')::int AS address_hour,
        count(*) FILTER (WHERE address_key=$1)::int AS address_day,
        count(*)::int AS all_day,
        count(*) FILTER (WHERE email_key=$2 AND created_at > now() - interval '1 minute')::int AS email_minute,
        count(*) FILTER (WHERE email_key=$2 AND created_at > now() - interval '1 hour')::int AS email_hour,
        count(*) FILTER (WHERE email_key=$2)::int AS email_day
      FROM demo_deliveries WHERE created_at > now() - interval '1 day'`, [input.addressKey, input.emailKey])).rows[0]!
    if (spent.address_hour >= ADDRESS_LIMIT.hour || spent.address_day >= ADDRESS_LIMIT.day || spent.all_day >= input.dailyLimit) return 'rate_limited'
    if (spent.email_minute >= EMAIL_LIMIT.minute || spent.email_hour >= EMAIL_LIMIT.hour || spent.email_day >= EMAIL_LIMIT.day) return 'quiet'
    const id = randomUUID()
    await client.query('INSERT INTO demo_deliveries(id,email_key,address_key) VALUES($1,$2,$3)', [id, input.emailKey, input.addressKey])
    return { id }
  })
}

/** Waits until a mailed or withheld code may be answered; `since` is `performance.now()` when the floor started. */
export async function codeAnswerFloor(since: number): Promise<void> {
  const early = CODE_ANSWER_FLOOR_MS - (performance.now() - since)
  if (early > 0) await sleep(early)
}

export type CodeRequest = { keys: DemoKeys; mail: MailAdapter; dailyLimit: number; emailKey: Buffer; addressKey: Buffer; email: string }

/** C1 to C3. The code is stored after the mail server took it, so a failed send gives the budget back and keeps the earlier code. */
export async function sendCode(pool: Pool, request: CodeRequest): Promise<CodeOutcome> {
  const reserved = await reserveDelivery(pool, request)
  if (reserved === 'rate_limited' || reserved === 'quiet') return reserved
  const code = newCode()
  if (!await sendDemoCode(request.mail, { to: request.email, deliveryId: reserved.id, code })) {
    await pool.query('DELETE FROM demo_deliveries WHERE id=$1', [reserved.id])
    return 'unavailable'
  }
  const exactKey = exactEmailKey(request.keys, request.email)
  await pool.query(`INSERT INTO demo_codes(exact_email_key,code_digest,attempts,expires_at) VALUES($1,$2,0,now() + make_interval(mins => $3))
    ON CONFLICT (exact_email_key) DO UPDATE SET code_digest=excluded.code_digest, attempts=0, expires_at=excluded.expires_at`,
    [exactKey, codeDigest(request.keys, exactKey, code), CODE_TTL_MINUTES])
  return 'sent'
}

/** C4: the attempt is committed on its own before the compare. Returns the digest of a right code, for the allocation to consume. */
export async function spendAttempt(pool: Pool, keys: DemoKeys, exactKey: Buffer, code: string): Promise<Buffer | null> {
  const held = (await pool.query<{ code_digest: Buffer }>('UPDATE demo_codes SET attempts=attempts+1 WHERE exact_email_key=$1 AND attempts<$2 AND expires_at>now() RETURNING code_digest',
    [exactKey, CODE_MAX_ATTEMPTS])).rows[0]
  const digest = codeDigest(keys, exactKey, code)
  return held && timingSafeEqual(held.code_digest, digest) ? digest : null
}
