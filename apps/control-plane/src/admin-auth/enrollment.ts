import type { PoolClient } from 'pg'
import type { Keyring } from '../shared/keyring.js'
import { hashToken, newRecoveryCodes, newToken, open, totpBoxAad } from './crypto.js'
import { checkTotp } from './totp.js'
import { hashPassword, passwordAcceptable } from './passwords.js'
import { actorName, AdminAuthError, audit, lockOwners, normalizeEmail, requireActingOwner, setRoles } from './accounts.js'
import type { VendorRole } from '@liwan/commercial-contracts'

const DAY = 24 * 3600_000

export async function inviteAccount(client: PoolClient, actor: { id: number } | 'operator', input: { email: string; displayName: string; roles: VendorRole[]; reason: string }, now: Date) {
  const email = normalizeEmail(input.email)
  const name = String(input.displayName ?? '').trim()
  if (!name || name.length > 120) throw new AdminAuthError(422, 'invalid')
  const inserted = await client.query('INSERT INTO vendor_accounts(email,display_name) VALUES($1,$2) ON CONFLICT (email) DO NOTHING RETURNING id', [email, name])
  if (!inserted.rowCount) throw new AdminAuthError(409, 'conflict')
  const accountId = Number(inserted.rows[0].id)
  await setRoles(client, actor, accountId, input.roles, input.reason)
  const token = newToken(); const expiresAt = new Date(now.getTime() + DAY)
  await client.query("INSERT INTO vendor_invitations(token_hash,account_id,purpose,created_by,expires_at,created_at) VALUES($1,$2,'enroll',$3,$4,$5)", [hashToken(token), accountId, actorName(actor), expiresAt, now])
  await audit(client, actorName(actor), 'account.invited', `account:${accountId}`, input.reason)
  return { accountId, token, expiresAt }
}

/**
 * A reset takes effect now, not when the new passkey arrives: the account goes back to `enrolling`, so no
 * sign-in works, and every credential, challenge and session of the old enrolment is removed. The reset
 * token then finishes the enrolment once (completeEnrollment consumes it); a second wipe needs a new reset.
 */
export async function issueReset(client: PoolClient, actor: { id: number } | 'operator', accountId: number, reason: string, now: Date) {
  // The last active owner cannot reset itself: it would leave no owner able to sign in. The operator CLI
  // (`admin reset-account`) is the recovery path for a lost owner. Owner lock first, then the account (the usual order).
  if (actor !== 'operator' && Number(actor.id) === Number(accountId)) {
    const owners = await lockOwners(client)
    if (owners.includes(Number(accountId)) && owners.length <= 1) throw new AdminAuthError(409, 'last_owner')
  }
  const account = await client.query('SELECT status FROM vendor_accounts WHERE id=$1 FOR UPDATE', [accountId])
  if (!account.rowCount) throw new AdminAuthError(404, 'not_found')
  if (account.rows[0].status === 'disabled') throw new AdminAuthError(422, 'invalid')
  const invitation = await restartEnrollment(client, actor, accountId, now)
  await audit(client, actorName(actor), 'account.reset_issued', `account:${accountId}`, reason)
  return invitation
}

/**
 * A disabled account comes back as an account that has never signed in: `enrolling` with no password, passkey, authenticator or recovery
 * code, no session and no old invitation, so nothing from before it was disabled works again. The person signs in by finishing the
 * enrolment with the link this returns, the same path as a reset. Only an owner may enable, and the account counts as an owner again
 * only once that enrolment is finished (`lockOwners` counts active accounts).
 */
export async function enableAccount(client: PoolClient, actor: { id: number } | 'operator', accountId: number, reason: string, now: Date) {
  requireActingOwner(actor, await lockOwners(client))
  const account = await client.query('SELECT status FROM vendor_accounts WHERE id=$1 FOR UPDATE', [accountId])
  if (!account.rowCount) throw new AdminAuthError(404, 'not_found')
  if (account.rows[0].status !== 'disabled') throw new AdminAuthError(422, 'invalid')
  const invitation = await restartEnrollment(client, actor, accountId, now)
  await audit(client, actorName(actor), 'account.enabled', `account:${accountId}`, reason)
  return invitation
}

