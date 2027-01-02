import http from 'node:http'
import { mkdtempSync, realpathSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { demoSignedBody } from '@liwan/commercial-contracts'
import {
  appendResponseHeader, createApp, createError, createRouter, defineEventHandler, getCookie, getHeader, getMethod, getRequestHeader, getRequestProtocol,
  getRequestURL, readBody, setCookie, setResponseHeader, setResponseStatus, toNodeListener,
} from 'h3'

// The demo's whole path through the edge: browser -> real guard -> the web server (real tenant boundary, relay and API proxy) ->
// real guard -> an Odoo stub that holds its own sessions. Only Odoo and the control plane are stubbed.
type Call = { path: string; body: string; headers: http.IncomingHttpHeaders }
type Answer = { status: number; headers: http.IncomingHttpHeaders; text: string; body: any }

const TOKEN = 'synthetic-demo-edge-marker-'.repeat(3)
const KEY = 'k'.repeat(40)
const keys = { test: 'synthetic-demo-edge-signing-'.repeat(3) }
const IP = '203.0.113.7'
const SITE = 'https://site.example'
const PROSPECT = 'app.liwan.example'
const hex = '0a1b2c3d4e5f'
const demo = { host: `demo-${hex}.liwan.example`, tenantId: `demo_${hex}`, database: `liwan_demo_${hex}`, filestore: `liwan_demo_${hex}`, enabled: true, registryRevision: 1 }
const tenant = { host: 'acme.liwan.example', tenantId: 'acme', database: 'acme_db', filestore: 'acme_db', enabled: true, registryRevision: 1 }
const credentials = { login: 'visitor@acme.com.sa', password: 'synthetic-demo-password', device_token: 'd'.repeat(43), expires_at: '2026-12-24T10:00:00Z' }
const entry = 't'.repeat(43)
const PENDING_SID = 'pending-raw-sid'
const FINISHED_SID = 'finished-raw-sid'
const actor = {
  id: 7, name: 'Visitor', login: credentials.login, email: credentials.login, lang: 'ar_001', tz: 'UTC', role: 'admin', capabilities: [], home_capabilities: [],
  company: { id: 1, name: 'C' }, companies: [{ id: 1, name: 'C' }], home_company_id: 1,
  platform: { schema_version: 1, policy_revision: 1, is_demo: true, demo_expires_at: credentials.expires_at, state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] },
}

let odooCalls: Call[] = []
let controlCalls: Call[] = []
let redeemed = false
let expired = false
let guardUrl = ''
let controlUrl = ''
let codec: { seal: (sid: string, target: object) => string; open: (value: string, target: object) => { sid: string } }
let oldCodec: typeof codec
const servers: http.Server[] = []

const listen = async (server: http.Server) => {
  servers.push(server)
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return `http://127.0.0.1:${(server.address() as { port: number }).port}`
}
const stub = (answer: (call: Call) => { status: number; body: unknown; cookies?: string[] }, calls: () => Call[]) => http.createServer(async (req, res) => {
  const chunks: Buffer[] = []
  for await (const chunk of req) chunks.push(Buffer.from(chunk))
  const call = { path: req.url!, body: Buffer.concat(chunks).toString(), headers: req.headers }
  calls().push(call)
  const reply = answer(call)
  res.writeHead(reply.status, { 'content-type': 'application/json', ...(reply.cookies ? { 'set-cookie': reply.cookies } : {}) })
  res.end(JSON.stringify(reply.body))
})

/** Odoo keeps its own session ids: the password step opens a pending one, the device step replaces it with a finished one. */
function odooAnswer({ path, headers }: Call) {
  const cookie = headers.cookie ?? ''
  if (path === '/web/session/authenticate') return { status: 200, body: { jsonrpc: '2.0', result: { uid: null } }, cookies: [`session_id=${PENDING_SID}; Path=/; HttpOnly`] }
  if (path === '/api/v1/auth/device') {
    if (cookie !== `session_id=${PENDING_SID}; liwan_device=${credentials.device_token}`) return { status: 401, body: { code: 'invalid_device', message: 'x' } }
    return { status: 200, body: actor, cookies: [`session_id=${FINISHED_SID}; Path=/; HttpOnly; Max-Age=604800`, 'frontend_lang=ar_001; Path=/'] }
  }
  if (expired) return { status: 403, body: { code: 'demo_expired', message: 'This demo has expired.' } }
  return cookie === `session_id=${FINISHED_SID}` ? { status: 200, body: actor } : { status: 401, body: { code: 'unauthorized', message: 'x' } }
}

