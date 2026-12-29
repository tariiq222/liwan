import http from 'node:http'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { demoSignedBody } from '@liwan/commercial-contracts'
import { createApp, createError, defineEventHandler, eventHandler, getCookie, getHeader, getRequestURL, setResponseHeader, setResponseStatus, toNodeListener } from 'h3'

// Entry by one-time link and the quote request inside a demo workspace: real registry files, a real H3 app, a stub control plane
// and a stub of the edge the web server reaches Odoo through.
let control: http.Server
let odoo: http.Server
let app: http.Server
let port = 0
let controlUrl = ''
let odooUrl = ''
let enabled = true
type Call = { path: string; body: string; headers: http.IncomingHttpHeaders }
type Reply = { status: number; body: unknown; cookies?: string[] }
let controlCalls: Call[] = []
let odooCalls: Call[] = []
let redeemed = false
let controlReply: Reply | null = null
let password: Reply
let device: Reply
let me: Reply
/** While set, the control plane or the workspace holds its answer. */
let held: { who: 'control plane' | 'workspace'; until: Promise<void> } | null = null

const KEY = 'k'.repeat(40)
const TOKEN = 'p'.repeat(40)
const IP = '203.0.113.7'
const CSRF = 'c'.repeat(40)
const hex = '0a1b2c3d4e5f'
const demo = { host: `demo-${hex}.liwan.example`, tenantId: `demo_${hex}`, database: `liwan_demo_${hex}`, filestore: `liwan_demo_${hex}`, enabled: true, registryRevision: 1 }
const tenant = { host: 'acme.liwan.example', tenantId: 'acme', database: 'acme_db', filestore: 'acme_db', enabled: true, registryRevision: 1 }
const entry = 't'.repeat(43)
const credentials = { login: 'visitor@acme.com.sa', password: 'synthetic-demo-password', device_token: 'd'.repeat(43), expires_at: '2026-12-24T10:00:00Z' }
const SESSION = 'session_id=finished-envelope; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=86400'
const expired = 'odoo.addons.liwan_platform.models.entitlement_service.LiwanDemoExpired'
const platform = (isDemo: boolean) => ({ schema_version: 1, policy_revision: 1, is_demo: isDemo, demo_expires_at: isDemo ? '2026-12-24T10:00:00Z' : null, state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] })
const actor = (isDemo: boolean) => ({ id: 7, name: 'Visitor', login: 'visitor@acme.com.sa', email: 'visitor@acme.com.sa', lang: 'ar_001', tz: 'UTC', role: 'admin', capabilities: [], home_capabilities: [], company: { id: 1, name: 'C' }, companies: [{ id: 1, name: 'C' }], home_company_id: 1, platform: platform(isDemo) })

const publish = (...targets: object[]) => {
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-demo-workspace-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: targets.length, targets }))
  return path
}
const listen = async (server: http.Server) => {
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return (server.address() as { port: number }).port
}
const stub = (who: 'control plane' | 'workspace', calls: () => Call[], reply: (path: string) => Reply) => http.createServer(async (req, res) => {
  const chunks: Buffer[] = []
  for await (const chunk of req) chunks.push(Buffer.from(chunk))
  calls().push({ path: req.url!, body: Buffer.concat(chunks).toString(), headers: req.headers })
  if (held?.who === who) await held.until
  const answer = reply(req.url!)
  res.writeHead(answer.status, { 'content-type': 'application/json', ...(answer.cookies ? { 'set-cookie': answer.cookies } : {}) })
  res.end(typeof answer.body === 'string' ? answer.body : JSON.stringify(answer.body))
})

