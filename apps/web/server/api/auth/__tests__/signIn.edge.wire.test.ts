import http from 'node:http'
import { mkdtempSync, realpathSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  appendResponseHeader, createApp, createError, createRouter, defineEventHandler, deleteCookie, getCookie, getHeader, getMethod, getRequestHeader, getRequestProtocol,
  getRequestURL, readBody, setCookie, setResponseHeader, setResponseStatus, toNodeListener,
} from 'h3'

// Every flow that gives a browser a session, on the wire: browser -> real shared guard -> real tenant boundary, auth handlers
// and API proxy -> real guard -> an Odoo stub that answers every request it serves with a session cookie of its own. Odoo sets
// none on a raised error or a `save_session=False` route; the stub sends one anyway, the hard case for the guard. Only the
// refused sign-out answers as Odoo does, and every route once `quiet` is set: no cookie for a session that did not change.
type Answer = { status: number; headers: http.IncomingHttpHeaders; cookies: string[]; body: any }
type State = 'pending' | 'signed' | 'anonymous'

const TOKEN = 'synthetic-sign-in-edge-marker-'.repeat(3)
const keys = { test: 'synthetic-sign-in-edge-signing-'.repeat(3) }
const hex = '0a1b2c3d4e5f'
const tenant = { host: 'acme.liwan.example', tenantId: 'acme', database: 'acme_db', filestore: 'acme_db', enabled: true, registryRevision: 1 }
const demo = { host: `demo-${hex}.liwan.example`, tenantId: `demo_${hex}`, database: `liwan_demo_${hex}`, filestore: `liwan_demo_${hex}`, enabled: true, registryRevision: 1 }
const PASSWORD = 'synthetic-right-password'
const DEVICE = 'd'.repeat(43)
const LOGO = '/web/binary/company_logo?company=1&v=abcdef123456'
const actor = {
  id: 7, name: 'User', login: 'user@acme.com.sa', email: 'user@acme.com.sa', lang: 'ar_001', tz: 'UTC', role: 'admin', capabilities: [], home_capabilities: [],
  company: { id: 1, name: 'C' }, companies: [{ id: 1, name: 'C' }], home_company_id: 1,
  platform: { schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] },
}

const sessions = new Map<string, State>()
let calls: { path: string; method: string; cookie: string }[] = []
// The address and forwarding headers of each request Odoo served, and the address on each hop the web server sent.
let origins: { path: string; address?: string | string[]; forwarded?: string | string[] }[] = []
let webHops: { path: string; address?: string | string[] }[] = []
let rotateOn = ''
let quiet = false
let heldCall: { path: string; entered: () => void; resume: Promise<void> } | undefined
let serial = 0
let browsers = 0
let guardUrl = ''
let webUrl = ''
let controlUrl = ''
let codec: { seal: (sid: string, target: object, startedAt?: number) => string; open: (value: string, target: object) => { sid: string; startedAt: number; remaining: number } }
let expiredCodec: typeof codec
const servers: http.Server[] = []
// An upgraded socket is no longer the HTTP server's: each one is tracked so the suite can close it.
const sockets = new Set<import('node:net').Socket>()

const open = (state: State) => { const sid = `${state}-sid-${++serial}`; sessions.set(sid, state); return sid }
const sessionLine = (sid: string) => `session_id=${sid}; Path=/; HttpOnly; Max-Age=604800`
const pairOf = (cookie: string, name: string) => cookie.split(';').map(part => part.trim()).find(part => part.startsWith(`${name}=`))?.slice(name.length + 1)

