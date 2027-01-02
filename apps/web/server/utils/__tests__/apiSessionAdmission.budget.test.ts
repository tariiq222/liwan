import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, createError, createRouter, defineEventHandler, getCookie, getHeader, getMethod, getRequestURL, setCookie, setResponseHeader, setResponseStatus, toNodeListener, toWebHandler } from 'h3'
import { ApiErrorSchema } from '../../../../../packages/contracts/src/common/error'
import { createGuard, hopCookies, sessionCodec } from '../../../../../deploy/shared/guard.mjs'
import { createKeyedBudget } from '../apiSessionBudget'
import { assertSameSiteJson } from '../same-site'

const CAPACITY = 300
const REFILL_PER_SECOND = 5
const IDLE_MS = 60_000
const START = 1_000_000

describe('keyed budget', () => {
  const create = (maxKeys: number, perMinute = CAPACITY) => createKeyedBudget({ capacity: perMinute, refillPerSecond: perMinute / 60, maxKeys })
  const spend = (budget: ReturnType<typeof createKeyedBudget>, key: string, count: number, now: number) =>
    Array.from({ length: count }, () => budget.charge(key, now)).filter(Boolean).length

  it('admits a burst of the capacity, refuses the next request and refills five a second', () => {
    const budget = create(8)
    expect(spend(budget, 'a', CAPACITY + 1, START)).toBe(CAPACITY)
    expect(spend(budget, 'a', REFILL_PER_SECOND + 1, START + 1_000)).toBe(REFILL_PER_SECOND)
  })

  it('follows a raised value in burst, refill and the same idle minute', () => {
    const budget = create(8, 1_200)
    expect(spend(budget, 'a', 1_201, START)).toBe(1_200)
    expect(spend(budget, 'a', 21, START + 1_000)).toBe(20)
    budget.charge('b', START + 1_000 + IDLE_MS)
    expect(budget.stats().keys).toBe(1)
  })

  it('never refuses a sustained five a second, even from an empty bucket', () => {
    const budget = create(8)
    spend(budget, 'a', CAPACITY, START)
    const interval = 1_000 / REFILL_PER_SECOND
    const answers = Array.from({ length: 1_000 }, (_, index) => budget.charge('a', START + (index + 1) * interval))
    expect(answers).not.toContain(false)
  })

  it('admits at most twice the capacity in one minute', () => {
    const budget = create(8)
    let admitted = 0
    for (let ms = 0; ms < 60_000; ms += 50) admitted += spend(budget, 'a', 1, START + ms)
    expect(admitted).toBeGreaterThan(CAPACITY)
    expect(admitted).toBeLessThanOrEqual(2 * CAPACITY)
  })

  it('refuses without spending, so refused attempts do not delay the refill', () => {
    const budget = create(8)
    spend(budget, 'a', CAPACITY, START)
    for (let ms = 10; ms < 200; ms += 10) expect(budget.charge('a', START + ms)).toBe(false)
    expect(budget.charge('a', START + 200)).toBe(true)
  })

  it('takes a clock that goes back as no time passed, and refills an empty bucket from there', () => {
    const budget = create(8)
    spend(budget, 'a', CAPACITY - 1, START)
    expect(spend(budget, 'a', 2, START - 5_000)).toBe(1)
    expect(budget.charge('a', START - 60_000)).toBe(false)
    expect(spend(budget, 'a', REFILL_PER_SECOND + 1, START - 59_000)).toBe(REFILL_PER_SECOND)
    expect(budget.isEmpty('a', START - 120_000)).toBe(true)
    expect(budget.isEmpty('a', START - 119_000)).toBe(false)
  })

  it('refills by the monotonic clock when the wall clock steps back', () => {
    vi.useFakeTimers({ toFake: ['Date', 'performance'] })
    try {
      const budget = create(8)
      for (let index = 0; index < CAPACITY; index++) budget.charge('a')
      vi.setSystemTime(Date.now() - 3_600_000)
      vi.advanceTimersByTime(1_000)
      expect(Array.from({ length: REFILL_PER_SECOND + 1 }, () => budget.charge('a'))).toEqual([...Array(REFILL_PER_SECOND).fill(true), false])
    } finally { vi.useRealTimers() }
  })

  it('reports an empty bucket with its refill applied, without creating, charging or reordering an entry', () => {
    const budget = create(2)
    expect(budget.isEmpty('a', START)).toBe(false)
    expect(budget.stats().keys).toBe(0)
    spend(budget, 'a', CAPACITY, START)
    budget.charge('b', START)
    expect(budget.isEmpty('a', START + 199)).toBe(true)
    for (let ask = 0; ask < 3; ask++) expect(budget.isEmpty('a', START + 200)).toBe(false)
    expect(spend(budget, 'a', 2, START + 200)).toBe(1)
    // `b` is now the least recently charged; asking about it does not save it from eviction.
    spend(budget, 'b', CAPACITY, START + 200)
    budget.charge('a', START + 400)
    expect(budget.isEmpty('b', START + 200)).toBe(true)
    budget.charge('c', START + 400)
    expect(budget.isEmpty('b', START + 200)).toBe(false)
  })

  it('keeps the map at its cap and evicts the least recently charged key, which starts full again', () => {
    const budget = create(3)
    spend(budget, 'a', CAPACITY, START)
    spend(budget, 'b', CAPACITY, START + 1)
    spend(budget, 'c', 1, START + 2)
    // `a` was created first but is charged again, so `b` is now the least recently charged.
    expect(budget.charge('a', START + 200)).toBe(true)
    budget.charge('d', START + 200)
    expect(budget.stats().keys).toBe(3)
    expect(budget.charge('a', START + 200)).toBe(false)
    expect(spend(budget, 'b', CAPACITY + 1, START + 200)).toBe(CAPACITY)
    for (let index = 0; index < 50; index++) budget.charge(`extra-${index}`, START + 201)
    expect(budget.stats().keys).toBe(3)
  })

  it('drops an entry idle for a minute and keeps one that is not', () => {
    const budget = create(8)
    budget.charge('idle', START)
    budget.charge('recent', START + 1)
    budget.charge('other', START + IDLE_MS)
    expect(budget.stats().keys).toBe(2)
    budget.charge('other', START + IDLE_MS + 1)
    expect(budget.stats().keys).toBe(1)
  })
})

const PROXY_TOKEN = 'synthetic-session-budget-token'.repeat(3)
const TASKS = '/api/v1/tasks'
const HOST_A = 'a.example.test'
const HOST_B = 'b.example.test'
type Reply = { status: number, retryAfter?: string, data?: unknown }
/** Waits for socket events; `vi.waitFor` would advance the frozen clock and refill the bucket. */
const until = async (condition: () => boolean) => { while (!condition()) await new Promise(resolve => setImmediate(resolve)) }
/** Lets every request that already arrived reach the point where it waits. */
const settle = async () => { for (let turn = 0; turn < 10; turn++) await new Promise(resolve => setImmediate(resolve)) }
const CLIENT = '203.0.113.7'
type CallOptions = { host?: string, cookie?: string, path?: string, method?: string, headers?: Record<string, string>, body?: string, upload?: 'complete' | 'stalled', clientIp?: string, proxyToken?: string }
type BudgetOptions = Parameters<typeof createKeyedBudget>[0]
/** The probes one client address may start. */
const CHECKS: BudgetOptions = { capacity: 60, refillPerSecond: 3, maxKeys: 4_096 }

/** The session the next hop reads from a raw header: the shared guard's own pairs, or werkzeug's parsing in Odoo (names and
 * values stripped, quoted values unescaped, first pair wins, no percent-decoding). */
const sessionReadBy = {
  shared: (header = '') => {
    const sessions = hopCookies(header, true).filter((pair: string) => pair.startsWith('session_id='))
    return sessions.length === 1 ? sessions[0]!.slice('session_id='.length) : undefined
  },
  dedicated: (header = '') => {
    const pair = Buffer.from(header, 'latin1').toString().split(';').find(item => item.split('=')[0]!.replace(/^[\s\x85]+|[\s\x85]+$/g, '') === 'session_id')
    const value = pair?.slice(pair.indexOf('=') + 1).trim()
    return value?.startsWith('"') ? value.slice(1, -1).replace(/\\([0-3][0-7]{2}|.)/g, (_, code: string) => code.length === 3 ? String.fromCharCode(parseInt(code, 8)) : code) : value
  },
}

