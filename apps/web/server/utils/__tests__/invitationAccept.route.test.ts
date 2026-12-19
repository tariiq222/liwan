import http from 'node:http'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { createApp, createError, defineEventHandler, getHeader, readRawBody, setResponseHeader, setResponseStatus, toNodeListener } from 'h3'

let upstream: http.Server
let odoo: http.Server
let app: http.Server
let base: string
let controlUrl = ''
let odooUrl = ''
let seen: http.IncomingHttpHeaders = {}
let calls = 0
let upstreamPayload: Record<string, unknown> | null = null
let odooCalls: { path: string; headers: http.IncomingHttpHeaders; body: string }[] = []
let odooHandler: (path: string, body: string, headers: http.IncomingHttpHeaders, res: http.ServerResponse) => void
const KEY = 'k'.repeat(40)
const TENANT = '11111111-2222-4333-8444-555555555555'
const IP = '203.0.113.7'
const DEVICE_TOKEN = 'founder-device-token-0123456789abcdef'

beforeAll(async () => {
  for (const [name, value] of Object.entries({ createError, defineEventHandler, getHeader, readRawBody, setResponseHeader, setResponseStatus })) vi.stubGlobal(name, value)
  vi.stubGlobal('useRuntimeConfig', () => ({
    customerCommercialPublicOrigin: 'https://app.example.test',
    customerCommercialControlUrl: controlUrl,
    customerCommercialIssuer: 'liwan-web',
    customerCommercialServiceKey: KEY,
    customerCommercialTenantId: TENANT,
    odooUrl,
    odooDb: 'tenant_db',
  }))
  vi.stubGlobal('$fetch', {
    raw: async (url: string, options: RequestInit) => {
      const res = await fetch(url, options)
      const data = await res.json()
      if (!res.ok) throw Object.assign(new Error('upstream'), { statusCode: res.status, data })
      return Object.assign(res, { _data: data })
    },
  })
  // The token names the upstream answer, so each case drives one control-plane status.
  upstream = http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    seen = req.headers
    calls++
    const status = Number(JSON.parse(Buffer.concat(chunks).toString()).token.split('-')[1])
    res.writeHead(status, { 'content-type': 'application/json' })
    res.end(JSON.stringify(status === 200 ? (upstreamPayload ?? { login: 'invitee@example.test' }) : { code: 'refused', message: 'refused' }))
  })
  odoo = http.createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    const body = Buffer.concat(chunks).toString()
    odooCalls.push({ path: req.url!, headers: req.headers, body })
    odooHandler(req.url!, body, req.headers, res)
  })
  await Promise.all([
    new Promise<void>(resolve => upstream.listen(0, '127.0.0.1', resolve)),
    new Promise<void>(resolve => odoo.listen(0, '127.0.0.1', resolve)),
  ])
  controlUrl = `http://127.0.0.1:${(upstream.address() as { port: number }).port}`
  odooUrl = `http://127.0.0.1:${(odoo.address() as { port: number }).port}`
  const h3 = createApp()
  h3.use('/accept', (await import('../../api/invitations/accept.post')).default)
  app = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  base = `http://127.0.0.1:${(app.address() as { port: number }).port}`
})
afterAll(async () => {
  await Promise.all([upstream, odoo, app].map(s => new Promise<void>(resolve => s.close(() => resolve()))))
  vi.unstubAllGlobals()
})
beforeEach(() => {
  upstreamPayload = null
  odooCalls = []
  odooHandler = (_path, _body, _headers, res) => {
    res.writeHead(500, { 'content-type': 'application/json' })
    res.end('{}')
  }
})

// The edge always supplies the visitor address on a tenant host; a request without one is the case the last test covers.
async function accept(upstreamStatus: number, extra: Record<string, string> = { 'x-liwan-client-ip': IP }) {
  const res = await fetch(`${base}/accept`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', origin: 'https://app.example.test', 'sec-fetch-site': 'same-origin', ...extra },
    body: JSON.stringify({ token: `status-${upstreamStatus}-${'x'.repeat(24)}`, password: 'a-long-enough-password' }),
  })
  return { status: res.status, body: await res.json(), cookies: res.headers.getSetCookie() }
}