beforeAll(async () => {
  for (const [name, value] of Object.entries({ createError, defineEventHandler, getCookie, getHeader, getRequestURL, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  const { assertSameSiteJson } = await import('../same-site')
  vi.stubGlobal('assertSameSiteJson', assertSameSiteJson)
  vi.stubGlobal('useRuntimeConfig', () => ({
    customerCommercialEnabled: enabled, customerCommercialControlUrl: controlUrl, customerCommercialIssuer: 'liwan-web',
    customerCommercialServiceKey: KEY, odooUrl, authProxyClientIpHeader: '',
  }))
  vi.stubGlobal('$fetch', Object.assign(async () => { throw new Error('unused') }, {
    raw: async (url: string, options: RequestInit) => {
      const res = await fetch(url, options)
      return { ok: res.ok, status: res.status, _data: await res.json() }
    },
  }))
  // The control plane: a token redeems once, a quote is received.
  control = stub('control plane', () => controlCalls, (path) => {
    if (controlReply) return controlReply
    if (path.endsWith('/quote')) return { status: 202, body: { status: 'received' } }
    if (redeemed) return { status: 400, body: { code: 'invalid_handoff', message: 'used' } }
    redeemed = true
    return { status: 200, body: credentials }
  })
  odoo = stub('workspace', () => odooCalls, path => (path === '/web/session/authenticate' ? password : path === '/api/v1/auth/device' ? device : me))
  controlUrl = `http://127.0.0.1:${await listen(control)}`
  odooUrl = `http://127.0.0.1:${await listen(odoo)}`
  const enter = (await import('../../api/commercial/demo/enter.post')).default
  const action = (await import('../../api/commercial/demo/[action].post')).default
  const h3 = createApp()
  h3.use(eventHandler(event => (event.path === '/api/commercial/demo/enter' ? enter(event) : action(event))))
  app = http.createServer(toNodeListener(h3))
  port = await listen(app)
})
afterAll(async () => {
  for (const server of [app, control, odoo]) {
    server.closeAllConnections()
    await new Promise<void>(resolve => server.close(() => resolve()))
  }
  vi.unstubAllGlobals()
})
beforeEach(() => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', publish(tenant))
  vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', publish(demo))
  controlCalls = []; odooCalls = []; redeemed = false; controlReply = null; enabled = true; held = null
  password = { status: 200, body: { jsonrpc: '2.0', result: { uid: null } }, cookies: ['session_id=pending-envelope; Path=/; HttpOnly'] }
  device = { status: 200, body: actor(true), cookies: [SESSION, 'frontend_lang=ar_001; Path=/'] }
  me = { status: 200, body: actor(true) }
})
afterEach(() => vi.unstubAllEnvs())

type Answer = { status: number; headers: http.IncomingHttpHeaders; text: string; body: { ok?: boolean; status?: string; data?: { code?: string } } }
function post(path: string, body: string, headers: Record<string, string> = {}): Promise<Answer> {
  const sent = { host: demo.host, 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1', 'x-liwan-client-ip': IP, 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...headers }
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path, method: 'POST', headers: sent }, (res) => {
      const chunks: Buffer[] = []
      res.on('data', chunk => chunks.push(chunk))
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString()
        resolve({ status: res.statusCode!, headers: res.headers, text, body: JSON.parse(text) })
      })
    })
    req.on('error', reject)
    req.end(body)
  })
}
const enter = (body: string = JSON.stringify({ token: entry }), headers: Record<string, string> = {}) => post('/api/commercial/demo/enter', body, headers)
const browserCookies = `session_id=stale-envelope; liwan_device=${'o'.repeat(43)}`

