import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, toNodeListener, toWebHandler } from 'h3'
import { ApiErrorSchema } from '../../../../../packages/contracts/src/common/error'
import { hopCookies, sessionCodec } from '../../../../../deploy/shared/guard.mjs'
import { createSessionBudget } from '../apiSessionBudget'

const CAPACITY = 300
const REFILL_PER_SECOND = 5
const IDLE_MS = 60_000
const START = 1_000_000

describe('session budget', () => {
  const create = (maxSessions: number, perMinute = CAPACITY) => createSessionBudget({ capacity: perMinute, refillPerSecond: perMinute / 60, maxSessions })
  const spend = (budget: ReturnType<typeof createSessionBudget>, key: string, count: number, now: number) =>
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
    expect(budget.stats().sessions).toBe(1)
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
    expect(budget.stats().sessions).toBe(0)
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

  it('keeps the map at its cap and evicts the least recently charged session, which starts full again', () => {
    const budget = create(3)
    spend(budget, 'a', CAPACITY, START)
    spend(budget, 'b', CAPACITY, START + 1)
    spend(budget, 'c', 1, START + 2)
    // `a` was created first but is charged again, so `b` is now the least recently charged.
    expect(budget.charge('a', START + 200)).toBe(true)
    budget.charge('d', START + 200)
    expect(budget.stats().sessions).toBe(3)
    expect(budget.charge('a', START + 200)).toBe(false)
    expect(spend(budget, 'b', CAPACITY + 1, START + 200)).toBe(CAPACITY)
    for (let index = 0; index < 50; index++) budget.charge(`extra-${index}`, START + 201)
    expect(budget.stats().sessions).toBe(3)
  })

  it('drops an entry idle for a minute and keeps one that is not', () => {
    const budget = create(8)
    budget.charge('idle', START)
    budget.charge('recent', START + 1)
    budget.charge('other', START + IDLE_MS)
    expect(budget.stats().sessions).toBe(2)
    budget.charge('other', START + IDLE_MS + 1)
    expect(budget.stats().sessions).toBe(1)
  })
})

const PROXY_TOKEN = 'synthetic-session-budget-token'.repeat(3)
const TASKS = '/api/v1/tasks'
const HOST_A = 'a.example.test'
const HOST_B = 'b.example.test'
type Reply = { status: number, retryAfter?: string, data?: unknown }
/** Waits for socket events; `vi.waitFor` would advance the frozen clock and refill the bucket. */
const until = async (condition: () => boolean) => { while (!condition()) await new Promise(resolve => setImmediate(resolve)) }
type CallOptions = { host?: string, cookie?: string, path?: string, upload?: 'complete' | 'stalled', clientIp?: string }
type BudgetOptions = Parameters<typeof createSessionBudget>[0]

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
const SEAL_KEYS = { test: 'synthetic-session-budget-seal-key-'.repeat(2) }
/** The guard's own envelope of one session id, sealed the given number of seconds ago. */
const seal = (sid: string, secondsAgo = 0): string => sessionCodec(SEAL_KEYS, 'test', () => Math.floor(Date.now() / 1000) - secondsAgo).seal(sid, TARGETS[0])
/** An envelope the upstream vouches for whatever its payload says, as a guard with another envelope layout would. */
const vouched = (payload: string) => `${Buffer.from(payload).toString('base64url')}.vouched`
/** Whether the upstream knows a session: by Odoo's id, or by an envelope the guard's codec opens. */
function isKnownSession(value = ''): boolean {
  if (value.endsWith('.vouched')) return true
  if (!value.includes('.')) return value.startsWith('verified')
  try { return sessionCodec(SEAL_KEYS, 'test').open(value, TARGETS[0]).startsWith('verified') } catch { return false }
}

/** The real route over HTTP, with the clock frozen and every charge recorded: two tenants of one shared deployment, or one
 * dedicated deployment behind its release boundary. */
