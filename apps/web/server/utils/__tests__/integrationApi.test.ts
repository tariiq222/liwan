import http from 'node:http'
import { EventEmitter } from 'node:events'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { H3Event } from 'h3'
import { forwardPublicApi, INTEGRATION_API_NAMESPACE_METHODS, isCookielessApiPath, isIntegrationApiPath, MAX_PUBLIC_API_BODY, publicBodyLimit } from '../publicApi'
import { assertSameOriginWrite } from '../same-site'

afterEach(() => vi.unstubAllEnvs())

const KEY = `Bearer liwan_pk_${'a'.repeat(43)}`

describe('the integration-key namespace', () => {
  it('is the singular path only: the plural session settings API keeps its session behaviour', () => {
    expect(isIntegrationApiPath('/api/v1/integration/crm/leads')).toBe(true)
    expect(isIntegrationApiPath('/api/v1/integrations/keys')).toBe(false)
    expect(isIntegrationApiPath('/api/v1/integration')).toBe(false)
    expect(isCookielessApiPath('/api/v1/integration/crm/leads')).toBe(true)
    expect(isCookielessApiPath('/api/v1/integrations/keys')).toBe(false)
  })

  it('takes GET, POST, PUT and the CORS preflight, with the public form size', () => {
    expect(INTEGRATION_API_NAMESPACE_METHODS).toEqual(['GET', 'POST', 'PUT', 'OPTIONS'])
    expect(publicBodyLimit('/api/v1/integration/crm/leads')).toBe(MAX_PUBLIC_API_BODY)
    expect(publicBodyLimit('/api/v1/integrations/keys')).toBeUndefined()
  })

  it('lets a cross-origin write through, and still refuses one to the session settings API', () => {
    const event = (headers: Record<string, string>) => ({ method: 'POST', node: { req: { headers: { host: 'alpha.example.test', ...headers } } } }) as unknown as H3Event
    const cross = { 'sec-fetch-site': 'cross-site', origin: 'https://shop.example.test' }
    expect(() => assertSameOriginWrite(event(cross), '/api/v1/integration/crm/leads', {})).not.toThrow()
    expect(() => assertSameOriginWrite(event(cross), '/api/v1/integrations/keys', {})).toThrow()
  })
})