/** The stub's cookie rule: a request that names a session it knows keeps it, any other one is handed a fresh anonymous one. */
function odooAnswer(method: string, path: string, cookie: string, body: string): { status: number; body: unknown; cookies: string[] } {
  const held = pairOf(cookie, 'session_id') ?? ''
  const route = path.split('?')[0]!
  const reply = (status: number, answer: unknown, sid?: string, extra: string[] = []) => {
    let own = sid ?? (sessions.has(held) ? held : open('anonymous'))
    if (!sid && rotateOn === route && sessions.get(own) === 'signed') {
      rotateOn = ''
      own = open('signed')
    }
    return { status, body: answer, cookies: [...(quiet && own === held ? [] : [sessionLine(own)]), ...extra] }
  }
  const rotate = (extra: string[] = []) => { sessions.delete(held); return reply(200, { ...actor, remembered: extra.length > 0 }, open('signed'), extra) }
  if (route === '/web/session/authenticate') {
    if (JSON.parse(body).params.password !== PASSWORD) return reply(200, { jsonrpc: '2.0', error: { code: 200, message: 'Odoo Server Error', data: { name: 'odoo.exceptions.AccessDenied' } } }, open('anonymous'))
    return reply(200, { jsonrpc: '2.0', result: { uid: null } }, open('pending'))
  }
  if (route === '/web/session/destroy') {
    // `auth='user'`: without a signed-in session Odoo raises, which is a JSON-RPC error on HTTP 200 and sets no cookie.
    if (sessions.get(held) !== 'signed') return { status: 200, body: { jsonrpc: '2.0', error: { code: 100, message: 'Odoo Session Expired', data: { name: 'odoo.http.SessionExpiredException' } } }, cookies: [] }
    sessions.delete(held)
    return reply(200, { jsonrpc: '2.0', result: true }, open('anonymous'))
  }
  if (route.startsWith('/api/v1/auth/')) {
    if (sessions.get(held) !== 'pending') return reply(401, { code: 'no_pending_login', message: 'x' })
    if (route === '/api/v1/auth/channels') return reply(200, { channels: ['email'], sms_available: false, has_mobile: false, has_email: true })
    if (route === '/api/v1/auth/code') return reply(200, { channel: 'email', destination: 'u***@acme.com.sa', resend_after: 60 })
    if (route === '/api/v1/auth/device') return pairOf(cookie, 'liwan_device') === DEVICE ? rotate() : reply(401, { code: 'invalid_device', message: 'x' })
    if (JSON.parse(body).code !== '123456') return reply(401, { code: 'invalid_code', message: 'x' })
    return rotate(JSON.parse(body).remember ? [`liwan_device=${DEVICE}; Path=/; HttpOnly`] : [])
  }
  if (route.startsWith('/api/v1/public/') || route.startsWith('/web/binary/')) return reply(200, { ok: true })
  return sessions.get(held) === 'signed' ? reply(200, route === '/api/v1/me' ? actor : { items: [], total: 0 }) : reply(401, { code: 'unauthorized', message: 'x' })
}

const listen = async (server: http.Server) => {
  servers.push(server)
  server.on('connection', (socket) => { sockets.add(socket); socket.once('close', () => sockets.delete(socket)) })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return `http://127.0.0.1:${(server.address() as { port: number }).port}`
}

