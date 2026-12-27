import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { platformActorIdSchema, platformCapabilitySchema, type PlatformActorGrant, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import { transaction } from '../db.js'
import type { RegistryActor } from '../shared/registry-store.js'

/**
 * Grants are keyed by the Liwan user id alone, and user ids are reused: replacing or restoring the Liwan instance database requires
 * revoking every platform grant first.
 */
const change = z.strictObject({
  user_id: platformActorIdSchema, capability: platformCapabilitySchema,
  by: z.string().trim().min(1).max(200), reason: z.string().trim().min(3).max(1000),
})
export type PlatformActorChange = z.input<typeof change>

const iso = (value: Date | null): string | null => value === null ? null : value.toISOString()
const grantOf = (row: Record<string, any>): PlatformActorGrant => ({
  user_id: Number(row.user_id), capability: row.capability, granted_at: row.granted_at.toISOString(), granted_by: row.granted_by, grant_reason: row.grant_reason,
  revoked_at: iso(row.revoked_at), revoked_by: row.revoked_by, revoke_reason: row.revoke_reason,
})

async function recordChange(client: PoolClient, action: 'platform_actor.granted' | 'platform_actor.revoked', input: z.output<typeof change>): Promise<void> {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), input.by, action, `platform-user:${input.user_id}`, input.reason, JSON.stringify({ capability: input.capability })])
}

/** Gives a Liwan user a capability on the platform API. An active grant is returned as it is: no second row, no second audit event. */
export async function grantPlatformActor(pool: Pool, request: PlatformActorChange): Promise<PlatformActorGrant> {
  const input = change.parse(request)
  return transaction(pool, async client => {
    const inserted = (await client.query(`INSERT INTO platform_actors(id,user_id,capability,granted_by,grant_reason) VALUES($1,$2,$3,$4,$5)
      ON CONFLICT (user_id, capability) WHERE revoked_at IS NULL DO NOTHING RETURNING *`, [randomUUID(), input.user_id, input.capability, input.by, input.reason])).rows[0]
    if (inserted) {
      await recordChange(client, 'platform_actor.granted', input)
      return grantOf(inserted)
    }
    return grantOf((await client.query('SELECT * FROM platform_actors WHERE user_id=$1 AND capability=$2 AND revoked_at IS NULL', [input.user_id, input.capability])).rows[0])
  })
}

/** Ends the active grant of a capability; null when there is none, which is not an error. The row stays as history. */
export async function revokePlatformActor(pool: Pool, request: PlatformActorChange): Promise<PlatformActorGrant | null> {
  const input = change.parse(request)
  return transaction(pool, async client => {
    const revoked = (await client.query(`UPDATE platform_actors SET revoked_at=now(),revoked_by=$3,revoke_reason=$4
      WHERE user_id=$1 AND capability=$2 AND revoked_at IS NULL RETURNING *`, [input.user_id, input.capability, input.by, input.reason])).rows[0]
    if (!revoked) return null
    await recordChange(client, 'platform_actor.revoked', input)
    return grantOf(revoked)
  })
}

/** Every grant, revoked ones included, oldest first; one user's when `user_id` is given. */
export async function listPlatformActors(pool: Pool, filter: { user_id?: number } = {}): Promise<PlatformActorGrant[]> {
  const userId = filter.user_id === undefined ? null : platformActorIdSchema.parse(filter.user_id)
  const rows = (await pool.query('SELECT * FROM platform_actors WHERE $1::bigint IS NULL OR user_id=$1 ORDER BY user_id, capability, granted_at', [userId])).rows
  return rows.map(grantOf)
}

/**
 * Whether the user holds the capability now. A user never granted and a user whose grant was revoked give the same answer.
 * `lock` pins the grant until commit: a revocation waits for the transaction, and one that came first makes the answer false.
 */
export async function actorHasCapability(db: Pool | PoolClient, userId: number, capability: PlatformCapability, lock = false): Promise<boolean> {
  return (await db.query(`SELECT 1 FROM platform_actors WHERE user_id=$1 AND capability=$2 AND revoked_at IS NULL${lock ? ' FOR SHARE' : ''}`, [userId, capability])).rowCount === 1
}

const JOB_ISSUER = 'platform'
/**
 * The actor a Liwan user is on a shared job: on a recovery or abandonment request (`requireJobRequestAuthority`) and on an on-demand
 * workspace backup (`requireCaptureGrant`). No other gate accepts it.
 */
export const platformJobActor = (userId: number): RegistryActor => ({ issuer: JOB_ISSUER, actorUid: userId })
/** No vendor, enrollment or host actor carries this issuer: theirs end in a suffix of their own or are `operator`. */
export const isPlatformJobActor = (actor: RegistryActor): boolean => actor.issuer === JOB_ISSUER