/** The BFF forward to a recording upstream, in shared (bound) and dedicated (legacy) mode. */
async function forward(mode: 'shared' | 'dedicated', path: string, extra: Record<string, string> = {}, clientIpHeader?: string) {
  const token = 'synthetic-wire-token'.repeat(3)
  const dir = mkdtempSync(join(tmpdir(), 'liwan-integration-'))
  const registry = join(dir, 'registry.json')
  writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', mode)
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registry)
  let received: http.IncomingHttpHeaders = {}
  const server = http.createServer((req, res) => {
    received = req.headers
    req.resume()
    res.setHeader('set-cookie', 'session_id=minted; HttpOnly')
    res.setHeader('access-control-allow-origin', 'https://shop.example.test')
    res.setHeader('vary', 'Origin')
    res.statusCode = 204
    res.end()
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const headers: Record<string, string> = {
    host: 'a.example.test', authorization: KEY, origin: 'https://shop.example.test', 'accept-language': 'ar', cookie: 'session_id=browser-session', 'content-type': 'application/json',
    ...(mode === 'shared' ? { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' } : {}), ...extra,
  }
  const event = { method: 'OPTIONS', path, node: { req: Object.assign(new EventEmitter(), { headers }), res: new EventEmitter() } } as unknown as H3Event
  try {
    const response = await forwardPublicApi(event, base, path, { method: 'OPTIONS', clientIpHeader })
    return { received, response }
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())) }
}

describe.each(['shared', 'dedicated'] as const)('forwarding an integration request (%s)', (mode) => {
  it('sends the key, the origin and the language, never the cookie, and drops the upstream cookie', async () => {
    const { received, response } = await forward(mode, '/api/v1/integration/crm/leads')
    expect(received.authorization).toBe(KEY)
    expect(received.origin).toBe('https://shop.example.test')
    expect(received['accept-language']).toBe('ar')
    expect(received.cookie).toBeUndefined()
    expect(response.headers.get('set-cookie')).toBeNull()
    expect(response.headers.get('access-control-allow-origin')).toBe('https://shop.example.test')
    expect(response.headers.get('vary')).toBe('Origin')
  })

  it('still strips the credentials header outside the namespace', async () => {
    const { received } = await forward(mode, '/api/v1/public/payments/invoices/7')
    expect(received.authorization).toBeUndefined()
    expect(received.cookie).toBeUndefined()
  })
})

describe('the caller address on an integration request (dedicated edge)', () => {
  const edge = { 'x-liwan-client-ip': '203.0.113.9', 'x-liwan-client-host': 'a.example.test', 'x-liwan-client-proto': 'https' }

  it('forwards the address the edge set, never a browser-supplied X-Forwarded-For', async () => {
    const { received } = await forward('dedicated', '/api/v1/integration/crm/leads', { ...edge, 'x-forwarded-for': '198.51.100.7', 'x-forwarded-host': 'evil.example.test', 'x-real-ip': '198.51.100.7' }, 'x-liwan-client-ip')
    expect(received['x-forwarded-for']).toBe('203.0.113.9')
    expect(received['x-forwarded-host']).toBe('a.example.test')
    expect(received['x-forwarded-proto']).toBe('https')
    expect(received['x-real-ip']).toBeUndefined()
  })

  it('forwards no address at all when the edge is not configured, and drops a spoofed one', async () => {
    const { received } = await forward('dedicated', '/api/v1/integration/crm/leads', { 'x-forwarded-for': '198.51.100.7', 'x-forwarded-proto': 'https' })
    expect(received['x-forwarded-for']).toBeUndefined()
    expect(received['x-forwarded-proto']).toBeUndefined()
  })

  it('never forwards a client-supplied X-Forwarded-For in shared mode', async () => {
    const { received } = await forward('shared', '/api/v1/integration/crm/leads', { 'x-forwarded-for': '198.51.100.7' })
    expect(received['x-forwarded-for']).toBeUndefined()
    expect(received['x-liwan-proxy-token']).toBeDefined()
    expect(received.cookie).toBeUndefined()
  })

  it('forwards the address the guard set on the bound hop as x-liwan-client-ip, never a browser-supplied header', async () => {
    const { received } = await forward('shared', '/api/v1/integration/crm/leads', { 'x-liwan-client-ip': '203.0.113.9', 'x-forwarded-for': '198.51.100.7', 'x-forwarded-host': 'evil.example.test', 'x-real-ip': '198.51.100.7' }, 'x-liwan-client-ip')
    expect(received['x-liwan-client-ip']).toBe('203.0.113.9')
    expect(received['x-forwarded-for']).toBeUndefined()
    expect(received['x-forwarded-host']).toBeUndefined()
    expect(received['x-real-ip']).toBeUndefined()
    expect(received.host).toBe('a.example.test')
  })

  it('forwards the bound hop address without the auth-proxy setting, and an IPv6 one as it is', async () => {
    expect((await forward('shared', '/api/v1/integration/crm/leads', { 'x-liwan-client-ip': '2001:db8::7' })).received['x-liwan-client-ip']).toBe('2001:db8::7')
  })

  it('forwards no address when the guard set none or a malformed one', async () => {
    for (const value of [undefined, '', 'not-an-ip', '203.0.113.9 ', '203.0.113.9, 198.51.100.7', 'fe80::1%eth0']) {
      const { received } = await forward('shared', '/api/v1/integration/crm/leads', value === undefined ? {} : { 'x-liwan-client-ip': value })
      expect(received['x-liwan-client-ip']).toBeUndefined()
      expect(received['x-liwan-proxy-token']).toBeDefined()
    }
  })

  it('refuses a request whose hop is not the trusted one, so a visitor-sent address never travels', async () => {
    await expect(forward('shared', '/api/v1/integration/crm/leads', { 'x-liwan-client-ip': '198.51.100.7', 'x-liwan-proxy-token': 'forged'.repeat(8) })).rejects.toBeDefined()
  })

  it('never sends the address on a path outside the integration namespace', async () => {
    const { received } = await forward('shared', '/api/v1/public/payments/invoices/7', { 'x-liwan-client-ip': '203.0.113.9' })
    expect(received['x-liwan-client-ip']).toBeUndefined()
  })

  it('never sends x-liwan-client-ip to a dedicated upstream that no edge configured', async () => {
    const { received } = await forward('dedicated', '/api/v1/integration/crm/leads', { 'x-liwan-client-ip': '198.51.100.7' })
    expect(received['x-liwan-client-ip']).toBeUndefined()
  })
})
