import http from 'node:http'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { appendResponseHeader, createApp, createError, defineEventHandler, getHeader, getRequestHeader, getRequestProtocol, readRawBody, toNodeListener } from 'h3'

let upstream: http.Server
let app: http.Server
let base: string
let odooUrl: string
let answer: { status: number; headers?: Record<string, string>; body: string } = {
  status: 200,
  body: JSON.stringify({ result: { uid: 7 } }),
}

beforeAll(async () => {
  for (const [name, value] of Object.entries({ appendResponseHeader, createError, defineEventHandler, getHeader, getRequestHeader, getRequestProtocol, readRawBody })) {
    vi.stubGlobal(name, value)
  }
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl, odooDb: 'scratch_login_classify', authProxyClientIpHeader: '' }))
  const { assertSameSiteJson } = await import('../../../utils/same-site')
  vi.stubGlobal('assertSameSiteJson', assertSameSiteJson)

  upstream = http.createServer(async (req, res) => {
    for await (const _chunk of req) { /* drain */ }
    res.writeHead(answer.status, { 'content-type': 'application/json', ...answer.headers })
    res.end(answer.body)
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  odooUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`

  const h3 = createApp()
  h3.use('/login', (await import('../login.post')).default)
  app = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  base = `http://127.0.0.1:${(app.address() as { port: number }).port}`
})

beforeEach(() => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
  answer = { status: 200, body: JSON.stringify({ result: { uid: 7 } }) }
})

afterAll(async () => {
  for (const server of [app, upstream]) {
    server?.closeAllConnections()
    if (server) await new Promise<void>(resolve => server.close(() => resolve()))
  }
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

function signIn(): Promise<{ status: number; body: { ok?: boolean; mfa?: string; data?: { code?: string; retry_after?: number; message?: string } } }> {
  return new Promise((resolve, reject) => {
    const req = http.request(`${base}/login`, { method: 'POST', headers: { 'content-type': 'application/json', 'sec-fetch-site': 'same-origin' } }, (res) => {
      const chunks: Buffer[] = []
      res.on('data', chunk => chunks.push(chunk))
      res.on('end', () => resolve({ status: res.statusCode!, body: JSON.parse(Buffer.concat(chunks).toString()) }))
    })
    req.on('error', reject)
    req.end(JSON.stringify({ login: 'user@example.test', password: 'synthetic-password' }))
  })
}

const rpcError = (name: string, message = 'Odoo Server Error', extra: Record<string, unknown> = {}) =>
  JSON.stringify({ jsonrpc: '2.0', id: null, error: { code: 200, message: 'Odoo Server Error', data: { name, message, ...extra } } })

describe('login error classification', () => {
  it('maps odoo.exceptions.AccessDenied to 401 invalid_credentials without leaking Odoo prose', async () => {
    answer = { status: 200, body: rpcError('odoo.exceptions.AccessDenied', 'Unknown user user@example.test') }
    const response = await signIn()
    expect(response.status).toBe(401)
    expect(response.body.data).toEqual({ code: 'invalid_credentials' })
    expect(JSON.stringify(response.body)).not.toContain('Unknown user')
  })

  it('maps bare Access Denied auth refusals to 401 invalid_credentials', async () => {
    answer = { status: 200, body: JSON.stringify({ jsonrpc: '2.0', id: null, error: { code: 100, message: 'Access Denied' } }) }
    const response = await signIn()
    expect(response.status).toBe(401)
    expect(response.body.data).toEqual({ code: 'invalid_credentials' })
  })

  it('preserves LiwanTenantSuspended as 403 tenant_suspended', async () => {
    answer = { status: 200, body: rpcError('odoo.addons.liwan_platform.models.entitlement_service.LiwanTenantSuspended', 'Suspended') }
    const response = await signIn()
    expect(response.status).toBe(403)
    expect(response.body.data).toEqual({ code: 'tenant_suspended' })
  })

  it('maps LiwanDemoExpired to 403 demo_expired', async () => {
    answer = { status: 200, body: rpcError('odoo.addons.liwan_platform.models.entitlement_service.LiwanDemoExpired', 'Expired') }
    const response = await signIn()
    expect(response.status).toBe(403)
    expect(response.body.data).toEqual({ code: 'demo_expired' })
  })

  it('maps HTTP 429 with Retry-After header to 429 rate_limited and preserves retry_after even for non-JSON bodies', async () => {
    answer = { status: 429, headers: { 'content-type': 'text/plain', 'retry-after': '45' }, body: 'Too Many Requests' }
    const response = await signIn()
    expect(response.status).toBe(429)
    expect(response.body.data).toEqual({ code: 'rate_limited', retry_after: 45 })
  })

  it('maps HTTP 429 with JSON retry_after (or without) to 429 rate_limited', async () => {
    answer = { status: 429, body: JSON.stringify({ code: 'rate_limited', retry_after: 30 }) }
    expect(await signIn()).toMatchObject({ status: 429, body: { data: { code: 'rate_limited', retry_after: 30 } } })

    answer = { status: 429, body: JSON.stringify({ code: 'rate_limited' }) }
    const noRetry = await signIn()
    expect(noRetry.status).toBe(429)
    expect(noRetry.body.data).toEqual({ code: 'rate_limited' })
  })

  it('maps JSON-RPC TooManyRequests exceptions to 429 rate_limited', async () => {
    answer = { status: 200, body: rpcError('werkzeug.exceptions.TooManyRequests', 'Too Many Requests', { retry_after: 60 }) }
    const response = await signIn()
    expect(response.status).toBe(429)
    expect(response.body.data).toEqual({ code: 'rate_limited', retry_after: 60 })
  })

  it.each([500, 502, 503, 504])('maps upstream HTTP %i JSON errors to 503 unavailable instead of invalid_credentials', async (status) => {
    answer = { status, body: JSON.stringify({ error: { code: status, message: 'Internal Server Error' } }) }
    const response = await signIn()
    expect(response.status).toBe(503)
    expect(response.body.data).toEqual({ code: 'unavailable' })
  })

  it.each([
    'psycopg2.OperationalError',
    'builtins.RuntimeError',
    'odoo.exceptions.CacheMiss',
    'odoo.exceptions.AccessError',
  ])('maps unexpected JSON-RPC server exception %s to 503 unavailable instead of invalid_credentials', async (name) => {
    answer = { status: 200, body: rpcError(name, 'Database connection lost') }
    const response = await signIn()
    expect(response.status).toBe(503)
    expect(response.body.data).toEqual({ code: 'unavailable' })
    expect(JSON.stringify(response.body)).not.toContain('Database connection lost')
  })

  it('maps a malformed success envelope without uid to 503 unavailable', async () => {
    answer = { status: 200, body: JSON.stringify({ jsonrpc: '2.0', result: {} }) }
    const response = await signIn()
    expect(response.status).toBe(503)
    expect(response.body.data).toEqual({ code: 'unavailable' })
  })

  it('returns mfa code step when uid is null and ok when uid is present', async () => {
    answer = { status: 200, body: JSON.stringify({ result: { uid: null } }) }
    expect(await signIn()).toEqual({ status: 200, body: { ok: false, mfa: 'code' } })

    answer = { status: 200, body: JSON.stringify({ result: { uid: 7 } }) }
    expect(await signIn()).toEqual({ status: 200, body: { ok: true } })
  })
})
