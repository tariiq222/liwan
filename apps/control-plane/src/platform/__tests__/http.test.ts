import { identityOf, call, config, freshUser, issuer, key, signed, withdrawPath, withForeignActorHeader } from './helpers.js'
import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { describe, expect, it, vi } from 'vitest'
import { platformConfig } from '../config.js'
import { platformHttp } from '../http.js'

const customer = randomUUID()
const path = withdrawPath(customer)
const reason = { reason: 'The customer asked us to stop' }

/** A pool with no database behind it: nonces are claimed in memory, grants come from a set, and every statement is recorded. */
function fakePool(grants: string[] = []) {
  const sql: string[] = []
  const nonces = new Set<string>()
  const audits: unknown[][] = []
  const query = vi.fn(async (text: string, values: unknown[] = []) => {
    sql.push(text)
    if (text.includes('service_nonces')) return { rowCount: nonces.size === nonces.add(`${values[0]}:${values[1]}`).size ? 0 : 1, rows: [] }
    if (text.includes('FROM platform_actors')) { const held = grants.includes(`${values[2]}:${values[3]}`); return { rowCount: held ? 1 : 0, rows: held ? [{ id: identityOf(Number(values[2])).subject, issuer: values[0], subject: values[1], user_id: values[2], capability: values[3] }] : [] } }
    if (text.includes('INSERT INTO platform_audit_events')) { audits.push(values); return { rowCount: 1, rows: [] } }
    throw new Error(`unexpected SQL: ${text}`)
  })
  return { pool: { query } as unknown as Pool, sql, audits }
}
const touchedActorsOrAudit = (sql: string[]) => sql.filter(text => /platform_actors|platform_audit_events/.test(text))

describe('platform routing before any signature', () => {
  it('leaves other paths to the rest of the server', async () => {
    const { pool, sql } = fakePool()
    expect(await platformHttp(pool, config, { ...signed({ path, actor: 7 }), pathname: '/v1/customer/subscription' })).toBeNull()
    expect(await platformHttp(pool, undefined, { ...signed({ path, actor: 7 }), pathname: '/v1/platformer' })).toBeNull()
    expect(sql).toEqual([])
  })

  it('leaves the vendor ai-provider family to the vendor router, with or without platform config, and nothing else of that name', async () => {
    const { pool, sql } = fakePool()
    for (const pathname of ['/v1/platform/ai-provider', '/v1/platform/ai-provider/presets']) {
      expect(await platformHttp(pool, config, { ...signed({ path, actor: 7 }), pathname }), pathname).toBeNull()
      expect(await platformHttp(pool, undefined, { ...signed({ path, actor: 7 }), pathname }), pathname).toBeNull()
    }
    expect(sql).toEqual([])
    const lookalike = { ...signed({ path, actor: 7 }), pathname: '/v1/platform/ai-provider-x' }
    expect(await platformHttp(pool, undefined, lookalike)).toEqual({ status: 404, data: { code: 'not_found', message: 'Endpoint not found' } })
    expect((await platformHttp(pool, config, lookalike))?.status).toBe(404)
  })

  it('answers 404 to every platform path when the API is off, like any unknown route', async () => {
    const { pool, sql } = fakePool()
    const off = await platformHttp(pool, undefined, signed({ path, actor: 7 }))
    expect(off).toEqual({ status: 404, data: { code: 'not_found', message: 'Endpoint not found' } })
    expect(await platformHttp(pool, undefined, { ...signed({ path, actor: 7 }), pathname: '/v1/platform' })).toEqual(off)
    expect(sql).toEqual([])
  })

  it('answers 404 to an unknown route or a method other than POST, signed or not', async () => {
    const { pool, sql } = fakePool(['7:workspaces.deletion.withdraw'])
    expect((await call(pool, signed({ path: '/v1/platform/unknown', actor: 7 })))?.status).toBe(404)
    expect((await call(pool, signed({ path, actor: 7, method: 'GET' })))?.status).toBe(404)
    expect((await call(pool, { ...signed({ path, actor: 7 }), pathname: '/v1/platform' }))?.status).toBe(404)
    expect(sql).toEqual([])
  })

  it('answers 404 to an address outside the allowlist before it looks at the signature', async () => {
    const restricted = platformConfig({ PLATFORM_SERVICE_ISSUER: 'liwan-instance-test', PLATFORM_SERVICE_KEY: key, PLATFORM_API_ALLOWED_ADDRESSES: '10.0.0.0/24' })!
    const { pool, sql } = fakePool()
    const outside = await platformHttp(pool, restricted, signed({ path, actor: 7, remoteAddress: '203.0.113.9' }))
    expect(outside).toEqual({ status: 404, data: { code: 'not_found', message: 'Endpoint not found' } })
    expect(await platformHttp(pool, restricted, { ...signed({ path, actor: 7 }), headers: {}, remoteAddress: '203.0.113.9' })).toEqual(outside)
    expect((await platformHttp(pool, restricted, { ...signed({ path, actor: 7 }), headers: {} }))?.status).toBe(401)
    expect(sql).toEqual([])
  })
})

