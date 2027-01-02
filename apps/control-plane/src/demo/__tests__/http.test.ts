import type { AddressInfo } from 'node:net'
import type { Pool } from 'pg'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEMO_ACTIONS, type DemoAction } from '@liwan/commercial-contracts'
import { createApp } from '../../http.js'
import { demoHandler, isDemoEndpoint } from '../http.js'
import { domainSuffix, fakeCrm, fakeMail, service, settings, signed } from './support-surface.js'

// Everything a route decides before it reads a demo: the signature, the nonce, the order of its checks and its fixed answers. The fake
// database knows the nonce table and records every other statement.

function fakePool(activeDemo: boolean | 'already' = false) {
  const nonces = new Set<string>()
  const statements: string[] = []
  const query = async (text: string, values: unknown[] = []) => {
    if (/^(BEGIN|COMMIT|ROLLBACK)/.test(text)) return { rows: [], rowCount: 0 }
    if (text.includes('INSERT INTO service_nonces')) {
      const fresh = !nonces.has(String(values[1]))
      nonces.add(String(values[1]))
      return { rows: [], rowCount: fresh ? 1 : 0 }
    }
    statements.push(text)
    if (activeDemo && text.includes('SELECT s.request_id FROM demo_sessions s JOIN demo_requests r')) return { rows: [{ request_id: '00000000-0000-4000-8000-000000000002' }], rowCount: 1 }
    if (activeDemo && text.includes('count(*)::int AS quotes')) return { rows: [{ quotes: activeDemo === 'already' ? 1 : 0, requested: activeDemo === 'already' }], rowCount: 1 }
    return { rows: [], rowCount: 0 }
  }
  return { statements, pool: { query, connect: async () => ({ query, release: () => {} }) } as unknown as Pool }
}

