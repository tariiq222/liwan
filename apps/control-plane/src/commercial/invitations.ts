import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { disabledRouteRefusal, onSharedRuntime } from '../entitlements/source.js'
import { foundedStageOf } from '../shared/onboarding.js'
import { CommercialHttpError } from './lifecycle.js'
import { enqueueOutbox, claimOutbox, deferOutbox, failOutbox, releaseOutbox, type OutboxRow } from './outbox.js'
import { isTenantHost, type ReturnOrigin } from './return-origin.js'
import { buildInvitationUrl, createInvitationToken, hashToken, invitationContent, invitationExpiry } from './invitation-tokens.js'
import { isLocalCapture, type MailAdapter } from './mail-adapter.js'
import { sendMail } from './mail-layout.js'

export const INVITATION_KIND = 'invitation.send'
/** How long a new invitation link works, for the first issue and the vendor's resend. */
export const DEFAULT_INVITATION_TTL_SECONDS = 72 * 3600
export const MIN_PASSWORD_LENGTH = 12
/** Same maxima as the internal effect protocol, enforced before the token is consumed. */
export const MAX_PASSWORD_LENGTH = 256
export const MAX_TOKEN_LENGTH = 200
/** An invitation that cannot be issued or sent is retried with the outbox backoff (1, 2, 4, 8 minutes); the fifth failure is final and shows as `failed`. */
export const INVITATION_MAX_ATTEMPTS = 5

const failureText = (error: unknown, fallback: string) => error instanceof Error ? error.message.slice(0, 200) : fallback
const lastAttempt = (row: Pick<OutboxRow, 'attempts'>) => row.attempts + 1 >= INVITATION_MAX_ATTEMPTS

/** Backs a failed invitation row off for another try, or fails it for good on its last allowed attempt. Returns true when it failed for good. */
export async function settleFailedInvitationOutbox(pool: Pool, row: Pick<OutboxRow, 'id' | 'attempts'>, error: unknown, fallback: string): Promise<boolean> {
  if (lastAttempt(row)) { await failOutbox(pool, row.id, failureText(error, fallback)); return true }
  await deferOutbox(pool, row.id, failureText(error, fallback))
  return false
}

/** Closes an invitation outbox row and removes the raw token from its payload. */
const DONE_WITHOUT_TOKEN = `status='done', processed_at=now(), payload = payload - 'token'`
const RECORD_DELIVERY_ATTEMPTS = 3

/** One statement records the delivery on the invitation and closes its outbox row, so the two cannot disagree.
 *  Retried in place, because the mail has already gone out and sending again would deliver it twice;
 *  only if every attempt fails does the row stay leased and get claimed again. */
async function recordDelivery(pool: Pool, outboxId: string, invitationId: string, delivery: { status: string; provider_message_id: string }) {
  for (let attempt = 1; ; attempt++) {
    try {
      await pool.query(
        `WITH delivered AS (UPDATE admin_invitations SET delivery_status=$3, sent_at=now(), message_id=$4 WHERE id=$2)
         UPDATE commercial_outbox SET ${DONE_WITHOUT_TOKEN} WHERE id=$1 AND status='pending'`,
        [outboxId, invitationId, delivery.status, delivery.provider_message_id])
      return
    } catch (e) { if (attempt >= RECORD_DELIVERY_ATTEMPTS) throw e }
  }
}

/** Sets the tenant admin's own Odoo password. Without a configured adapter the default refuses,
 *  so acceptance never fakes success. */
export type SetPassword = (input: { tenant_id: string; admin_login: string; password: string; token: string }) => Promise<number | void>
export const unimplementedSetPassword: SetPassword = async () => { throw new InvitationError('password_setter_unavailable') }

export class InvitationError extends Error { constructor(public code: string) { super(code) } }

/** Who asked for an invitation and why; recorded in the audit log in the same transaction as the invitation. */
export type InvitationAudit = { actor: string; reason: string; metadata: Record<string, unknown> }

type InvitationRequest = { customer_id: string; tenant_id: string; admin_login: string; ttl_seconds: number; audit?: InvitationAudit }

/** One lock per tenant serializes every issue, so the vendor's resend and the first issue cannot interleave and a count
 *  read under the lock is still true when the insert commits. Held to commit. */
const lockTenantInvitations = (c: PoolClient, tenant_id: string) => c.query(`SELECT pg_advisory_xact_lock(hashtextextended('invitation:' || $1::text, 0))`, [tenant_id])

