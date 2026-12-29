import http from 'node:http'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { demoSignedBody } from '@liwan/commercial-contracts'
import { createApp, createError, defineEventHandler, eventHandler, getHeader, getRequestURL, setResponseHeader, setResponseStatus, toNodeListener } from 'h3'

// The marketing site's demo calls on the common host, over a real H3 app and a stub control plane.
let upstream: http.Server
let app: http.Server
let base: string
let controlUrl = ''
let calls: { path: string; body: string; headers: http.IncomingHttpHeaders }[] = []
let answer: { status: number; body: unknown } = { status: 200, body: {} }
let enabled = true
const KEY = 'k'.repeat(40)
const TOKEN = 'p'.repeat(40)
const SITE = 'https://site.example'
const IP = '203.0.113.7'
const id = '6f0c2a1e-7b3d-4c5a-9e8f-1a2b3c4d5e6f'
const challenge = { challenge_id: id, resend_after_seconds: 60 }
const actions = [
  ['start', challenge, 28_000],
  ['resend', challenge, 28_000],
  ['verify', { outcome: 'busy' }, 28_000],
  ['status', { status: 'preparing' }, 10_000],
] as const

beforeAll(async () => {
  for (const [name, value] of Object.entries({ createError, defineEventHandler, getHeader, getRequestURL, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  vi.stubGlobal('useRuntimeConfig', () => ({
    customerCommercialEnabled: enabled, customerCommercialPublicOrigin: base, customerCommercialControlUrl: controlUrl,
    customerCommercialIssuer: 'liwan-web', customerCommercialServiceKey: KEY, marketingSiteOrigins: SITE,
  }))
  vi.stubGlobal('$fetch', Object.assign(async () => { throw new Error('unused') }, {
    raw: async (url: string, options: RequestInit) => {
      const res = await fetch(url, options)
      return { ok: res.ok, status: res.status, _data: await res.json() }
    },
  }))
  upstream = http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    calls.push({ path: req.url!, body: Buffer.concat(chunks).toString(), headers: req.headers })
    res.writeHead(answer.status, { 'content-type': 'application/json', 'set-cookie': 'control=leak' })
    res.end(JSON.stringify(answer.body))
  })
  await new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve))
  controlUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  const post = (await import('../../api/commercial/demo/[action].post')).default
  const options = (await import('../../api/commercial/demo/[action].options')).default
  const h3 = createApp()
  h3.use('/api/commercial/demo', eventHandler(event => (event.method === 'OPTIONS' ? options(event) : post(event))))
  app = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  base = `http://127.0.0.1:${(app.address() as { port: number }).port}`
})
afterAll(async () => {
  await Promise.all([upstream, app].map(s => new Promise<void>(resolve => s.close(() => resolve()))))
  vi.unstubAllGlobals()
})
beforeEach(() => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  calls = []; answer = { status: 200, body: challenge }; enabled = true
})
afterEach(() => { vi.unstubAllEnvs(); vi.restoreAllMocks() })

const edge = { 'x-liwan-proxy-token': TOKEN, 'x-liwan-client-ip': IP }
const site = { ...edge, origin: SITE, 'content-type': 'application/json' }
const post = (action: string, body = '{"email":"sara@acme.com.sa"}', headers: Record<string, string> = site) =>
  fetch(`${base}/api/commercial/demo/${action}`, { method: 'POST', body, headers })

