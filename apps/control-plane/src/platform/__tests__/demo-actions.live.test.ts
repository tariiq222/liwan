import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { activeSession, receivedRequest, resetDemo, url } from '../../demo/__tests__/support-surface.js'
import { actorLabelFor, call, identityOf, signed } from './helpers.js'
import { grantPlatformActor, revokePlatformActor } from '../actors.js'
import { askAs, auditRows, grantedActor } from '../read/__tests__/workspace-fixtures.js'

const reason = 'Operator verified the request'
const missing = 'demo-000000000000'

describe.skipIf(!url)('platform demo actions on scratch PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool) })
  afterAll(async () => { await resetDemo(pool); await pool.end() })
  const demo = async () => activeSession(pool, await receivedRequest(pool, 'operator@company.example.com'))
  const session = async (slug: string) => (await pool.query('SELECT state,expires_at,extended_count,dropped_at FROM demo_sessions WHERE slug=$1', [slug])).rows[0]!
  const path = (slug: string, action: 'extend' | 'drop') => `/v1/platform/demos/${slug}/${action}`
  const extend = async (slug: string) => ({ hours: 2, expected_expires_at: (await session(slug)).expires_at.toISOString(), reason })
  const drop = (slug: string, clear_cooldown = false) => ({ confirm_slug: slug, clear_cooldown, reason })
  const audit = async (slug: string) => (await pool.query('SELECT actor,action,subject,reason,metadata FROM audit_events WHERE subject=$1 ORDER BY created_at', [slug])).rows

  it('separates write permission from read permission, with no mutation', async () => {
    const one = await demo(), actor = await grantedActor(pool, 'workspaces.read')
    for (const [action, input] of [['extend', await extend(one.slug)], ['drop', drop(one.slug)]] as const) {
      expect(await askAs(pool, actor, path(one.slug, action), input)).toMatchObject({ status: 403, data: { code: 'forbidden' } })
    }
    expect(await session(one.slug)).toMatchObject({ state: 'active', extended_count: 0 })
    expect(await audit(one.slug)).toEqual([])
    expect((await auditRows(pool, actor)).map(row => [row.capability, row.result])).toEqual([['operations.manage', 'refused'], ['operations.manage', 'refused']])
  })

  it('refuses malformed slugs before recording untrusted path text', async () => {
    const actor = await grantedActor(pool, 'operations.manage')
    const inputs = { extend: { hours: 1, expected_expires_at: new Date().toISOString(), reason }, drop: drop(missing) }
    for (const action of ['extend', 'drop'] as const) expect(await askAs(pool, actor, path('private-visitor-marker', action), inputs[action])).toMatchObject({ status: 404 })
    expect(await auditRows(pool, actor)).toEqual([])
  })

  it('extends once under concurrent calls with the same observed expiry, auditing only the winner', async () => {
    const one = await demo(), actor = await grantedActor(pool, 'operations.manage')
    const before = await session(one.slug), input = await extend(one.slug)
    const answers = await Promise.all([askAs(pool, actor, path(one.slug, 'extend'), input), askAs(pool, actor, path(one.slug, 'extend'), input)])
    expect(answers.map(answer => answer.status).sort()).toEqual([200, 409])
    const after = await session(one.slug)
    expect(after.extended_count).toBe(before.extended_count + 1)
    expect(after.expires_at.getTime() - before.expires_at.getTime()).toBe(2 * 3_600_000)
    expect(answers.find(answer => answer.status === 200)!.data).toEqual({ slug: one.slug, outcome: 'extended', expires_at: after.expires_at.toISOString() })
    expect(await audit(one.slug)).toEqual([{ actor: await actorLabelFor(pool, actor, 'operations.manage'), action: 'demo.extended', subject: one.slug, reason, metadata: { hours: 2 } }])
  })

  it('refuses a signed replay without a second extension', async () => {
    const one = await demo(), actor = await grantedActor(pool, 'operations.manage')
    const request = signed({ actor, path: path(one.slug, 'extend'), input: await extend(one.slug) })
    expect(await call(pool, request)).toMatchObject({ status: 200 })
    expect(await call(pool, request)).toMatchObject({ status: 401 })
    expect((await session(one.slug)).extended_count).toBe(1)
  })

  it('requires bounded integer hours, an expected expiry and a reason', async () => {
    const one = await demo(), actor = await grantedActor(pool, 'operations.manage'), input = await extend(one.slug)
    for (const hours of [0, 25, 1.5]) expect(await askAs(pool, actor, path(one.slug, 'extend'), { ...input, hours })).toMatchObject({ status: 422 })
    for (const field of ['reason', 'expected_expires_at']) {
      const bad = { ...input } as Record<string, unknown>; delete bad[field]
      expect(await askAs(pool, actor, path(one.slug, 'extend'), bad)).toMatchObject({ status: 422 })
    }
    expect((await session(one.slug)).extended_count).toBe(0)
  })

  it('returns 404 for missing sessions and 409 for expired or ended sessions', async () => {
    const actor = await grantedActor(pool, 'operations.manage')
    expect(await askAs(pool, actor, path(missing, 'extend'), { hours: 1, expected_expires_at: new Date().toISOString(), reason })).toMatchObject({ status: 404 })
    expect(await askAs(pool, actor, path(missing, 'drop'), drop(missing))).toMatchObject({ status: 404 })
    const one = await demo()
    await pool.query("UPDATE demo_sessions SET created_at=now()-interval '25 hours',expires_at=now()-interval '1 second' WHERE slug=$1", [one.slug])
    expect(await askAs(pool, actor, path(one.slug, 'extend'), await extend(one.slug))).toMatchObject({ status: 409 })
    await askAs(pool, actor, path(one.slug, 'drop'), drop(one.slug))
    expect(await askAs(pool, actor, path(one.slug, 'extend'), await extend(one.slug))).toMatchObject({ status: 409 })
    expect((await session(one.slug)).extended_count).toBe(0)
  })

  it('queues cleanup, keeps cooldown by default, and clears it only with explicit matching confirmation', async () => {
    const one = await demo(), actor = await grantedActor(pool, 'operations.manage')
    const claims = async () => (await pool.query('SELECT count(*)::int AS n FROM demo_claims WHERE session_id=$1 AND revoked_at IS NULL', [one.id])).rows[0]!.n
    expect(await askAs(pool, actor, path(one.slug, 'drop'), drop(missing, true))).toMatchObject({ status: 422, data: { code: 'confirmation_mismatch', field: 'confirm_slug' } })
    expect(await claims()).toBe(1)
    const { clear_cooldown: _clear, ...input } = drop(one.slug)
    expect(await askAs(pool, actor, path(one.slug, 'drop'), input)).toMatchObject({ status: 200, data: { slug: one.slug, outcome: 'dropped' } })
    expect(await session(one.slug)).toMatchObject({ state: 'dropping', dropped_at: null })
    expect(await claims()).toBe(1)
    expect(await askAs(pool, actor, path(one.slug, 'drop'), drop(one.slug))).toMatchObject({ status: 200, data: { outcome: 'already_ended' } })
    expect(await askAs(pool, actor, path(one.slug, 'drop'), drop(one.slug, true))).toMatchObject({ status: 200, data: { outcome: 'cooldown_cleared' } })
    expect(await claims()).toBe(0)
    expect(await audit(one.slug)).toHaveLength(2)
  })

  it.each((['extend', 'drop'] as const).flatMap(action => (['revoked', 'regranted', 'replacement_issuer', 'reused_user_id'] as const).map(fault => ({ action, fault }))))('refuses $action after $fault between admission and mutation', async ({ action, fault }) => {
    const one = await demo(), actor = await grantedActor(pool, 'operations.manage')
    const identity = identityOf(actor), change = { capability: 'operations.manage' as const, by: 'test', reason: 'Revoked in flight' }
    let changed = false
    const late = new Proxy(pool, { get(target, property) {
      if (property === 'query') return async (text: string, values?: unknown[]) => {
        const result = await target.query(text, values)
        if (!changed && text.includes('INSERT INTO platform_audit_events')) {
          changed = true
          await revokePlatformActor(target, { ...identity, ...change })
          if (fault !== 'revoked') await grantPlatformActor(target, { ...identity, ...change,
            ...(fault === 'replacement_issuer' ? { issuer: 'replacement-instance-test' } : {}),
            ...(fault === 'reused_user_id' ? { subject: randomUUID() } : {}) })
        }
        return result
      }
      const value = Reflect.get(target, property)
      return typeof value === 'function' ? value.bind(target) : value
    } })
    const input = action === 'extend' ? await extend(one.slug) : drop(one.slug)
    expect(await askAs(late, actor, path(one.slug, action), input)).toMatchObject({ status: 403 })
    expect(await session(one.slug)).toMatchObject({ state: 'active', extended_count: 0 })
    expect(await audit(one.slug)).toEqual([])
    expect((await auditRows(pool, actor)).map(row => row.result)).toEqual(['authorized', 'refused'])
  })
})
