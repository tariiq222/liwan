import http from 'node:http'
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, createRouter, defineEventHandler, toNodeListener } from 'h3'

// Browser -> real shared guard -> real tenant middleware + support BFF -> real guard -> synthetic Odoo.
// Only Odoo's durable redemption and authority are stubbed; session envelopes and both HTTP hops are real.
const TOKEN = 'synthetic-support-edge-proxy-'.repeat(3)
const KEYS = { test: 'synthetic-support-edge-key-'.repeat(3) }
const ORIGIN = 'https://team.example.test'
const TICKET = 'key.syntheticpayload.syntheticsignature'
const RAW_SID = 'synthetic-native-support-session'
const tenant = { host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }
type Call = { path: string; headers: http.IncomingHttpHeaders; body: string }
type Answer = { status: number; headers: http.IncomingHttpHeaders; text: string }
let root: string
let registryPath: string
let guardUrl = ''
let codec: { seal(sid: string, tenant: object): string; open(value: string, tenant: object): { sid: string } }
let calls: Call[] = []
let redeemed = false
let revoked = false
const servers: http.Server[] = []
const listen = async (server: http.Server) => {
  servers.push(server)
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return `http://127.0.0.1:${(server.address() as { port: number }).port}`
}

beforeAll(async () => {
  root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-support-edge-')))
  registryPath = join(root, 'registry.json')
  writeFileSync(registryPath, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [tenant] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registryPath); vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '')
  vi.stubEnv('LIWAN_SUPPORT_BROWSER_ORIGIN', ORIGIN)
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: guardUrl }))

  const odooUrl = await listen(http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    const body = Buffer.concat(chunks).toString()
    calls.push({ path: req.url!, headers: req.headers, body })
    res.setHeader('content-type', 'application/json')
    if (req.url === '/api/v1/auth/support/enter') {
      if (redeemed || req.headers.cookie || req.headers.origin || req.headers['sec-fetch-site'] || req.headers['x-liwan-support-entry'] !== 'server-to-server' || body !== `{"token":"${TICKET}"}`) {
        res.writeHead(403); res.end('{"code":"forbidden","message":"Refused"}'); return
      }
      redeemed = true
      res.setHeader('set-cookie', `session_id=${RAW_SID}; HttpOnly; Path=/; SameSite=Lax; Max-Age=604800`)
      res.end('{"ok":true}'); return
    }
    if (revoked) { res.writeHead(403); res.end('{"code":"forbidden","message":"Revoked"}'); return }
    if ([`session_id=${RAW_SID}`, 'session_id=existing-customer-session'].includes(req.headers.cookie ?? '')) res.end('{"id":7,"company":{"id":1}}')
    else { res.writeHead(401); res.end('{"code":"unauthorized","message":"Refused"}') }
  }))
  const router = createRouter({ preemptive: true })
  router.post('/api/auth/support/enter', (await import('../../api/auth/support/enter.post')).default)
  router.use('/api/v1/**', (await import('../../routes/api/v1/[...path]')).default)
  const app = createApp()
  app.use((await import('../../middleware/tenant-boundary')).default)
  app.use(router.handler)
  const webUrl = await listen(http.createServer(toNodeListener(app)))
  const { createGuard, sessionCodec } = await import('../../../../../deploy/shared/guard.mjs')
  codec = sessionCodec(KEYS, 'test')
  guardUrl = await listen(createGuard({ registryPath, proxyToken: TOKEN, keys: KEYS, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, releaseRoutesDir: undefined, releaseAssetsDir: undefined }))
})

beforeEach(() => { calls = []; redeemed = false; revoked = false })
afterAll(async () => {
  for (const server of servers) { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())) }
  rmSync(root, { recursive: true, force: true })
  vi.unstubAllGlobals(); vi.unstubAllEnvs()
})

function request(path = '/api/auth/support/enter', headers: Record<string, string> = {}, body: string | null = `token=${TICKET}`): Promise<Answer> {
  return new Promise((resolve, reject) => {
    const req = http.request(guardUrl, { path, method: body === null ? 'GET' : 'POST', headers: {
      host: tenant.host, origin: ORIGIN, 'sec-fetch-site': 'same-site', 'sec-fetch-mode': 'navigate', 'sec-fetch-dest': 'document',
      'content-type': 'application/x-www-form-urlencoded', ...headers,
    } }, res => {
      const chunks: Buffer[] = []; res.on('data', chunk => chunks.push(Buffer.from(chunk)))
      res.on('end', () => resolve({ status: res.statusCode!, headers: res.headers, text: Buffer.concat(chunks).toString() }))
    })
    req.on('error', reject); req.end(body ?? undefined)
  })
}