describe('POST /api/commercial/demo/{start,resend,verify,status}', () => {
  it.each(actions)('forwards %s as typed, signed with the edge address, under its own deadline', async (action, body, timeoutMs) => {
    const timeout = vi.spyOn(AbortSignal, 'timeout')
    answer = { status: 200, body }
    const res = await post(action, '{"email":"sara@acme.com.sa"}', { ...site, cookie: 'session_id=visitor' })
    expect(res.status).toBe(200)
    expect(await res.json()).toEqual(body)
    expect(res.headers.get('access-control-allow-origin')).toBe(SITE)
    expect(res.headers.get('vary')).toBe('origin')
    expect(res.headers.get('cache-control')).toBe('no-store')
    expect(res.headers.getSetCookie()).toEqual([])
    expect(timeout).toHaveBeenCalledWith(timeoutMs)
    expect(calls).toHaveLength(1)
    const [call] = calls
    expect(call!.path).toBe(`/v1/customer/demo/${action}`)
    expect(call!.body).toBe('{"email":"sara@acme.com.sa"}')
    expect(call!.headers.cookie).toBeUndefined()
    expect(call!.headers['x-liwan-tenant']).toBeUndefined()
    expect(call!.headers['x-liwan-client-ip']).toBe(IP)
    expect(verifyServiceRequest({ method: 'POST', path: call!.path, body: demoSignedBody(action, IP, '', call!.body), headers: call!.headers, key: KEY, anonymous: true })).toMatchObject({ issuer: 'liwan-web' })
  })
  it.each([true, false])('passes the SMS continuation including sent=%s', async (sent) => {
    const body = { outcome: 'sms_required', challenge_id: id, resend_after_seconds: 60, sent }
    answer = { status: 200, body }
    const res = await post('verify')
    expect(res.status).toBe(200)
    expect(await res.json()).toEqual(body)
  })
  it.each([['business_email_required', 422], ['invalid_code', 422], ['rate_limited', 429], ['unavailable', 503]])('passes %s through as a flat body with a fixed message', async (code, status) => {
    answer = { status, body: { code, message: 'control text' } }
    const res = await post('start')
    expect(res.status).toBe(status)
    expect(await res.json()).toEqual({ code, message: 'Request rejected' })
  })
  it.each([
    ['another refusal code', 409, { code: 'conflict' }],
    ['a success outside the contract', 200, { ...challenge, email: 'leak@acme.com.sa' }],
  ])('answers unavailable for %s', async (_case, status, body) => {
    answer = { status, body }
    const res = await post('start')
    expect(res.status).toBe(503)
    expect(await res.json()).toEqual({ code: 'unavailable', message: 'Request rejected' })
  })
  it('refuses another origin, a missing origin, a non-JSON body, a body that is not an object and a missing address before the control plane is called', async () => {
    expect((await post('start', '{}', { ...site, origin: 'https://evil.example' })).status).toBe(403)
    expect((await post('start', '{}', { ...edge, 'content-type': 'application/json' })).status).toBe(403)
    expect((await post('start', '{}', { ...site, 'content-type': 'text/plain' })).status).toBe(415)
    expect((await post('start', '[1]')).status).toBe(422)
    expect((await post('start', 'not json')).status).toBe(422)
    expect((await post('start', '{}', { 'x-liwan-proxy-token': TOKEN, origin: SITE, 'content-type': 'application/json' })).status).toBe(503)
    expect((await post('start', JSON.stringify({ name: 'x'.repeat(9000) }))).status).toBe(413)
    expect(calls).toHaveLength(0)
  })
  it('is 404 for a query string, another action, without the proxy token, with the integration off and outside shared mode', async () => {
    expect((await post('start?x=1')).status).toBe(404)
    for (const action of ['redeem', 'enter', 'start/x']) expect((await post(action)).status).toBe(404)
    expect((await post('start', '{}', { origin: SITE, 'content-type': 'application/json' })).status).toBe(404)
    enabled = false
    expect((await post('start')).status).toBe(404)
    enabled = true
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    expect((await post('start')).status).toBe(404)
    expect(calls).toHaveLength(0)
  })
  it('is 404 on any host but the common one', async () => {
    const status = await new Promise<number>((resolve, reject) => {
      const req = http.request(`${base}/api/commercial/demo/start`, { method: 'POST', headers: { ...site, host: 'acme.liwan.example' } }, res => { res.resume(); resolve(res.statusCode ?? 0) })
      req.on('error', reject); req.end('{}')
    })
    expect(status).toBe(404)
    expect(calls).toHaveLength(0)
  })
})

describe('OPTIONS /api/commercial/demo/{action}', () => {
  const preflight = (action: string, origin: string) => fetch(`${base}/api/commercial/demo/${action}`, { method: 'OPTIONS', headers: { ...edge, origin, 'access-control-request-method': 'POST' } })
  it('lets the site post JSON and nothing else', async () => {
    const res = await preflight('start', SITE)
    expect(res.status).toBe(204)
    expect(res.headers.get('access-control-allow-origin')).toBe(SITE)
    expect(res.headers.get('access-control-allow-methods')).toBe('POST')
    expect(res.headers.get('access-control-allow-headers')).toBe('content-type')
  })
  it('refuses another origin, and does not exist for a demo workspace call', async () => {
    const refused = await preflight('verify', 'https://evil.example')
    expect(refused.status).toBe(403)
    expect(refused.headers.get('access-control-allow-origin')).toBeNull()
    for (const action of ['quote', 'enter']) expect((await preflight(action, SITE)).status).toBe(404)
  })
})
