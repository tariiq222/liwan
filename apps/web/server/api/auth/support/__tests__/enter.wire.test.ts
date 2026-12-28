import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, toNodeListener } from 'h3'

const BROWSER_ORIGIN = 'https://team.example.test'
const HOST = 'a.example.test'
const TICKET = 'key.payload.signature'
const SID = `${'a'.repeat(180)}.${'b'.repeat(43)}`
const COOKIE = `session_id=${SID}; Secure; HttpOnly; Path=/; SameSite=Lax`
const PROXY_TOKEN = 'synthetic-support-proxy-'.repeat(3)
let upstream: http.Server
let web: http.Server
let base: string
let root: string
let registry: string
let upstreamUrl: string
let answer: { status: number; body: string; cookies: string[]; location?: string }
let calls: { path: string; method: string; headers: http.IncomingHttpHeaders; body: string }[] = []
let spent: boolean

beforeAll(async () => {
  root = mkdtempSync(join(tmpdir(), 'liwan-support-web-'))
  registry = join(root, 'registry.json')
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: upstreamUrl }))
  upstream = http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    calls.push({ path: req.url!, method: req.method!, headers: req.headers, body: Buffer.concat(chunks).toString() })
    if (spent) { res.writeHead(403, { 'content-type': 'application/json' }); res.end(JSON.stringify({ code: 'support_entry_refused', message: TICKET })); return }
    spent = true
    res.writeHead(answer.status, { 'content-type': 'application/json', ...(answer.cookies.length ? { 'set-cookie': answer.cookies } : {}), ...(answer.location ? { location: answer.location } : {}) })
    res.end(answer.body)
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  upstreamUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  const h3 = createApp()
  const enter = (await import('../enter.post')).default
  const proxy = (await import('../../../../routes/api/v1/[...path]')).default
  h3.use(defineEventHandler(event => event.path.split('?')[0] === '/api/auth/support/enter' ? enter(event) : proxy(event)))
  web = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => web.listen(0, '127.0.0.1', resolve))
  base = `http://127.0.0.1:${(web.address() as { port: number }).port}`
})

beforeEach(() => {
  calls = []; spent = false
  answer = { status: 200, body: '{"ok":true}', cookies: [COOKIE] }
  writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: HOST, tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', PROXY_TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registry)
  vi.stubEnv('LIWAN_SUPPORT_BROWSER_ORIGIN', BROWSER_ORIGIN)
  vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '')
})

afterAll(async () => {
  for (const server of [web, upstream]) { server?.closeAllConnections(); if (server) await new Promise<void>(resolve => server.close(() => resolve())) }
  rmSync(root, { recursive: true, force: true })
  vi.unstubAllEnvs(); vi.unstubAllGlobals()
})

function request(options: { path?: string; method?: string; body?: string; headers?: Record<string, string> } = {}): Promise<Response> {
  return new Promise((resolve, reject) => {
    const req = http.request(base, { path: options.path ?? '/api/auth/support/enter', method: options.method ?? 'POST', headers: {
      host: HOST, 'x-liwan-proxy-token': PROXY_TOKEN, 'x-liwan-tenant-revision': '1', origin: BROWSER_ORIGIN,
      'content-type': 'application/x-www-form-urlencoded', 'sec-fetch-site': 'same-site', 'sec-fetch-mode': 'navigate', 'sec-fetch-dest': 'document',
      ...options.headers,
    } }, res => {
      const chunks: Buffer[] = []; res.on('data', chunk => chunks.push(Buffer.from(chunk)))
      res.on('end', () => {
        const headers = new Headers()
        for (const [name, value] of Object.entries(res.headers)) for (const item of Array.isArray(value) ? value : value ? [value] : []) headers.append(name, item)
        resolve(new Response(chunks.length ? Buffer.concat(chunks) : null, { status: res.statusCode, headers }))
      })
    })
    req.on('error', reject)
    req.end(options.method === 'GET' ? undefined : options.body ?? `token=${TICKET}`)
  })
}