/** Runs `work` in one transaction that holds the tenant's invitation lock. */
export async function withTenantInvitationLock<T>(pool: Pool, tenant_id: string, work: (c: PoolClient) => Promise<T>): Promise<T> {
  const c = await pool.connect()
  try {
    await c.query('BEGIN')
    await lockTenantInvitations(c, tenant_id)
    const result = await work(c)
    await c.query('COMMIT')
    return result
  } catch (e) { await c.query('ROLLBACK').catch(() => {}); throw e } finally { c.release() }
}

/** Inside the caller's transaction (which holds the tenant lock): revokes the earlier links and records the new one.
 *  Rows are never returned with token material; the raw token only leaves via the outbox payload→email. */
async function insertInvitation(c: PoolClient, i: InvitationRequest) {
  // An accepted invitation never issues another to the same address: the link would set the manager's password again.
  if ((await c.query('SELECT 1 FROM admin_invitations WHERE tenant_id=$1 AND admin_login=$2 AND consumed_at IS NOT NULL LIMIT 1', [i.tenant_id, i.admin_login])).rowCount) throw new InvitationError('accepted')
  const { token, token_hash } = createInvitationToken()
  const expires = invitationExpiry(i.ttl_seconds)
  await c.query(`UPDATE admin_invitations SET revoked_at=now() WHERE tenant_id=$1 AND admin_login=$2 AND consumed_at IS NULL AND revoked_at IS NULL`, [i.tenant_id, i.admin_login])
  const id = randomUUID()
  await c.query(`INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,delivery_status) VALUES($1,$2,$3,$4,$5,$6,'queued')`,
    [id, i.customer_id, i.tenant_id, i.admin_login, token_hash, expires])
  // The token is sent through the outbox; only its hash is stored on the invitation.
  const queued = await enqueueOutbox(c, { kind: INVITATION_KIND, aggregate_id: id, dedupe_key: id, payload: { invitation_id: id, token } })
  if (i.audit) {
    await c.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), i.audit.actor, 'invitation.reissued', id, i.audit.reason,
        JSON.stringify({ ...i.audit.metadata, tenant_id: i.tenant_id, customer_id: i.customer_id, expires_at: expires.toISOString() })])
  }
  // Same transaction, so this is what the commit will leave: the row itself and the delivery it queued. A caller never
  // answers for an invitation it cannot read back, whatever the write looked like.
  const recorded = (await c.query(`SELECT EXISTS(SELECT 1 FROM admin_invitations WHERE id=$1::uuid) AS recorded,
    EXISTS(SELECT 1 FROM commercial_outbox WHERE kind=$2 AND aggregate_id=$1::text) AS queued`, [id, INVITATION_KIND])).rows[0] as { recorded: boolean; queued: boolean }
  if (!recorded.recorded || !(queued && recorded.queued)) throw new InvitationError('not_recorded')
  return { id, expires_at: expires }
}

/** The customer's address on record, read on the connection that holds the tenant lock: a change of address (`changeAdminLogin`) holds the
 *  same lock, so an invitation issued to this address is never one to the address a change has just replaced. */
const addressUnderLock = async (c: PoolClient, customer_id: string): Promise<string | null> =>
  (await c.query('SELECT admin_login FROM customers WHERE id=$1', [customer_id])).rows[0]?.admin_login ?? null

/** Refuses a workspace whose manager is not this control plane's to invite or to re-address: one hosted elsewhere, one with a route here that no
 *  onboarding provisioned (`tenant-adopt`), because the password setter reads the manager from the active onboarding, and one whose route is off.
 *  A write passes `lock`: the tenant's row then stays locked to the commit, so a hand-over (`tenant-hosting`) either landed and is seen here, or waits. */
export async function assertManagerReachable(c: Pick<PoolClient, 'query'>, tenantId: string, lock = false): Promise<void> {
  const tenant = (await c.query(`SELECT t.hosting_model,
      EXISTS (SELECT 1 FROM shared_registry_bindings b WHERE b.control_tenant_id=t.id)
        AND NOT EXISTS (SELECT 1 FROM shared_onboardings o WHERE o.control_tenant_id=t.id AND o.stage='active') AS not_onboarded
    FROM tenants t WHERE t.id=$1${lock ? ' FOR SHARE OF t' : ''}`, [tenantId])).rows[0]
  if (!onSharedRuntime(tenant.hosting_model)) throw new CommercialHttpError('tenant_hosted_elsewhere', 409)
  if (tenant.not_onboarded) throw new CommercialHttpError('not_ready', 409)
  const refusal = await disabledRouteRefusal(c, tenantId)
  if (refusal) throw new CommercialHttpError(refusal, 409)
}

