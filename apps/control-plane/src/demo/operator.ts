import type { Pool, PoolClient } from 'pg'
import type { PlatformDemoAction } from '@liwan/commercial-contracts/platform'
import { runAudited } from '../admin-cli/audit.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { transaction } from '../db.js'
import { platformActorLabel, platformJobActor, platformJobHasCapability, type PlatformAuthority } from '../platform/actors.js'
import { accountCapabilities } from '../admin-auth/grants.js'
import { endSession } from './transitions.js'

type Operator = { reason: string; dryRun?: boolean } & (
  { operator: string; accountId?: number; platformActor?: never } | { platformActor: PlatformAuthority; operator?: never; accountId?: never }
)
type Session = { id: string; expires_at: Date }

/** A platform grant is checked again and pinned until the mutation and its audit row commit together. */
async function authorize(client: PoolClient, who: Operator) {
  if (who.platformActor !== undefined && !await platformJobHasCapability(client, platformJobActor(who.platformActor), 'operations.manage', true)) throw new CommercialHttpError('forbidden', 403)
  if (who.accountId !== undefined && !(await accountCapabilities(client, who.accountId, true))?.includes('vendor.operations.run')) throw new CommercialHttpError('forbidden', 403)
}

function auditWho(who: Operator) {
  return { operator: who.platformActor === undefined ? who.operator : platformActorLabel(who.platformActor), reason: who.reason, dryRun: who.dryRun ?? false }
}

async function sessionForUpdate(client: PoolClient, slug: string): Promise<Session> {
  const session = (await client.query<Session>('SELECT id,expires_at FROM demo_sessions WHERE slug=$1 FOR UPDATE', [slug])).rows[0]
  if (!session) throw new CommercialHttpError('not_found', 404)
  return session
}

/** Move an active expiry, recording only the slug, hours and reason. The worker applies the new expiry to the runtime. */
export async function extendDemo(pool: Pool, who: Operator, input: { slug: string; hours: number; expectedExpiresAt?: string }): Promise<PlatformDemoAction> {
  if (!Number.isInteger(input.hours) || input.hours < 1 || input.hours > 24) throw new CommercialHttpError('invalid', 422, 'hours')
  return runAudited(pool, auditWho(who), { action: 'demo.extended', subject: input.slug, metadata: { hours: input.hours } }, handle => transaction(handle, async client => {
    await authorize(client, who)
    const session = await sessionForUpdate(client, input.slug)
    if (input.expectedExpiresAt !== undefined && session.expires_at.getTime() !== new Date(input.expectedExpiresAt).getTime()) throw new CommercialHttpError('demo_expiry_changed', 409)
    const extended = await client.query<{ expires_at: Date }>(
      `UPDATE demo_sessions SET expires_at=expires_at+make_interval(hours => $2), extended_count=extended_count+1
       WHERE id=$1 AND state='active' AND expires_at > clock_timestamp() RETURNING expires_at`, [session.id, input.hours])
    if (!extended.rows[0]) throw new CommercialHttpError('demo_not_active', 409)
    return { slug: input.slug, outcome: 'extended', expires_at: extended.rows[0].expires_at.toISOString() }
  }))
}

/** End a session now; cleanup is asynchronous. An explicit clear also works after the session ended. */
export async function dropDemo(pool: Pool, who: Operator, input: { slug: string; clearCooldown: boolean }): Promise<PlatformDemoAction> {
  return runAudited(pool, auditWho(who), { action: 'demo.dropped', subject: input.slug }, handle => transaction(handle, async client => {
    await authorize(client, who)
    const session = await sessionForUpdate(client, input.slug)
    let outcome: PlatformDemoAction['outcome'] = 'already_ended'
    if (await endSession(client, session.id, { reason: 'operator', revokeClaim: input.clearCooldown })) outcome = 'dropped'
    else if (input.clearCooldown) {
      const cleared = await client.query('UPDATE demo_claims SET revoked_at=now() WHERE session_id=$1 AND revoked_at IS NULL', [session.id])
      if (cleared.rowCount) outcome = 'cooldown_cleared'
    }
    return { slug: input.slug, outcome, expires_at: session.expires_at.toISOString() }
  }), result => result.outcome !== 'already_ended')
}