beforeAll(async () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-demo-edge-')))
  const publish = (name: string, target: object) => {
    const path = join(root, name)
    writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [target] }))
    return path
  }
  const registryPath = publish('registry.json', tenant)
  const demoRegistryPath = publish('demo-registry.json', demo)
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registryPath)
  vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', demoRegistryPath)

  for (const [name, value] of Object.entries({ appendResponseHeader, createError, defineEventHandler, getCookie, getHeader, getMethod, getRequestHeader, getRequestProtocol, getRequestURL, readBody, setCookie, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  const { assertSameSiteJson } = await import('../same-site')
  vi.stubGlobal('assertSameSiteJson', assertSameSiteJson)
  vi.stubGlobal('useRuntimeConfig', () => ({
    odooUrl: guardUrl, authProxyClientIpHeader: '', customerCommercialEnabled: true, customerCommercialPublicOrigin: `https://${PROSPECT}`,
    customerCommercialControlUrl: controlUrl, customerCommercialIssuer: 'liwan-web', customerCommercialServiceKey: KEY, marketingSiteOrigins: SITE,
  }))
  vi.stubGlobal('$fetch', Object.assign(async () => { throw new Error('unused') }, {
    raw: async (url: string, options: RequestInit) => {
      const res = await fetch(url, options)
      return { ok: res.ok, status: res.status, _data: await res.json() }
    },
  }))

  controlUrl = await listen(stub(({ path }) => {
    if (path.endsWith('/quote')) return { status: 202, body: { status: 'received' } }
    if (path.endsWith('/start')) return { status: 200, body: { challenge_id: '6f0c2a1e-7b3d-4c5a-9e8f-1a2b3c4d5e6f', resend_after_seconds: 60 } }
    if (redeemed) return { status: 400, body: { code: 'invalid_handoff', message: 'used' } }
    redeemed = true
    return { status: 200, body: credentials }
  }, () => controlCalls))
  const odooUrl = await listen(stub(odooAnswer, () => odooCalls))

  const router = createRouter({ preemptive: true })
  router.post('/api/commercial/demo/enter', (await import('../../api/commercial/demo/enter.post')).default)
  router.post('/api/commercial/demo/:action', (await import('../../api/commercial/demo/[action].post')).default)
  router.options('/api/commercial/demo/:action', (await import('../../api/commercial/demo/[action].options')).default)
  router.get('/api/commercial/csrf', (await import('../../api/commercial/csrf.get')).default)
  router.use('/api/v1/**', (await import('../../routes/api/v1/[...path]')).default)
  router.get('/demo/**', defineEventHandler(() => 'demo page'))
  const app = createApp()
  app.use((await import('../../middleware/tenant-boundary')).default)
  app.use(router.handler)
  const webUrl = await listen(http.createServer(toNodeListener(app)))

  const { createGuard, sessionCodec } = await import('../../../../../deploy/shared/guard.mjs')
  codec = sessionCodec(keys, 'test')
  oldCodec = sessionCodec(keys, 'test', () => 0)
  guardUrl = await listen(createGuard({ registryPath, demoRegistryPath, proxyToken: TOKEN, prospectHost: PROSPECT, keys, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, releaseRoutesDir: undefined, releaseAssetsDir: undefined }))
})
afterAll(async () => {
  for (const server of servers) {
    server.closeAllConnections()
    await new Promise<void>(resolve => server.close(() => resolve()))
  }
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})
beforeEach(() => { odooCalls = []; controlCalls = []; redeemed = false; expired = false })

function send(method: string, host: string, path: string, headers: Record<string, string> = {}, body?: string): Promise<Answer> {
  return new Promise((resolve, reject) => {
    const req = http.request(new URL(path, guardUrl), { method, headers: { host, ...headers, ...(body === undefined ? {} : { 'content-length': String(Buffer.byteLength(body)) }) } }, (res) => {
      const chunks: Buffer[] = []
      res.on('data', chunk => chunks.push(chunk))
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString()
        let parsed: unknown = null
        try { parsed = JSON.parse(text) } catch { /* a plain-text refusal */ }
        resolve({ status: res.statusCode!, headers: res.headers, text, body: parsed })
      })
    })
    req.on('error', reject)
    req.end(body)
  })
}
// What the edge adds to every demo call of a browser: the visitor address, taken from the socket.
const browser = { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', 'x-liwan-client-ip': IP }
const enter = (cookie = '', host = demo.host) => send('POST', host, '/api/commercial/demo/enter', { ...browser, ...(cookie ? { cookie } : {}) }, JSON.stringify({ token: entry }))
const pairs = (answer: Answer) => (answer.headers['set-cookie'] ?? []).map(cookie => cookie.split(';', 1)[0]!)

describe('a demo visitor through the edge', () => {
  it('enters over stale cookies, holds one sealed session and one device cookie, and they work until the demo expires', async () => {
    const logs = (['log', 'info', 'warn', 'error', 'debug'] as const).map(level => vi.spyOn(console, level).mockImplementation(() => {}))
    const stale = `__Host-session_id=${oldCodec.seal('old-sid', demo)}; session_id=planted; liwan_device=${'p'.repeat(43)}; __Host-liwan_device=${'o'.repeat(43)}`
    const entered = await enter(stale)
    expect([entered.status, entered.body]).toEqual([200, { ok: true }])
    expect(entered.headers['referrer-policy']).toBe('no-referrer')
    expect(entered.headers['cache-control']).toBe('no-store')
    const cookies = entered.headers['set-cookie']!
    expect(cookies).toEqual([
      expect.stringMatching(/^__Host-session_id=[\w-]+\.[\w-]+; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=(?:86400|8639\d)$/),
      `__Host-liwan_device=${credentials.device_token}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=86400`,
    ])
    // The browser holds the sealed envelope of Odoo's finished session, never Odoo's own id.
    const envelope = pairs(entered)[0]!.slice('__Host-session_id='.length)
    expect(codec.open(envelope, demo).sid).toBe(FINISHED_SID)
    expect(entered.text + cookies.join()).not.toContain(FINISHED_SID)
    expect(odooCalls.map(call => [call.path, call.headers.host, call.headers.cookie])).toEqual([
      ['/web/session/authenticate', demo.database, ''],
      ['/api/v1/auth/device', demo.database, `session_id=${PENDING_SID}; liwan_device=${credentials.device_token}`],
    ])

    // The two cookies the browser now holds sign it in, and ask for a quote.
    const jar = pairs(entered).join('; ')
    odooCalls = []
    const me = await send('GET', demo.host, '/api/v1/me', { cookie: jar })
    expect([me.status, me.body.platform.is_demo]).toEqual([200, true])
    expect(odooCalls.map(call => call.headers.cookie)).toEqual([`session_id=${FINISHED_SID}`])

    const csrf = await send('GET', demo.host, '/api/commercial/csrf', { cookie: jar })
    expect(pairs(csrf)).toEqual([`__Host-liwan_csrf=${csrf.body.token}`])
    const asking = { ...browser, origin: `https://${demo.host}`, cookie: `${jar}; ${pairs(csrf)[0]}`, 'x-liwan-csrf': csrf.body.token as string }
    const quote = await send('POST', demo.host, '/api/commercial/demo/quote', asking, JSON.stringify({ company: 'New Co', activity: 'Retail', contact: 'registered' }))
    expect([quote.status, quote.body]).toEqual([202, { status: 'received' }])
    const relayed = controlCalls.at(-1)!
    expect(relayed.path).toBe('/v1/customer/demo/quote')
    expect(JSON.parse(relayed.body)).toEqual({ company: 'New Co', activity: 'Retail', contact: 'registered' })
    expect(relayed.headers.cookie).toBeUndefined()
    expect(verifyServiceRequest({ method: 'POST', path: relayed.path, body: demoSignedBody('quote', IP, demo.tenantId, relayed.body), headers: relayed.headers, key: KEY, anonymous: true })).toMatchObject({ issuer: 'liwan-web' })

    // Expiry: the proxied call, the admission probe of a session not seen yet and the quote all name it, in shapes the web app reads.
    expired = true
    const proxied = await send('GET', demo.host, '/api/v1/projects', { cookie: jar })
    const admitted = await send('GET', demo.host, '/api/v1/projects', { cookie: `__Host-session_id=${codec.seal('another-sid', demo)}` })
    const refusedQuote = await send('POST', demo.host, '/api/commercial/demo/quote', asking, '{}')
    for (const answer of [proxied, admitted, refusedQuote]) {
      // The proxied upstream body carries the code itself; the BFF's own refusals wrap it in H3's envelope.
      expect([answer.status, answer.body.data?.code ?? answer.body.code]).toEqual([403, 'demo_expired'])
    }

    const logged = JSON.stringify(logs.flatMap(spy => spy.mock.calls))
    for (const secret of [entry, credentials.password, credentials.device_token, credentials.login, FINISHED_SID, envelope]) expect(logged).not.toContain(secret)
    logs.forEach(spy => spy.mockRestore())
  })

  it('refuses the link a second time and leaves the cookies alone', async () => {
    const first = await enter()
    expect(first.status).toBe(200)
    odooCalls = []
    const replay = await enter(pairs(first).join('; '))
    expect([replay.status, replay.body.data.code]).toEqual([400, 'invalid_handoff'])
    expect(replay.headers['set-cookie']).toBeUndefined()
    expect(odooCalls).toEqual([])
  })

  it('serves none of the demo pages and calls on a paying tenant host', async () => {
    expect((await send('GET', demo.host, '/demo/enter')).text).toBe('demo page')
    for (const path of ['/demo/enter', '/demo/quote']) expect((await send('GET', tenant.host, path)).status).toBe(404)
    expect((await enter('', tenant.host)).status).toBe(404)
    expect((await send('POST', tenant.host, '/api/commercial/demo/quote', { ...browser, origin: `https://${tenant.host}` }, '{}')).status).toBe(404)
    expect([...controlCalls, ...odooCalls]).toEqual([])
  })
})

describe('the marketing site through the edge and the tenant boundary', () => {
  const site = { origin: SITE, 'sec-fetch-site': 'cross-site', 'x-liwan-client-ip': IP }

  it('preflights and posts on the common host, cookie-free both ways', async () => {
    const preflight = await send('OPTIONS', PROSPECT, '/api/commercial/demo/start', { ...site, 'access-control-request-method': 'POST', 'access-control-request-headers': 'content-type' })
    expect([preflight.status, preflight.headers['access-control-allow-origin'], preflight.headers['access-control-allow-headers']]).toEqual([204, SITE, 'content-type'])
    const started = await send('POST', PROSPECT, '/api/commercial/demo/start', { ...site, 'content-type': 'application/json', cookie: '__Host-session_id=visitor; other=1' }, '{"email":"sara@acme.com.sa"}')
    expect([started.status, started.body.resend_after_seconds, started.headers['access-control-allow-origin']]).toEqual([200, 60, SITE])
    expect(started.headers['set-cookie']).toBeUndefined()
    expect(controlCalls.map(call => [call.path, call.headers.cookie, call.headers['x-liwan-client-ip']])).toEqual([['/v1/customer/demo/start', undefined, IP]])
    expect(odooCalls).toEqual([])
  })

  it('refuses another origin, and the demo workspace calls do not exist there', async () => {
    const foreign = await send('POST', PROSPECT, '/api/commercial/demo/start', { ...site, origin: 'https://site.example.evil.test', 'content-type': 'application/json' }, '{}')
    expect([foreign.status, foreign.headers['access-control-allow-origin']]).toEqual([403, undefined])
    for (const path of ['/api/commercial/demo/enter', '/api/commercial/demo/quote']) expect((await send('POST', PROSPECT, path, { ...browser }, '{}')).status).toBe(403)
    expect(controlCalls).toEqual([])
  })
})