const secret = 'A'.repeat(43)
const uuid = '00000000-0000-4000-8000-000000000001'
const tenant = 'demo_0123456789ab'
const bodies: Record<DemoAction, object> = {
  start: { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', mobile: '+966500000001', turnstile_token: 'good' },
  resend: { challenge_id: uuid, channel: 'email' }, verify: { challenge_id: uuid, channel: 'email', code: '123456' }, status: { session_id: uuid, status_secret: secret },
  redeem: { token: secret }, quote: { company: 'New Co', activity: 'Retail', contact: 'registered' },
}
const tenantOf = (action: DemoAction) => action === 'redeem' || action === 'quote' ? tenant : undefined

describe('demo routes', () => {
  let db: ReturnType<typeof fakePool>, checked: number
  beforeEach(() => { db = fakePool(); checked = 0 })

  const handler = () => demoHandler(db.pool, {
    service, settings, domainSuffix: () => domainSuffix, crm: fakeCrm().client, mail: fakeMail().adapter,
    humanCheck: async () => { checked++; return false }, overLimit: () => false, bucket: address => address })
  const call = (h: ReturnType<typeof handler>, action: DemoAction, request = signed(action, bodies[action], { tenant: tenantOf(action) })) =>
    h(`/v1/customer/demo/${action}`, 'POST', request.raw, request.headers)

  it('owns six paths and answers POST alone', async () => {
    for (const action of DEMO_ACTIONS) expect(isDemoEndpoint(`/v1/customer/demo/${action}`)).toBe(true)
    expect(isDemoEndpoint('/v1/customer/demo/other')).toBe(false)
    expect(await handler()('/v1/customer/demo/start', 'GET', '', {})).toMatchObject({ status: 404, data: { code: 'not_found' } })
  })

  it('takes a signature for its own route, address, tenant and issuer only, once', async () => {
    const h = handler()
    for (const action of DEMO_ACTIONS) {
      const good = () => signed(action, bodies[action], { tenant: tenantOf(action) })
      const other = action === 'start' ? 'resend' : 'start'
      const moved = good()
      moved.headers['x-liwan-client-ip'] = '203.0.113.99'
      const tampered = good()
      tampered.raw = `${tampered.raw} `
      for (const bad of [{ raw: good().raw, headers: {} }, moved, tampered, signed(action, bodies[action], { tenant: tenantOf(action), signedAs: other }),
        signed(action, bodies[action], { tenant: tenantOf(action), issuer: 'another-service' }), signed(action, bodies[action], { tenant: tenantOf(action), ip: 'nobody' })])
        expect(await call(h, action, bad), action).toMatchObject({ status: 403, data: { code: 'forbidden' } })
      const once = good()
      expect((await call(h, action, once)).status, action).not.toBe(403)
      expect(await call(h, action, once), action).toMatchObject({ status: 403 })
    }
  })

  it('requires the tenant from a demo host and refuses it from the prospect host', async () => {
    const h = handler()
    for (const action of ['redeem', 'quote'] as const) {
      expect(await call(h, action, signed(action, bodies[action]))).toMatchObject({ status: 403 })
      expect(await call(h, action, signed(action, bodies[action], { tenant: 'Bad:tenant' }))).toMatchObject({ status: 403 })
    }
    for (const action of ['start', 'resend', 'verify', 'status'] as const)
      expect(await call(h, action, signed(action, bodies[action], { tenant }))).toMatchObject({ status: 403 })
  })

  it('names the first problem of a body, before the human check', async () => {
    const h = handler()
    const start = (body: unknown) => call(h, 'start', signed('start', body))
    for (const [body, code] of [
      [{ ...bodies.start, email: 'no' }, 'invalid_email'], [{ ...bodies.start, mobile: '0500000001' }, 'invalid_mobile'],
      [{ ...bodies.start, turnstile_token: undefined }, 'turnstile_required'], [{ ...bodies.start, name: '' }, 'validation_failed'], ['{', 'validation_failed'],
    ] as const) expect(await start(body)).toEqual({ status: 422, data: { code, message: expect.any(String) } })
    expect(checked).toBe(0)
    expect(await start(bodies.start)).toMatchObject({ status: 422, data: { code: 'turnstile_failed' } })
    expect(db.statements).toEqual([])
  })

  it('refuses a valid form without worker readiness before visitor persistence or CRM submission', async () => {
    const crm = fakeCrm(), mail = fakeMail()
    const h = demoHandler(db.pool, { service, settings, domainSuffix: () => domainSuffix, crm: crm.client, mail: mail.adapter,
      humanCheck: async () => true, overLimit: () => false, bucket: address => address })
    expect(await call(h, 'start')).toMatchObject({ status: 503, data: { code: 'unavailable' } })
    expect(db.statements).toHaveLength(1)
    expect(db.statements[0]).toContain('SELECT 1 FROM demo_crm_readiness')
    expect(crm.leads).toEqual([])
    expect(mail.sent).toEqual([])
  })

  it('receives a structured sales request for the signed demo', async () => {
    db = fakePool(true)
    expect(await call(handler(), 'quote')).toEqual({ status: 202, data: { status: 'received' } })
  })

  it('returns the already-submitted receipt without pretending new details were accepted', async () => {
    db = fakePool('already')
    expect(await call(handler(), 'quote')).toEqual({ status: 202, data: { status: 'already_received' } })
    expect(db.statements.some(text => text.includes('INSERT INTO demo_quotes'))).toBe(false)
  })

  it.each([
    {}, { message: '' }, { message: 'private callback note' }, { message: null },
    { mobile: '+966500000099' }, { phone: '+966500000099' }, { email: 'private@example.test' },
    { name: 'Private visitor' }, { metadata: { email: 'private@example.test' } }, { status: 'received' }, { tenant_id: 'other' }, { extra: true },
  ])('refuses a nonempty callback body %j before reading demo data', async (body) => {
    const result = await call(handler(), 'quote', signed('quote', body, { tenant }))
    expect(result).toEqual({ status: 422, data: { code: 'validation_failed', message: 'Request could not be accepted' } })
    expect(db.statements).toEqual([])
    for (const value of ['private callback note', '+966500000099', 'private@example.test', 'Private visitor']) expect(JSON.stringify(result)).not.toContain(value)
  })

  it('rejects forged identity and unselected alternate contact in a valid sales form before reading storage', async () => {
    for (const extra of [{ email: 'forged@example.test' }, { name: 'Other' }, { phone: '+966500000099' }, { contact_name: 'Ali', contact_mobile: '+966500000099' }])
      expect(await call(handler(), 'quote', signed('quote', { ...bodies.quote, ...extra }, { tenant }))).toMatchObject({ status: 422, data: { code: 'validation_failed' } })
    expect(db.statements).toEqual([])
  })

  it('refuses a text the lead intake would refuse, before it reaches the database', async () => {
    const h = handler()
    for (const message of ['a\u0000b', 'a\u0085b', 'a\ud800b'])
      expect(await call(h, 'quote', signed('quote', { message }, { tenant })), JSON.stringify(message)).toMatchObject({ status: 422, data: { code: 'validation_failed' } })
    for (const bad of [{ page_url: 'https://site.example.test/a\u0000b' }, { name: 'Sara\u202e' }])
      expect(await call(h, 'start', signed('start', { ...bodies.start, ...bad }))).toMatchObject({ status: 422, data: { code: 'validation_failed' } })
    expect([db.statements, checked]).toEqual([[], 0])
  })

  it('answers the fixed refusals of a demo that is not there', async () => {
    const h = handler()
    expect(await call(h, 'resend')).toMatchObject({ status: 404, data: { code: 'not_found' } })
    expect(await call(h, 'verify')).toMatchObject({ status: 422, data: { code: 'invalid_code' } })
    expect(await call(h, 'status')).toEqual({ status: 200, data: { status: 'expired' } })
    expect(await call(h, 'redeem')).toMatchObject({ status: 400, data: { code: 'invalid_handoff' } })
    expect(await call(h, 'quote')).toMatchObject({ status: 404, data: { code: 'not_found' } })
  })

  it('lets eight forms wait on outside services at once', async () => {
    let release = () => {}
    const waiting = new Promise<void>(resolve => { release = resolve })
    const h = demoHandler(db.pool, { service, settings, domainSuffix: () => domainSuffix, crm: fakeCrm().client,
      humanCheck: async () => { await waiting; return false }, overLimit: () => false, bucket: address => address })
    const held = Array.from({ length: 8 }, () => call(h, 'start'))
    expect(await call(h, 'start')).toMatchObject({ status: 503, data: { code: 'unavailable' } })
    release()
    expect((await Promise.all(held)).map(answer => answer.status)).toEqual(Array(8).fill(422))
  })

  it('answers unavailable when the database fails, without its message', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const broken = { connect: db.pool.connect.bind(db.pool), query: async () => { throw Object.assign(new Error('secret detail'), { code: '08006' }) } } as unknown as Pool
    const h = demoHandler(broken, { service, settings, domainSuffix: () => domainSuffix, crm: fakeCrm().client, overLimit: () => false, bucket: address => address })
    expect(await call(h, 'status')).toEqual({ status: 503, data: { code: 'unavailable', message: 'Service unavailable' } })
    expect(JSON.stringify(log.mock.calls)).not.toContain('secret detail')
    log.mockRestore()
  })
})