beforeAll(async () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-sign-in-edge-')))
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

  for (const [name, value] of Object.entries({ appendResponseHeader, createError, defineEventHandler, deleteCookie, getCookie, getHeader, getMethod, getRequestHeader, getRequestProtocol, getRequestURL, readBody, setCookie, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  const { assertSameSiteJson } = await import('../../../utils/same-site')
  vi.stubGlobal('assertSameSiteJson', assertSameSiteJson)
  vi.stubGlobal('useRuntimeConfig', () => ({
    odooUrl: guardUrl, authProxyClientIpHeader: '', customerCommercialEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example',
    customerCommercialControlUrl: controlUrl, customerCommercialIssuer: 'liwan-web', customerCommercialServiceKey: 'k'.repeat(40), marketingSiteOrigins: '',
  }))
  vi.stubGlobal('$fetch', Object.assign(async () => { throw new Error('unused') }, {
    raw: async (url: string, options: RequestInit) => {
      const res = await fetch(url, options)
      return { ok: res.ok, status: res.status, _data: await res.json() }
    },
  }))

  controlUrl = await listen(http.createServer((req, res) => {
    req.resume()
    res.setHeader('content-type', 'application/json')
    res.end(JSON.stringify({ login: 'visitor@acme.com.sa', password: PASSWORD, device_token: DEVICE, expires_at: '2027-12-24T10:00:00Z' }))
  }))
  const odoo = http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    const cookie = req.headers.cookie ?? ''
    calls.push({ path: req.url!, method: req.method!, cookie })
    origins.push({ path: req.url!, address: req.headers['x-liwan-client-ip'], forwarded: req.headers['x-forwarded-for'] })
    if (heldCall && heldCall.path === req.url) { heldCall.entered(); await heldCall.resume }
    const answer = odooAnswer(req.method!, req.url!, cookie, Buffer.concat(chunks).toString())
    res.writeHead(answer.status, { 'content-type': 'application/json', 'set-cookie': answer.cookies })
    res.end(JSON.stringify(answer.body))
  })
  odoo.on('upgrade', (req, socket) => {
    socket.on('error', () => {})
    const answer = odooAnswer('GET', req.url!, req.headers.cookie ?? '', '')
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n${answer.cookies.map(value => `Set-Cookie: ${value}\r\n`).join('')}\r\n`)
  })
  const odooUrl = await listen(odoo)

  const router = createRouter({ preemptive: true })
  router.post('/api/auth/login', (await import('../login.post')).default)
  router.post('/api/auth/logout', (await import('../logout.post')).default)
  router.get('/api/auth/channels', (await import('../channels.get')).default)
  router.post('/api/auth/code', (await import('../code.post')).default)
  router.post('/api/auth/verify', (await import('../verify.post')).default)
  router.post('/api/auth/device', (await import('../device.post')).default)
  router.post('/api/commercial/demo/enter', (await import('../../commercial/demo/enter.post')).default)
  router.use('/api/v1/**', (await import('../../../routes/api/v1/[...path]')).default)
  const app = createApp()
  app.use((await import('../../../middleware/tenant-boundary')).default)
  app.use(router.handler)
  webUrl = await listen(http.createServer(toNodeListener(app)))

  const { createGuard, sessionCodec } = await import('../../../../../../deploy/shared/guard.mjs')
  codec = sessionCodec(keys, 'test')
  expiredCodec = sessionCodec(keys, 'test', () => 0)
  const guard = createGuard({ registryPath, demoRegistryPath, proxyToken: TOKEN, keys, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, releaseRoutesDir: undefined, releaseAssetsDir: undefined })
  // Only the web server's own hops carry the proxy token.
  guard.prependListener('request', (req: http.IncomingMessage) => { if (req.headers['x-liwan-proxy-token']) webHops.push({ path: req.url!, address: req.headers['x-liwan-client-ip'] }) })
  guardUrl = await listen(guard)
})
afterAll(async () => {
  for (const socket of sockets) socket.destroy()
  for (const server of servers) {
    server.closeAllConnections()
    await new Promise<void>(resolve => server.close(() => resolve()))
  }
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})
beforeEach(() => { calls = []; origins = []; webHops = []; rotateOn = ''; quiet = false; heldCall = undefined })
afterEach(() => { vi.useRealTimers() })

/** A browser: it keeps what the edge sets for the lifetime it is given, drops what the edge clears and sends the rest back. */
class Browser {
  jar = new Map<string, string>()
  expiry = new Map<string, number>()
  // An address of its own: a test that lives through a week in a second spends the session checks of its address.
  constructor(readonly host = tenant.host, readonly address = `198.51.100.${++browsers}`) {}
  send(method: string, path: string, options: { body?: unknown; cookie?: string; headers?: Record<string, string> } = {}): Promise<Answer> {
    this.dropExpired()
    const body = options.body === undefined ? undefined : JSON.stringify(options.body)
    const cookie = options.cookie ?? [...this.jar].map(([name, value]) => `${name}=${value}`).join('; ')
    const headers = {
      host: this.host, 'sec-fetch-site': 'same-origin', ...(this.address ? { 'x-liwan-client-ip': this.address } : {}),
      ...(cookie ? { cookie } : {}), ...(body === undefined ? {} : { 'content-type': 'application/json', 'content-length': String(Buffer.byteLength(body)) }), ...options.headers,
    }
    return new Promise((resolve, reject) => {
      const req = http.request(new URL(path, guardUrl), { method, headers }, (res) => {
        const chunks: Buffer[] = []
        res.on('data', chunk => chunks.push(chunk))
        res.on('end', () => {
          let parsed: unknown = null
          try { parsed = JSON.parse(Buffer.concat(chunks).toString()) } catch { /* a plain-text refusal */ }
          const cookies = res.headers['set-cookie'] ?? []
          this.keep(cookies)
          resolve({ status: res.statusCode!, headers: res.headers, cookies, body: parsed })
        })
      })
      req.on('error', reject)
      req.end(body)
    })
  }
  keep(cookies: string[]) {
    for (const line of cookies) {
      const first = line.split(';', 1)[0]!
      const name = first.slice(0, first.indexOf('='))
      if (/;\s*max-age=0(?:;|$)/i.test(line)) this.jar.delete(name)
      else this.jar.set(name, first.slice(name.length + 1))
      const maxAge = /;\s*max-age=(\d+)/i.exec(line)?.[1]
      if (maxAge) this.expiry.set(name, Date.now() + Number(maxAge) * 1000)
    }
  }
  dropExpired() { for (const [name, end] of this.expiry) if (end <= Date.now()) { this.jar.delete(name); this.expiry.delete(name) } }
  /** What the browser's envelope opens to. */
  session() { const held = this.jar.get('__Host-session_id'); return held ? codec.open(held, this.host === demo.host ? demo : tenant) : undefined }
  /** The Odoo session the browser's envelope names. */
  sid() { return this.session()?.sid }
  login(password = PASSWORD) { return this.send('POST', '/api/auth/login', { body: { login: 'user@acme.com.sa', password } }) }
  verify(remember = false) { return this.send('POST', '/api/auth/verify', { body: { code: '123456', ...(remember ? { remember: true, label: 'Chrome' } : {}) } }) }
  logout() { return this.send('POST', '/api/auth/logout', { body: {} }) }
  async signIn(remember = false) { await this.login(); await this.verify(remember); return this.sid()! }
  upgrade(): Promise<Answer> {
    return new Promise((resolve, reject) => {
      const req = http.request(new URL('/websocket', guardUrl), { headers: { host: this.host, origin: `https://${this.host}`, connection: 'Upgrade', upgrade: 'websocket', cookie: [...this.jar].map(([name, value]) => `${name}=${value}`).join('; ') } })
      req.on('upgrade', (res, socket) => {
        socket.on('error', () => {}); socket.destroy()
        const cookies = res.headers['set-cookie'] ?? []
        this.keep(cookies)
        resolve({ status: res.statusCode!, headers: res.headers, cookies, body: null })
      })
      req.on('response', res => { res.resume(); resolve({ status: res.statusCode!, headers: res.headers, cookies: [], body: null }) })
      req.on('error', reject)
      req.end()
    })
  }
}