/** Wipes every credential, challenge, session and open invitation of the account, puts it in `enrolling` and issues the one reset link that finishes the enrolment. */
async function restartEnrollment(client: PoolClient, actor: { id: number } | 'operator', accountId: number, now: Date) {
  await client.query("UPDATE vendor_accounts SET status='enrolling', password_hash=NULL, disabled_at=NULL WHERE id=$1", [accountId])
  for (const table of ['vendor_passkeys', 'vendor_totp', 'vendor_recovery_codes', 'vendor_auth_challenges']) await client.query(`DELETE FROM ${table} WHERE account_id=$1`, [accountId])
  await client.query('UPDATE vendor_invitations SET consumed_at=$2 WHERE account_id=$1 AND consumed_at IS NULL', [accountId, now])
  await client.query('UPDATE vendor_sessions SET revoked_at=$2 WHERE account_id=$1 AND revoked_at IS NULL', [accountId, now])
  const token = newToken(); const expiresAt = new Date(now.getTime() + DAY)
  await client.query("INSERT INTO vendor_invitations(token_hash,account_id,purpose,created_by,expires_at,created_at) VALUES($1,$2,'reset',$3,$4,$5)", [hashToken(token), accountId, actorName(actor), expiresAt, now])
  return { token, expiresAt }
}

export async function openInvitation(client: PoolClient, token: string, now: Date) {
  const tokenHash = hashToken(String(token ?? ''))
  // Account first, then invitation: the order every other writer (disable, reset) uses.
  const owner = await client.query('SELECT account_id FROM vendor_invitations WHERE token_hash=$1', [tokenHash])
  if (!owner.rowCount) throw new AdminAuthError(401, 'auth_failed')
  await client.query('SELECT 1 FROM vendor_accounts WHERE id=$1 FOR UPDATE', [owner.rows[0].account_id])
  const row = await client.query('SELECT i.account_id, i.purpose, i.expires_at, i.consumed_at, a.email, a.status FROM vendor_invitations i JOIN vendor_accounts a ON a.id=i.account_id WHERE i.token_hash=$1 FOR UPDATE OF i', [tokenHash])
  const inv = row.rows[0]
  if (!inv || inv.consumed_at || inv.status === 'disabled' || new Date(inv.expires_at) <= now) throw new AdminAuthError(401, 'auth_failed')
  return { accountId: Number(inv.account_id), purpose: inv.purpose as 'enroll' | 'reset', email: inv.email as string }
}

export async function completeEnrollment(client: PoolClient, token: string, input: { password: string; totpCode: string; totpSecretBox: Buffer; passkeyRegistered: boolean }, keyring: Keyring, now: Date) {
  const inv = await openInvitation(client, token, now)
  if (!input.passkeyRegistered || !passwordAcceptable(input.password)) throw new AdminAuthError(422, 'invalid')
  let secret: Buffer
  try { secret = open(keyring, input.totpSecretBox, totpBoxAad(inv.accountId)) } catch { throw new AdminAuthError(422, 'invalid') }
  const step = checkTotp(secret, String(input.totpCode ?? ''), now.getTime(), 0)
  if (step === null) throw new AdminAuthError(422, 'invalid')
  const activated = await client.query("UPDATE vendor_accounts SET status='active', password_hash=$2 WHERE id=$1 AND status='enrolling' RETURNING id", [inv.accountId, await hashPassword(input.password)])
  if (!activated.rowCount) throw new AdminAuthError(401, 'auth_failed')
  await client.query('INSERT INTO vendor_totp(account_id,secret_box,last_step,confirmed_at) VALUES($1,$2,$3,$4) ON CONFLICT (account_id) DO UPDATE SET secret_box=EXCLUDED.secret_box,last_step=EXCLUDED.last_step,confirmed_at=EXCLUDED.confirmed_at', [inv.accountId, input.totpSecretBox, step, now])
  await client.query('DELETE FROM vendor_recovery_codes WHERE account_id=$1', [inv.accountId])
  const recoveryCodes = newRecoveryCodes()
  for (const code of recoveryCodes) await client.query('INSERT INTO vendor_recovery_codes(account_id,code_hash) VALUES($1,$2)', [inv.accountId, hashToken(code)])
  await client.query('UPDATE vendor_invitations SET consumed_at=$2 WHERE token_hash=$1', [hashToken(token), now])
  await audit(client, `account:${inv.accountId}`, inv.purpose === 'reset' ? 'account.reset_completed' : 'account.enrolled', `account:${inv.accountId}`, inv.purpose)
  return { accountId: inv.accountId, recoveryCodes }
}