const TARGETS = ['a', 'b'].map(id => ({ host: `${id}.example.test`, tenantId: id, database: `db_${id}`, filestore: `db_${id}`, registryRevision: 1, enabled: true }))
const DEMO_ID = '0a1b2c3d4e5f'
const DEMO_HOST = `demo-${DEMO_ID}.example.test`
const DEMO_TARGET = { host: DEMO_HOST, tenantId: `demo_${DEMO_ID}`, database: `liwan_demo_${DEMO_ID}`, filestore: `liwan_demo_${DEMO_ID}`, registryRevision: 1, enabled: true }
const SEAL_KEYS = { test: 'synthetic-session-budget-seal-key-'.repeat(2) }
/** The guard's own envelope of one session id, sealed the given number of seconds ago. */
const seal = (sid: string, secondsAgo = 0, target = TARGETS[0]): string => sessionCodec(SEAL_KEYS, 'test', () => Math.floor(Date.now() / 1000) - secondsAgo).seal(sid, target)
/** Whether the upstream knows a session: by Odoo's id, or by an envelope the guard's codec opens. */
function isKnownSession(value = ''): boolean {
  if (!value.includes('.')) return value.startsWith('verified')
  try { return sessionCodec(SEAL_KEYS, 'test').open(value, TARGETS[0]).sid.startsWith('verified') } catch { return false }
}

const CSRF = 'c'.repeat(40)
const COMPANY_HEADER = 'x-liwan-expected-company-id'
type OwnRoute = { method: string, path: string, body?: object, demo?: boolean, status: number, odoo: string[] }
const ME_CALL = 'GET /api/v1/me'
const TOOLS_CALL = 'GET /api/v1/ai/tools'
const CONFIG_CALLS = ['POST /api/v1/ai/config/authorize', ME_CALL]
/** Every route of the web server itself that asks Odoo about the caller's session, with the Odoo calls it makes for an admitted
 * request. No AI service is configured, so the AI routes stop there with 503, after those calls. */
const OWN_ROUTES: OwnRoute[] = [
  { method: 'GET', path: '/api/commercial/v1/subscription', status: 200, odoo: [ME_CALL] },
  { method: 'POST', path: '/api/commercial/v1/quotes', body: { kind: 'new' }, status: 200, odoo: [ME_CALL] },
  { method: 'POST', path: '/api/commercial/demo/quote', body: { company: 'New Co', activity: 'Retail', contact: 'registered' }, demo: true, status: 202, odoo: [ME_CALL] },
  { method: 'GET', path: '/api/feedback/config', status: 200, odoo: [ME_CALL] },
  { method: 'POST', path: '/api/feedback', body: { type: 'feedback', subject: 'Slow list', body: 'It takes long.', page: '/crm/leads' }, status: 201, odoo: [ME_CALL] },
  { method: 'PATCH', path: '/api/me/profile', body: { lang: 'ar_001' }, status: 200, odoo: ['PATCH /api/v1/me/profile'] },
  { method: 'GET', path: '/api/ai/config', status: 503, odoo: ['GET /api/v1/ai/settings', ME_CALL] },
  { method: 'PUT', path: '/api/ai/config/key', body: { provider: 'openrouter', model: 'm', api_key: 'synthetic' }, status: 503, odoo: CONFIG_CALLS },
  { method: 'DELETE', path: '/api/ai/config/key', status: 503, odoo: CONFIG_CALLS },
  { method: 'PUT', path: '/api/ai/config/retention', body: { retention_days: 30 }, status: 503, odoo: CONFIG_CALLS },
  { method: 'PUT', path: '/api/ai/config/leaver-retention', body: { leaver_retention_days: 30 }, status: 503, odoo: CONFIG_CALLS },
  { method: 'GET', path: '/api/ai/memory', status: 503, odoo: [TOOLS_CALL, ME_CALL] },
  { method: 'DELETE', path: '/api/ai/memory', status: 503, odoo: [TOOLS_CALL, ME_CALL] },
  { method: 'DELETE', path: '/api/ai/memory/5', status: 503, odoo: [TOOLS_CALL, ME_CALL] },
  { method: 'GET', path: '/api/ai/company-memory', status: 503, odoo: ['GET /api/v1/ai/company-memory/authorize', ME_CALL] },
  { method: 'DELETE', path: '/api/ai/company-memory/5', status: 503, odoo: ['POST /api/v1/ai/company-memory/authorize', ME_CALL] },
  { method: 'POST', path: '/api/ai/company-memory/5/approve', status: 503, odoo: ['GET /api/v1/ai/company-memory/authorize', ME_CALL] },
  { method: 'GET', path: '/api/ai/runs', status: 503, odoo: [ME_CALL, TOOLS_CALL] },
  { method: 'POST', path: '/api/ai/runs', body: { message: 'Hello' }, status: 503, odoo: [ME_CALL, TOOLS_CALL] },
  { method: 'GET', path: '/api/ai/runs/r_1', status: 503, odoo: ['GET /api/v1/ai/conversations/r_1/mode', ME_CALL, TOOLS_CALL] },
  { method: 'PATCH', path: '/api/ai/runs/r_1', body: { title: 'Renamed' }, status: 503, odoo: [ME_CALL, TOOLS_CALL] },
  { method: 'POST', path: '/api/ai/runs/r_1/resume', body: { call_id: 'c_1', decision: 'approved' }, status: 503, odoo: [ME_CALL] },
]
const ownRoute = (method: string, path: string) => OWN_ROUTES.find(route => route.method === method && route.path === path)!
/** The request a browser sends to an own route; it always holds the CSRF pair, which the commercial writes check before the session. */
const browserRequest = (route: OwnRoute, session?: string): CallOptions => {
  const host = route.demo ? DEMO_HOST : HOST_A
  return {
    host, path: route.path, method: route.method, body: route.body && JSON.stringify(route.body),
    cookie: [`__Host-liwan_csrf=${CSRF}`, ...(session === undefined ? [] : [`session_id=${session}`])].join('; '),
    headers: { origin: `https://${host}`, 'sec-fetch-site': 'same-origin', 'x-liwan-csrf': CSRF, 'content-type': 'application/json' },
  }
}
const AI_TOOLS = {
  items: [], total: 0, agents: [], blocked_fields: [],
  limits: { tool_calls_per_run: 8, messages_monthly: 100, messages_used: 1, assist_monthly: null, assist_used: 0, policy: { provider_mode: 'platform', consent_signed: true, read_only: null, balance_granted: null, balance_left: null, allowance: null, allowance_left: null, allowance_resets_at: null, blocked: null, blocked_resets_at: null, spend_ceiling: null, spend_this_month: null, output_tokens_per_run: 8000, input_tokens_per_run: 100000 } },
}
/** Odoo's user as `/api/v1/me` answers it on one host. */
const identity = (host = '') => ({
  id: 7, name: 'Sara', login: 'sara@acme.test', email: 'sara@acme.test', lang: 'ar_001', tz: 'Asia/Riyadh', role: 'admin',
  capabilities: ['settings.subscription.manage'], home_capabilities: ['settings.subscription.manage'],
  company: { id: 1, name: 'Acme' }, companies: [{ id: 1, name: 'Acme' }], home_company_id: 1, is_root_company: true,
  platform: { schema_version: 1, policy_revision: 1, is_demo: host === DEMO_HOST, demo_expires_at: host === DEMO_HOST ? '2026-12-24T10:00:00Z' : null, state: 'active', valid_until: null, read_only: false, readable_features: [], writable_features: [] },
})
/** The calls an own route makes to the vendor: the control plane and the feedback intake. */
const VENDOR_CALLS = ['/v1/customer/', '/api/v1/integration/']
/** What the other hops answer an own route: Odoo's application routes, the control plane and the feedback intake. */
function hopAnswer(url: string): [number, object] {
  if (url === '/v1/customer/demo/quote') return [202, { status: 'received' }]
  if (url === '/api/v1/integration/helpdesk/tickets') return [201, { ticket_number: 'HD-1', follow_up_url: 'https://support.example.test/t/HD-1', next_step: 'We will reply.' }]
  if (url === '/api/v1/ai/tools') return [200, AI_TOOLS]
  if (url.endsWith('/mode')) return [200, { mode: null }]
  if (url.endsWith('/company-memory/authorize')) return [200, { company_id: 1 }]
  return [200, {}]
}
/** The routes themselves, mounted under their own paths. */
async function ownRoutes() {
  const customer = (await import('../../api/commercial/v1/[...path]')).default
  return createRouter()
    .use('/api/commercial/v1/**', customer)
    .post('/api/commercial/demo/quote', (await import('../../api/commercial/demo/[action].post')).default)
    .get('/api/feedback/config', (await import('../../api/feedback/config.get')).default)
    .post('/api/feedback', (await import('../../api/feedback/index.post')).default)
    .patch('/api/me/profile', (await import('../../api/me/profile.patch')).default)
    .get('/api/ai/config', (await import('../../api/ai/config/index.get')).default)
    .put('/api/ai/config/key', (await import('../../api/ai/config/key.put')).default)
    .delete('/api/ai/config/key', (await import('../../api/ai/config/key.delete')).default)
    .put('/api/ai/config/retention', (await import('../../api/ai/config/retention.put')).default)
    .put('/api/ai/config/leaver-retention', (await import('../../api/ai/config/leaver-retention.put')).default)
    .get('/api/ai/memory', (await import('../../api/ai/memory/index.get')).default)
    .delete('/api/ai/memory', (await import('../../api/ai/memory/index.delete')).default)
    .delete('/api/ai/memory/:id', (await import('../../api/ai/memory/[id].delete')).default)
    .get('/api/ai/company-memory', (await import('../../api/ai/company-memory/index.get')).default)
    .delete('/api/ai/company-memory/:id', (await import('../../api/ai/company-memory/[id]/index.delete')).default)
    .post('/api/ai/company-memory/:id/approve', (await import('../../api/ai/company-memory/[id]/approve.post')).default)
    .get('/api/ai/runs', (await import('../../api/ai/runs/index.get')).default)
    .post('/api/ai/runs', (await import('../../api/ai/runs/index.post')).default)
    .get('/api/ai/runs/:id', (await import('../../api/ai/runs/[id]/index.get')).default)
    .patch('/api/ai/runs/:id', (await import('../../api/ai/runs/[id]/index.patch')).default)
    .post('/api/ai/runs/:id/resume', (await import('../../api/ai/runs/[id]/resume.post')).default)
}