const SEALED = /^__Host-session_id=[\w-]+\.[\w-]+; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=(?:28800|2879\d)$/
const CLEARED = '__Host-session_id=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0'
const sessionLines = (answer: Answer) => answer.cookies.filter(line => /session_id/i.test(line))

describe('flows that give a browser a session', () => {
  it('password step: the right password ends with the pending session sealed at the browser', async () => {
    const browser = new Browser()
    const answer = await browser.login()
    expect([answer.status, answer.body]).toEqual([200, { ok: false, mfa: 'code' }])
    expect(answer.cookies).toEqual([expect.stringMatching(SEALED)])
    expect(sessions.get(browser.sid()!)).toBe('pending')
    expect(calls.map(call => [call.path, call.cookie])).toEqual([['/web/session/authenticate', '']])
  })

  it('password step: a wrong password yields no session cookie, although Odoo sent one', async () => {
    const answer = await new Browser().login('wrong')
    expect([answer.status, answer.body.data.code]).toEqual([401, 'invalid_credentials'])
    expect(answer.headers['set-cookie']).toBeUndefined()
  })

  it('code step: channels, code and verify carry the pre-session and verify answers the rotated one', async () => {
    const browser = new Browser()
    await browser.login()
    const pending = browser.sid()!
    expect((await browser.send('GET', '/api/auth/channels')).status).toBe(200)
    expect((await browser.send('POST', '/api/auth/code', { body: { channel: 'email' } })).status).toBe(200)
    expect(browser.sid()).toBe(pending)
    const verified = await browser.verify()
    expect(verified.status).toBe(200)
    expect(sessionLines(verified)).toEqual([expect.stringMatching(SEALED)])
    expect([browser.sid() === pending, sessions.get(browser.sid()!)]).toEqual([false, 'signed'])
    expect((await browser.send('GET', '/api/v1/me')).status).toBe(200)
  })

  it('code step: a refused code keeps the pre-session usable', async () => {
    const browser = new Browser()
    await browser.login()
    const pending = browser.sid()!
    const refused = await browser.send('POST', '/api/auth/verify', { body: { code: '000000' } })
    expect([refused.status, refused.body.data.code]).toEqual([401, 'invalid_code'])
    expect(browser.sid()).toBe(pending)
    expect((await browser.verify()).status).toBe(200)
  })

  it('remembered device: the pre-session and the device pair finish the sign-in', async () => {
    const browser = new Browser()
    const first = await browser.signIn(true)
    expect(browser.jar.get('__Host-liwan_device')).toBe(DEVICE)
    await browser.logout()
    await browser.login()
    const pending = browser.sid()!
    calls = []
    const answer = await browser.send('POST', '/api/auth/device', { body: {} })
    expect(answer.status).toBe(200)
    expect(calls.map(call => [call.path, call.cookie])).toEqual([['/api/v1/auth/device', `session_id=${pending}; liwan_device=${DEVICE}`]])
    expect([pending, first]).not.toContain(browser.sid())
    expect(sessions.get(browser.sid()!)).toBe('signed')
  })

  it('demo entry: two hops from an empty cookie end with a signed-in session and the device cookie', async () => {
    const browser = new Browser(demo.host)
    const answer = await browser.send('POST', '/api/commercial/demo/enter', { body: { token: 't'.repeat(43) } })
    expect([answer.status, answer.body]).toEqual([200, { ok: true }])
    expect(calls.map(call => call.path)).toEqual(['/web/session/authenticate', '/api/v1/auth/device'])
    expect(calls[0]!.cookie).toBe('')
    expect(sessions.get(browser.sid()!)).toBe('signed')
    expect(browser.jar.get('__Host-liwan_device')).toBe(DEVICE)
  })

  it.each([
    ['an expired envelope', () => expiredCodec.seal('old-sid', tenant)],
    ['another tenant\'s envelope', () => codec.seal('demo-sid', demo)],
    ['a garbled value', () => 'not-an-envelope'],
  ])('sign-in over %s recovers, and its wrong password only clears', async (_name, stale) => {
    const browser = new Browser()
    browser.jar.set('__Host-session_id', stale())
    const wrong = await browser.login('wrong')
    expect([wrong.status, sessionLines(wrong)]).toEqual([401, [CLEARED]])
    browser.jar.set('__Host-session_id', stale())
    const answer = await browser.login()
    expect(answer.status).toBe(200)
    expect(sessionLines(answer)).toEqual([expect.stringMatching(SEALED)])
    expect((await browser.verify()).status).toBe(200)
  })

  it('sign-in again while holding a valid envelope replaces it', async () => {
    const browser = new Browser()
    const first = await browser.signIn()
    const second = await browser.signIn()
    expect(second).not.toBe(first)
    expect(sessions.get(second)).toBe('signed')
  })

  it('sign-out leaves the browser with a cleared cookie and no new session', async () => {
    const browser = new Browser()
    const sid = await browser.signIn()
    const answer = await browser.logout()
    expect(answer.status).toBe(204)
    expect(sessionLines(answer).length).toBeGreaterThan(0)
    for (const line of sessionLines(answer)) expect(line).toMatch(/^__Host-session_id=;.*Max-Age=0/)
    expect(browser.jar.has('__Host-session_id')).toBe(false)
    expect(sessions.has(sid)).toBe(false)
  })

  it.each([
    ['no cookie', '', []],
    ['a rejected envelope', 'garbled', [CLEARED]],
  ])('sign-out with %s is refused by Odoo and issues nothing', async (_name, held, cleared) => {
    const browser = new Browser()
    if (held) browser.jar.set('__Host-session_id', held)
    const answer = await browser.logout()
    expect(answer.status).toBe(502)
    expect(calls.map(call => call.path)).toEqual(['/web/session/destroy'])
    expect(sessionLines(answer)).toEqual(cleared)
    expect(browser.jar.size).toBe(0)
  })

  it.each([
    ['the reused identity probe', '/api/v1/me'],
    ['a proxied API call', '/api/v1/projects'],
    ['the logo', LOGO],
  ])('Odoo rotating on %s reaches the signed-in browser sealed', async (_name, path) => {
    const browser = new Browser()
    const sid = await browser.signIn()
    rotateOn = path.split('?')[0]!
    const answer = await browser.send('GET', path)
    expect(answer.status).toBe(200)
    expect(rotateOn).toBe('')
    expect(sessionLines(answer)).toEqual([expect.stringMatching(SEALED)])
    expect([browser.sid() === sid, sessions.get(browser.sid()!)]).toEqual([false, 'signed'])
  })

  it('Odoo rotating on the bus reaches the signed-in browser sealed', async () => {
    const browser = new Browser()
    const sid = await browser.signIn()
    rotateOn = '/websocket'
    const answer = await browser.upgrade()
    expect(answer.status).toBe(101)
    expect(sessionLines(answer)).toEqual([expect.stringMatching(SEALED)])
    expect(browser.sid()).not.toBe(sid)
  })

  it('a look-alike next to a valid session neither locks it out nor replaces it', async () => {
    const browser = new Browser()
    const sid = await browser.signIn()
    const real = `__Host-session_id=${browser.jar.get('__Host-session_id')}`
    for (const planted of ['session_id =x', 'session_id\u00a0=x', '"session_id"=x', 'session_id\t=x', '__Host-session_id\u00a0=x']) {
      for (const cookie of [`${planted}; ${real}`, `${real}; ${planted}`]) {
        for (const path of ['/api/v1/me', '/api/v1/projects', LOGO]) {
          calls = []
          expect((await browser.send('GET', path, { cookie })).status, `${JSON.stringify(cookie.slice(0, 30))} ${path}`).toBe(200)
          for (const call of calls) expect(call.cookie).toBe(`session_id=${sid}`)
        }
      }
    }
  })
})