/** Issues a new invitation to the customer's address on record, under the tenant lock. `assertIssuable` refuses in the same transaction, before anything is written. */
export const issueInvitation = (pool: Pool, i: Omit<InvitationRequest, 'admin_login'>, assertIssuable?: (c: PoolClient) => Promise<void>) => withTenantInvitationLock(pool, i.tenant_id, async c => {
  await assertIssuable?.(c)
  const admin_login = await addressUnderLock(c, i.customer_id)
  if (!admin_login) throw new InvitationError('no_address')
  return insertInvitation(c, { ...i, admin_login })
})

/** Readiness rule: call only once the subscription's first fulfillment is applied.
 *  Answers with the id of the invitation row that is now in the database. A subscription that cannot yet name its
 *  workspace, its applied revision or its manager refuses `not_ready`, so the caller reports it and retries instead of
 *  closing the work as done with no invitation behind it; an invitation that is already there is answered as it is,
 *  because a resend is the vendor's explicit action. Both answers are read under the tenant's issue lock. */
export async function onSubscriptionActivated(pool: Pool, subscription_id: string, opts: { ttl_seconds?: number } = {}): Promise<string> {
  const r = await pool.query(
    `SELECT s.customer_id, s.tenant_id, s.applied_revision_id, c.admin_login FROM subscriptions s JOIN customers c ON c.id=s.customer_id WHERE s.id=$1`, [subscription_id])
  const s = r.rows[0]
  if (!s || !s.tenant_id || !s.applied_revision_id || !s.admin_login) throw new InvitationError('not_ready')
  return withTenantInvitationLock(pool, s.tenant_id, async c => {
    const admin_login = await addressUnderLock(c, s.customer_id)
    if (!admin_login) throw new InvitationError('not_ready')
    const existing = await c.query(`SELECT id FROM admin_invitations WHERE tenant_id=$1 AND admin_login=$2 ORDER BY created_at DESC LIMIT 1`, [s.tenant_id, admin_login])
    if (existing.rowCount) return existing.rows[0].id as string
    return (await insertInvitation(c, { customer_id: s.customer_id, tenant_id: s.tenant_id, admin_login, ttl_seconds: opts.ttl_seconds ?? DEFAULT_INVITATION_TTL_SECONDS })).id
  })
}

/** The same rule for a workspace a Liwan subscription founded, which has no subscription here: ready once it is active and its first release is
 *  applied. The person invited is the administrator the onboarding froze and the workspace was built with, whatever the source says since.
 *  A workspace is founded once, so any invitation it already has is answered as it is. */
export async function onFoundedWorkspaceDelivered(pool: Pool, tenant_id: string): Promise<string> {
  return withTenantInvitationLock(pool, tenant_id, async c => {
    const founded = (await c.query(`SELECT c.id AS customer_id, o.admin_login FROM shared_onboardings o JOIN customers c ON c.tenant_id=o.control_tenant_id
      JOIN entitlement_state e ON e.control_tenant_id=o.control_tenant_id WHERE o.control_tenant_id=$1 AND e.applied_release_id IS NOT NULL`, [tenant_id])).rows[0]
    if (!founded?.admin_login || await foundedStageOf(c, tenant_id) !== 'active') throw new InvitationError('not_ready')
    const existing = await c.query('SELECT id FROM admin_invitations WHERE tenant_id=$1 ORDER BY created_at DESC LIMIT 1', [tenant_id])
    if (existing.rowCount) return existing.rows[0].id as string
    return (await insertInvitation(c, { customer_id: founded.customer_id, tenant_id, admin_login: founded.admin_login, ttl_seconds: DEFAULT_INVITATION_TTL_SECONDS })).id
  })
}

/** `signal` is the worker shutdown: the message in flight finishes, every other claimed row gives its lease back untouched.
 *  `failed` counts invitations that failed for good; a failed attempt with retries left is only logged. */
