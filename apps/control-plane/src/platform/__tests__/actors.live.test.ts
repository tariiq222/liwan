import { identityOf, freshUser } from './helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { PLATFORM_CAPABILITIES } from '@liwan/commercial-contracts/platform'
import { migrate } from '../../db.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { actorHasCapability, grantPlatformActor, listPlatformActors, revokePlatformActor } from '../actors.js'
import { recordPlatformCall } from '../audit.js'

describe.skipIf(!url)('platform actors (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  const grant = (user_id: number, capability: 'audit.read' | 'workspaces.read' = 'audit.read') => grantPlatformActor(pool, { ...identityOf(user_id), capability, by: 'cli:owner', reason: 'Support rota' })
  const revoke = (user_id: number, capability: 'audit.read' | 'workspaces.read' = 'audit.read') => revokePlatformActor(pool, { ...identityOf(user_id), capability, by: 'cli:owner', reason: 'Left the rota' })
  const rows = async (user: number) => (await pool.query('SELECT * FROM platform_actors WHERE user_id=$1 ORDER BY granted_at', [user])).rows
  const audits = async (user: number, action: string) => (await pool.query("SELECT actor,reason,metadata FROM audit_events WHERE metadata->>'user_id'=$1 AND action=$2", [String(user), action])).rows

  it('grants once: a second grant returns the active one, adds no row and writes no second audit event', async () => {
    const user = freshUser()
    const first = await grant(user)
    expect(first).toMatchObject({ user_id: user, capability: 'audit.read', granted_by: 'cli:owner', grant_reason: 'Support rota', revoked_at: null })
    expect(await grant(user)).toEqual(first)
    expect(await rows(user)).toHaveLength(1)
    expect(await audits(user, 'platform_actor.granted')).toEqual([{ actor: 'cli:owner', reason: 'Support rota', metadata: { grant_id: expect.any(String), issuer: identityOf(user).issuer, subject: identityOf(user).subject, user_id: user, capability: 'audit.read' } }])
    expect(await actorHasCapability(pool, identityOf(user), 'audit.read')).toBe(true)
    expect(await actorHasCapability(pool, identityOf(user), 'workspaces.read')).toBe(false)
  })

  it('revokes the active grant, keeps the row, audits it, and answers null when nothing is active', async () => {
    const user = freshUser()
    expect(await revoke(user)).toBeNull()
    await grant(user)
    const revoked = await revoke(user)
    expect(revoked).toMatchObject({ user_id: user, revoked_by: 'cli:owner', revoke_reason: 'Left the rota' })
    expect(revoked!.revoked_at).toEqual(expect.any(String))
    expect(await actorHasCapability(pool, identityOf(user), 'audit.read')).toBe(false)
    expect(await revoke(user)).toBeNull()
    expect(await audits(user, 'platform_actor.revoked')).toEqual([{ actor: 'cli:owner', reason: 'Left the rota', metadata: { grant_id: expect.any(String), issuer: identityOf(user).issuer, subject: identityOf(user).subject, user_id: user, capability: 'audit.read' } }])
  })

  it('grants again after a revoke as a new row and lists both', async () => {
    const user = freshUser()
    await grant(user)
    await revoke(user)
    await grant(user)
    await grant(user, 'workspaces.read')
    expect(await rows(user)).toHaveLength(3)
    expect((await listPlatformActors(pool, { user_id: user })).map(g => [g.capability, g.revoked_at !== null])).toEqual([['audit.read', true], ['audit.read', false], ['workspaces.read', false]])
    expect((await listPlatformActors(pool)).length).toBeGreaterThanOrEqual(3)
  })

  it('refuses an unknown capability, a short reason, a missing actor and a bad user id', async () => {
    const user = freshUser()
    await expect(grantPlatformActor(pool, { ...identityOf(user), capability: 'everything' as never, by: 'cli:owner', reason: 'Support rota' })).rejects.toThrow()
    await expect(grantPlatformActor(pool, { ...identityOf(user), capability: 'audit.read', by: 'cli:owner', reason: 'no' })).rejects.toThrow()
    await expect(grantPlatformActor(pool, { ...identityOf(user), capability: 'audit.read', by: ' ', reason: 'Support rota' })).rejects.toThrow()
    await expect(grantPlatformActor(pool, { ...identityOf(0), capability: 'audit.read', by: 'cli:owner', reason: 'Support rota' })).rejects.toThrow()
    await expect(revokePlatformActor(pool, { ...identityOf(user), capability: 'audit.read', by: 'x'.repeat(201), reason: 'Left the rota' })).rejects.toThrow()
    expect(await rows(user)).toEqual([])
  })

  it('requires an explicit support-entry grant even when the actor holds every other platform capability', async () => {
    const user = freshUser()
    for (const capability of PLATFORM_CAPABILITIES) {
      if (capability !== 'workspaces.support.enter') await grantPlatformActor(pool, { ...identityOf(user), capability, by: 'cli:owner', reason: 'Platform management assignment' })
    }
    expect(await actorHasCapability(pool, identityOf(user), 'workspaces.support.enter')).toBe(false)
    const support = await grantPlatformActor(pool, { ...identityOf(user), capability: 'workspaces.support.enter', by: 'cli:owner', reason: 'Assigned support visit' })
    expect(await actorHasCapability(pool, identityOf(user), 'workspaces.support.enter')).toBe(true)
    if (!support.issuer || !support.subject) throw Error('support grant fixture requires its exact actor identity')
    await recordPlatformCall(pool, { issuer: support.issuer, actor_subject: support.subject, grant_id: support.grant_id, actor_user_id: user, capability: 'workspaces.support.enter', method: 'POST', route: 'workspaces.support.enter', target: 'workspace-123', result: 'authorized', status: null, code: null })
    expect((await pool.query('SELECT capability,target,grant_id FROM platform_audit_events WHERE actor_user_id=$1', [user])).rows).toEqual([
      { capability: 'workspaces.support.enter', target: 'workspace-123', grant_id: support.grant_id },
    ])
    await revokePlatformActor(pool, { ...identityOf(user), capability: 'workspaces.support.enter', by: 'cli:owner', reason: 'Visit no longer assigned' })
    expect(await actorHasCapability(pool, identityOf(user), 'workspaces.support.enter')).toBe(false)
    expect(await actorHasCapability(pool, identityOf(user), 'workspaces.read')).toBe(true)
    const next = await grantPlatformActor(pool, { ...identityOf(user), capability: 'workspaces.support.enter', by: 'cli:owner', reason: 'New support assignment' })
    expect(next.grant_id).not.toBe(support.grant_id)
  })

  it('lets the database allow only the one revoke transition', async () => {
    const user = freshUser()
    await grant(user)
    await expect(pool.query('UPDATE platform_actors SET user_id=user_id+1 WHERE user_id=$1', [user])).rejects.toThrow('platform_actors_immutable')
    await expect(pool.query("UPDATE platform_actors SET capability='workspaces.read' WHERE user_id=$1", [user])).rejects.toThrow('platform_actors_immutable')
    await expect(pool.query('DELETE FROM platform_actors WHERE user_id=$1', [user])).rejects.toThrow('platform_actors_immutable')
    await revoke(user)
    await expect(pool.query("UPDATE platform_actors SET revoked_by='someone-else' WHERE user_id=$1", [user])).rejects.toThrow('platform_actors_immutable')
    await expect(pool.query("UPDATE platform_actors SET revoked_at=now(),revoked_by='x',revoke_reason='again' WHERE user_id=$1", [user])).rejects.toThrow('platform_actors_immutable')
    await expect(pool.query('DELETE FROM platform_actors WHERE user_id=$1', [user])).rejects.toThrow('platform_actors_immutable')
    expect(await rows(user)).toHaveLength(1)
  })

  it('refuses half a revoke and a second active grant', async () => {
    const user = freshUser()
    await grant(user)
    await expect(pool.query("UPDATE platform_actors SET revoked_at=now() WHERE user_id=$1", [user])).rejects.toThrow()
    await expect(pool.query("INSERT INTO platform_actors(id,user_id,capability,granted_by,grant_reason) VALUES($1,$2,'audit.read','x','duplicate')", [randomUUID(), user])).rejects.toThrow()
  })

  it('the database allows exactly the contract\'s capabilities, in the grants and in the audit rows', async () => {
    const user = freshUser()
    const store = {
      platform_actors: (capability: string) => pool.query("INSERT INTO platform_actors(id,user_id,capability,granted_by,grant_reason,issuer,subject) VALUES($1,$2,$3,'x','Allowed names','liwan-instance-test',$4)", [randomUUID(), user, capability, identityOf(user).subject]),
      platform_audit_events: (capability: string) => pool.query("INSERT INTO platform_audit_events(id,actor_user_id,capability,method,route,result) VALUES($1,$2,$3,'POST','names','authorized')", [randomUUID(), user, capability]),
    }
    expect(PLATFORM_CAPABILITIES).toEqual(expect.arrayContaining(['workspaces.admin_contact.manage', 'workspaces.support.enter', 'backups.start']))
    for (const [table, insert] of Object.entries(store)) {
      for (const capability of PLATFORM_CAPABILITIES) expect((await insert(capability)).rowCount, `${table} ${capability}`).toBe(1)
      for (const unknown of ['everything', 'workspaces.admin_contact', 'workspaces.admin_contact.read', 'backups.restore']) await expect(insert(unknown), `${table} ${unknown}`).rejects.toMatchObject({ code: '23514', constraint: `${table}_capability_check` })
    }
  })

  it('keeps the per-call audit rows as history: no update, no delete, only known results and capabilities', async () => {
    const user = freshUser()
    await recordPlatformCall(pool, { issuer: identityOf(user).issuer, actor_subject: identityOf(user).subject, grant_id: null, actor_user_id: user, capability: 'audit.read', method: 'POST', route: 'audit.read', target: null, result: 'refused', status: 403, code: 'forbidden' })
    await expect(pool.query("UPDATE platform_audit_events SET status=200 WHERE actor_user_id=$1", [user])).rejects.toThrow('platform_audit_events_immutable')
    await expect(pool.query('DELETE FROM platform_audit_events WHERE actor_user_id=$1', [user])).rejects.toThrow('platform_audit_events_immutable')
    await expect(recordPlatformCall(pool, { issuer: identityOf(user).issuer, actor_subject: identityOf(user).subject, grant_id: null, actor_user_id: user, capability: 'audit.read', method: 'POST', route: 'audit.read', target: null, result: 'maybe' as never, status: 200, code: null })).rejects.toThrow()
    await expect(recordPlatformCall(pool, { issuer: identityOf(user).issuer, actor_subject: identityOf(user).subject, grant_id: null, actor_user_id: user, capability: 'everything' as never, method: 'POST', route: 'audit.read', target: null, result: 'succeeded', status: 200, code: null })).rejects.toThrow()
    expect((await pool.query('SELECT count(*)::int AS n FROM platform_audit_events WHERE actor_user_id=$1', [user])).rows[0].n).toBe(1)
  })
})
