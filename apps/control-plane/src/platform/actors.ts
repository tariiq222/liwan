import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { platformActorIdSchema, platformActorSubjectSchema, platformIssuerSchema, platformCapabilitySchema, type PlatformActorGrant, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import { transaction } from '../db.js'
import type { RegistryActor } from '../shared/registry-store.js'

export const platformIdentitySchema = z.strictObject({ issuer: platformIssuerSchema, subject: platformActorSubjectSchema, user_id: platformActorIdSchema })
export type PlatformIdentity = z.infer<typeof platformIdentitySchema>
export type PlatformAuthority = PlatformIdentity & { grant_id: string; capability: PlatformCapability }
const operatorChange = z.strictObject({ by: z.string().trim().min(1).max(200), reason: z.string().trim().min(3).max(1000) })
const change = platformIdentitySchema.extend({ capability: platformCapabilitySchema, ...operatorChange.shape })
export type PlatformActorChange = z.input<typeof change>
const iso = (value: Date | null): string | null => value === null ? null : value.toISOString()
const grantOf = (row: Record<string, any>): PlatformActorGrant => ({
  grant_id: row.id, issuer: row.issuer, subject: row.subject,
  user_id: Number(row.user_id), capability: row.capability, granted_at: row.granted_at.toISOString(), granted_by: row.granted_by, grant_reason: row.grant_reason,
  revoked_at: iso(row.revoked_at), revoked_by: row.revoked_by, revoke_reason: row.revoke_reason,
})
const authorityOf = (row: Record<string, any>): PlatformAuthority => ({ grant_id: row.id, issuer: row.issuer, subject: row.subject, user_id: Number(row.user_id), capability: row.capability })

/** Serialize all grant writers with replacement revocation, including grants not yet visible to another transaction. */
const lockGrantChanges = (client: PoolClient) => client.query("SELECT pg_advisory_xact_lock(hashtextextended('platform-grant-changes',0))")

/** A permanent account subject cannot acquire different numeric metadata on another capability or a later grant. */
export async function assertPlatformAccountMetadata(db: Pool | PoolClient, identity: PlatformIdentity): Promise<void> {
  const mismatched = await db.query('SELECT 1 FROM platform_actors WHERE issuer=$1 AND subject=$2 AND user_id<>$3 LIMIT 1', [identity.issuer, identity.subject, identity.user_id])
  if (mismatched.rowCount) throw new Error('platform_actor_account_mismatch')
}

async function recordChange(client: PoolClient, action: 'platform_actor.granted' | 'platform_actor.revoked', row: Record<string, any>, operator: z.infer<typeof operatorChange>): Promise<void> {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), operator.by, action, `platform-grant:${row.id}`, operator.reason, JSON.stringify({ grant_id: row.id, issuer: row.issuer, subject: row.subject, user_id: Number(row.user_id), capability: row.capability })])
}

/** Idempotent only within the same permanent identity and numeric account metadata. Regrant creates a new immutable grant. */
export async function grantPlatformActor(pool: Pool, request: PlatformActorChange): Promise<PlatformActorGrant> {
  const input = change.parse(request)
  return transaction(pool, async client => {
    await lockGrantChanges(client)
    await assertPlatformAccountMetadata(client, input)
    const inserted = (await client.query(`INSERT INTO platform_actors(id,issuer,subject,user_id,capability,granted_by,grant_reason) VALUES($1,$2,$3,$4,$5,$6,$7)
      ON CONFLICT (issuer,subject,capability) WHERE revoked_at IS NULL DO NOTHING RETURNING *`, [randomUUID(), input.issuer, input.subject, input.user_id, input.capability, input.by, input.reason])).rows[0]
    if (inserted) { await recordChange(client, 'platform_actor.granted', inserted, input); return grantOf(inserted) }
    const existing = (await client.query('SELECT * FROM platform_actors WHERE issuer=$1 AND subject=$2 AND capability=$3 AND revoked_at IS NULL', [input.issuer, input.subject, input.capability])).rows[0]
    if (!existing || Number(existing.user_id) !== input.user_id) throw new Error('platform_actor_account_mismatch')
    return grantOf(existing)
  })
}