describe('invitation accept route', () => {
  it('treats a rate-limited accept as a temporary outage, not an invalid link', async () => {
    const { status, body } = await accept(429)
    expect(status).toBe(503)
    expect(body.data?.code ?? body.code).toBe('unavailable')
  })

  it('still answers an unusable link as invalid', async () => {
    const { status } = await accept(410)
    expect(status).toBe(400)
  })

  it('signs the workspace and the edge-derived visitor address together for the control plane', async () => {
    await accept(200)
    expect(seen['x-liwan-tenant']).toBe(TENANT)
    expect(seen['x-liwan-client-ip']).toBe(IP)
    expect(verifyServiceRequest({ method: 'POST', path: '/v1/invitations/accept', body: `liwan-invitation-accept:${TENANT}\n${IP}\n`, headers: seen, key: KEY, anonymous: true })).toMatchObject({ issuer: 'liwan-web' })
  })

  it('refuses as unavailable, without forwarding, when the edge supplied no address', async () => {
    const before = calls
    const { status } = await accept(200, {})
    expect(status).toBe(503)
    expect(calls).toBe(before)
  })

  it('auto-signs a founder in through authenticate + device, sets cookies, and never returns device_token', async () => {
    upstreamPayload = {
      ok: true,
      login: 'founder@company.sa',
      mode: 'founder',
      device_token: DEVICE_TOKEN,
      setup_draft: { city: '  الرياض  ', vat: '300000000000003', team_emails: ['Admin@Company.SA'] },
    }
    odooHandler = (path, _body, _headers, res) => {
      if (path === '/web/session/authenticate') {
        res.writeHead(200, {
          'content-type': 'application/json',
          'set-cookie': 'session_id=pre-session-123; HttpOnly; Path=/',
        })
        res.end(JSON.stringify({ jsonrpc: '2.0', result: { uid: null } }))
        return
      }
      if (path === '/api/v1/auth/device') {
        res.writeHead(200, {
          'content-type': 'application/json',
          'set-cookie': 'session_id=final-session-456; HttpOnly; Path=/',
        })
        res.end(JSON.stringify({ id: 2, login: 'founder@company.sa', remembered: true }))
        return
      }
      res.writeHead(404)
      res.end('{}')
    }

    const { status, body, cookies } = await accept(200)
    expect(status).toBe(200)
    expect(body).toEqual({
      login: 'founder@company.sa',
      mode: 'founder',
      signed_in: true,
      setup_draft: { city: 'الرياض', vat: '300000000000003', team_emails: ['admin@company.sa'] },
    })
    expect(JSON.stringify(body)).not.toContain(DEVICE_TOKEN)

    expect(odooCalls).toHaveLength(2)
    expect(odooCalls[0]!.path).toBe('/web/session/authenticate')
    expect(JSON.parse(odooCalls[0]!.body)).toEqual({
      jsonrpc: '2.0',
      method: 'call',
      params: { db: 'tenant_db', login: 'founder@company.sa', password: 'a-long-enough-password' },
    })
    expect(odooCalls[1]!.path).toBe('/api/v1/auth/device')
    expect(odooCalls[1]!.headers.cookie).toBe(`session_id=pre-session-123; liwan_device=${DEVICE_TOKEN}`)
    expect(odooCalls[1]!.body).toBe('{}')

    expect(cookies.some(c => c.startsWith('session_id=final-session-456;') && /SameSite=Lax/i.test(c))).toBe(true)
    expect(cookies.some(c => c.startsWith(`liwan_device=${DEVICE_TOKEN};`) && /HttpOnly/i.test(c) && /SameSite=Lax/i.test(c) && /Path=\//i.test(c) && /Max-Age=2592000/i.test(c))).toBe(true)
  })

  it('auto-signs a founder in directly when authenticate already returns a positive uid', async () => {
    upstreamPayload = {
      ok: true,
      login: 'founder@company.sa',
      mode: 'founder',
      device_token: DEVICE_TOKEN,
    }
    odooHandler = (path, _body, _headers, res) => {
      if (path === '/web/session/authenticate') {
        res.writeHead(200, {
          'content-type': 'application/json',
          'set-cookie': 'session_id=direct-session-789; HttpOnly; Path=/',
        })
        res.end(JSON.stringify({ jsonrpc: '2.0', result: { uid: 2 } }))
        return
      }
      res.writeHead(500)
      res.end('{}')
    }

    const { status, body, cookies } = await accept(200)
    expect(status).toBe(200)
    expect(body).toEqual({ login: 'founder@company.sa', mode: 'founder', signed_in: true })
    expect(odooCalls).toHaveLength(1)
    expect(cookies.some(c => c.startsWith('session_id=direct-session-789;'))).toBe(true)
    expect(cookies.some(c => c.startsWith(`liwan_device=${DEVICE_TOKEN};`))).toBe(true)
  })

  it('keeps the accept response successful with signed_in:false when Odoo auto-sign-in fails transiently', async () => {
    upstreamPayload = {
      ok: true,
      login: 'founder@company.sa',
      mode: 'founder',
      device_token: DEVICE_TOKEN,
      setup_draft: { city: 'جدة' },
    }
    odooHandler = (path, _body, _headers, res) => {
      if (path === '/web/session/authenticate') {
        res.writeHead(200, { 'content-type': 'application/json', 'set-cookie': 'session_id=pre-session; HttpOnly; Path=/' })
        res.end(JSON.stringify({ jsonrpc: '2.0', result: { uid: null } }))
        return
      }
      res.writeHead(401, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ code: 'invalid_device' }))
    }

    const { status, body, cookies } = await accept(200)
    expect(status).toBe(200)
    expect(body).toEqual({ login: 'founder@company.sa', mode: 'founder', signed_in: false, setup_draft: { city: 'جدة' } })
    expect(JSON.stringify(body)).not.toContain(DEVICE_TOKEN)
    expect(cookies).toEqual([])
  })

  it('does not attempt auto-sign-in for invite mode and drops invalid setup_draft', async () => {
    upstreamPayload = {
      ok: true,
      login: 'member@company.sa',
      mode: 'invite',
      device_token: DEVICE_TOKEN,
      setup_draft: { unknown_field: 'nope' },
    }

    const { status, body, cookies } = await accept(200)
    expect(status).toBe(200)
    expect(body).toEqual({ login: 'member@company.sa', mode: 'invite', signed_in: false })
    expect(JSON.stringify(body)).not.toContain(DEVICE_TOKEN)
    expect(odooCalls).toHaveLength(0)
    expect(cookies).toEqual([])
  })
})
