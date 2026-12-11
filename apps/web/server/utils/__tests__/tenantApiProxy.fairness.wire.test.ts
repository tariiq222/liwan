import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, toNodeListener } from 'h3'

// The fairness that matters is in front of the upstream gate: every proxied request holds a credit of its admission pool for
// the whole upstream call, and those pools are far smaller than the 32-slot gate. This drives the real route behind the real
// tenant-boundary middleware, so a quiet tenant is measured against a flood the way a browser would meet it.
const PROXY_TOKEN = 'synthetic-fairness-wire-token'.repeat(3)
const HOSTS = { a: 'a.example.test', b: 'b.example.test' } as const
type Tenant = keyof typeof HOSTS
// A small session pool keeps the flood cheap: two credits run, four more wait.
const POOL_ACTIVE = 2
const POOL_QUEUED = 4
const SETTLE_TURNS = 20

let upstream: http.Server
let app: http.Server
let url: string
let registryDirectory: string
let held: Array<{ url: string; res: http.ServerResponse }> = []
let reached: string[] = []
let entered = 0

beforeAll(async () => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', PROXY_TOKEN)
  vi.stubEnv('NUXT_ODOO_POOL_SESSION_ACTIVE', String(POOL_ACTIVE))
  vi.stubEnv('NUXT_ODOO_POOL_SESSION_QUEUED', String(POOL_QUEUED))
  registryDirectory = mkdtempSync(join(tmpdir(), 'liwan-fairness-wire-'))
  writeFileSync(join(registryDirectory, 'registry.json'), JSON.stringify({
    schemaVersion: 1, snapshotRevision: 1,
    targets: (Object.keys(HOSTS) as Tenant[]).map(tenantId => ({ host: HOSTS[tenantId], tenantId, database: `db_${tenantId}`, filestore: `db_${tenantId}`, registryRevision: 1, enabled: true })),
  }))
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', join(registryDirectory, 'registry.json'))
  let upstreamUrl = ''
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ get odooUrl() { return upstreamUrl }, authProxyClientIpHeader: '' }))
  vi.resetModules()
  const boundary = (await import('../../middleware/tenant-boundary')).default
  const handler = (await import('../../routes/api/v1/[...path]')).default
  upstream = http.createServer((req, res) => {
    req.resume()
    res.setHeader('content-type', 'application/json')
    if (req.url === '/api/v1/me') { res.end(JSON.stringify({ id: 7, company: { id: 1 } })); return }
    reached.push(req.url!)
    if (req.url!.includes('hold=1')) held.push({ url: req.url!, res }); else res.end('{}')
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  upstreamUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  const h3 = createApp()
  h3.use(boundary)
  h3.use(handler)
  app = http.createServer(toNodeListener(h3))
  app.on('request', () => { entered++ })
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  url = `http://127.0.0.1:${(app.address() as { port: number }).port}`
})
beforeEach(() => { held = []; reached = []; entered = 0 })
afterAll(async () => {
  for (const server of [app, upstream]) {
    server?.closeAllConnections()
    if (server) await new Promise<void>(resolve => server.close(() => resolve()))
  }
  rmSync(registryDirectory, { recursive: true })
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

type Reply = { status: number; body?: { data?: { code?: string } } }
/** Plain http.request, because fetch cannot set the Host header the tenant is resolved from. */
const call = (tenant: Tenant, path: string) => new Promise<Reply>((resolve, reject) => {
  const headers = { cookie: `session_id=valid-${tenant}`, 'sec-fetch-site': 'same-origin', host: HOSTS[tenant], 'x-liwan-proxy-token': PROXY_TOKEN, 'x-liwan-tenant-revision': '1' }
  const request = http.request(`${url}${path}`, { headers, agent: false }, response => {
    const chunks: Buffer[] = []
    response.on('data', chunk => chunks.push(chunk))
    response.on('end', () => {
      let body: Reply['body']
      try { body = JSON.parse(Buffer.concat(chunks).toString()) } catch { body = undefined }
      resolve({ status: response.statusCode!, body })
    })
  })
  request.on('error', reject)
  request.end()
})
const heldPath = (name: string) => `/api/v1/tasks?hold=1&name=${name}`
const unavailable = { status: 502, body: { data: { code: 'tenant_upstream_unavailable' } } }
/** Real-time wait for socket events and the continuations they start. */
const until = async (condition: () => boolean) => { while (!condition()) await new Promise(resolve => setImmediate(resolve)) }
const settle = async () => { for (let turn = 0; turn < SETTLE_TURNS; turn++) await new Promise(resolve => setImmediate(resolve)) }
/** Sends one held request and waits until the proxy has taken it up (admitted or queued); the reply is awaited later. */
async function send(tenant: Tenant, name: string): Promise<{ reply: Promise<Reply> }> {
  const before = entered
  const reply = call(tenant, heldPath(name))
  await until(() => entered === before + 1)
  await settle()
  return { reply }
}

it('serves a quiet tenant at the first completion while a flood holds every credit and the whole queue of the session pool', async () => {
  // Warm both sessions, so every later request goes straight to admission.
  for (const tenant of ['a', 'b'] as const) expect((await call(tenant, '/api/v1/warm')).status).toBe(200)
  reached = []
  const flood: Array<Promise<Reply>> = []
  for (let index = 1; index <= POOL_ACTIVE + POOL_QUEUED; index++) flood.push((await send('a', `a${index}`)).reply)
  expect(reached).toEqual([heldPath('a1'), heldPath('a2')])
  // The flood's own seventh request finds its share of the queue full and gets today's refusal shape.
  expect(await call('a', heldPath('a7'))).toMatchObject(unavailable)
  // The quiet tenant arrives to a full queue: the flood's newest waiter gives its place up, with the same shape.
  const quiet = call('b', heldPath('b1'))
  expect(await flood[POOL_ACTIVE + POOL_QUEUED - 1]).toMatchObject(unavailable)
  held[0]!.res.end('{}')
  // One completion later the quiet request is running, ahead of four older requests of the flood.
  await until(() => reached.length === POOL_ACTIVE + 1)
  expect(reached).toEqual([heldPath('a1'), heldPath('a2'), heldPath('b1')])
  // Drain: answer whatever reaches the upstream until every request has an answer.
  const everything = Promise.allSettled([...flood.slice(0, POOL_ACTIVE + POOL_QUEUED - 1), quiet])
  let settled = false
  void everything.then(() => { settled = true })
  while (!settled) {
    while (held.length) held.shift()!.res.end('{}')
    await new Promise(resolve => setImmediate(resolve))
  }
  expect((await quiet).status).toBe(200)
  expect(reached).toEqual([1, 2].map(n => heldPath(`a${n}`)).concat(heldPath('b1'), [3, 4, 5].map(n => heldPath(`a${n}`))))
})