function cookiePair(answer: Answer) { return answer.headers['set-cookie']?.[0]?.split(';', 1)[0] ?? '' }

describe('support entry through the shared edge', () => {
  it('seals a new Odoo session on the internal hop, exposes one host cookie and keeps normal authenticated calls working', async () => {
    const spies = (['log', 'info', 'warn', 'error', 'debug'] as const).map(level => vi.spyOn(console, level).mockImplementation(() => {}))
    try {
      const entered = await request()
      expect(entered.status).toBe(303)
      expect(entered.headers.location).toBe('/')
      expect(entered.headers['cache-control']).toBe('no-store')
      expect(entered.headers['referrer-policy']).toBe('no-referrer')
      expect(entered.headers['set-cookie']).toHaveLength(1)
      expect(entered.headers['set-cookie']![0]).toMatch(/^__Host-session_id=[\w-]+\.[\w-]+; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=\d+$/)
      const pair = cookiePair(entered)
      const sealed = pair.slice('__Host-session_id='.length)
      expect(codec.open(sealed, tenant).sid).toBe(RAW_SID)
      expect(entered.text + JSON.stringify(entered.headers)).not.toContain(RAW_SID)
      expect(calls).toHaveLength(1)
      expect(calls[0]).toMatchObject({ path: '/api/v1/auth/support/enter', headers: { host: tenant.database, 'x-liwan-support-entry': 'server-to-server' } })
      for (const name of ['cookie', 'authorization', 'origin', 'sec-fetch-site', 'sec-fetch-mode', 'sec-fetch-dest']) expect(calls[0]!.headers[name], name).toBeUndefined()

      calls = []
      expect((await request('/api/v1/me', { cookie: pair }, null)).status).toBe(200)
      expect(calls.length).toBeGreaterThan(0)
      expect(calls.every(call => call.headers.cookie === `session_id=${RAW_SID}`)).toBe(true)
      // Even after the web admission accepted it, Odoo's next request still refuses revoked authority.
      revoked = true; calls = []
      expect((await request('/api/v1/me', { cookie: pair }, null)).status).toBe(403)
      expect(calls.length).toBeGreaterThan(0)
      const logged = JSON.stringify(spies.flatMap(spy => spy.mock.calls))
      for (const secret of [TICKET, RAW_SID, sealed]) expect(logged).not.toContain(secret)
    } finally { spies.forEach(spy => spy.mockRestore()) }
  })

  it('refuses overwriting a current customer cookie before redemption and preserves that ordinary session', async () => {
    const cookie = `__Host-session_id=${codec.seal('existing-customer-session', tenant)}`
    const entered = await request(undefined, { cookie })
    expect(entered.status).toBe(403)
    expect(entered.headers['set-cookie']).toBeUndefined()
    expect(calls).toEqual([])
    expect((await request('/api/v1/me', { cookie }, null)).status).toBe(200)
  })

  it('keeps replay generic and does not emit another cookie', async () => {
    expect((await request()).status).toBe(303)
    calls = []
    const replay = await request()
    expect(replay.status).toBe(403)
    expect(replay.headers['set-cookie']).toBeUndefined()
    expect(replay.text).not.toContain(TICKET)
    expect(replay.text).not.toContain(RAW_SID)
  })

  it.each([
    { 'sec-fetch-site': 'cross-site' }, { origin: 'https://evil.test' },
    { 'x-liwan-support-entry': 'server-to-server' }, { 'x_liwan_support_entry': 'server-to-server' },
  ] as Record<string, string>[])('refuses browser spoofing or hidden Lax sessions: %j', async headers => {
    const answer = await request(undefined, headers)
    expect(answer.status).toBe(403)
    expect(answer.headers['set-cookie']).toBeUndefined()
    expect(calls).toEqual([])
  })

  it('never admits a browser directly to the upstream support API even with a signed-in customer cookie', async () => {
    const cookie = `__Host-session_id=${codec.seal('existing-customer-session', tenant)}`
    const answer = await request('/api/v1/auth/support/enter', { cookie, 'content-type': 'application/json', origin: `https://${tenant.host}`, 'sec-fetch-site': 'same-origin' }, `{"token":"${TICKET}"}`)
    expect([403, 404]).toContain(answer.status)
    expect(answer.headers['set-cookie']).toBeUndefined()
    expect(calls).toEqual([])
  })
})
