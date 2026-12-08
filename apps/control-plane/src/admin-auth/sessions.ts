import type { PoolClient } from 'pg'
import { hashToken, newToken } from './crypto.js'
import { AdminAuthError } from './accounts.js'

export const IDLE_MS = 30 * 60_000
export const ABSOLUTE_MS = 12 * 3600_000
export const STEP_UP_MS = 5 * 60_000
const LAST_SEEN_TOUCH_INTERVAL_MS = 60_000
// Requests inside the write threshold are not persisted. Grace avoids expiring them early; absolute expiry stays exact.
const STORED_IDLE_LIMIT_MS = IDLE_MS + LAST_SEEN_TOUCH_INTERVAL_MS

export function parseSession(value: unknown): { accountId: number; token: string } | null {
  if (typeof value !== 'string') return null
  const match = /^([1-9][0-9]{0,15})\.([A-Za-z0-9_-]{43})$/.exec(value)
  if (!match) return null
  const accountId = Number(match[1])
  return Number.isSafeInteger(accountId) ? { accountId, token: match[2] } : null
}
// Rows that can never be accepted again: dead sessions, spent or expired invitations, used recovery codes.
// Run on every sign-in so the tables stay the size of the live state without a separate job.
export async function pruneAuthState(client: PoolClient, now: Date) {
  await client.query('DELETE FROM vendor_sessions WHERE expires_at <= $1 OR revoked_at IS NOT NULL', [now])
  await client.query('DELETE FROM vendor_invitations WHERE expires_at <= $1 OR consumed_at IS NOT NULL', [now])
  await client.query('DELETE FROM vendor_recovery_codes WHERE used_at IS NOT NULL')
}
export async function createSession(client: PoolClient, accountId: number, now: Date, stepUp: boolean) {
  await pruneAuthState(client, now)
  const token = newToken()
  const expiresAt = new Date(now.getTime() + ABSOLUTE_MS)
  await client.query('INSERT INTO vendor_sessions(token_hash,account_id,created_at,last_seen_at,expires_at,step_up_at) VALUES($1,$2,$3,$3,$4,$5)', [hashToken(token), accountId, now, expiresAt, stepUp ? now : null])
  return { session: `${accountId}.${token}`, expiresAt, idleExpiresAt: new Date(Math.min(now.getTime() + STORED_IDLE_LIMIT_MS, expiresAt.getTime())) }
}
export async function resolveSession(client: PoolClient, value: unknown, now: Date) {
  const parsed = parseSession(value)
  if (!parsed) throw new AdminAuthError(401, 'auth_failed')
  const tokenHash = hashToken(parsed.token)
  const idleCutoff = new Date(now.getTime() - STORED_IDLE_LIMIT_MS)
  const touchCutoff = new Date(now.getTime() - LAST_SEEN_TOUCH_INTERVAL_MS)
  const read = async () => {
    const { rows: [session] } = await client.query<{ account_id: string; expires_at: Date; last_seen_at: Date; step_up_at: Date | null }>(
      `SELECT s.account_id, s.expires_at, s.last_seen_at, s.step_up_at FROM vendor_sessions s JOIN vendor_accounts a ON a.id=s.account_id
       WHERE s.token_hash=$1 AND s.revoked_at IS NULL AND a.status='active'`, [tokenHash])
    if (!session || Number(session.account_id) !== parsed.accountId || now >= session.expires_at || session.last_seen_at <= idleCutoff) throw new AdminAuthError(401, 'auth_failed')
    return session
  }
  let session = await read()
  if (session.last_seen_at < touchCutoff) {
    // Recheck validity and age on the update: a concurrent touch must not regress the timestamp, and a revoked session must not be touched.
    const { rows: [touched] } = await client.query<typeof session>(
      `UPDATE vendor_sessions s SET last_seen_at=$2 FROM vendor_accounts a
       WHERE s.token_hash=$1 AND s.account_id=$3 AND a.id=s.account_id AND a.status='active'
         AND s.revoked_at IS NULL AND s.expires_at>$2 AND s.last_seen_at>$4 AND s.last_seen_at<$5
       RETURNING s.account_id, s.expires_at, s.last_seen_at, s.step_up_at`, [tokenHash, now, parsed.accountId, idleCutoff, touchCutoff])
    // A zero-row update may be a newer valid touch or a revocation. Check rather than accepting the old snapshot.
    session = touched ?? await read()
  }
  const stepUpFresh = session.step_up_at !== null && now.getTime() - session.step_up_at.getTime() < STEP_UP_MS
  return { accountId: parsed.accountId, tokenHash, stepUpFresh }
}
export async function markStepUp(client: PoolClient, tokenHash: string, now: Date) {
  const updated = await client.query('UPDATE vendor_sessions SET step_up_at=$2 WHERE token_hash=$1 AND revoked_at IS NULL', [tokenHash, now])
  if (updated.rowCount !== 1) throw new AdminAuthError(401, 'auth_failed')
}
export async function revokeSession(client: PoolClient, tokenHash: string) {
  await client.query('UPDATE vendor_sessions SET revoked_at=now() WHERE token_hash=$1 AND revoked_at IS NULL', [tokenHash])
}