describe('where a sign-in comes from', () => {
  const credentials = { login: 'user@acme.com.sa', password: PASSWORD }

  it('password step: Odoo sees the edge address and the device pair', async () => {
    const browser = new Browser()
    browser.jar.set('__Host-liwan_device', DEVICE)
    expect((await browser.login()).status).toBe(200)
    expect(origins).toEqual([{ path: '/web/session/authenticate', address: browser.address }])
    expect(calls.map(call => call.cookie)).toEqual([`liwan_device=${DEVICE}`])
  })

  it('a browser\'s own X-Forwarded-For names no address', async () => {
    const browser = new Browser()
    const answer = await browser.send('POST', '/api/auth/login', { body: credentials, headers: { 'x-forwarded-for': '203.0.113.99' } })
    expect(answer.status).toBe(200)
    expect(origins).toEqual([{ path: '/web/session/authenticate', address: browser.address }])
    origins = []
    await new Browser(tenant.host, '').send('POST', '/api/auth/login', { body: credentials, headers: { 'x-forwarded-for': '203.0.113.99' } })
    expect(origins).toEqual([{ path: '/web/session/authenticate' }])
  })

  it('without address or device the password step still works', async () => {
    const browser = new Browser(tenant.host, '')
    const answer = await browser.login()
    expect([answer.status, answer.body]).toEqual([200, { ok: false, mfa: 'code' }])
    expect(origins).toEqual([{ path: '/web/session/authenticate' }])
    expect(calls.map(call => call.cookie)).toEqual([''])
  })

  /** The sign-in as the web server receives it, past the edge and the guard that would refuse such a header first. */
  const webSignIn = (address: string | string[]) => new Promise<number>((resolve, reject) => {
    const body = JSON.stringify(credentials)
    const req = http.request(new URL('/api/auth/login', webUrl), {
      method: 'POST',
      headers: {
        host: tenant.host, 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1', 'sec-fetch-site': 'same-origin',
        'content-type': 'application/json', 'content-length': String(Buffer.byteLength(body)), 'x-liwan-client-ip': address,
      },
    }, (res) => { res.resume(); res.on('end', () => resolve(res.statusCode!)) })
    req.on('error', reject)
    req.end(body)
  })

  it.each([
    '', 'not-an-ip', 'fe80::1%en0', '192.0.2.1:80', '192.0.2.1, 192.0.2.2', ['192.0.2.1', '192.0.2.2'],
  ])('an address header of %j is not forwarded and the sign-in still works', async (address) => {
    expect(await webSignIn(address)).toBe(200)
    expect(webHops).toEqual([{ path: '/web/session/authenticate' }])
    expect(origins).toEqual([{ path: '/web/session/authenticate' }])
  })

  it('only the password step sends the address on', async () => {
    const browser = new Browser()
    await browser.login()
    await browser.send('GET', '/api/auth/channels')
    await browser.send('POST', '/api/auth/code', { body: { channel: 'email' } })
    await browser.verify()
    await browser.send('GET', '/api/v1/projects')
    await browser.logout()
    expect(webHops.map(hop => hop.path)).toEqual([
      '/web/session/authenticate', '/api/v1/auth/channels', '/api/v1/auth/code', '/api/v1/auth/verify', '/api/v1/me', '/api/v1/projects', '/web/session/destroy',
    ])
    expect(webHops.filter(hop => hop.address !== undefined)).toEqual([{ path: '/web/session/authenticate', address: browser.address }])
  })
})

