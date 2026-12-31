import http from 'node:http'
import { createHash, createHmac } from 'node:crypto'
import { existsSync, mkdtempSync, readdirSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, expect, it, vi } from 'vitest'
import { appendResponseHeader, createApp, createError, createRouter, defineEventHandler, getHeader, getRequestHeader, getRequestProtocol, readBody, toNodeListener } from 'h3'
import { ApiErrorSchema } from '../../../../../packages/contracts/src/common/error'

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules() })
const responseBody = (text: string): unknown => { try { return text ? JSON.parse(text) : undefined } catch { return text } }
const listen = (server: http.Server) => new Promise<string>(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(server.address() as { port: number }).port}`)))

async function fixture(mode: 'shared' | 'dedicated', guarded = false) {
  vi.resetModules()
  vi.stubEnv('LIWAN_TENANCY_MODE', mode)
  vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '')
  vi.stubEnv('NUXT_ODOO_MAX_CONCURRENCY', '1')
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-public-body-')))
  const token = 'synthetic-public-body-token-'.repeat(3)
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', join(root, 'registry.json'))
  const calls: Array<{ path: string; bytes: number; digest: string; signature?: string | string[]; tiktokSignature?: string | string[] }> = []
  const authCalls: Array<{ path: string; body: Record<string, unknown>; headers: http.IncomingHttpHeaders }> = []
  let holdReplies = false
  const heldReplies: Array<() => void> = []
  const releaseReplies = () => { holdReplies = false; for (const reply of heldReplies.splice(0)) reply() }
  const upstream = http.createServer((req, res) => {
    const hash = createHash('sha256'); let bytes = 0; let authText = ''
    req.on('data', chunk => { bytes += chunk.length; hash.update(chunk); if (req.url === '/web/session/authenticate' || req.url === '/api/v1/auth/verify') authText += chunk.toString() })
    req.on('end', () => {
      const received = { path: req.url!, bytes, digest: hash.digest('hex'), ...(req.headers['x-hub-signature-256'] ? { signature: req.headers['x-hub-signature-256'] } : {}), ...(req.headers['tiktok-signature'] ? { tiktokSignature: req.headers['tiktok-signature'] } : {}) }
      calls.push(received)
      const respond = () => {
      res.setHeader('content-type', 'application/json')
      if (authText) authCalls.push({ path: req.url!, body: JSON.parse(authText), headers: req.headers })
      if (req.url === '/web/session/authenticate') {
        const pending = JSON.parse(authText).params.login === 'mfa'
        res.setHeader('set-cookie', `session_id=${pending ? 'pending-wire' : 'verified-wire'}; HttpOnly; Path=/`)
        res.end(JSON.stringify({ result: { uid: pending ? null : 7 } })); return
      }
      if (req.url === '/api/v1/auth/verify') {
        res.setHeader('set-cookie', 'session_id=verified-wire; HttpOnly; Path=/')
        res.end(JSON.stringify({ id: 7, name: 'User', login: 'user', email: '', lang: 'ar_001', tz: 'UTC', role: 'employee', company: { id: 1, name: 'Company' }, remembered: false }))
        return
      }
      res.end(JSON.stringify(req.url === '/api/v1/me' ? { id: 7, company: { id: 1 } } : received))
      }
      if (holdReplies) heldReplies.push(respond); else respond()
    })
  })
  const upstreamUrl = await listen(upstream)
  let configuredUpstream = upstreamUrl
  if (guarded) {
    vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', root)
    vi.stubEnv('LIWAN_RELEASE_TENANT_ID', 'a')
    vi.stubEnv('LIWAN_RELEASE_TENANT_HOST', 'a.example.test')
    vi.stubEnv('LIWAN_RELEASE_IDENTITY_REVISION', '1')
    vi.stubEnv('LIWAN_DEDICATED_PROXY_TOKEN', token)
    vi.stubEnv('LIWAN_RELEASE_POOL_ID', 'blue')
    writeFileSync(join(root, 'binding.json'), JSON.stringify({ tenantId: 'a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', identityRevision: 1, commercialMode: 'non_saas' }))
    writeFileSync(join(root, 'a.json'), JSON.stringify({ schemaVersion: 1, tenantId: 'a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }))
  }
  for (const [name, value] of Object.entries({ appendResponseHeader, createError, defineEventHandler, getHeader, getRequestHeader, getRequestProtocol, readBody })) vi.stubGlobal(name, value)
  const { assertSameSiteJson } = await import('../same-site')
  vi.stubGlobal('assertSameSiteJson', assertSameSiteJson)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: configuredUpstream, odooDb: guarded ? 'db_a' : 'scratch_auth_body', authProxyClientIpHeader: '' }))
  const transport = await import('../tenantTransport')
  const handler = (await import('../../routes/api/v1/[...path]')).default
  const login = (await import('../../api/auth/login.post')).default
  const verify = (await import('../../api/auth/verify.post')).default
  const app = createApp()
  if (guarded) app.use((await import('../../middleware/tenant-boundary')).default)
  // Mirror Nitro's own mounting (nitropack/dist/runtime/internal/app.mjs): ONE preemptive router holds every
  // method-scoped server/api route plus the `/api/v1/**` catch-all. `preemptive` is what makes an unsupported
  // method answer 405 from the router; without it the request falls through to the proxy and is refused as an
  // unauthenticated session (401) instead. The router is also what accepts trailing-slash aliases.
  const router = createRouter({ preemptive: true })
  router.post('/api/auth/login', login); router.post('/api/auth/verify', verify)
  // `use` is the method-agnostic registration (`method` defaults to "all"), the same as Nitro's `h.method === undefined`.
  router.use('/api/v1/**', handler)
  app.use(router.handler)
  const webRequests: http.IncomingMessage[] = []
  const guardRequests: http.IncomingMessage[] = []
  const bodyBytes = new WeakMap<http.IncomingMessage, number>()
  const observe = (requests: http.IncomingMessage[], req: http.IncomingMessage) => {
    requests.push(req)
    // Observe emitted bytes without installing a consumer or changing stream flow.
    const emit = req.emit.bind(req)
    req.emit = (name: string | symbol, ...args: unknown[]) => {
      if (name === 'data' && Buffer.isBuffer(args[0])) bodyBytes.set(req, (bodyBytes.get(req) ?? 0) + args[0].length)
      return emit(name, ...args)
    }
  }
  const listener = toNodeListener(app)
  const web = http.createServer((req, res) => { observe(webRequests, req); listener(req, res) })
  let url = await listen(web)
  let guard: http.Server | undefined
  let openCookie: (value: string) => string = value => value
  if (guarded) {
    writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: upstreamUrl, webUrl: url, wsUrl: upstreamUrl } } }))
    const { createGuard, sessionCodec } = await import('../../../../../deploy/shared/guard.mjs')
    const { createDedicatedGuard } = await import('../../../../../deploy/shared/dedicated_guard.mjs')
    const keys = { test: 'synthetic-public-body-cookie-'.repeat(3) }
    guard = mode === 'shared'
      ? createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'test', odooUrl: upstreamUrl, webUrl: url, wsUrl: upstreamUrl, releaseRoutesDir: root, releaseAssetsDir: undefined })
      : createDedicatedGuard({ bindingPath: join(root, 'binding.json'), releaseRoutesDir: root, proxyToken: token, releaseAssetsDir: undefined })
    guard.prependListener('request', req => observe(guardRequests, req))
    url = await listen(guard)
    configuredUpstream = url
    if (mode === 'shared') openCookie = value => sessionCodec(keys, 'test').open(value, { tenantId: 'a', registryRevision: 1 }).sid
  }
  const headers: Record<string, string> = guarded ? { host: 'a.example.test' } : mode === 'shared'
    ? { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' } : {}
  let release: (() => void) | undefined
  let blocker: Promise<void> | undefined
  return {
    url, headers, calls, authCalls, webRequests, guardRequests, openCookie,
    internalHeaders: { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' },
    readBytes: (req: http.IncomingMessage) => bodyBytes.get(req) ?? 0,
    holdReplies() { holdReplies = true },
    releaseReplies,
    async hold() {
      blocker = transport.withUpstreamSlot(() => new Promise<void>(resolve => { release = resolve }))
      await Promise.resolve()
    },
    async release() { release?.(); await blocker },
    call(path: string, body?: Buffer, extra: Record<string, string> = {}, method = body ? 'POST' : 'GET') {
      return new Promise<{ status: number; body: unknown; headers: http.IncomingHttpHeaders }>((resolve, reject) => {
        const request = http.request(new URL(path, url), { method, headers: { ...headers, ...extra } }, response => {
          let text = ''; response.on('data', chunk => { text += chunk }); response.on('end', () => resolve({ status: response.statusCode!, body: responseBody(text), headers: response.headers }))
        })
        request.on('error', reject); request.setTimeout(2000, () => request.destroy(Error('wire_timeout'))); request.end(body)
      })
    },
    async close() {
      releaseReplies()
      release?.(); await blocker
      for (const server of [guard, web, upstream]) { if (server) { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())) } }
      if (guarded) await vi.waitFor(() => {
        const leases = join(root, 'leases', 'a')
        expect(existsSync(leases) ? readdirSync(leases) : []).toHaveLength(0)
      })
      rmSync(root, { recursive: true })
    },
  }
}

// The WhatsApp hook has no session: the signed envelope must reach Odoo byte for byte, since
// Odoo verifies Meta's HMAC over the raw body, and a body above 1 MiB never reaches the queue.
it.each(['shared', 'dedicated'] as const)('%s forwards the session-less WhatsApp hook body unchanged', async mode => {
  const wire = await fixture(mode)
  try {
    const envelope = Buffer.from('{"object":"whatsapp_business_account","entry":[]}')
    const hook = await wire.call('/api/v1/inbox/hooks/whatsapp', envelope, { 'content-type': 'application/json', 'x-hub-signature-256': 'sha256=00' })
    expect(hook.status).toBe(200)
    expect(hook.body).toEqual({ path: '/api/v1/inbox/hooks/whatsapp', bytes: envelope.length, digest: createHash('sha256').update(envelope).digest('hex'), signature: 'sha256=00' })
    expect(wire.calls.map(call => call.path)).toEqual(['/api/v1/inbox/hooks/whatsapp'])
  } finally { await wire.close() }
})

// TikTok signs `{t}.{raw body}` and Odoo checks it, so the hook must be session-less, keep the body byte for byte
// (the pretty-printed spacing below would not survive a JSON round trip) and forward only its own header.
const tiktokSignature = (body: Buffer, secret = 'synthetic-client-secret') => {
  const t = String(Math.floor(Date.now() / 1000))
  return `t=${t},s=${createHmac('sha256', secret).update(`${t}.`).update(body).digest('hex')}`
}

it.each(['shared', 'dedicated'] as const)('%s forwards a signed session-less TikTok hook delivery unchanged', async mode => {
  const wire = await fixture(mode)
  try {
    const envelope = Buffer.from('{ "event": "message",\n  "user_openid": "u-1",  "content": "{\\"text\\": \\"مرحبا\\"}" }')
    const signature = tiktokSignature(envelope)
    const hook = await wire.call('/api/v1/inbox/hooks/tiktok', envelope, { 'content-type': 'application/json', 'tiktok-signature': signature })
    expect(hook.status).toBe(200)
    expect(hook.body).toEqual({ path: '/api/v1/inbox/hooks/tiktok', bytes: envelope.length, digest: createHash('sha256').update(envelope).digest('hex'), tiktokSignature: signature })
    // No session probe (`/api/v1/me`) or login reached Odoo: the delivery was admitted as public.
    expect(wire.calls.map(call => call.path)).toEqual(['/api/v1/inbox/hooks/tiktok'])
  } finally { await wire.close() }
})

// The customer's quotation answer carries a drawn signature (a base64 PNG of up to 48 KB), so only the
// quotation routes take a body above the 16 KB form size, up to 96 KB; every other public route keeps 16 KB.
const PADDING = '{"access_token":"tok-7","signature":""}'.length
const jsonBody = (bytes: number) => Buffer.from(`{"access_token":"tok-7","signature":"${'A'.repeat(bytes - PADDING)}"}`)

it.each(['shared', 'dedicated'] as const)('%s forwards a public quotation answer up to 96 KB and refuses larger ones and other public bodies above 16 KB', async mode => {
  const wire = await fixture(mode)
  try {
    const headers = { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin' }
    const signed = jsonBody(64 * 1024)
    const accepted = await wire.call('/api/v1/public/sales/quotations/7/accept', signed, headers)
    expect(accepted.status).toBe(200)
    expect(accepted.body).toMatchObject({ path: '/api/v1/public/sales/quotations/7/accept', bytes: signed.length, digest: createHash('sha256').update(signed).digest('hex') })
    for (const path of ['/api/v1/public/sales/quotations/7/accept', '/api/v1/public/payments/invoices/7/transactions']) {
      const over = await wire.call(path, jsonBody(path.includes('/sales/') ? 96 * 1024 + 1 : 16 * 1024 + 1), headers)
      expect(over.status).toBe(413)
      expect(ApiErrorSchema.parse((over.body as { data: unknown }).data).code).toBe('payload_too_large')
    }
    expect(wire.calls.map(call => call.path)).toEqual(['/api/v1/public/sales/quotations/7/accept'])
  } finally { await wire.close() }
})

it.each([
  ['shared', '/api/v1/inbox/hooks/whatsapp', 'POST'],
  ['dedicated', '/api/v1/inbox/hooks/whatsapp', 'POST'],
  ['shared', '/api/v1/inbox/hooks/tiktok', 'POST'],
  ['dedicated', '/api/v1/inbox/hooks/tiktok', 'POST'],
  ['shared', '/api/v1/branding', 'GET'],
  ['dedicated', '/api/v1/branding', 'GET'],
] as const)('%s %s %s forwards only the signature header that path owns', async (mode, path, method) => {
  // Guarded, so both modes reach Odoo through `tenantTransport`; the unguarded dedicated mode proxies every browser header.
  const wire = await fixture(mode, true)
  try {
    const body = method === 'POST' ? Buffer.from('{}') : undefined
    const owned = path.endsWith('/tiktok') ? 'tiktok-signature' : path.endsWith('/whatsapp') ? 'x-hub-signature-256' : undefined
    const response = await wire.call(path, body, { 'content-type': 'application/json', 'tiktok-signature': 't=1,s=00', 'x-hub-signature-256': 'sha256=00' }, method)
    expect(response.status).toBe(200)
    const [received] = wire.calls
    expect(received?.tiktokSignature).toBe(owned === 'tiktok-signature' ? 't=1,s=00' : undefined)
    expect(received?.signature).toBe(owned === 'x-hub-signature-256' ? 'sha256=00' : undefined)
  } finally { await wire.close() }
})

it.each([
  ['shared', 'whatsapp'], ['dedicated', 'whatsapp'], ['shared', 'tiktok'], ['dedicated', 'tiktok'],
] as const)('%s rejects a %s hook body above 1 MiB before queueing it', async (mode, provider) => {
  const wire = await fixture(mode)
  let upload: http.ClientRequest | undefined
  try {
    const result = await new Promise<{ status: number; body: unknown }>((resolve, reject) => {
      upload = http.request(new URL(`/api/v1/inbox/hooks/${provider}`, wire.url), { method: 'POST', headers: { ...wire.headers, 'content-type': 'application/json', 'content-length': String(1024 * 1024 + 1) } }, response => {
        let text = ''; response.on('data', chunk => { text += chunk }); response.on('end', () => resolve({ status: response.statusCode!, body: JSON.parse(text) }))
      })
      upload.on('error', reject); upload.setTimeout(500, () => upload!.destroy(Error('waited_for_oversized_hook_body'))); upload.flushHeaders()
    })
    expect(result.status).toBe(413)
    expect(ApiErrorSchema.parse((result.body as { data: unknown }).data).code).toBe('payload_too_large')
    expect(wire.calls).toHaveLength(0)
  } finally { upload?.destroy(); await wire.close() }
})

// Both declared and chunked overflows must fail before a second-step body reaches the work queue. This is the
// route's own 1 KiB limit (the shared `MAX_PUBLIC_MFA_BODY`), proven at the BFF because the edges do not cap these
// paths yet.
it.each([
  ['shared', 'declared'], ['shared', 'chunked'], ['dedicated', 'declared'], ['dedicated', 'chunked'],
] as const)('%s rejects an oversized second-step %s body before buffering/queueing it', async (mode, framing) => {
  const wire = await fixture(mode)
  let upload: http.ClientRequest | undefined
  try {
    await wire.hold()
    const result = await new Promise<{ status: number; body: unknown }>((resolve, reject) => {
      upload = http.request(new URL('/api/auth/verify', wire.url), { method: 'POST', headers: { ...wire.headers, cookie: 'session_id=unverified-mfa', 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...(framing === 'declared' ? { 'content-length': '1025' } : {}) } }, response => {
        let text = ''; response.on('data', chunk => { text += chunk }); response.on('end', () => resolve({ status: response.statusCode!, body: JSON.parse(text) }))
      })
      upload.on('error', reject); upload.setTimeout(500, () => upload!.destroy(Error('waited_for_oversized_mfa_body')))
      if (framing === 'chunked') upload.write(Buffer.alloc(1025, 32)); else upload.flushHeaders()
      // Leave the body incomplete: a declared length check / incremental byte limit must reject now.
    })
    expect(result.status).toBe(413)
    expect(ApiErrorSchema.parse((result.body as { data: unknown }).data).code).toBe('payload_too_large')
    expect(wire.calls).toHaveLength(0)
    if (!upload) throw Error('wire upload was not created')
    upload.destroy()
    await wire.release()
    expect((await wire.call('/api/v1/branding')).status).toBe(200)
  } finally { upload?.destroy(); await wire.close() }
})

// The second sign-in step is a BFF route: the browser posts /api/auth/verify and this server hops to Odoo with the
// pending cookie. Its Odoo path is a public API route too (a visitor has only the pre-login session), so it is
// listed in PUBLIC_API_METHODS with the small public-auth body limit; a session is never required to finish a
// sign-in, and the pending cookie is what bounds it to one account.
it.each(['shared', 'dedicated'] as const)('%s carries the small second-step payload at the BFF and keeps the exact 16MiB authenticated upload', async mode => {
  const wire = await fixture(mode)
  try {
    const code = Buffer.from('{"code":"123456"}')
    const small = await wire.call('/api/auth/verify', code, { 'content-type': 'application/json', cookie: 'session_id=pending-wire' })
    expect(small.status).toBe(200)
    expect(small.body).toMatchObject({ login: 'user', remembered: false })
    expect(wire.authCalls[0]!.body).toEqual({ code: '123456' })

    // The same path through the browser proxy reaches Odoo without a session: the pending cookie is
    // the only authority, exactly as on the BFF hop above.
    const direct = await wire.call('/api/v1/auth/verify', code, { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', cookie: 'session_id=pending-wire' })
    expect(direct.status).toBe(200)
    expect(wire.authCalls).toHaveLength(2)
    expect(wire.authCalls[1]!.body).toEqual({ code: '123456' })

    const upload = Buffer.alloc(16 * 1024 * 1024, 65)
    const result = await wire.call('/api/v1/echo', upload, { cookie: 'session_id=verified', 'sec-fetch-site': 'same-origin', 'content-type': 'application/octet-stream' })
    expect(result.status).toBe(200)
    expect(result.body).toEqual({ path: '/api/v1/echo', bytes: 16 * 1024 * 1024, digest: createHash('sha256').update(upload).digest('hex') })
    expect(wire.calls.map(call => call.path)).toEqual(['/api/v1/auth/verify', '/api/v1/auth/verify', '/api/v1/me', '/api/v1/echo'])
  } finally { await wire.close() }
})

// Removing the structured failure data must break useApi's real strict-schema parse over HTTP.
it.each([['shared', 'overflow'], ['shared', 'timeout'], ['dedicated', 'overflow'], ['dedicated', 'timeout']] as const)('%s serializes queue %s with strict errors and restores capacity', async (mode, kind) => {
  const wire = await fixture(mode)
  const waiting: Array<ReturnType<typeof wire.call>> = []
  try {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await wire.hold()
    // Public response admission is the outer bound: two active +16 queued.
    const count = kind === 'overflow' ? 18 : 1
    for (let i = 0; i < count; i++) { const response = wire.call('/api/v1/branding'); void response.catch(() => {}); waiting.push(response) }
    await vi.waitFor(() => expect(vi.getTimerCount()).toBe(count + 1))
    if (kind === 'overflow') {
      const overflow = await wire.call('/api/v1/branding')
      expect(overflow.status).toBe(502)
      expect(ApiErrorSchema.parse((overflow.body as { data: unknown }).data)).toEqual({ code: 'tenant_upstream_unavailable', message: 'The upstream service is temporarily unavailable.' })
      expect(vi.getTimerCount()).toBe(19)
    }
    expect(wire.calls).toHaveLength(0)
    // A response waiter can be admitted into the separate work queue after its first15s phase.
    await vi.advanceTimersByTimeAsync(30_000)
    vi.useRealTimers()
    for (const response of await Promise.all(waiting)) {
      expect(response.status).toBe(502)
      expect(ApiErrorSchema.parse((response.body as { data: unknown }).data)).toEqual({ code: 'tenant_upstream_unavailable', message: 'The upstream service is temporarily unavailable.' })
    }
    await wire.release()
    expect((await wire.call('/api/v1/branding')).status).toBe(200)
    expect(wire.calls.map(call => call.path)).toEqual(['/api/v1/branding'])
  } finally {
    vi.useRealTimers()
    await wire.release()
    await Promise.allSettled(waiting)
    await wire.close()
  }
})


it.each([
  ['shared', 'verify', 'declared', 1024], ['shared', 'verify', 'chunked', 1024],
  ['dedicated', 'verify', 'declared', 1024], ['dedicated', 'verify', 'chunked', 1024],
  ['shared', 'login', 'declared', 65536], ['shared', 'login', 'chunked', 65536],
  ['dedicated', 'login', 'declared', 65536], ['dedicated', 'login', 'chunked', 65536],
] as const)('%s BFF %s rejects %s oversized JSON before parsing or upstream admission', async (mode, endpoint, framing, limit) => {
  const wire = await fixture(mode)
  let upload: http.ClientRequest | undefined
  try {
    await wire.hold()
    const response = await new Promise<{ status: number; body: unknown }>((resolve, reject) => {
      upload = http.request(new URL('/api/auth/' + endpoint, wire.url), { method: 'POST', headers: { ...wire.headers, 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...(framing === 'declared' ? { 'content-length': String(limit + 1) } : {}) } }, reply => {
        let text = ''; reply.on('data', chunk => { text += chunk }); reply.on('end', () => resolve({ status: reply.statusCode!, body: JSON.parse(text) }))
      })
      upload.on('error', reject); upload.setTimeout(500, () => upload!.destroy(Error('waited_for_oversized_bff_body')))
      if (framing === 'declared') upload.flushHeaders(); else upload.write(Buffer.alloc(limit + 1, 32))
    })
    expect(response.status).toBe(413)
    expect(ApiErrorSchema.parse((response.body as { data: unknown }).data).code).toBe('payload_too_large')
    expect(wire.calls).toHaveLength(0)
  } finally { upload?.destroy(); await wire.close() }
})

it.each(['shared', 'dedicated'] as const)('%s BFF auth retains pending MFA, rotated cookies and valid boundary-sized credentials', async mode => {
  const wire = await fixture(mode)
  try {
    const login = Buffer.from('{"login":"mfa","password":"synthetic"}')
    const padded = Buffer.concat([login, Buffer.alloc(65536 - login.length, 32)])
    const first = await wire.call('/api/auth/login', padded, { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin' })
    expect(first.status).toBe(200)
    expect(first.body).toEqual({ ok: false, mfa: 'code' })
    expect(first.headers['set-cookie']![0]).toContain('session_id=pending-wire')
    expect(/; Secure/.test(first.headers['set-cookie']![0]!)).toBe(mode === 'shared')
    const code = Buffer.from('{"code":"123456"}')
    const mfa = await wire.call('/api/auth/verify', Buffer.concat([code, Buffer.alloc(1024 - code.length, 32)]), { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', cookie: 'session_id=pending-wire' })
    expect(mfa.status).toBe(200)
    expect(mfa.body).toMatchObject({ login: 'user', remembered: false })
    expect(mfa.headers['set-cookie']![0]).toContain('session_id=verified-wire')
    expect(wire.authCalls[0]!.body).toEqual({ jsonrpc: '2.0', method: 'call', params: { db: mode === 'shared' ? 'db_a' : 'scratch_auth_body', login: 'mfa', password: 'synthetic' } })
    expect(wire.authCalls[1]!.body).toEqual({ code: '123456' })
    expect(wire.authCalls[1]!.headers.cookie).toBe('session_id=pending-wire')
    const calls = wire.calls.length
    expect((await wire.call('/api/auth/verify', code, { 'content-type': 'application/json', 'sec-fetch-site': 'cross-site' })).status).toBe(403)
    expect(wire.calls).toHaveLength(calls)
  } finally { await wire.close() }
})

it.each([['shared', 'login'], ['shared', 'verify'], ['dedicated', 'login'], ['dedicated', 'verify']] as const)('%s BFF %s reports malformed JSON and non-object payloads with strict 400 errors', async (mode, endpoint) => {
  const wire = await fixture(mode)
  try {
    for (const text of ['{', 'null', '[]']) {
      const response = await wire.call('/api/auth/' + endpoint, Buffer.from(text), { 'content-type': 'application/json' })
      expect(response.status).toBe(400)
      expect(ApiErrorSchema.parse((response.body as { data: unknown }).data)).toEqual({ code: 'invalid_json', message: 'The request body must be a valid JSON object.' })
    }
    expect(wire.calls).toHaveLength(0)
  } finally { await wire.close() }
})

it.each(['shared', 'dedicated'] as const)('%s BFF login preserves missing credentials status/code with a strict error', async mode => {
  const wire = await fixture(mode)
  try {
    const response = await wire.call('/api/auth/login', Buffer.from('{}'), { 'content-type': 'application/json' })
    expect(response.status).toBe(400)
    expect(ApiErrorSchema.parse((response.body as { data: unknown }).data)).toEqual({ code: 'missing_credentials', message: 'Login and password are required.' })
    expect(wire.calls).toHaveLength(0)
  } finally { await wire.close() }
})


// The edges still cap only the retired /api/auth/totp path at the public-MFA size (package P3 owns both guard
// files, so this file must not assume a guard cap for /api/auth/verify). Every guard-level case therefore stays on
// /api/auth/login's 64 KiB limit; the BFF-level cases above already prove the verify route's own 1 KiB limit.
it.each(([
  ['shared', 'login', 'declared', 65536], ['shared', 'login', 'chunked', 65536],
  ['dedicated', 'login', 'declared', 65536], ['dedicated', 'login', 'chunked', 65536],
] as const).flatMap(testCase => ['', '/'].map(suffix => [...testCase, suffix] as const)))('%s guard caps public BFF %s %s body before forwarding or buffering it (limit %i suffix %s)', async (mode, endpoint, framing, limit, suffix) => {
  const wire = await fixture(mode, true)
  let upload: http.ClientRequest | undefined
  try {
    const response = await new Promise<{ status: number; body: unknown }>((resolve, reject) => {
      upload = http.request(new URL('/api/auth/' + endpoint + suffix + '?step=confirm', wire.url), { method: 'POST', headers: { ...wire.headers, 'content-type': 'application/json', ...(framing === 'declared' ? { 'content-length': String(limit + 1) } : {}) } }, reply => {
        let text = ''; reply.on('data', chunk => { text += chunk }); reply.on('end', () => resolve({ status: reply.statusCode!, body: JSON.parse(text) }))
      })
      upload.on('error', reject); upload.setTimeout(500, () => upload!.destroy(Error('guard_waited_for_oversized_body')))
      if (framing === 'declared') upload.flushHeaders(); else upload.write(Buffer.alloc(limit + 1, 32))
    })
    expect(response.status).toBe(413)
    expect(ApiErrorSchema.parse(response.body)).toEqual({ code: 'payload_too_large', message: 'The request body exceeds the allowed size.' })
    expect(wire.webRequests).toHaveLength(0)
    expect(wire.calls).toHaveLength(0)
  } finally { upload?.destroy(); await wire.close() }
})

it.each((['shared', 'dedicated'] as const).flatMap(mode => ['', '/'].map(suffix => [mode, suffix] as const)))('%s real guard and BFF retain boundary-sized auth, MFA cookie rotation and selector checks (suffix %s)', async (mode, suffix) => {
  const wire = await fixture(mode, true)
  try {
    const login = Buffer.from('{"login":"mfa","password":"synthetic"}')
    const first = await wire.call('/api/auth/login' + suffix + '?step=confirm', Buffer.concat([login, Buffer.alloc(65536 - login.length, 32)]), { 'content-type': 'application/json' })
    expect(first.status).toBe(200)
    expect(first.body).toEqual({ ok: false, mfa: 'code' })
    const cookie = first.headers['set-cookie']![0]!.split(';')[0]!
    const cookieName = '__Host-session_id='
    expect(cookie.startsWith(cookieName)).toBe(true)
    expect(wire.openCookie(cookie.slice(cookieName.length))).toBe('pending-wire')
    const code = Buffer.from('{"code":"123456"}')
    const second = await wire.call('/api/auth/verify' + suffix + '?step=confirm', Buffer.concat([code, Buffer.alloc(1024 - code.length, 32)]), { 'content-type': 'application/json', cookie })
    expect(second.status).toBe(200)
    // The second step answers the signed-in identity plus whether this browser was remembered, never `{ok:true}`.
    expect(second.body).toMatchObject({ login: 'user', company: { id: 1, name: 'Company' }, remembered: false })
    expect(wire.openCookie(second.headers['set-cookie']![0]!.split(';')[0]!.slice(cookieName.length))).toBe('verified-wire')
    expect(wire.authCalls[0]!.body).toEqual({ jsonrpc: '2.0', method: 'call', params: { db: 'db_a', login: 'mfa', password: 'synthetic' } })
    expect(wire.authCalls[1]!.headers.cookie).toBe('session_id=pending-wire')
    expect(wire.authCalls[1]!.body).toEqual({ code: '123456' })
    for (const call of wire.authCalls) expect(call.headers['x-liwan-proxy-token']).toBeUndefined()
    const before = wire.calls.length
    const selected = await wire.call('/api/auth/login' + suffix + '?step=confirm', Buffer.from('{"db":"foreign","login":"user","password":"synthetic"}'), { 'content-type': 'application/json' })
    expect(selected.status).toBe(mode === 'shared' ? 400 : 403)
    expect(wire.calls).toHaveLength(before)
  } finally { await wire.close() }
})

// An unsupported method is refused before any body is buffered or any upstream slot is taken. Two owners answer
// it, and each keeps its own real envelope: this server's public proxy answers 405 with an `allow` header and the
// structured `method_not_allowed` code; the method-scoped BFF route (`/api/auth/login`, declared as `*.post.ts`)
// is refused by Nitro's preemptive router itself, which answers a bare 405 before its handler runs. The dedicated
// edge refuses a GET that carries a body itself (403, plain text) before it reaches either owner.
it.each([
  ['shared', '/api/v1/branding', 'POST', 'GET, HEAD', 'proxy'],
  ['dedicated', '/api/v1/branding', 'POST', 'GET, HEAD', 'proxy'],
  ['shared', '/api/v1/inbox/hooks/whatsapp', 'PUT', 'GET, POST', 'proxy'],
  ['dedicated', '/api/v1/inbox/hooks/whatsapp', 'PUT', 'GET, POST', 'proxy'],
  ['shared', '/api/v1/inbox/hooks/tiktok', 'GET', 'POST', 'proxy'],
  ['dedicated', '/api/v1/inbox/hooks/tiktok', 'GET', 'POST', 'guard'],
  ['shared', '/api/auth/login', 'GET', 'POST', 'router'],
  ['dedicated', '/api/auth/login', 'GET', 'POST', 'guard'],
] as const)('%s public %s refuses unsupported %s before body buffering (%s)', async (mode, path, method, allow, owner) => {
  const wire = await fixture(mode, true)
  let upload: http.ClientRequest | undefined
  try {
    const response = await new Promise<{ status: number; body: unknown; allow: string | undefined; connection: string | undefined }>((resolve, reject) => {
      upload = http.request(new URL(path, wire.url), { method, headers: { ...wire.headers, 'content-type': 'application/json', 'content-length': '1000000' } }, reply => {
        let text = ''; reply.on('data', chunk => { text += chunk }); reply.on('end', () => resolve({ status: reply.statusCode!, body: owner === 'guard' ? text : JSON.parse(text), allow: reply.headers.allow, connection: reply.headers.connection }))
      })
      upload.on('error', reject); upload.setTimeout(500, () => upload!.destroy(Error('waited_for_unsupported_method_body'))); upload.write('{')
    })
    if (owner === 'guard') {
      expect(response.status).toBe(403)
      expect(response.body).toBe('dedicated_boundary_rejected')
      expect(wire.calls).toHaveLength(0)
      expect(wire.webRequests).toHaveLength(0)
      expect(wire.guardRequests).toHaveLength(1)
      expect(wire.guardRequests[0]!.complete).toBe(false)
      // The refusal closes the connection instead of draining the declared body.
      expect(response.connection).toBe('close')
      await vi.waitFor(() => expect(wire.guardRequests[0]!.socket.destroyed).toBe(true))
      upload!.destroy()
      expect((await wire.call('/api/v1/branding')).status).toBe(200)
      expect((await wire.call('/api/v1/branding', undefined, {}, 'HEAD')).status).toBe(200)
      return
    }
    expect(response.status).toBe(405)
    if (owner === 'proxy') {
      expect(response.allow).toBe(allow)
      expect(ApiErrorSchema.parse((response.body as { data: unknown }).data).code).toBe('method_not_allowed')
    } else {
      // The router names no allowed methods and carries no structured data; its message names the method.
      expect(response.allow).toBeUndefined()
      expect(response.body).toMatchObject({ statusCode: 405 })
      expect((response.body as { statusMessage?: string }).statusMessage).toContain(method.toLowerCase())
    }
    expect(wire.calls).toHaveLength(0)
    expect(wire.webRequests).toHaveLength(1)
    expect(wire.webRequests[0]!.complete).toBe(false)
    await vi.waitFor(() => expect(wire.webRequests[0]!.socket.destroyed).toBe(true))
    if (!upload) throw Error('wire upload was not created')
    upload.destroy()
    expect((await wire.call('/api/v1/branding')).status).toBe(200)
    expect((await wire.call('/api/v1/branding', undefined, {}, 'HEAD')).status).toBe(200)
  } finally { upload?.destroy(); await wire.close() }
})


// Without a body the dedicated edge forwards the unsupported GET, so each owner keeps its own 405 envelope there too.
it.each([
  ['/api/v1/inbox/hooks/tiktok', 'proxy'],
  ['/api/auth/login', 'router'],
] as const)('dedicated public %s answers its own 405 to a GET without a body (%s)', async (path, owner) => {
  const wire = await fixture('dedicated', true)
  try {
    const response = await wire.call(path, undefined, {}, 'GET')
    expect(response.status).toBe(405)
    if (owner === 'proxy') {
      expect(response.headers.allow).toBe('POST')
      expect(ApiErrorSchema.parse((response.body as { data: unknown }).data).code).toBe('method_not_allowed')
    } else expect(response.body).toMatchObject({ statusCode: 405 })
    expect(wire.calls).toHaveLength(0)
  } finally { await wire.close() }
})



function startBody(wire: Awaited<ReturnType<typeof fixture>>, path: string, bytes: Buffer, headers: Record<string, string>, finish = true) {
  const request = http.request(new URL(path, wire.url), { method: 'POST', headers: { ...wire.headers, 'sec-fetch-site': 'same-origin', 'content-type': 'application/json', 'content-length': String(16 * 1024 * 1024), ...headers } })
  const response = new Promise<{ status: number; body: unknown }>((resolve, reject) => {
    request.on('response', reply => {
      let text = ''; reply.on('data', chunk => { text += chunk }); reply.on('end', () => resolve({ status: reply.statusCode!, body: responseBody(text) }))
    })
    request.on('error', reject)
  })
  void response.catch(() => {})
  if (finish) request.end(bytes); else request.write(bytes)
  return { request, response }
}
const uploadBytes = () => Buffer.concat([Buffer.from('{}'), Buffer.alloc(16 * 1024 * 1024 - 2, 32)])
async function verifiedCookie(wire: Awaited<ReturnType<typeof fixture>>) {
  const login = await wire.call('/api/auth/login', Buffer.from('{"login":"user","password":"synthetic"}'), { 'content-type': 'application/json' })
  expect(login.status).toBe(200)
  const cookie = login.headers['set-cookie']?.[0]?.split(';')[0]
  if (!cookie) throw Error('verified login did not issue a session cookie')
  expect((await wire.call('/api/v1/branding', undefined, { cookie })).status).toBe(200)
  // Warm real session admission before holding the work gate.
  expect((await wire.call('/api/v1/echo', Buffer.from('{}'), { cookie, 'sec-fetch-site': 'same-origin', 'content-type': 'application/json' })).status).toBe(200)
  return cookie
}

it.each(['shared', 'dedicated'] as const)('%s bounds aggregate authenticated 16MiB read/retain before the upstream work queue', async mode => {
  const wire = await fixture(mode, true)
  const uploads: ReturnType<typeof startBody>[] = []
  try {
    const cookie = await verifiedCookie(wire)
    await wire.hold()
    const bytes = uploadBytes()
    for (let i = 0; i < 5; i++) uploads.push(startBody(wire, '/api/v1/echo?aggregate=' + i, bytes, { cookie }))
    await vi.waitFor(() => {
      const requests = wire.webRequests.filter(req => req.url?.includes('aggregate='))
      expect(requests).toHaveLength(5)
      for (const req of requests.slice(0, 4)) expect(wire.readBytes(req)).toBe(bytes.length)
    }, { timeout: 3000 })
    const fifth = wire.webRequests.find(req => req.url?.endsWith('aggregate=4'))
    if (!fifth) throw Error('fifth upload did not reach Nuxt')
    // Four bodies have finished reading and await work; releasing body credits after read fails this oracle.
    expect(wire.readBytes(fifth)).toBe(0)
    expect(wire.calls.filter(call => call.path.includes('aggregate='))).toHaveLength(0)
    await wire.release()
    const results = await Promise.all(uploads.map(upload => upload.response))
    for (const result of results) expect(result.status).toBe(200)
    const calls = wire.calls.filter(call => call.path.includes('aggregate='))
    expect(calls).toHaveLength(5)
    for (const call of calls) expect(call).toMatchObject({ bytes: bytes.length, digest: createHash('sha256').update(bytes).digest('hex') })
  } finally { for (const upload of uploads) upload.request.destroy(); await wire.close() }
})

it.each((['shared', 'dedicated'] as const).flatMap(mode => ['external', 'internal'].map(hop => [mode, hop] as const)))('%s guard bounds %s buffering and retains credit through real upstream settlement', async (mode, hop) => {
  const wire = await fixture(mode, true)
  const uploads: ReturnType<typeof startBody>[] = []
  try {
    wire.holdReplies()
    const prefix = hop === 'external' ? '/api/auth/login?guard-body=' : '/api/v1/echo?guard-body='
    const bytes = hop === 'external' ? Buffer.from('{"login":"user","password":"synthetic"}') : uploadBytes()
    const headers: Record<string, string> = hop === 'external' ? { 'content-length': String(bytes.length) } : wire.internalHeaders
    for (let i = 0; i < 5; i++) uploads.push(startBody(wire, prefix + i, bytes, headers))
    await vi.waitFor(() => {
      const requests = wire.guardRequests.filter(req => req.url?.startsWith(prefix))
      expect(requests).toHaveLength(5)
      for (const req of requests.slice(0, 4)) expect(wire.readBytes(req)).toBe(bytes.length)
      expect(wire.calls.length).toBeGreaterThanOrEqual(hop === 'external' ? 1 : 4)
    }, { timeout: 3000 })
    const fifth = wire.guardRequests.find(req => req.url === prefix + '4')
    if (!fifth) throw Error('fifth guarded body did not arrive')
    expect(wire.readBytes(fifth)).toBe(0)
    const disconnected = mode === 'shared' && hop === 'internal' ? uploads[0] : undefined
    if (disconnected) {
      disconnected.request.destroy()
      await vi.waitFor(() => expect(wire.guardRequests.find(req => req.url === prefix + '0')?.destroyed).toBe(true))
      expect(wire.readBytes(fifth)).toBe(0)
    }
    wire.releaseReplies()
    for (const response of await Promise.all(uploads.filter(upload => upload !== disconnected).map(upload => upload.response))) expect(response.status).toBe(200)
    expect(wire.calls).toHaveLength(5)
    if (disconnected) {
      // Refill all four credits: one leaked continuation credit must fail this oracle.
      wire.holdReplies()
      const recoveryPrefix = '/api/v1/echo?credit-recovery='
      const recovery = Array.from({ length: 4 }, (_, index) => startBody(wire, recoveryPrefix + index, bytes, headers))
      uploads.push(...recovery)
      await vi.waitFor(() => {
        const requests = wire.guardRequests.filter(req => req.url?.startsWith(recoveryPrefix))
        expect(requests).toHaveLength(4)
        for (const req of requests) expect(wire.readBytes(req)).toBe(bytes.length)
        expect(wire.calls).toHaveLength(9)
      }, { timeout: 3000 })
      wire.releaseReplies()
      for (const response of await Promise.all(recovery.map(upload => upload.response))) expect(response.status).toBe(200)
    }
  } finally { wire.releaseReplies(); for (const upload of uploads) upload.request.destroy(); await wire.close() }
})

it.each((['shared', 'dedicated'] as const).flatMap(mode => ['nuxt', 'guard-external', 'guard-internal'].map(hop => [mode, hop] as const)))('%s %s body queue is unread and bounded, cancels waiters/readers and serializes timeouts with recovery', async (mode, hop) => {
  const wire = await fixture(mode, true)
  const uploads: ReturnType<typeof startBody>[] = []
  try {
    const headers: Record<string, string> = hop === 'nuxt' ? { cookie: await verifiedCookie(wire) } : hop === 'guard-internal' ? wire.internalHeaders : { 'content-length': '65536' }
    const prefix = (hop === 'guard-external' ? '/api/auth/login' : '/api/v1/echo') + '?body-queue='
    const requests = hop === 'nuxt' ? wire.webRequests : wire.guardRequests
    const errorData = (body: unknown) => ApiErrorSchema.parse(hop === 'nuxt' ? (body as { data: unknown }).data : body)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    for (let i = 0; i < 68; i++) uploads.push(startBody(wire, prefix + i, Buffer.from('{'), headers, false))
    await vi.waitFor(() => expect(requests.filter(req => req.url?.startsWith(prefix))).toHaveLength(68), { timeout: 4000 })
    // Each request's lease is flushed off the event loop before its body admission, so the 68 timers arrive over several turns.
    await vi.waitFor(() => expect(vi.getTimerCount()).toBe(68), { timeout: 4000 })
    const queued = requests.filter(req => req.url?.startsWith(prefix)).slice(4, 68)
    for (const req of queued) expect(wire.readBytes(req)).toBe(0)
    const overflow = startBody(wire, prefix + 'overflow', Buffer.from('{'), headers, false)
    uploads.push(overflow)
    const rejected = await overflow.response
    expect(vi.getTimerCount()).toBe(68)
    expect(rejected.status).toBe(502)
    expect(errorData(rejected.body)).toEqual({ code: 'tenant_upstream_unavailable', message: 'The upstream service is temporarily unavailable.' })
    // Slow uploads hold memory credits, never Odoo work slots; GET/HEAD bypass body admission.
    expect((await wire.call('/api/v1/branding')).status).toBe(200)
    expect((await wire.call('/api/v1/branding', undefined, {}, 'HEAD')).status).toBe(200)
    expect(vi.getTimerCount()).toBe(68)
    const cancelled = uploads[4]
    if (!cancelled) throw Error('missing queued client')
    cancelled.request.destroy()
    await vi.waitFor(() => expect(queued[0]?.destroyed).toBe(true))
    const replacement = startBody(wire, prefix + 'replacement', Buffer.from('{'), headers, false)
    uploads.push(replacement)
    await vi.waitFor(() => expect(requests.some(req => req.url === prefix + 'replacement')).toBe(true))
    const excess = startBody(wire, prefix + 'excess', Buffer.from('{'), headers, false)
    uploads.push(excess)
    expect((await excess.response).status).toBe(502)
    expect(vi.getTimerCount()).toBe(68)
    const abortedReader = uploads[0]
    if (!abortedReader) throw Error('missing active reader')
    abortedReader.request.destroy()
    await vi.waitFor(() => expect(wire.readBytes(queued[1]!)).toBe(1))
    // A waiter admitted when an active reader times out receives its own read deadline.
    await vi.advanceTimersByTimeAsync(30_000)
    vi.useRealTimers()
    for (const upload of uploads.filter(upload => upload !== cancelled && upload !== abortedReader)) {
      const response = await upload.response
      expect(response.status).toBe(502)
      expect(errorData(response.body).code).toBe('tenant_upstream_unavailable')
    }
    expect(wire.calls.filter(call => call.path.startsWith(prefix))).toHaveLength(0)
    const recovery = hop === 'guard-external' ? Buffer.from('{"login":"user","password":"synthetic"}') : uploadBytes()
    const result = await wire.call(hop === 'guard-external' ? '/api/auth/login' : '/api/v1/echo', recovery, { ...headers, 'sec-fetch-site': 'same-origin', 'content-length': String(recovery.length), 'content-type': 'application/json' })
    expect(result.status).toBe(200)
  } finally { vi.useRealTimers(); for (const upload of uploads) upload.request.destroy(); await wire.close() }
})