export async function sendInvitationOutbox(pool: Pool, o: { mail: MailAdapter; returnOrigin: ReturnOrigin; smtpHost?: string; limit?: number; signal?: AbortSignal; log?: (message: string, error?: unknown) => void }) {
  let sent = 0, failed = 0
  for (const row of await claimOutbox(pool, [INVITATION_KIND], o.limit ?? 20)) {
    if (o.signal?.aborted) { await releaseOutbox(pool, row.id); continue }
    const { invitation_id, token } = row.payload as { invitation_id: string; token?: string }
    let delivery: { status: string; provider_message_id: string }
    try {
      const q = await pool.query(
        `SELECT i.admin_login, i.customer_id, c.name FROM admin_invitations i JOIN customers c ON c.id=i.customer_id
         WHERE i.id=$1 AND i.consumed_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()`, [invitation_id])
      if (!q.rows[0] || !token) { await pool.query(`UPDATE commercial_outbox SET ${DONE_WITHOUT_TOKEN} WHERE id=$1 AND status='pending'`, [row.id]); continue } // superseded/expired: nothing to send
      const origin = await o.returnOrigin(q.rows[0].customer_id)
      const content = invitationContent({ companyName: q.rows[0].name, url: buildInvitationUrl(origin, token), origin, tenantHost: isTenantHost(o.returnOrigin, origin) })
      const message_id = `${invitation_id}@liwan`
      const res = await sendMail(o.mail, { to: q.rows[0].admin_login, message_id, content })
      delivery = { status: o.smtpHost && isLocalCapture(o.smtpHost) ? 'local_capture' : 'sent', provider_message_id: res.provider_message_id }
    } catch (e) {
      // The raw token stays in the outbox payload while retries remain (it is what the next attempt mails); the final failure scrubs it.
      o.log?.(`invitation ${invitation_id} send failed (attempt ${row.attempts + 1} of ${INVITATION_MAX_ATTEMPTS})`, e)
      if (lastAttempt(row)) {
        await pool.query(`UPDATE admin_invitations SET delivery_status='failed' WHERE id=$1`, [invitation_id])
        await pool.query(`UPDATE commercial_outbox SET payload = payload - 'token' WHERE id=$1`, [row.id])
      }
      if (await settleFailedInvitationOutbox(pool, row, e, 'send_failed')) failed++
      continue
    }
    // The mail is out: a recording failure must never count as a failed send or mark a delivered mail `failed`.
    try { await recordDelivery(pool, row.id, invitation_id, delivery); sent++ }
    catch (e) { o.log?.(`invitation ${invitation_id} was sent but its delivery could not be recorded`, e) }
  }
  return { sent, failed }
}

export type AcceptedInvitation = { tenant_id: string; admin_login: string }

/** Read-only: true only when acceptInvitation's consume condition would match (unconsumed, not revoked, not expired, of this workspace).
 *  Unusable tokens (unknown, malformed, expired, used, revoked, of another workspace) all answer false with no oracle. */
export async function isInvitationUsable(pool: Pool, token: unknown, tenantId: string): Promise<boolean> {
  if (typeof token !== 'string' || token.length < 20 || token.length > MAX_TOKEN_LENGTH) return false
  const r = await pool.query(
    'SELECT 1 FROM admin_invitations WHERE token_hash=$1 AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at > now() AND tenant_id=$2', [hashToken(token), tenantId])
  return r.rowCount === 1
}

/** Consumes the invitation for the workspace `tenant_id` names: a valid token bound to another workspace is the same
 *  generic `invalid` as a wrong or expired token, so the answer never distinguishes the two. */
export async function acceptInvitation(pool: Pool, a: { token: string; password: string; tenant_id: string; setPassword?: SetPassword }): Promise<AcceptedInvitation> {
  if (typeof a.token !== 'string' || a.token.length < 20 || typeof a.password !== 'string' || a.password.length < MIN_PASSWORD_LENGTH || a.token.length > MAX_TOKEN_LENGTH) throw new InvitationError('invalid')
  if (a.password.length > MAX_PASSWORD_LENGTH) throw new InvitationError('password_policy')
  const c = await pool.connect()
  try {
    await c.query('BEGIN')
    // A concurrent accept of the same token holds the row while its setter runs; do not queue behind it indefinitely.
    await c.query("SET LOCAL lock_timeout = '5s'")
    const r = await c.query<{ tenant_id: string; admin_login: string }>(
      `UPDATE admin_invitations SET consumed_at=now() WHERE token_hash=$1 AND tenant_id=$2 AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at > now()
       RETURNING tenant_id, admin_login`, [hashToken(a.token), a.tenant_id])
    const row = r.rows[0]
    if (!row) { await c.query('ROLLBACK'); throw new InvitationError('invalid') }
    // Failure here rolls back the consume, so the invitation stays usable; the password is never stored.
    await (a.setPassword ?? unimplementedSetPassword)({ tenant_id: row.tenant_id, admin_login: row.admin_login, password: a.password, token: a.token })
    await c.query('COMMIT')
    return { tenant_id: row.tenant_id, admin_login: row.admin_login }
  } catch (e) {
    await c.query('ROLLBACK').catch(() => {})
    if ((e as { code?: string }).code === '55P03') throw new InvitationError('busy')
    throw e
  } finally { c.release() }
}