async function fixture(mode: 'shared' | 'dedicated' = 'shared') {
  vi.resetModules()
  vi.useFakeTimers({ toFake: ['Date', 'performance'] })
  const root = mkdtempSync(join(tmpdir(), 'liwan-session-budget-'))
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: TARGETS }))
  vi.stubEnv('LIWAN_TENANCY_MODE', mode)
  if (mode === 'dedicated') {
    vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', root)
    vi.stubEnv('LIWAN_DEDICATED_PROXY_TOKEN', PROXY_TOKEN)
    vi.stubEnv('LIWAN_RELEASE_TENANT_HOST', HOST_A)
    vi.stubEnv('LIWAN_RELEASE_IDENTITY_REVISION', '1')
  }
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', PROXY_TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', join(root, 'registry.json'))
  // One body credit, so a request that needs one while it is held cannot be answered.
  vi.stubEnv('NUXT_ODOO_POOL_SESSION_ACTIVE', '1')
  const charged: string[] = []
  let sessions = () => 0
  vi.doMock('../apiSessionBudget', async importOriginal => {
    const original = await importOriginal<typeof import('../apiSessionBudget')>()
    return {
      createSessionBudget: (options: BudgetOptions) => {
        const budget = original.createSessionBudget(options)
        sessions = () => budget.stats().sessions
        return { ...budget, charge: (key: string) => { charged.push(key); return budget.charge(key) } }
      },
    }
  })
  let probes = 0
  let hold = false
  const held: Array<() => void> = []
  const upstream = http.createServer((req, res) => {
    req.resume()
    res.setHeader('content-type', 'application/json')
    if (req.url !== '/api/v1/me') { res.end('{}'); return }
    probes++
    const respond = () => {
      if (!isKnownSession(sessionReadBy[mode](req.headers.cookie))) res.statusCode = 401
      res.end(JSON.stringify({ id: 7, company: { id: 1 } }))
    }
    if (hold) held.push(respond); else respond()
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  const odooUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl, authProxyClientIpHeader: '' }))
  const h3 = createApp()
  // What the tenant boundary installs in a dedicated deployment; the route revision changes with a release switch.
  const release = { tenantId: 'a', poolId: 'blue', routeRevision: 1, fence: 1 }
  if (mode === 'dedicated') h3.use(defineEventHandler(event => { event.context.liwanRelease = { ...release } }))
  h3.use((await import('../../routes/api/v1/[...path]')).default)
  let arrived = 0
  const app = http.createServer(toNodeListener(h3))
  app.on('request', () => { arrived++ })
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  const port = (app.address() as { port: number }).port

  const boundary = (session: string, host: string, clientIp: string): Record<string, string> => ({
    host, cookie: `session_id=${session}`, 'x-liwan-proxy-token': PROXY_TOKEN, 'x-liwan-tenant-revision': '1',
    ...(mode === 'dedicated' && { 'x-liwan-client-ip': clientIp, 'x-liwan-client-host': host, 'x-liwan-client-proto': 'https' }),
  })
  const call = (session: string, { host = HOST_A, path = TASKS, upload, clientIp = '203.0.113.7', cookie = `session_id=${session}` }: CallOptions = {}) => new Promise<Reply>((resolve, reject) => {
    const headers: http.OutgoingHttpHeaders = { ...boundary(session, host, clientIp), cookie }
    if (upload) Object.assign(headers, { origin: `https://${host}`, 'x-forwarded-proto': 'https', 'content-type': 'application/json', 'content-length': '2' })
    const request = http.request({ host: '127.0.0.1', port, path, method: upload ? 'POST' : 'GET', headers, agent: false }, response => {
      const chunks: Buffer[] = []
      response.on('data', chunk => chunks.push(chunk))
      response.on('error', reject)
      response.on('end', () => resolve({ status: response.statusCode!, retryAfter: response.headers['retry-after'], data: JSON.parse(Buffer.concat(chunks).toString()).data }))
    })
    request.on('error', reject)
    if (upload === 'stalled') request.write('{'); else request.end(upload && '{}')
  })
  // h3 answers a web request with the same socketless response Nitro gives a call made inside the server.
  const inProcess = toWebHandler(h3)
  return {
    call, charged,
    async callInProcess(session: string) { return (await inProcess(new Request(`http://localhost${TASKS}`, { headers: boundary(session, HOST_A, '203.0.113.7') }))).status },
    switchRelease() { release.routeRevision++; release.fence++ },
    get probes() { return probes }, get sessions() { return sessions() }, get arrived() { return arrived }, get held() { return held.length },
    hold() { hold = true },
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

  it('keeps one budget for a session across client addresses and a release switch, though each is verified anew', async () => {
    const wire = await fixture('dedicated')
    try {
      await wire.spend('verified-roaming', CAPACITY - 2)
      expect((await wire.call('verified-roaming', { clientIp: '198.51.100.9' })).status).toBe(200)
      wire.switchRelease()
      expect((await wire.call('verified-roaming')).status).toBe(200)
      expect([wire.probes, wire.sessions]).toEqual([3, 1])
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

    it('admits a real id and a sealed envelope among other cookies', async () => {
      const wire = await fixture(mode)
      try {
        for (const value of [SID, seal(SID)]) {
          for (const path of ['/api/v1/me', TASKS]) expect((await wire.call('', { cookie: `liwan-locale=ar;  session_id=${value} ; __Host-session_id=other`, path })).status).toBe(200)
        }
        // Each is verified on its own text, and both name one session.
        expect([wire.probes, wire.charged.length, wire.sessions]).toEqual([2, 4, 1])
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
    // The guard seals a new envelope whenever Odoo sets the session cookie again. Sealing with its real codec makes a new
    // envelope layout fail here instead of handing every envelope its own budget.
    it('charges two envelopes of one session to one budget, and another session to its own', async () => {
      const wire = await fixture()
      try {
        const [older, newer] = [seal(SID, 1), seal(SID)]
        expect(older).not.toBe(newer)
        await wire.spend(older, CAPACITY / 2)
        await wire.spend(newer, CAPACITY / 2)
        expect([wire.probes, wire.sessions]).toEqual([2, 1])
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
      ['a missing field', JSON.stringify([1, 'test', 'a', 1, 2_000])],
      ['an extra field', JSON.stringify([1, 'test', 'a', 1, 2_000, SID, 'more'])],
      ['another version', JSON.stringify([2, 'test', 'a', 1, 2_000, SID])],
      ['a numeric id', JSON.stringify([1, 'test', 'a', 1, 2_000, 12345])],
      ['an id in a list', JSON.stringify([1, 'test', 'a', 1, 2_000, [SID]])],
      ['an id outside the alphabet', JSON.stringify([1, 'test', 'a', 1, 2_000, 'verified id'])],
      ['an object', JSON.stringify({ 0: 1, 5: SID, length: 6 })],
      ['null', 'null'],
      ['broken JSON', `[1,"test","a",1,2000,"${SID}"`],
    ])('refuses a verified envelope with %s and never keys it on its text', async (_layout, payload) => {
      const wire = await fixture()
      try {
        const reply = await wire.call(vouched(payload))
        expect([reply.status, reply.data]).toEqual([401, { code: 'session_required', message: 'A valid session is required.' }])
        expect([wire.probes, wire.charged, wire.sessions]).toEqual([1, [], 0])
      } finally { await wire.close() }
    })

    it('refuses a verified envelope whose payload is not base64 of anything readable', async () => {
      const wire = await fixture()
      try {
        expect((await wire.call('A.vouched')).status).toBe(401)
        expect([wire.probes, wire.charged, wire.sessions]).toEqual([1, [], 0])
      } finally { await wire.close() }
    })

    it('charges nothing for a forged envelope that names the id of another session', async () => {
      const wire = await fixture()
      try {
        await wire.call(seal(SID))
        const charges = wire.charged.length
        const forged = `${seal(SID, 1).split('.')[0]}.${'A'.repeat(43)}`
        for (let attempt = 0; attempt < 2; attempt++) expect((await wire.call(forged)).status).toBe(401)
        expect([wire.charged.length, wire.sessions]).toEqual([charges, 1])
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

describe('NUXT_SESSION_BUDGET_PER_MINUTE', () => {
  afterEach(() => { vi.doUnmock('../apiSessionBudget'); vi.unstubAllEnvs(); vi.restoreAllMocks(); vi.resetModules() })

  /** Loads the module as a server start does, and reports the budget it created and what it logged. */
  async function start(value?: string) {
    vi.resetModules()
    if (value !== undefined) vi.stubEnv('NUXT_SESSION_BUDGET_PER_MINUTE', value)
    const created: BudgetOptions[] = []
    vi.doMock('../apiSessionBudget', () => ({ createSessionBudget: (options: BudgetOptions) => { created.push(options) } }))
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await import('../apiSessionAdmission')
    return { created, warnings: warn.mock.calls.map(([line]) => String(line)) }
  }

  it.each([undefined, '', '300'])('keeps 300 a minute without a warning when set to %j', async value => {
    const { created, warnings } = await start(value)
    expect(created).toEqual([{ capacity: CAPACITY, refillPerSecond: REFILL_PER_SECOND, maxSessions: 512 }])
    expect(warnings).toEqual([])
  })

  it('raises the burst and the refill together and says so once', async () => {
    const { created, warnings } = await start('60000')
    expect(created).toEqual([{ capacity: 60_000, refillPerSecond: 1_000, maxSessions: 512 }])
    expect(warnings).toEqual(['[session-admission] per-session request budget raised to 60000 a minute (default 300)'])
  })

  it.each(['299', '0', '-1', '60001', '450.5', 'unlimited'])('refuses to start with "%s"', async value => {
    await expect(start(value)).rejects.toThrow('NUXT_SESSION_BUDGET_PER_MINUTE must be an integer from 300 to 60000')
  })
})
