import { Readable } from 'node:stream'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { migrate } from '../../db.js'
import { createApp } from '../../http.js'
import { activeSession, receivedRequest, resetDemo, url } from './support-surface.js'
import { replaceRoles, vendorSession } from '../../__tests__/helpers/vendor-session.js'

const reason = 'Staff confirmed repeated abusive uploads'
const key = 'synthetic-vendor-demo-key-'.repeat(3)
const config = { installationId: 'vendor-demo-live', key, inventoryPath: '/unused', stateDir: '/unused', repositoryRoot: '/unused', python: 'python3' }

describe.skipIf(!url)('staff emergency demo stop on scratch PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool) })
  afterAll(async () => { await resetDemo(pool); await pool.end() })
  const demo = async () => activeSession(pool, await receivedRequest(pool, 'staff-demo@company.example.test'))
  const session = async (slug: string) => (await pool.query('SELECT state,dropped_at FROM demo_sessions WHERE slug=$1', [slug])).rows[0]
  const claims = async (id: string) => (await pool.query('SELECT count(*)::int AS n FROM demo_claims WHERE session_id=$1 AND revoked_at IS NULL AND cooldown_until > now()', [id])).rows[0]!.n
  const audit = async (slug: string) => (await pool.query('SELECT actor,action,subject,reason,metadata FROM audit_events WHERE subject=$1 ORDER BY created_at', [slug])).rows
  async function call(db: Pool, staff: Awaited<ReturnType<typeof vendorSession>>, slug: string, extra: Record<string, unknown> = {}) {
    const path = `/v1/demos/${slug}/drop`, raw = JSON.stringify({ confirm_slug: slug, reason, ...extra })
    const request = Object.assign(Readable.from([raw]), { method: 'POST', url: path, headers: staff.headers('POST', path, raw), socket: { remoteAddress: '127.0.0.1' } })
    const server = createApp(db, config)
    return new Promise<{ status: number; body: any }>(resolve => {
      let status: number
      server.emit('request', request, { writeHead(value: number) { status = value }, end(body?: string) { resolve({ status, body: body ? JSON.parse(body) : null }) } })
    })
  }
  it('ends under the vendor operations grant, keeps cooldown and audits the actual numeric account once', async () => {
    const one = await demo(), staff = await vendorSession(pool, config.installationId, ['operations'], { key })
    expect(await call(pool, staff, one.slug)).toMatchObject({ status: 200, body: { slug: one.slug, outcome: 'dropped' } })
    expect(await session(one.slug)).toEqual({ state: 'dropping', dropped_at: null })
    expect(await claims(one.id)).toBe(1)
    expect(await audit(one.slug)).toEqual([{ actor: `account:${staff.accountId}`, action: 'demo.dropped', subject: one.slug, reason, metadata: {} }])
    expect(await call(pool, staff, one.slug)).toMatchObject({ status: 200, body: { outcome: 'already_ended' } })
    expect(await audit(one.slug)).toHaveLength(1)
    expect(await claims(one.id)).toBe(1)
  })
  it('refuses a removed grant between signed-session authorization and mutation with no state or audit change', async () => {
    const one = await demo(), staff = await vendorSession(pool, config.installationId, ['operations'], { key })
    let connections = 0
    const late = new Proxy(pool, { get(target, property) {
      if (property === 'connect') return async () => {
        if (++connections === 2) await replaceRoles(pool, staff.accountId, ['support'])
        return target.connect()
      }
      const value = Reflect.get(target, property)
      return typeof value === 'function' ? value.bind(target) : value
    } })
    expect(await call(late, staff, one.slug)).toMatchObject({ status: 403, body: { code: 'forbidden' } })
    expect(await session(one.slug)).toEqual({ state: 'active', dropped_at: null })
    expect(await audit(one.slug)).toEqual([])
    expect(await claims(one.id)).toBe(1)
  })
  it('keeps a valid demo and cooldown when step-up or typed confirmation is refused', async () => {
    const one = await demo(), staff = await vendorSession(pool, config.installationId, ['operations'], { key, stepUp: false })
    expect(await call(pool, staff, one.slug)).toMatchObject({ status: 403, body: { code: 'step_up_required' } })
    const fresh = await vendorSession(pool, config.installationId, ['owner'], { key })
    for (const extra of [{ confirm_slug: 'demo-aaaaaaaaaaaa' }, { clear_cooldown: true }, { operator: 'account:1' }]) expect((await call(pool, fresh, one.slug, extra)).status).toBe(422)
    expect(await session(one.slug)).toEqual({ state: 'active', dropped_at: null })
    expect(await audit(one.slug)).toEqual([])
    expect(await claims(one.id)).toBe(1)
  })
  it('rolls back the real state change when its audit cannot be recorded', async () => {
    const one = await demo(), staff = await vendorSession(pool, config.installationId, ['operations'], { key })
    const failedAudit = new Proxy(pool, { get(target, property) {
      if (property === 'connect') return async () => {
        const client = await target.connect(), query = client.query, release = client.release
        client.query = ((text: unknown, ...args: unknown[]) => {
          if (typeof text === 'string' && text.startsWith('INSERT INTO audit_events')) throw new Error('synthetic_audit_failure')
          return Reflect.apply(query, client, [text, ...args])
        }) as PoolClient['query']
        client.release = error => { client.query = query; client.release = release; release.call(client, error) }
        return client
      }
      const value = Reflect.get(target, property)
      return typeof value === 'function' ? value.bind(target) : value
    } })
    expect(await call(failedAudit, staff, one.slug)).toMatchObject({ status: 503 })
    expect(await session(one.slug)).toEqual({ state: 'active', dropped_at: null })
    expect(await audit(one.slug)).toEqual([])
    expect(await claims(one.id)).toBe(1)
  })
})