describe('demo routes on the control API', () => {
  const config = {
    installationId: 'demo-http-test', key: 'synthetic-control-key-'.repeat(2), customerCommercialIssuer: service.issuer, customerCommercialServiceKey: service.key,
    inventoryPath: '/unused', stateDir: '/unused', repositoryRoot: '/unused', python: 'python3',
  }
  const db = fakePool()
  const off = createApp(db.pool, config)
  const on = createApp(db.pool, { ...config, demo: settings, sharedRuntimeConfigPath: '/unused' })
  const listen = async (server: typeof off) => {
    await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
    return `http://127.0.0.1:${(server.address() as AddressInfo).port}`
  }
  let offUrl: string, onUrl: string
  beforeAll(async () => { offUrl = await listen(off); onUrl = await listen(on) })
  afterAll(async () => { await Promise.all([off, on].map(server => new Promise<void>(resolve => server.close(() => resolve())))) })

  it('answers 404 on all six while the demo is off, whatever the body', async () => {
    for (const action of DEMO_ACTIONS) {
      const response = await fetch(`${offUrl}/v1/customer/demo/${action}`, { method: 'POST', body: 'x'.repeat(20_000) })
      expect([response.status, (await response.json() as { code: string }).code]).toEqual([404, 'not_found'])
    }
  })

  it('takes 8192 bytes of body and no more', async () => {
    const post = (bytes: number) => fetch(`${onUrl}/v1/customer/demo/start`, { method: 'POST', body: 'x'.repeat(bytes) })
    expect((await post(8192)).status).toBe(403)
    expect((await post(8193)).status).toBe(413)
  })
})