describe('how long a session lasts', () => {
  const HOUR = 60 * 60
  const DAY = 24 * HOUR
  const SIGNED_IN_AT = 1_800_000_000
  /** Moves every clock of the test to the given number of seconds after the sign-in. */
  const wait = (seconds: number) => vi.setSystemTime((SIGNED_IN_AT + seconds) * 1000)
  const ask = (browser: Browser) => browser.send('GET', '/api/v1/projects')
  const signedInBrowser = async (host = tenant.host) => {
    vi.useFakeTimers({ toFake: ['Date'], now: SIGNED_IN_AT * 1000 })
    quiet = true
    const browser = new Browser(host)
    if (host === demo.host) await browser.send('POST', '/api/commercial/demo/enter', { body: { token: 't'.repeat(43) } })
    else await browser.signIn()
    return browser
  }

  it('a browser idle for eight hours is asked to sign in again', async () => {
    const browser = await signedInBrowser()
    wait(8 * HOUR - 1)
    expect((await ask(browser)).status).toBe(200)
    const idle = await signedInBrowser()
    wait(8 * HOUR)
    expect((await ask(idle)).status).toBe(401)
  })

  it('a browser in use stays signed in through rotations until day seven, and its sign-in time never moves', async () => {
    const browser = await signedInBrowser()
    const sids = new Set([browser.sid()])
    for (let at = 3 * HOUR; at < 7 * DAY; at += 3 * HOUR) {
      wait(at)
      if (at % (24 * HOUR) === 0) rotateOn = '/api/v1/projects'
      expect((await ask(browser)).status, `${at / HOUR} hours`).toBe(200)
      expect(browser.session()!.startedAt).toBe(SIGNED_IN_AT)
      sids.add(browser.sid())
    }
    // One rotation on each of the six full days; the hours between them live on the guard's own renewals.
    expect(sids.size).toBe(7)
    wait(7 * DAY - 1)
    expect((await ask(browser)).status).toBe(200)
    wait(7 * DAY)
    expect((await ask(browser)).status).toBe(401)
    await browser.signIn()
    expect(browser.session()!.startedAt).toBe(SIGNED_IN_AT + 7 * DAY)
  })

  it('a sign-in over an envelope that still opens starts seven new days; a wrong password changes nothing', async () => {
    const browser = await signedInBrowser()
    const old = browser.sid()!
    const startedAt = SIGNED_IN_AT - 6 * DAY - 17 * HOUR
    browser.jar.set('__Host-session_id', codec.seal(old, tenant, startedAt))
    expect((await browser.login('wrong')).status).toBe(401)
    expect(browser.session()).toMatchObject({ sid: old, startedAt })
    calls = []
    await browser.login()
    // Odoo is told which session the sign-in replaces.
    expect(calls.map(call => [call.path, call.cookie])).toEqual([['/web/session/authenticate', `session_id=${old}`]])
    await browser.verify()
    expect(browser.session()!.startedAt).toBe(SIGNED_IN_AT)
    wait(8 * HOUR - 1)
    expect((await ask(browser)).status).toBe(200)
  })

  /** A public call that never names the session to Odoo, held there until `finish`: the late reply of a tab that woke up. */
  const lateReply = async (browser: Browser) => {
    let entered!: () => void
    let resume!: () => void
    const reached = new Promise<void>(resolve => { entered = resolve })
    heldCall = { path: '/api/v1/public/account/password/forgot', entered, resume: new Promise<void>(resolve => { resume = resolve }) }
    const reply = browser.send('POST', heldCall.path, { body: { email: 'user@acme.com.sa' } })
    await reached
    return { finish: () => { resume(); return reply } }
  }

  it('a late reply does not put back the session Odoo rotated meanwhile', async () => {
    const browser = await signedInBrowser()
    const old = browser.sid()
    wait(5 * HOUR)
    const late = await lateReply(browser)
    rotateOn = '/api/v1/projects'
    await ask(browser)
    const rotated = browser.sid()
    expect(rotated).not.toBe(old)
    const reply = await late.finish()
    expect([reply.status, sessionLines(reply), browser.sid()]).toEqual([200, [], rotated])
  })

  it('the same reply before the rotation renews the session, and the rotated one replaces it', async () => {
    const browser = await signedInBrowser()
    const old = browser.sid()
    wait(5 * HOUR)
    const reply = await (await lateReply(browser)).finish()
    expect([reply.status, sessionLines(reply).length, browser.sid()]).toEqual([200, 1, old])
    rotateOn = '/api/v1/projects'
    await ask(browser)
    expect(browser.sid()).not.toBe(old)
    expect(browser.session()!.startedAt).toBe(SIGNED_IN_AT)
  })

  it('a late reply does not bring back a session that signed out', async () => {
    const browser = await signedInBrowser()
    wait(5 * HOUR)
    const late = await lateReply(browser)
    expect((await browser.logout()).status).toBe(204)
    const reply = await late.finish()
    expect([reply.status, sessionLines(reply), browser.sid()]).toEqual([200, [], undefined])
  })

  it('a demo session keeps its one day', async () => {
    const browser = await signedInBrowser(demo.host)
    wait(DAY - 1)
    expect((await ask(browser)).status).toBe(200)
    const visitor = await signedInBrowser(demo.host)
    wait(DAY)
    expect((await ask(visitor)).status).toBe(401)
  })
})