describe('platform authentication', () => {
  const now = Math.floor(Date.now() / 1000)
  const bad: [string, () => ReturnType<typeof signed>][] = [
    ['a body changed after signing', () => ({ ...signed({ path, actor: 7, input: reason }), raw: JSON.stringify({ actor_user_id: 7, input: { reason: 'Another reason entirely' } }) })],
    ['another key', () => signed({ path, actor: 7, input: reason, key: 'another-key-'.repeat(4) })],
    ['another issuer', () => signed({ path, actor: 7, input: reason, issuer: 'someone-else' })],
    ['a stale timestamp', () => signed({ path, actor: 7, input: reason, timestamp: now - 31 })],
    ['an actor header that is not the actor in the body', () => withForeignActorHeader({ path, actor: 7, input: reason }, 8)],
    ['no signature headers', () => ({ ...signed({ path, actor: 7, input: reason }), headers: {} })],
    ['a body that is not an envelope', () => ({ ...signed({ path, actor: 7, input: reason }), raw: 'not json' })],
  ]

  it.each(bad)('answers 401 to %s without reading actors or writing an audit row', async (_name, make) => {
    const { pool, sql, audits } = fakePool(['7:workspaces.deletion.withdraw'])
    const answer = await call(pool, make())
    expect(answer).toEqual({ status: 401, data: { code: 'unauthorized', message: 'Unauthorized' } })
    expect(touchedActorsOrAudit(sql)).toEqual([])
    expect(audits).toEqual([])
  })

  it('answers a granted actor and an unknown actor with the same bytes when the signature is bad', async () => {
    const { pool } = fakePool(['7:workspaces.deletion.withdraw'])
    const granted = await call(pool, signed({ path, actor: 7, input: reason, key: 'another-key-'.repeat(4) }))
    const unknown = await call(pool, signed({ path, actor: 9, input: reason, key: 'another-key-'.repeat(4) }))
    expect(JSON.stringify(granted)).toBe(JSON.stringify(unknown))
  })

  it('answers the same body sent twice with 401 the second time and reads no actor for it', async () => {
    const { pool, sql } = fakePool(['7:workspaces.deletion.withdraw'])
    const request = signed({ path, actor: 7, input: { reason: 'x' } })
    expect((await call(pool, request))?.status).toBe(422)
    sql.length = 0
    expect(await call(pool, request)).toEqual({ status: 401, data: { code: 'unauthorized', message: 'Unauthorized' } })
    expect(touchedActorsOrAudit(sql)).toEqual([])
  })
})