export async function revokePlatformActor(pool: Pool, request: PlatformActorChange): Promise<PlatformActorGrant | null> {
  const input = change.parse(request)
  return transaction(pool, async client => {
    await lockGrantChanges(client)
    const row = (await client.query(`UPDATE platform_actors SET revoked_at=clock_timestamp(),revoked_by=$5,revoke_reason=$6
      WHERE issuer=$1 AND subject=$2 AND user_id=$3 AND capability=$4 AND revoked_at IS NULL RETURNING *`, [input.issuer, input.subject, input.user_id, input.capability, input.by, input.reason])).rows[0]
    if (!row) return null
    await recordChange(client, 'platform_actor.revoked', row, input)
    return grantOf(row)
  })
}

/** Replacement is global: end every active platform grant atomically, with one event per row and a receipt. */
export async function revokeAllPlatformActors(pool: Pool, request: z.input<typeof operatorChange>): Promise<number> {
  const input = operatorChange.parse(request)
  return transaction(pool, async client => {
    await lockGrantChanges(client)
    const { rows } = await client.query('UPDATE platform_actors SET revoked_at=clock_timestamp(),revoked_by=$1,revoke_reason=$2 WHERE revoked_at IS NULL RETURNING *', [input.by, input.reason])
    for (const row of rows) await recordChange(client, 'platform_actor.revoked', row, input)
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), input.by, 'platform_actor.all_revoked', 'platform-grants', input.reason, { count: rows.length }])
    return rows.length
  })
}

/** History includes unresolved pre-subject grants, which are always revoked. Numeric filtering is display-only. */
export async function listPlatformActors(pool: Pool, filter: { user_id?: number } = {}): Promise<PlatformActorGrant[]> {
  const userId = filter.user_id === undefined ? null : platformActorIdSchema.parse(filter.user_id)
  return (await pool.query('SELECT * FROM platform_actors WHERE $1::bigint IS NULL OR user_id=$1 ORDER BY user_id,capability,granted_at', [userId])).rows.map(grantOf)
}

export async function resolvePlatformActor(db: Pool | PoolClient, request: PlatformIdentity, capability: PlatformCapability, lock = false): Promise<PlatformAuthority | null> {
  const parsed = platformIdentitySchema.safeParse(request)
  if (!parsed.success) return null
  const identity = parsed.data
  const row = (await db.query(`SELECT id,issuer,subject,user_id,capability FROM platform_actors WHERE issuer=$1 AND subject=$2 AND user_id=$3 AND capability=$4 AND revoked_at IS NULL${lock ? ' FOR SHARE' : ''}`, [identity.issuer, identity.subject, identity.user_id, capability])).rows[0]
  return row ? authorityOf(row) : null
}
export async function actorHasCapability(db: Pool | PoolClient, identity: PlatformIdentity, capability: PlatformCapability, lock = false): Promise<boolean> {
  return (await resolvePlatformActor(db, identity, capability, lock)) !== null
}

const JOB_PREFIX = 'platform:'
/** An opaque reference to the original immutable grant; user id is checked metadata, never a grant selector. */
export const platformActorLabel = (grant: Pick<PlatformActorGrant, 'grant_id'>): string => `${JOB_PREFIX}${grant.grant_id}`
export const platformJobActor = (grant: Pick<PlatformActorGrant, 'grant_id' | 'user_id'>): RegistryActor => ({ issuer: platformActorLabel(grant), actorUid: grant.user_id })
/** Recognise malformed/old platform actors too so they fail at the dedicated gate, never another authority path. */
export const isPlatformJobActor = (actor: RegistryActor): boolean => actor.issuer === 'platform' || actor.issuer.startsWith(JOB_PREFIX)
export async function platformJobHasCapability(db: Pool | PoolClient, actor: RegistryActor, capability: PlatformCapability, lock = false): Promise<boolean> {
  const grantId = actor.issuer.startsWith(JOB_PREFIX) ? actor.issuer.slice(JOB_PREFIX.length) : ''
  if (!platformActorSubjectSchema.safeParse(grantId).success || !platformActorIdSchema.safeParse(actor.actorUid).success) return false
  const row = (await db.query(`SELECT 1 FROM platform_actors WHERE id=$1 AND user_id=$2 AND capability=$3 AND issuer IS NOT NULL AND subject IS NOT NULL AND revoked_at IS NULL${lock ? ' FOR SHARE' : ''}`, [grantId, actor.actorUid, capability])).rowCount
  return row === 1
}