/** The real routes over HTTP, with the clock frozen and every charge recorded: two tenants of one shared deployment, or one
 * dedicated deployment behind its release boundary. `own` mounts the web server's own routes in front of the `/api/v1` one. */
async function fixture(mode: 'shared' | 'dedicated' = 'shared', lanes = 1, own = false) {
  vi.resetModules()
  vi.useFakeTimers({ toFake: ['Date', 'performance'] })
  const root = mkdtempSync(join(tmpdir(), 'liwan-session-budget-'))
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: TARGETS }))
  writeFileSync(join(root, 'demo-registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [DEMO_TARGET] }))
  writeFileSync(join(root, 'feedback-keys.json'), JSON.stringify({ a: 'synthetic-intake-key-of-tenant-a' }))
  vi.stubEnv('LIWAN_TENANCY_MODE', mode)
  if (mode === 'dedicated') {
    vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', root)
    vi.stubEnv('LIWAN_DEDICATED_PROXY_TOKEN', PROXY_TOKEN)
    vi.stubEnv('LIWAN_RELEASE_TENANT_HOST', HOST_A)
    vi.stubEnv('LIWAN_RELEASE_IDENTITY_REVISION', '1')
  }
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', PROXY_TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', join(root, 'registry.json'))
  vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', join(root, 'demo-registry.json'))
  // One body credit, so a request that needs one while it is held cannot be answered.
  vi.stubEnv('NUXT_ODOO_POOL_SESSION_ACTIVE', '1')
  vi.stubEnv('NUXT_SESSION_CHECK_CONCURRENCY', String(lanes))
  const charged: string[] = []
  let sessions = () => 0
  vi.doMock('../apiSessionBudget', async importOriginal => {
    const original = await importOriginal<typeof import('../apiSessionBudget')>()
    return {
      createKeyedBudget: (options: BudgetOptions) => {
        const budget = original.createKeyedBudget(options)
        if (options.capacity === CHECKS.capacity) return budget
        sessions = () => budget.stats().keys
        return { ...budget, charge: (key: string) => { charged.push(key); return budget.charge(key) } }
      },
    }
  })
  const probed: string[] = []
  // Every request Odoo got, in order: a session check (the one call that asks for an unencoded body), or the call itself.
  const calls: Array<{ call: string, company?: string }> = []
  let me: object = {}
  let hold = false
  let outage = false
  const held: Array<() => void> = []
  const upstream = http.createServer((req, res) => {
    req.resume()
    res.setHeader('content-type', 'application/json')
    const vendor = VENDOR_CALLS.some(prefix => req.url!.startsWith(prefix))
    const check = req.url === '/api/v1/me' && req.headers['accept-encoding'] === 'identity'
    const company = req.headers[COMPANY_HEADER] as string | undefined
    if (!vendor) calls.push({ call: check ? 'check' : `${req.method} ${req.url}`, company })
    // Odoo's `require_expected_company`: the session works in company 1.
    if (company !== undefined && company !== '1') { res.statusCode = 409; res.end(JSON.stringify({ code: 'request_context_changed', message: 'reload' })); return }
    if (req.url !== '/api/v1/me') {
      const [status, answer] = hopAnswer(req.url!)
      res.statusCode = status
      res.end(JSON.stringify(answer))
      return
    }
    probed.push(sessionReadBy[mode](req.headers.cookie) ?? '')
    const respond = () => {
      if (outage) res.statusCode = 503; else
      if (!isKnownSession(sessionReadBy[mode](req.headers.cookie))) res.statusCode = 401
      res.end(JSON.stringify({ ...identity(req.headers.host), ...me }))
    }
    if (hold) held.push(respond); else respond()
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  const odooUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  for (const [name, value] of Object.entries({ assertSameSiteJson, createError, defineEventHandler, getCookie, getHeader, getMethod, getRequestURL, setCookie, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  // The upstream also stands in for the control plane and the feedback intake.
  vi.stubGlobal('useRuntimeConfig', () => ({
    odooUrl, authProxyClientIpHeader: '', aiTokenKey: 'synthetic-ai-token-key-'.repeat(2),
    customerCommercialEnabled: true, customerCommercialControlUrl: odooUrl, customerCommercialServiceKey: 'k'.repeat(48), customerCommercialIssuer: 'customer-web',
    feedbackIntakeUrl: odooUrl, feedbackIntakeKeysFile: join(root, 'feedback-keys.json'),
  }))
  vi.stubGlobal('$fetch', { raw: async (url: string, options: RequestInit) => {
    const response = await fetch(url, options)
    return { ok: response.ok, status: response.status, _data: await response.json() }
  } })
  const h3 = createApp()
  // What the tenant boundary installs in a dedicated deployment; the route revision changes with a release switch.
  const release = { tenantId: 'a', poolId: 'blue', routeRevision: 1, fence: 1 }
  if (mode === 'dedicated') h3.use(defineEventHandler(event => { event.context.liwanRelease = { ...release } }))
  else h3.use((await import('../../middleware/tenant-boundary')).default)
  // Whether the body of each request an own route refused had been read when it was refused.
  const refusedBodyReads: boolean[] = []
  if (own) {
    const routes = await ownRoutes()
    h3.use(defineEventHandler(async event => {
      try { return await routes.handler(event) } catch (error) { refusedBodyReads.push(event.node.req.readableDidRead); throw error }
    }))
  }
  h3.use((await import('../../routes/api/v1/[...path]')).default)
  let arrived = 0
  const app = http.createServer(toNodeListener(h3))
  app.on('request', () => { arrived++ })
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  const port = (app.address() as { port: number }).port

  // An empty address stands for a hop that sent none.
  const boundary = (session: string, host: string, clientIp: string): Record<string, string> => ({
    host, cookie: `session_id=${session}`, 'x-liwan-proxy-token': PROXY_TOKEN, 'x-liwan-tenant-revision': '1',
    ...(clientIp && { 'x-liwan-client-ip': clientIp }),
    ...(mode === 'dedicated' && { 'x-liwan-client-host': host, 'x-liwan-client-proto': 'https' }),
  })
  const call = (session: string, { host = HOST_A, path = TASKS, method, headers: extra, body, upload, clientIp = CLIENT, proxyToken = PROXY_TOKEN, cookie = `session_id=${session}` }: CallOptions = {}) => new Promise<Reply>((resolve, reject) => {
    const headers: http.OutgoingHttpHeaders = { ...boundary(session, host, clientIp), 'x-liwan-proxy-token': proxyToken, cookie, ...extra }
    if (upload) Object.assign(headers, { origin: `https://${host}`, 'x-forwarded-proto': 'https', 'content-type': 'application/json', 'content-length': '2' })
    const request = http.request({ host: '127.0.0.1', port, path, method: method ?? (upload ? 'POST' : 'GET'), headers, agent: false }, response => {
      const chunks: Buffer[] = []
      response.on('data', chunk => chunks.push(chunk))
      response.on('error', reject)
      response.on('end', () => resolve({ status: response.statusCode!, retryAfter: response.headers['retry-after'], data: JSON.parse(Buffer.concat(chunks).toString()).data }))
    })
    request.on('error', reject)
    if (upload === 'stalled') request.write('{'); else request.end(body ?? (upload && '{}'))
  })
  // h3 answers a web request with the same socketless response Nitro gives a call made inside the server.
  const inProcess = toWebHandler(h3)
  return {
    call, charged, calls, refusedBodyReads, app: h3,
    /** What Odoo was sent since the last time this was asked. */
    sent: () => calls.splice(0).map(({ call }) => call),
    /** Changes the user Odoo answers from now on, on every host. */
    become(change: object) { me = change },
    async callInProcess(session: string, { host = HOST_A, path = TASKS, clientIp = CLIENT }: CallOptions = {}) { return (await inProcess(new Request(`http://localhost${path}`, { headers: boundary(session, host, clientIp) }))).status },
    /** The shared guard in front of the web server, taking a browser's request with the address the edge wrote. */
    async guarded() {
      const webUrl = `http://127.0.0.1:${port}`
      const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: PROXY_TOKEN, keys: SEAL_KEYS, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, releaseRoutesDir: undefined, releaseAssetsDir: undefined })
      await new Promise<void>(resolve => guard.listen(0, '127.0.0.1', () => resolve()))
      return {
        status: (sid: string, headers: http.OutgoingHttpHeaders = {}) => new Promise<number>((resolve, reject) => {
          const request = http.request({ host: '127.0.0.1', port: (guard.address() as { port: number }).port, path: TASKS, agent: false,
            headers: { host: HOST_A, cookie: `__Host-session_id=${seal(sid)}`, 'x-liwan-client-ip': CLIENT, ...headers } }, response => { response.resume(); response.on('end', () => resolve(response.statusCode!)) })
          request.on('error', reject)
          request.end()
        }),
        async close() { guard.closeAllConnections(); await new Promise<void>(resolve => guard.close(() => resolve())) },
      }
    },
    switchRelease() { release.routeRevision++; release.fence++ },
    get probes() { return probed.length }, probed, get sessions() { return sessions() }, get arrived() { return arrived }, get held() { return held.length },
    hold() { hold = true }, fail() { outage = true },
    answerOldest() { held.shift()!() },
    release() { hold = false; for (const respond of held.splice(0)) respond() },
    async spend(session: string, count: number) { for (let index = 0; index < count; index++) expect((await call(session)).status).toBe(200) },
    async close() {
      for (const server of [app, upstream]) { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())) }
      rmSync(root, { recursive: true })
    },
  }
}

describe('session budget on the API route', () => {
  afterEach(() => { vi.useRealTimers(); vi.doUnmock('../apiSessionBudget'); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules() })

  const refusal = { status: 429, retryAfter: '1', data: { code: 'rate_limited', message: 'Too many requests. Try again shortly.' } }

  it('refuses request 301 of a burst with rate_limited and Retry-After, then admits five a second', async () => {
    const wire = await fixture()
    try {
      await wire.spend('verified-busy', CAPACITY)
      const refused = await wire.call('verified-busy')
      expect(refused).toEqual(refusal)
      expect(ApiErrorSchema.parse(refused.data)).toEqual(refusal.data)
      vi.advanceTimersByTime(1_000)
      await wire.spend('verified-busy', REFILL_PER_SECOND)
      expect((await wire.call('verified-busy')).status).toBe(429)
    } finally { await wire.close() }
  })

  it('leaves another session of the tenant and the same cookie on another tenant their own budgets', async () => {
    const wire = await fixture()
    try {
      await wire.spend('verified-busy', CAPACITY)
      expect((await wire.call('verified-busy')).status).toBe(429)
      expect((await wire.call('verified-other')).status).toBe(200)
      expect((await wire.call('verified-busy', { host: HOST_B })).status).toBe(200)
      expect(wire.sessions).toBe(3)
      // The boundary accepts any letter case of a host; that must neither open a second budget nor cost a probe.
      const probes = wire.probes
      expect((await wire.call('verified-busy', { host: HOST_A.toUpperCase() })).status).toBe(429)
      expect(wire.probes).toBe(probes)
    } finally { await wire.close() }
  })

  it.each([['verified', 200], ['forged', 401]] as const)('probes a %s session once for every spelling of its host', async (session, status) => {
    const wire = await fixture()
    try {
      for (const host of [HOST_A, HOST_A.toUpperCase(), 'A.example.test']) expect((await wire.call(session, { host })).status).toBe(status)
      expect(wire.probes).toBe(1)
    } finally { await wire.close() }
  })

  it('refuses a drained session before any probe, however its host or envelope is spelled', async () => {
    const wire = await fixture()
    try {
      await wire.spend(seal(SID), CAPACITY)
      const { length } = wire.charged
      const retries: Array<[string, CallOptions]> = [
        [seal(SID), { host: 'A.example.test' }], [seal(SID), { host: 'a.EXAMPLE.test' }],
        [seal(SID, 1), {}], [seal(SID, 2), { path: '/api/v1/me' }], [SID, {}],
        [seal(SID, 3), {}], [seal(SID, 3), {}],
      ]
      for (const [session, options] of retries) expect(await wire.call(session, options)).toEqual(refusal)
      expect([wire.probes, wire.charged.length, wire.sessions]).toEqual([1, length, 1])
    } finally { await wire.close() }
  })

  it('refuses a drained session on another client address before any probe', async () => {
    const wire = await fixture('dedicated')
    try {
      await wire.spend('verified-roaming', CAPACITY)
      expect(await wire.call('verified-roaming', { clientIp: '198.51.100.9' })).toEqual(refusal)
      expect(wire.probes).toBe(1)
    } finally { await wire.close() }
  })

  it('admits a drained session again after the refill, still from the verified cache', async () => {
    const wire = await fixture()
    try {
      await wire.spend('verified-busy', CAPACITY)
      for (let attempt = 0; attempt < 3; attempt++) expect((await wire.call('verified-busy')).status).toBe(429)
      vi.advanceTimersByTime(1_000 / REFILL_PER_SECOND)
      await wire.spend('verified-busy', 1)
      expect(await wire.call('verified-busy')).toEqual(refusal)
      expect(wire.probes).toBe(1)
    } finally { await wire.close() }
  })

  it('keeps one budget for a session across client addresses and a release switch, which alone verifies it anew', async () => {
    const wire = await fixture('dedicated')
    try {
      await wire.spend('verified-roaming', CAPACITY - 2)
      expect((await wire.call('verified-roaming', { clientIp: '198.51.100.9' })).status).toBe(200)
      wire.switchRelease()
      expect((await wire.call('verified-roaming')).status).toBe(200)
      expect([wire.probes, wire.sessions]).toEqual([2, 1])
      expect(await wire.call('verified-roaming', { clientIp: '198.51.100.10' })).toEqual(refusal)
    } finally { await wire.close() }
  })

  // The shape of a real Odoo session id: 84 URL-safe base64 characters.
  const SID = `verified_-${'aB3'.repeat(24)}xy`.padEnd(84, '0')
  const OTHER = `decoy_-${'zY9'.repeat(24)}`.padEnd(84, '1')

  // A cold GET /me sends the caller's own cookie header to Odoo, so a spelling only Odoo understands would be verified there.
  describe.each(['shared', 'dedicated'] as const)('spellings of one session in %s mode', mode => {
    it.each([
      ['quoted', `session_id="${SID}"`],
      ['backslash-escaped', `session_id="\\${SID}"`],
      ['octal-escaped', `session_id="\\${SID.charCodeAt(0).toString(8)}${SID.slice(1)}"`],
      ['percent-encoded', `session_id=%${SID.charCodeAt(0).toString(16)}${SID.slice(1)}`],
      ['spaced', `session_id= ${SID}`],
      ['duplicated', `session_id=${SID}; session_id=${SID}`],
      ['shadowed by a decoy before it', `session_id=${OTHER}; session_id=${SID}`],
      ['shadowed by a decoy after it', `session_id=${SID}; session_id=${OTHER}`],
      ['shadowed by a spaced name', `session_id =${OTHER}; session_id=${SID}`],
      ['hidden behind a Unicode space', `session_id\xc2\x85=${SID}; session_id=${OTHER}`],
    ])('refuses the session %s before any probe or charge', async (_spelling, cookie) => {
      const wire = await fixture(mode)
      try {
        for (const path of ['/api/v1/me', TASKS]) {
          const reply = await wire.call('', { cookie, path })
          expect([reply.status, reply.data]).toEqual([401, { code: 'session_required', message: 'A valid session is required.' }])
        }
        expect([wire.probes, wire.charged, wire.sessions]).toEqual([0, [], 0])
      } finally { await wire.close() }
    })

    it('admits the deployment\'s own form of the session among other cookies', async () => {
      const wire = await fixture(mode)
      try {
        const value = mode === 'shared' ? seal(SID) : SID
        for (const path of ['/api/v1/me', TASKS]) expect((await wire.call('', { cookie: `liwan-locale=ar;  session_id=${value} ; __Host-session_id=other`, path })).status).toBe(200)
        expect([wire.probes, wire.charged.length, wire.sessions]).toEqual([1, 2, 1])
      } finally { await wire.close() }
    })
  })

  it('refuses a value outside the alphabet or the length of a session', async () => {
    const wire = await fixture()
    try {
      for (const value of ['', 'verified id', 'verified/id', 'verified.', 'verified.a.b', `verified${'a'.repeat(249)}`, `verified.${'a'.repeat(1_016)}`]) expect((await wire.call(value)).status).toBe(401)
      expect(wire.probes).toBe(0)
    } finally { await wire.close() }
  })

  describe('sealed envelopes', () => {
    // The guard seals a new envelope whenever Odoo sets the session cookie again or a session in use is renewed. Sealing with its real codec makes a new
    // envelope layout fail here instead of handing every envelope its own budget.
    it('charges two envelopes of one session to one budget, and another session to its own', async () => {
      const wire = await fixture()
      try {
        const [older, newer] = [seal(SID, 1), seal(SID)]
        expect(older).not.toBe(newer)
        await wire.spend(older, CAPACITY / 2)
        await wire.spend(newer, CAPACITY / 2)
        expect([wire.probes, wire.sessions]).toEqual([1, 1])
        for (const envelope of [older, newer]) expect(await wire.call(envelope)).toEqual(refusal)
        expect((await wire.call(seal(`${SID}2`))).status).toBe(200)
        expect(wire.sessions).toBe(2)
      } finally { await wire.close() }
    })

    it('keys a raw id by its value, so its envelope names the same budget', async () => {
      const wire = await fixture()
      try {
        await wire.call(SID)
        await wire.call(seal(SID))
        await wire.call(`${SID}2`)
        expect([new Set(wire.charged).size, wire.sessions]).toEqual([2, 2])
        expect(wire.charged[0]).toBe(wire.charged[1])
      } finally { await wire.close() }
    })

    it.each([
      ['a missing field', JSON.stringify([2, 'test', 'a', 1, 1_000, 2_000])],
      ['an extra field', JSON.stringify([2, 'test', 'a', 1, 1_000, 2_000, SID, 'more'])],
      ['the old layout', JSON.stringify([1, 'test', 'a', 1, 2_000, SID])],
      ['another version', JSON.stringify([1, 'test', 'a', 1, 1_000, 2_000, SID])],
      ['a numeric id', JSON.stringify([2, 'test', 'a', 1, 1_000, 2_000, 12345])],
      ['an id in a list', JSON.stringify([2, 'test', 'a', 1, 1_000, 2_000, [SID]])],
      ['an id outside the alphabet', JSON.stringify([2, 'test', 'a', 1, 1_000, 2_000, 'verified id'])],
      ['an object', JSON.stringify({ 0: 2, 6: SID, length: 7 })],
      ['null', 'null'],
      ['broken JSON', `[2,"test","a",1,1000,2000,"${SID}"`],
    ])('refuses an envelope with %s before any probe', async (_layout, payload) => {
      const wire = await fixture()
      try {
        const reply = await wire.call(`${Buffer.from(payload).toString('base64url')}.signature`)
        expect([reply.status, reply.data]).toEqual([401, { code: 'session_required', message: 'A valid session is required.' }])
        expect([wire.probes, wire.charged, wire.sessions]).toEqual([0, [], 0])
      } finally { await wire.close() }
    })

    it('refuses an envelope whose payload is not base64 of anything readable', async () => {
      const wire = await fixture()
      try {
        expect((await wire.call('A.signature')).status).toBe(401)
        expect([wire.probes, wire.charged, wire.sessions]).toEqual([0, [], 0])
      } finally { await wire.close() }
    })

    // Only a shared deployment has a guard that opens envelopes; elsewhere the id inside one is a bare claim.
    it('refuses an envelope outside a shared deployment, even one naming a verified session', async () => {
      const wire = await fixture('dedicated')
      try {
        expect((await wire.call(SID)).status).toBe(200)
        expect((await wire.call(seal(SID))).status).toBe(401)
        expect([wire.probes, wire.charged.length]).toEqual([1, 1])
      } finally { await wire.close() }
    })
  })

  it('verifies a call made inside the server without charging it, even when the bucket is empty', async () => {
    const wire = await fixture()
    try {
      expect(await wire.callInProcess('verified-busy')).toBe(200)
      expect([wire.probes, wire.charged, wire.sessions]).toEqual([1, [], 0])
      expect(await wire.callInProcess('forged')).toBe(401)
      await wire.spend('verified-busy', CAPACITY)
      expect((await wire.call('verified-busy')).status).toBe(429)
      expect(await wire.callInProcess('verified-busy')).toBe(200)
      expect(wire.charged).toHaveLength(CAPACITY)
    } finally { await wire.close() }
  })

  it('creates no entry for a forged cookie, first refused by the probe and then from the cache', async () => {
    const wire = await fixture()
    try {
      for (let attempt = 0; attempt < 2; attempt++) {
        const response = await wire.call('forged')
        expect([response.status, response.data]).toEqual([401, { code: 'session_required', message: 'A valid session is required.' }])
      }
      expect(wire.probes).toBe(1)
      expect((await wire.call(`${seal(SID).split('.')[0]}.${'A'.repeat(43)}`)).status).toBe(401)
      expect([wire.charged, wire.sessions]).toEqual([[], 0])
    } finally { await wire.close() }
  })

  it('charges once for an own probe, a cached session and a reused identity', async () => {
    const wire = await fixture()
    try {
      await wire.call('verified-cold')
      expect([wire.probes, wire.charged.length]).toEqual([1, 1])
      await wire.call('verified-cold')
      expect([wire.probes, wire.charged.length]).toEqual([1, 2])
      expect(new Set(wire.charged).size).toBe(1)
      expect(wire.charged[0]).toMatch(/^[0-9a-f]{64}$/)
      await wire.call('verified-identity', { path: '/api/v1/me' })
      expect([wire.probes, wire.charged.length]).toEqual([2, 3])
    } finally { await wire.close() }
  })

  it('charges every request that shared one probe exactly once, and only after it verified the session', async () => {
    const SHARING = 16
    const wire = await fixture()
    try {
      wire.hold()
      const together = Array.from({ length: SHARING }, () => wire.call('verified-together'))
      await until(() => wire.held === 1 && wire.arrived === SHARING)
      expect([wire.charged, wire.sessions]).toEqual([[], 0])
      wire.release()
      expect((await Promise.all(together)).map(reply => reply.status)).toEqual(Array(SHARING).fill(200))
      expect([wire.probes, wire.charged.length]).toEqual([1, SHARING])
      await wire.spend('verified-together', CAPACITY - SHARING)
      expect((await wire.call('verified-together')).status).toBe(429)
    } finally { await wire.close() }
  })

  it('refuses an upload without waiting for a body credit and without holding one', async () => {
    const wire = await fixture()
    const pending: Array<Promise<unknown>> = []
    try {
      await wire.spend('verified-busy', CAPACITY)
      // The refused upload never completes its body, yet it leaves the only credit free for another session.
      expect((await wire.call('verified-busy', { upload: 'stalled' })).status).toBe(429)
      expect((await wire.call('verified-other', { upload: 'complete' })).status).toBe(200)
      // Another session's unfinished upload now holds that credit: a third session queues for it, the refusal does not.
      const charges = wire.charged.length
      pending.push(wire.call('verified-other', { upload: 'stalled' }).catch(() => undefined))
      await until(() => wire.charged.length === charges + 1)
      let queuedSettled = false
      pending.push(wire.call('verified-third', { upload: 'complete' }).catch(() => undefined).finally(() => { queuedSettled = true }))
      await until(() => wire.charged.length === charges + 2)
      expect(await wire.call('verified-busy', { upload: 'complete' })).toEqual(refusal)
      expect(queuedSettled).toBe(false)
    } finally { await wire.close(); await Promise.all(pending) }
  })
})

// A sealed cookie proves that Odoo once issued the id, not that anyone signed in, and can be collected without an account.
describe('session checks of one client address', () => {
  afterEach(() => { vi.useRealTimers(); vi.doUnmock('../apiSessionBudget'); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules() })

  const BURST = CHECKS.capacity
  const PER_SECOND = CHECKS.refillPerSecond
  const TTL_MS = 45_000
  const OTHER_CLIENT = '198.51.100.9'
  const limited = { status: 429, retryAfter: '1', data: { code: 'rate_limited', message: 'Too many requests. Try again shortly.' } }
  type Wire = Awaited<ReturnType<typeof fixture>>

  it.each([
    ['one IPv4 address', () => CLIENT],
    ['one IPv4 address in both notations', (index: number) => index % 2 ? CLIENT : `::ffff:${CLIENT}`],
    ['neighbours of one IPv6 /64', (index: number) => `2001:db8:0:1::${index.toString(16)}`],
  ] as const)('starts at most 60 probes at once and 3 a second for %s, whatever it presents', async (_kind, address) => {
    const wire = await fixture()
    try {
      const hosts = [HOST_A, HOST_B, HOST_A.toUpperCase(), 'B.example.test']
      const present = (index: number) => {
        const options = { host: hosts[index % 4], path: [TASKS, '/api/v1/me', '/api/v1/projects?page=2'][index % 3], clientIp: address(index) }
        const cookie = seal(`anonymous-${index}`, 0, TARGETS[index % 2])
        return index % 5 ? wire.call(cookie, options).then(reply => reply.status) : wire.callInProcess(cookie, options)
      }
      const statuses = []
      for (let index = 0; index < 260; index++) statuses.push(await present(index))
      expect(statuses).toEqual([...Array(BURST).fill(401), ...Array(260 - BURST).fill(429)])
      expect(wire.probes).toBe(BURST)
      vi.advanceTimersByTime(10_000)
      for (let index = 0; index < 100; index++) await present(index)
      expect(wire.probes).toBe(BURST + 10 * PER_SECOND)
    } finally { await wire.close() }
  })

  it('counts the repeated probe of a failing upstream', async () => {
    const wire = await fixture()
    try {
      wire.fail()
      vi.spyOn(console, 'warn').mockImplementation(() => {})
      const statuses = []
      for (let index = 0; index < BURST; index++) statuses.push((await wire.call(`verified-${index}`)).status)
      expect(statuses).toEqual([...Array(BURST / 2).fill(503), ...Array(BURST / 2).fill(429)])
      expect(wire.probes).toBe(BURST)
    } finally { await wire.close(); vi.restoreAllMocks() }
  })

  const drain = async (wire: Wire, options: CallOptions = {}) => {
    for (let index = 0; index < BURST; index++) expect((await wire.call(`forged-${index}`, options)).status).toBe(401)
  }

  it('refuses a check over the budget without a probe or an entry, and leaves other addresses and cached sessions alone', async () => {
    const wire = await fixture()
    try {
      expect((await wire.call('verified-warm')).status).toBe(200)
      for (let index = 1; index < BURST; index++) await wire.call(`forged-${index}`)
      for (let attempt = 0; attempt < 2; attempt++) expect(await wire.call('verified-late')).toEqual(limited)
      expect(await wire.callInProcess('verified-late')).toBe(429)
      expect([wire.probes, wire.charged.length]).toEqual([BURST, 1])
      expect((await wire.call('verified-warm')).status).toBe(200)
      // Neither rejected nor pending: another address has it checked at once, and so does this one after the refill.
      expect((await wire.call('verified-late', { clientIp: OTHER_CLIENT })).status).toBe(200)
      vi.advanceTimersByTime(1_000)
      expect((await wire.call('verified-later')).status).toBe(200)
    } finally { await wire.close() }
  })

  // One budget for callers nothing tells apart would let any of them lock out the rest.
  it('never refuses a caller without an attested address for the flood of another caller of its tenant', async () => {
    const wire = await fixture()
    try {
      const options = { clientIp: '' }
      for (let index = 0; index < 2 * BURST; index++) expect((await wire.call(`forged-${index}`, options)).status).toBe(401)
      expect((await wire.call('verified', options)).status).toBe(200)
      expect(await wire.callInProcess('verified-rendering', options)).toBe(200)
    } finally { await wire.close() }
  })

  it('shares the lane between tenants when no address is attested', async () => {
    const wire = await fixture()
    const flood: Array<Promise<Reply>> = []
    try {
      wire.hold()
      for (let index = 0; index < 2 * BURST; index++) flood.push(wire.call(`forged-${index}`, { clientIp: '' }))
      await until(() => wire.arrived === flood.length)
      await settle()
      const other = wire.call('verified-other', { clientIp: '', host: HOST_B })
      await until(() => wire.arrived === flood.length + 1)
      await settle()
      wire.answerOldest()
      await until(() => wire.probes === 2)
      expect(wire.probed[1]).toBe('verified-other')
      wire.release()
      expect((await other).status).toBe(200)
      // The lane holds one check and queues 96; what the flood sent beyond that is refused as busy, never as over a budget.
      const codes = (await Promise.all(flood)).filter(reply => reply.status === 429).map(reply => (reply.data as { code: string }).code)
      expect(new Set(codes)).toEqual(new Set(['session_admission_busy']))
    } finally { await wire.close(); await Promise.allSettled(flood) }
  })

  // The edge writes the address on every request and refuses a client's own copy (deploy/test_edge_rate_limit.py). This is the rest of the
  // way: whatever else the caller sends, the real guard refuses it or the address the edge wrote still pays.
  it('gives a caller of a shared deployment no way to be without an address', async () => {
    const wire = await fixture()
    const guard = await wire.guarded()
    try {
      const attempts: Array<[Record<string, string | string[]>, number]> = [
        [{}, 401],
        [{ connection: 'x-liwan-client-ip' }, 401],
        [{ 'x-forwarded-for': OTHER_CLIENT, 'forwarded': `for=${OTHER_CLIENT}` }, 401],
        [{ 'x-liwan-client-ip': '' }, 403],
        [{ 'x-liwan-client-ip': 'unknown' }, 403],
        [{ 'x-liwan-client-ip': [CLIENT, OTHER_CLIENT] }, 403],
        [{ 'x-liwan-proxy-token': 'guessed' }, 403],
      ]
      for (const [index, [headers, status]] of attempts.entries()) expect(await guard.status(`attempt-${index}`, headers)).toBe(status)
      const admitted = attempts.filter(([, status]) => status === 401)
      for (let index = 0; index < 2 * BURST; index++) await guard.status(`rotated-${index}`, admitted[index % admitted.length]![0])
      expect(wire.probes).toBe(BURST)
      expect(await guard.status('rotated-last')).toBe(429)
      // Reaching the web server around the guard proves no hop at all.
      expect((await wire.call('verified', { proxyToken: 'guessed' })).status).toBe(403)
      expect(wire.probes).toBe(BURST)
    } finally { await guard.close(); await wire.close() }
  })

  it('checks one session once at a time and once per lifetime, across its envelopes and client addresses', async () => {
    const wire = await fixture()
    try {
      const envelopes = Array.from({ length: 12 }, (_, age) => seal('verified-resealed', age))
      const present = () => envelopes.map((envelope, index) => wire.call(envelope, { clientIp: `203.0.113.${index}` }))
      wire.hold()
      const together = present()
      await until(() => wire.held === 1 && wire.arrived === envelopes.length)
      await settle()
      expect([wire.probes, wire.held]).toEqual([1, 1])
      wire.release()
      expect((await Promise.all(together)).map(reply => reply.status)).toEqual(Array(envelopes.length).fill(200))
      vi.advanceTimersByTime(TTL_MS - 1)
      await Promise.all(present())
      expect(wire.probes).toBe(1)
      vi.advanceTimersByTime(1)
      await Promise.all(present())
      expect(wire.probes).toBe(2)
    } finally { await wire.close() }
  })

  describe.each([1, 4])('with a lane of %i', lanes => {
    /** Queues every session of each client in turn, then answers the oldest probe each time. Reports who took each place
     * after the first ones, and which clients still waited then, with the places each held. */
    async function serve(wire: Wire, clients: Array<{ name: string, checks: number }>) {
      const waiting = new Map(clients.map(({ name, checks }) => [name, checks]))
      const replies: Array<Promise<Reply>> = []
      const total = clients.reduce((sum, { checks }) => sum + checks, 0)
      wire.hold()
      for (const [position, { name, checks }] of clients.entries()) {
        for (let index = 0; index < checks; index++) replies.push(wire.call(`${name}-${index}`, { clientIp: `198.51.100.${position}` }))
        await until(() => wire.arrived === replies.length)
        await settle()
      }
      await until(() => wire.held === lanes)
      const owner = (index: number) => wire.probed[index]!.split('-')[0]!
      const running = Array.from({ length: lanes }, (_, index) => owner(index))
      for (const name of running) waiting.set(name, waiting.get(name)! - 1)
      const places = []
      while (wire.probes < total) {
        running.shift()
        const rivals = [...waiting].filter(([, count]) => count > 0).map(([name]) => ({ name, holds: running.filter(item => item === name).length }))
        const { probes } = wire
        wire.answerOldest()
        await until(() => wire.probes === probes + 1)
        const name = owner(probes)
        running.push(name)
        waiting.set(name, waiting.get(name)! - 1)
        places.push({ name, rivals: rivals.filter(rival => rival.name !== name), holds: rivals.find(rival => rival.name === name)!.holds })
      }
      wire.release()
      await Promise.all(replies)
      return places
    }
    const inARow = (places: Awaited<ReturnType<typeof serve>>) => places.filter(({ name }, index) => index > 0 && places[index - 1]!.name === name)

    it.each([
      ['another', [{ name: 'office', checks: 8 }]],
      ['one of two others', [{ name: 'office', checks: 8 }, { name: 'third', checks: 3 }]],
    ])('never gives the next place to an address holding its share or more while %s is waiting', async (_rivals, others) => {
      const wire = await fixture('shared', lanes)
      try {
        const places = await serve(wire, [{ name: 'flood', checks: 20 }, ...others])
        const contested = places.filter(({ rivals }) => rivals.length)
        expect(contested.length).toBeGreaterThan(0)
        for (const { holds, rivals } of contested) {
          expect(holds).toBeLessThan(lanes / (rivals.length + 1))
          expect(holds).toBeLessThanOrEqual(Math.min(...rivals.map(rival => rival.holds)))
        }
        // With one place nobody waiting holds any: that is strict alternation.
        if (lanes === 1) expect(inARow(places).filter(({ rivals }) => rivals.length)).toEqual([])
      } finally { await wire.close() }
    })

    it('serves the addresses holding fewer places before a flood gets its next one', async () => {
      const wire = await fixture('shared', lanes)
      try {
        const single = ['a', 'b', 'c', 'd', 'e', 'f'].map(name => ({ name, checks: 1 }))
        const places = await serve(wire, [{ name: 'flood', checks: 20 }, ...single])
        expect(places.slice(0, single.length).map(({ name }) => name)).toEqual(single.map(({ name }) => name))
      } finally { await wire.close() }
    })
  })

  const OFFICE = Array.from({ length: 50 }, (_, index) => `verified-desk-${index}`)

  it('admits an office of 50 sessions behind one address whose checks all go cold at once', async () => {
    const wire = await fixture()
    try {
      wire.hold()
      const cold = OFFICE.map(session => wire.call(session))
      await until(() => wire.held === 1 && wire.arrived === OFFICE.length)
      wire.release()
      expect((await Promise.all(cold)).map(reply => reply.status)).toEqual(Array(OFFICE.length).fill(200))
      expect(wire.probes).toBe(OFFICE.length)
    } finally { await wire.close() }
  })

  it('leaves the burst whole while 50 sessions of one address are re-checked once per lifetime', async () => {
    const LIFETIMES = 3
    const wire = await fixture()
    try {
      for (let lifetime = 0; lifetime < LIFETIMES; lifetime++) {
        for (const session of OFFICE) {
          expect((await wire.call(session)).status).toBe(200)
          vi.advanceTimersByTime(TTL_MS / OFFICE.length)
        }
      }
      expect(wire.probes).toBe(LIFETIMES * OFFICE.length)
      await drain(wire)
      expect(await wire.call('verified-new')).toEqual(limited)
    } finally { await wire.close() }
  })
})

describe('NUXT_SESSION_BUDGET_PER_MINUTE', () => {
  afterEach(() => { vi.doUnmock('../apiSessionBudget'); vi.unstubAllEnvs(); vi.restoreAllMocks(); vi.resetModules() })

  /** Loads the module as a server start does, and reports the budgets it created and what it logged. */
  async function start(value?: string) {
    vi.resetModules()
    if (value !== undefined) vi.stubEnv('NUXT_SESSION_BUDGET_PER_MINUTE', value)
    const created: BudgetOptions[] = []
    vi.doMock('../apiSessionBudget', () => ({ createKeyedBudget: (options: BudgetOptions) => { created.push(options) } }))
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await import('../apiSessionAdmission')
    return { created, warnings: warn.mock.calls.map(([line]) => String(line)) }
  }

  it.each([undefined, '', '300'])('keeps 300 a minute without a warning when set to %j', async value => {
    const { created, warnings } = await start(value)
    expect(created).toEqual([{ capacity: CAPACITY, refillPerSecond: REFILL_PER_SECOND, maxKeys: 4_096 }, CHECKS])
    expect(warnings).toEqual([])
  })

  it('raises the burst and the refill together and says so once', async () => {
    const { created, warnings } = await start('60000')
    expect(created).toEqual([{ capacity: 60_000, refillPerSecond: 1_000, maxKeys: 4_096 }, CHECKS])
    expect(warnings).toEqual(['[session-admission] per-session request budget raised to 60000 a minute (default 300)'])
  })

  it.each(['299', '0', '-1', '60001', '450.5', 'unlimited'])('refuses to start with "%s"', async value => {
    await expect(start(value)).rejects.toThrow('NUXT_SESSION_BUDGET_PER_MINUTE must be an integer from 300 to 60000')
  })
})

describe('the web server\'s own routes that ask Odoo about a session', () => {
  afterEach(() => { vi.useRealTimers(); vi.doUnmock('../apiSessionBudget'); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules(); vi.restoreAllMocks() })

  const limited = { status: 429, retryAfter: '1', data: { code: 'rate_limited', message: 'Too many requests. Try again shortly.' } }
  const noSession = { code: 'session_required', message: 'A valid session is required.' }
  const QUOTES = ownRoute('POST', '/api/commercial/v1/quotes')
  const PROFILE = ownRoute('PATCH', '/api/me/profile')
  const FEEDBACK = ownRoute('POST', '/api/feedback')
  type Wire = Awaited<ReturnType<typeof fixture>>
  const ask = (wire: Wire, route: OwnRoute, session?: string, options: CallOptions = {}) => wire.call('', { ...browserRequest(route, session), ...options })
  const quiet = () => { vi.spyOn(console, 'error').mockImplementation(() => {}) }

  it.each(OWN_ROUTES)('answers 401 to $method $path without a valid session pair, and Odoo hears nothing', async (route) => {
    const wire = await fixture('shared', 1, true)
    try {
      const other = browserRequest(route).cookie!
      const cookies = [other, `${other}; liwan-locale=ar`, `${other}; session_id=`, `${other}; session_id=not valid`, `${other}; session_id="verified"`, `${other}; session_id=verified; session_id=verified`]
      for (const cookie of cookies) {
        const reply = await ask(wire, route, undefined, { cookie })
        expect([reply.status, reply.data]).toEqual([401, noSession])
      }
      expect([wire.calls, wire.charged]).toEqual([[], []])
    } finally { await wire.close() }
  })

  it.each(OWN_ROUTES)('sends one check before the Odoo calls of $method $path for a cold session, and those calls alone for a warm one', async (route) => {
    quiet()
    const wire = await fixture('shared', 1, true)
    try {
      const host = browserRequest(route).host
      expect((await ask(wire, route, 'verified-cold')).status).toBe(route.status)
      expect(wire.sent()).toEqual(['check', ...route.odoo])
      expect((await ask(wire, route, 'verified-cold')).status).toBe(route.status)
      expect(wire.sent()).toEqual(route.odoo)
      // A session is warm here once `/api/v1` verified it, and the reverse, on one budget.
      expect((await wire.call('verified-cold', { host })).status).toBe(200)
      expect(wire.sent()).toEqual([`GET ${TASKS}`])
      expect([new Set(wire.charged).size, wire.charged.length]).toEqual([1, 3])
      await wire.call('verified-api', { host })
      wire.sent()
      expect((await ask(wire, route, 'verified-api')).status).toBe(route.status)
      expect(wire.sent()).toEqual(route.odoo)
    } finally { await wire.close() }
  })

  it('starts at most 60 checks at once for one address over all of them and /api/v1 together', async () => {
    const wire = await fixture('shared', 1, true)
    try {
      const count = 4 * CHECKS.capacity
      const present = (index: number, options: CallOptions = {}) => {
        const route = OWN_ROUTES[index % (OWN_ROUTES.length + 1)]
        return route ? ask(wire, route, `forged-${index}`, options) : wire.call(`forged-${index}`, options)
      }
      const replies = []
      for (let index = 0; index < count; index++) replies.push(await present(index))
      expect(replies.slice(0, CHECKS.capacity).map(reply => reply.status)).toEqual(Array(CHECKS.capacity).fill(401))
      for (const reply of replies.slice(CHECKS.capacity)) expect(reply).toEqual(limited)
      expect(wire.sent()).toEqual(Array(CHECKS.capacity).fill('check'))
      expect((await ask(wire, QUOTES, 'verified-late')).status).toBe(429)
      expect((await ask(wire, QUOTES, 'verified-late', { clientIp: '198.51.100.9' })).status).toBe(200)
    } finally { await wire.close() }
  })

  it('refuses a session whose own budget is empty before any Odoo call', async () => {
    const wire = await fixture('shared', 1, true)
    try {
      await wire.spend('verified-busy', CAPACITY)
      wire.sent()
      expect(await ask(wire, QUOTES, 'verified-busy')).toEqual(limited)
      expect(wire.sent()).toEqual([])
    } finally { await wire.close() }
  })

  it('does not charge the session for a call made inside the server', async () => {
    const wire = await fixture('shared', 1, true)
    try {
      expect(await wire.callInProcess('verified-rendering', { path: '/api/commercial/v1/subscription' })).toBe(200)
      expect(await wire.callInProcess('verified-rendering', { path: '/api/feedback/config' })).toBe(200)
      expect([wire.sent(), wire.charged]).toEqual([['check', ME_CALL, ME_CALL], []])
    } finally { await wire.close() }
  })

  it.each([
    ['a capability was removed', { capabilities: [], home_capabilities: [] }, 'forbidden'],
    ['the account became read-only', { read_only: true }, 'user_read_only'],
  ])('refuses the second commercial write after %s, while the session is still verified', async (_case, change, code) => {
    const wire = await fixture('shared', 1, true)
    try {
      expect((await ask(wire, QUOTES, 'verified-writer')).status).toBe(200)
      expect(wire.sent()).toEqual(['check', ME_CALL])
      wire.become(change)
      const refused = await ask(wire, QUOTES, 'verified-writer')
      expect([refused.status, (refused.data as { code: string }).code]).toEqual([403, code])
      expect(wire.sent()).toEqual([ME_CALL])
    } finally { await wire.close() }
  })

  it('answers 409 to a stated company the session no longer works in, on every AI route, and never states one on the check', async () => {
    const wire = await fixture('shared', 1, true)
    try {
      for (const [index, route] of OWN_ROUTES.filter(({ path }) => path.startsWith('/api/ai/')).entries()) {
        const { headers } = browserRequest(route)
        const reply = await ask(wire, route, `verified-${index}`, { headers: { ...headers, [COMPANY_HEADER]: '9' } })
        expect([route.path, reply.status, (reply.data as { code: string }).code]).toEqual([route.path, 409, 'request_context_changed'])
        expect(wire.calls.splice(0)).toEqual([{ call: 'check', company: undefined }, { call: route.odoo[0], company: '9' }])
      }
    } finally { await wire.close() }
  })

  describe('one request that asks more than once', () => {
    const LIFETIME_MS = 45_000

    it('is one check and one charge, even after the verified entry expired', async () => {
      const wire = await fixture('shared', 1, true)
      const { requireRequestSession } = await import('../apiSessionAdmission')
      wire.app.stack.unshift(...createApp().use('/long-run', defineEventHandler(async event => {
        await Promise.all([requireRequestSession(event), requireRequestSession(event)])
        vi.advanceTimersByTime(LIFETIME_MS + 1_000)
        await requireRequestSession(event)
        return {}
      })).stack)
      try {
        expect((await wire.call('verified-run', { path: '/long-run' })).status).toBe(200)
        expect([wire.sent(), wire.charged.length]).toEqual([['check'], 1])
        // The entry really is gone: the next request is checked again.
        expect((await wire.call('verified-run')).status).toBe(200)
        expect(wire.sent()).toEqual(['check', `GET ${TASKS}`])
      } finally { await wire.close() }
    })

    it('is refused with the same error every time', async () => {
      const wire = await fixture('shared', 1, true)
      const { requireRequestSession } = await import('../apiSessionAdmission')
      const errors: unknown[] = []
      wire.app.stack.unshift(...createApp().use('/refused', defineEventHandler(async event => {
        for (let attempt = 0; attempt < 2; attempt++) await requireRequestSession(event).catch(error => errors.push(error))
        vi.advanceTimersByTime(LIFETIME_MS)
        return requireRequestSession(event)
      })).stack)
      try {
        const reply = await wire.call('forged', { path: '/refused' })
        expect([reply.status, reply.data]).toEqual([401, noSession])
        expect(errors).toHaveLength(2)
        expect(errors[0]).toBe(errors[1])
        expect([wire.sent(), wire.charged]).toEqual([['check'], []])
      } finally { await wire.close() }
    })
  })

  it.each([PROFILE, FEEDBACK, QUOTES])('refuses $method $path before it reads the body or takes the body place', async (route) => {
    const wire = await fixture('shared', 1, true)
    const pending: Array<Promise<unknown>> = []
    try {
      // Another session's unfinished upload holds the only place, so a refusal that needed one could not be answered.
      pending.push(wire.call('verified-other', { upload: 'stalled' }).catch(() => undefined))
      await until(() => wire.charged.length === 1)
      await settle()
      for (const session of [undefined, 'forged']) {
        const reply = await ask(wire, route, session, { upload: 'stalled' })
        expect([reply.status, reply.data]).toEqual([401, noSession])
      }
      expect(wire.refusedBodyReads).toEqual([false, false])
    } finally { await wire.close(); await Promise.all(pending) }
  })
})