describe('platform authorization', () => {
  it('refuses an actor who was never granted with 403 and one audit row', async () => {
    const actor = freshUser()
    const { pool, audits } = fakePool()
    expect(await call(pool, signed({ path, actor, input: reason }))).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
    expect(audits).toEqual([[expect.any(String), actor, 'workspaces.deletion.withdraw', 'POST', 'workspaces.deletion.withdraw', customer, 'refused', 403, 'forbidden', issuer, identityOf(actor).subject, null]])
  })

  it('refuses an actor granted only another capability', async () => {
    const actor = freshUser()
    const { pool, audits } = fakePool([`${actor}:audit.read`])
    expect((await call(pool, signed({ path, actor, input: reason })))?.status).toBe(403)
    expect(audits).toHaveLength(1)
  })

  it('refuses invalid input from a granted actor with 422 and an audit row, before it looks for the customer', async () => {
    const actor = freshUser()
    const { pool, sql, audits } = fakePool([`${actor}:workspaces.deletion.withdraw`])
    for (const input of [{}, { reason: 'x' }, { reason: 'a valid reason', extra: 1 }]) {
      expect((await call(pool, signed({ path, actor, input })))?.status).toBe(422)
    }
    expect(audits.map(row => row.slice(6, 9))).toEqual(Array(3).fill(['refused', 422, 'invalid']))
    expect(sql.some(text => text.includes('FROM customers'))).toBe(false)
  })

  it('answers 403 before 404: an ungranted actor learns nothing about a customer id', async () => {
    const { pool } = fakePool()
    const unknownCustomer = await call(pool, signed({ path: withdrawPath('not-a-uuid'), actor: freshUser(), input: reason }))
    expect(unknownCustomer?.status).toBe(403)
  })

  it('records the call as authorized before the route runs, then answers 503 with a failed row when the route fails, logging no error text', async () => {
    const actor = freshUser()
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { pool, audits } = fakePool([`${actor}:workspaces.deletion.withdraw`])
    const failing = { query: vi.fn(async (text: string, values?: unknown[]) => {
      if (text.includes('FROM customers')) throw new Error('database is down')
      return pool.query(text, values)
    }) } as unknown as Pool
    expect(await call(failing, signed({ path, actor, input: reason }))).toEqual({ status: 503, data: { code: 'service_unavailable', message: 'Control service is unavailable' } })
    expect(audits.map(row => row.slice(6, 9))).toEqual([['authorized', null, null], ['failed', 503, 'service_unavailable']])
    expect(log.mock.calls.flat().join(' ')).not.toMatch(/database is down/)
    log.mockRestore()
  })

  it('never runs the route when its authorized row cannot be written, and answers 503', async () => {
    const actor = freshUser()
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { pool, sql } = fakePool([`${actor}:workspaces.deletion.withdraw`])
    const failing = { query: vi.fn(async (text: string, values?: unknown[]) => {
      if (text.includes('INSERT INTO platform_audit_events')) throw new Error('audit is down')
      return pool.query(text, values)
    }) } as unknown as Pool
    expect(await call(failing, signed({ path, actor, input: reason }))).toEqual({ status: 503, data: { code: 'service_unavailable', message: 'Control service is unavailable' } })
    expect(sql.some(text => text.includes('FROM customers'))).toBe(false)
    expect(log.mock.calls.flat().join(' ')).not.toMatch(/audit is down/)
    log.mockRestore()
  })

  it('keeps the answer of the route when only the outcome row cannot be written', async () => {
    const actor = freshUser()
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { pool } = fakePool([`${actor}:workspaces.deletion.withdraw`])
    const failing = { query: vi.fn(async (text: string, values?: unknown[]) => {
      if (text.includes('FROM customers')) throw new Error('database is down')
      if (text.includes('INSERT INTO platform_audit_events') && values?.[6] !== 'authorized') throw new Error('audit is down')
      return pool.query(text, values)
    }) } as unknown as Pool
    expect((await call(failing, signed({ path, actor, input: reason })))?.status).toBe(503)
    expect(log.mock.calls.filter(args => args[0] === '[control-plane] platform audit row not written')).toHaveLength(1)
    log.mockRestore()
  })

  it('keeps a refusal when its audit row cannot be written', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { pool } = fakePool()
    const failing = { query: vi.fn(async (text: string, values?: unknown[]) => {
      if (text.includes('INSERT INTO platform_audit_events')) throw new Error('audit is down')
      return pool.query(text, values)
    }) } as unknown as Pool
    expect((await call(failing, signed({ path, actor: freshUser(), input: reason })))?.status).toBe(403)
    log.mockRestore()
  })
})