describe('POST /api/commercial/demo/enter', () => {
  it('redeems the token, signs in with the two hops and answers only the session and device cookies', async () => {
    const res = await enter(undefined, { cookie: browserCookies })
    expect(res.status).toBe(200)
    expect(res.body).toEqual({ ok: true })
    expect(res.headers['set-cookie']).toEqual([SESSION, `liwan_device=${credentials.device_token}; Path=/; HttpOnly; Secure; SameSite=Lax`])
    expect(res.headers['referrer-policy']).toBe('no-referrer')
    expect(res.headers['cache-control']).toBe('no-store')

    const [redeem] = controlCalls
    expect(redeem!.path).toBe('/v1/customer/demo/redeem')
    expect(redeem!.headers['x-liwan-tenant']).toBe(demo.tenantId)
    expect(redeem!.headers['x-liwan-client-ip']).toBe(IP)
    expect(redeem!.headers.cookie).toBeUndefined()
    expect(verifyServiceRequest({ method: 'POST', path: redeem!.path, body: demoSignedBody('redeem', IP, demo.tenantId, redeem!.body), headers: redeem!.headers, key: KEY, anonymous: true })).toMatchObject({ issuer: 'liwan-web' })

    expect(odooCalls.map(call => call.path)).toEqual(['/web/session/authenticate', '/api/v1/auth/device'])
    const [first, second] = odooCalls
    expect(first!.headers.cookie).toBeUndefined()
    expect(first!.headers.host).toBe(demo.host)
    expect(JSON.parse(first!.body).params).toEqual({ db: demo.database, login: credentials.login, password: credentials.password })
    expect(second!.headers.cookie).toBe(`session_id=pending-envelope; liwan_device=${credentials.device_token}`)
    expect(second!.body).toBe('{}')
  })
  it('refuses a replayed token as invalid_handoff without signing in', async () => {
    expect((await enter()).status).toBe(200)
    odooCalls = []
    const replay = await enter()
    expect(replay.status).toBe(400)
    expect(replay.body.data).toEqual({ code: 'invalid_handoff', message: 'Request rejected' })
    expect(replay.headers['set-cookie']).toBeUndefined()
    expect(odooCalls).toHaveLength(0)
  })
  it.each(['{"token":"short"}', `{"token":"${entry}","login":"x"}`, '[]', 'not json'])('refuses the body %s before the control plane', async (body) => {
    const res = await enter(body)
    expect(res.status).toBe(400)
    expect(res.body.data?.code).toBe('invalid_handoff')
    expect(controlCalls).toHaveLength(0)
  })
  it('answers unavailable for any other refusal of the redeem', async () => {
    controlReply = { status: 429, body: { code: 'rate_limited' } }
    const res = await enter()
    expect(res.status).toBe(503)
    expect(res.body.data?.code).toBe('unavailable')
    expect(odooCalls).toHaveLength(0)
  })
  it.each([
    ['the password step is refused', () => { password = { status: 200, body: { jsonrpc: '2.0', error: { data: { name: 'odoo.exceptions.AccessDenied' } } } } }, 503, 'unavailable'],
    ['the password step is not JSON', () => { password = { status: 502, body: '<html>' } }, 503, 'unavailable'],
    ['the device is not accepted', () => { device = { status: 401, body: { code: 'invalid_device', message: 'x' } } }, 503, 'unavailable'],
    ['the demo expired at the password step', () => { password = { status: 200, body: { jsonrpc: '2.0', error: { data: { name: expired } } } } }, 403, 'demo_expired'],
    ['the demo expired at the device step', () => { device = { status: 403, body: { code: 'demo_expired', message: 'x' } } }, 403, 'demo_expired'],
  ] as const)('sets no cookie and names no secret when %s', async (_case, arrange, status, code) => {
    arrange()
    const res = await enter()
    expect(res.status).toBe(status)
    expect(res.body.data).toEqual({ code })
    expect(res.headers['set-cookie']).toBeUndefined()
    for (const secret of [credentials.password, credentials.login, credentials.device_token, entry]) expect(res.text).not.toContain(secret)
  })
  it.each([
    ['control plane', () => controlCalls],
    ['workspace', () => odooCalls],
  ] as const)('holds no sign-in credit while the %s is answering', async (who, calls) => {
    let release!: () => void
    held = { who, until: new Promise<void>((resolve) => { release = resolve }) }
    controlReply = { status: 200, body: credentials }
    // The `public` pool has two credits. With two entries waiting, a third body is still read and refused at once.
    const waiting = [enter(), enter()]
    await vi.waitFor(() => expect(calls()).toHaveLength(2))
    expect((await enter('[]')).status).toBe(400)
    release()
    expect((await Promise.all(waiting)).map(res => res.status)).toEqual([200, 200])
  })
  it('refuses a cross-site call', async () => {
    expect((await enter(undefined, { 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect(controlCalls).toHaveLength(0)
  })
  it('is 404 on a tenant host and with the integration off', async () => {
    expect((await enter(undefined, { host: tenant.host })).status).toBe(404)
    enabled = false
    expect((await enter()).status).toBe(404)
    expect(controlCalls).toHaveLength(0)
  })
})

const session = { cookie: '', origin: `https://${demo.host}`, 'x-liwan-csrf': CSRF }
let visitors = 0
/** A visitor whose session the web server has not seen yet; the next quote is theirs. */
const newVisitor = () => { session.cookie = `session_id=demo-${++visitors}; __Host-liwan_csrf=${CSRF}` }
const quote = (body = JSON.stringify({ company: 'New Co', activity: 'Retail', contact: 'registered' }), headers: Record<string, string> = session) => post('/api/commercial/demo/quote', body, headers)

describe('POST /api/commercial/demo/quote', () => {
  beforeEach(newVisitor)
  it('forwards the request of a demo session signed with its tenant', async () => {
    const res = await quote()
    expect(res.status).toBe(202)
    expect(res.body).toEqual({ status: 'received' })
    // The admission check of a new session, then the route's own read of who it is.
    expect(odooCalls.map(call => [call.path, call.headers.cookie])).toEqual([['/api/v1/me', `session_id=demo-${visitors}`], ['/api/v1/me', session.cookie]])
    const [call] = controlCalls
    expect(call!.path).toBe('/v1/customer/demo/quote')
    expect(JSON.parse(call!.body)).toEqual({ company: 'New Co', activity: 'Retail', contact: 'registered' })
    expect(call!.headers.cookie).toBeUndefined()
    expect(call!.headers['x-liwan-tenant']).toBe(demo.tenantId)
    expect(verifyServiceRequest({ method: 'POST', path: call!.path, body: demoSignedBody('quote', IP, demo.tenantId, call!.body), headers: call!.headers, key: KEY, anonymous: true })).toMatchObject({ issuer: 'liwan-web' })
  })
  it('forwards an accurate receipt for the first details already submitted', async () => {
    controlReply = { status: 202, body: { status: 'already_received' } }
    const res = await quote()
    expect([res.status, res.body]).toEqual([202, { status: 'already_received' }])
  })
  it('normalizes alternate contact without accepting a forged registration identity or inactive contact fields', async () => {
    const alternate = { company: ' New Co ', activity: ' Retail ', contact: 'alternate', contact_name: ' Ali ', contact_mobile: '+٩٦٦٥٠٠٠٠٠٠٩٩' }
    expect((await quote(JSON.stringify(alternate))).status).toBe(202)
    expect(JSON.parse(controlCalls.at(-1)!.body)).toEqual({ company: 'New Co', activity: 'Retail', contact: 'alternate', contact_name: 'Ali', contact_mobile: '+966500000099' })
    controlCalls = []
    for (const forged of [{ ...alternate, email: 'other@example.test' }, { ...alternate, name: 'Other' }, { ...alternate, phone: '+966500000001' }, { ...alternate, contact: 'registered' }])
      expect((await quote(JSON.stringify(forged))).status).toBe(422)
    expect(controlCalls).toEqual([])
  })
  it.each([
    ['no CSRF token', { 'x-liwan-csrf': '' }, 403, 'csrf_failed'],
    ['another origin', { origin: `https://${tenant.host}` }, 403, 'cross_site_request'],
    ['a form content type', { 'content-type': 'text/plain' }, 415, 'unsupported_media_type'],
  ])('refuses %s before reading the session', async (_case, headers, status, code) => {
    const res = await quote('{}', { ...session, ...headers })
    expect(res.status).toBe(status)
    expect(res.body.data?.code).toBe(code)
    expect(odooCalls).toHaveLength(0)
    expect(controlCalls).toHaveLength(0)
  })
  it('needs a session, and a demo one', async () => {
    me = { status: 401, body: { code: 'unauthorized', message: 'x' } }
    const anonymous = await quote()
    expect([anonymous.status, anonymous.body.data?.code]).toEqual([401, 'session_required'])
    newVisitor()
    me = { status: 200, body: actor(false) }
    const paying = await quote()
    expect([paying.status, paying.body.data?.code]).toEqual([404, 'not_found'])
    expect(controlCalls).toHaveLength(0)
  })
  it('refuses vendor support in a demo, and nothing reaches the control plane', async () => {
    me = { status: 200, body: { ...actor(true), role: 'vendor' } }
    const res = await quote()
    expect([res.status, res.body.data?.code]).toEqual([403, 'support_cannot_decide'])
    expect(controlCalls).toHaveLength(0)
  })
  it.each([
    ['a new', 'demo_expired', 403, 'demo_expired'],
    ['a new', 'tenant_suspended', 403, 'tenant_suspended'],
    ['a verified', 'demo_expired', 403, 'demo_expired'],
    ['a verified', 'tenant_suspended', 401, 'unauthorized'],
  ])('answers %s session refused as %s with %s %s', async (state, refusal, status, code) => {
    if (state === 'a verified') expect((await quote()).status).toBe(202)
    controlCalls = []
    me = { status: 403, body: { code: refusal, message: 'x' } }
    const res = await quote()
    expect([res.status, res.body.data?.code]).toEqual([status, code])
    expect(controlCalls).toHaveLength(0)
  })
  it.each([
    {}, { message: '' }, { message: 'private callback note' }, { message: null },
    { mobile: '+966500000099' }, { phone: '+966500000099' }, { email: 'private@example.test' },
    { name: 'Private visitor' }, { metadata: { email: 'private@example.test' } }, { status: 'received' }, { extra: true },
  ])('refuses a nonempty callback body %j before forwarding it', async (body) => {
    const res = await quote(JSON.stringify(body))
    expect([res.status, res.body.data?.code]).toEqual([422, 'validation_failed'])
    expect(controlCalls).toHaveLength(0)
    for (const value of ['private callback note', '+966500000099', 'private@example.test', 'Private visitor']) expect(res.text).not.toContain(value)
  })
  it('refuses identity fields and a body that is not an object', async () => {
    expect((await quote('{"tenant_id":"acme"}')).body.data?.code).toBe('forbidden_field')
    const list = await quote('[1]')
    expect([list.status, list.body.data?.code]).toEqual([422, 'validation_failed'])
    expect(controlCalls).toHaveLength(0)
  })
  it('passes a contract refusal on as an error and hides any other', async () => {
    controlReply = { status: 429, body: { code: 'rate_limited' } }
    const limited = await quote()
    expect([limited.status, limited.body.data?.code]).toEqual([429, 'rate_limited'])
    controlReply = { status: 409, body: { code: 'conflict' } }
    const other = await quote()
    expect([other.status, other.body.data?.code]).toEqual([503, 'unavailable'])
  })
  it('is 404 on a tenant host', async () => {
    expect((await quote('{}', { ...session, host: tenant.host, origin: `https://${tenant.host}` })).status).toBe(404)
    expect(odooCalls).toHaveLength(0)
    expect(controlCalls).toHaveLength(0)
  })
})