describe('sources that give a caller without a session nothing', () => {
  const planted = ['', 'session_id=planted', 'session_id =planted', 'session_id\u00a0=planted']

  it.each(planted)('anonymous calls (cookie %j) are answered without a session cookie', async (cookie) => {
    const browser = new Browser()
    const requests: [string, string, unknown, number][] = [
      ['GET', LOGO, undefined, 200],
      ['GET', '/api/auth/channels', undefined, 401],
      ['POST', '/api/auth/code', { channel: 'email' }, 401],
      ['POST', '/api/auth/verify', { code: '123456' }, 401],
      ['POST', '/api/auth/device', {}, 401],
      ['GET', '/api/v1/auth/channels', undefined, 401],
      ['POST', '/api/v1/auth/code', { channel: 'email' }, 401],
      ['POST', '/api/v1/auth/verify', { code: '123456' }, 401],
      ['POST', '/api/v1/auth/device', {}, 401],
      // Account recovery: the public namespace, cookie-free both ways.
      ['POST', '/api/v1/public/account/password/forgot', { email: 'user@acme.com.sa' }, 200],
      ['POST', '/api/v1/public/account/password/reset', { token: 'x', password: 'y' }, 200],
    ]
    for (const [method, path, body, status] of requests) {
      const answer = await browser.send(method, path, { body, cookie })
      expect([answer.status, sessionLines(answer)], `${method} ${path}`).toEqual([status, []])
    }
    expect(browser.jar.size).toBe(0)
  })
})