async function expectRefused(response: Response) {
  expect(response.status).toBe(403)
  expect(response.headers.get('cache-control')).toBe('no-store')
  expect(response.headers.get('referrer-policy')).toBe('no-referrer')
  expect(response.headers.get('set-cookie')).toBeNull()
  expect(response.headers.get('location')).toBeNull()
  const body = await response.text()
  expect(body).not.toContain(TICKET)
  expect(body).not.toContain(SID)
  expect(body).toContain('support_entry_refused')
}

describe('support entry browser handoff', () => {
  it('redeems one form by an isolated trusted tenant hop and rotates only a secure host cookie', async () => {
    const response = await request({ headers: { cookie: 'preference=ar; liwan_device=untrusted-device', authorization: 'Bearer browser-supplied', 'x-liwan-support-entry': 'forged', 'x-liwan-expected-user-id': '88', 'idempotency-key': 'untrusted', 'user-agent': 'browser', range: 'bytes=0-1' } })
    expect(response.status).toBe(303)
    expect(response.headers.get('location')).toBe('/')
    expect(response.headers.get('cache-control')).toBe('no-store')
    expect(response.headers.get('referrer-policy')).toBe('no-referrer')
    expect(response.headers.getSetCookie()).toEqual([COOKIE])
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject({ path: '/api/v1/auth/support/enter', method: 'POST', body: `{"token":"${TICKET}"}` })
    expect(calls[0]!.headers).toMatchObject({ host: HOST, 'x-liwan-proxy-token': PROXY_TOKEN, 'x-liwan-tenant-revision': '1', 'content-type': 'application/json', 'x-liwan-support-entry': 'server-to-server' })
    for (const name of ['cookie', 'authorization', 'origin', 'sec-fetch-site', 'sec-fetch-mode', 'sec-fetch-dest', 'x-liwan-expected-user-id', 'idempotency-key', 'user-agent', 'range']) expect(calls[0]!.headers[name], name).toBeUndefined()
    expect(await response.text()).not.toContain(TICKET)
  })

  it('adds Secure on the trusted HTTPS boundary when Odoo uses a private HTTP hop', async () => {
    answer.cookies = [`session_id=${SID}; HttpOnly; Path=/; SameSite=Lax`]
    const response = await request()
    expect(response.status).toBe(303)
    expect(response.headers.getSetCookie()).toEqual([COOKIE])
  })

  it('preserves the signed tenant session envelope returned by the upstream guard', async () => {
    const envelope = `${'a'.repeat(180)}.${'b'.repeat(43)}`
    answer.cookies = [`session_id=${envelope}; HttpOnly; Path=/; SameSite=Lax; Max-Age=604800`]
    const response = await request()
    expect(response.status).toBe(303)
    expect(response.headers.getSetCookie()).toEqual([`session_id=${envelope}; Secure; HttpOnly; Path=/; SameSite=Lax`])
  })

  it('keeps replay and non-SaaS upstream refusals generic without cookies or reflected ticket', async () => {
    expect((await request()).status).toBe(303)
    await expectRefused(await request())
    spent = false; answer = { status: 403, body: JSON.stringify({ code: 'non_saas', message: TICKET }), cookies: [COOKIE] }
    await expectRefused(await request())
  })

  it.each([
    { origin: '' }, { origin: 'null' }, { origin: 'http://team.example.test' }, { origin: `${BROWSER_ORIGIN}/` }, { origin: 'https://team.example.test.evil.test' }, { origin: `${BROWSER_ORIGIN}, https://evil.test` },
    { 'sec-fetch-site': 'cross-site' }, { 'sec-fetch-site': '' }, { 'sec-fetch-mode': 'cors' }, { 'sec-fetch-dest': 'empty' },
    { 'content-type': 'application/json' }, { 'content-type': 'text/plain' },
    { cookie: `session_id=${SID}` }, { cookie: 'session_id=' }, { cookie: 'session_id=one; session_id=two' },
    { host: 'other.example.test' }, { host: `${HOST}:443` }, { 'x-liwan-proxy-token': '' }, { 'x-liwan-tenant-revision': '2' },
  ] as Record<string, string>[])('rejects unsafe browser headers before any redemption: %j', async headers => {
    await expectRefused(await request({ headers }))
    expect(calls).toHaveLength(0)
  })

  it.each(['', 'token=', `token=${TICKET}&token=${TICKET}`, `token=${TICKET}&cookie=x`, `token=${TICKET}&return_to=https://evil.test`, `token=${TICKET}%0A`, `token=${'a'.repeat(2049)}`, '%74oken=bad%ZZ', 'token=%FF', `token=${TICKET}&`])('rejects malformed or expanded form %j without redemption', async body => {
    await expectRefused(await request({ body }))
    expect(calls).toHaveLength(0)
  })

  it('refuses URL tokens and methods other than POST without redemption', async () => {
    for (const options of [{ path: `/api/auth/support/enter?token=${TICKET}` }, { path: '/api/auth/support/enter?' }, { method: 'GET' }, { method: 'PUT' }]) await expectRefused(await request(options))
    expect(calls).toHaveLength(0)
  })

  it.each(['', 'https://team.example.test/', 'http://team.example.test', 'https://user:password@team.example.test', 'https://team.example.test/path'])('fails closed without an exact configured secure origin %j', async origin => {
    vi.stubEnv('LIWAN_SUPPORT_BROWSER_ORIGIN', origin)
    await expectRefused(await request())
    expect(calls).toHaveLength(0)
  })

  it('refuses dedicated mode and disabled tenant bindings', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    await expectRefused(await request())
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 2, targets: [{ host: HOST, tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: false }] }))
    await expectRefused(await request())
    expect(calls).toHaveLength(0)
  })

  it.each(['demo-0123456789ab.example.test', 'r' + 'a'.repeat(32) + '.restore.example.test'])('refuses temporary demo or restore host %s', async host => {
    writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 2, targets: [{ host, tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
    await expectRefused(await request({ headers: { host } }))
    expect(calls).toHaveLength(0)
  })

  it.each([
    [], [COOKIE, COOKIE], [`session_id=${'native'.repeat(10)}; Secure; HttpOnly; Path=/; SameSite=Lax`], [`other=${SID}; Secure; HttpOnly; Path=/; SameSite=Lax`],
    [`session_id=${SID}; Secure; Path=/; SameSite=Lax`], [`session_id=${SID}; Secure; HttpOnly; Path=/api; SameSite=Lax`],
    [`${COOKIE}; Domain=${HOST}`], [`${COOKIE}; Max-Age=0`], [`${COOKIE}; SameSite=None`], [`${COOKIE}; Path=/evil`],
  ].map(cookies => ({ cookies })))('does not forward unsafe upstream cookie collection %j', async ({ cookies }) => {
    answer.cookies = cookies
    await expectRefused(await request())
  })

  it.each(['{}', '{"ok":false}', '{"ok":true,"token":"secret"}', '{"result":{"ok":true}}', 'not-json'])('requires strict successful upstream shape %j', async body => {
    answer.body = body
    await expectRefused(await request())
  })

  it('refuses upstream redirects without following them or exposing their location', async () => {
    answer = { status: 303, body: TICKET, cookies: [COOKIE], location: `https://evil.test/?token=${TICKET}` }
    await expectRefused(await request())
    expect(calls).toHaveLength(1)
  })

  it.each(['/api/v1/auth/support/enter', '/api/v1/auth/support/enter/', '/api/v1/auth/support/%65nter', `/api/v1/auth/support/enter?token=${TICKET}`])('blocks direct generic proxy access to %s before an upstream hop', async path => {
    const response = await request({ path, headers: { 'x-liwan-support-entry': 'server-to-server', cookie: `session_id=${SID}` } })
    expect(response.status).toBe(404)
    expect(calls).toHaveLength(0)
    expect(await response.text()).not.toContain(TICKET)
  })
})
