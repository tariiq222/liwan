import { afterEach, describe, expect, it, vi } from 'vitest'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const proxyMock = vi.hoisted(() => vi.fn().mockResolvedValue(new Response('{}')))
const transport = vi.hoisted(() => vi.fn().mockResolvedValue(new Response('{}')))
const scopes = vi.hoisted(() => [] as unknown[])
vi.mock('../tenantTransport', () => ({ tenantTransport: transport, legacyTenantResponse: proxyMock, MAX_PUBLIC_MFA_BODY: 1024, MAX_PUBLIC_HOOK_BODY: 1024 * 1024, boundedTenantBody: async () => undefined, withTenantBody: async (_event: unknown, scope: unknown, run: () => unknown) => { scopes.push(scope); return run() }, withTenantResponse: async (_event: unknown, _scope: unknown, run: () => unknown) => run(), withUpstreamSlot: async (run: (signal: AbortSignal) => unknown) => run(new AbortController().signal) }))
vi.mock('../apiSessionAdmission', () => ({ requireApiSession: async (event: { node: { req: { headers: { cookie?: string } } } }) => { if (!event.node.req.headers.cookie) { const error = Object.assign(new Error('session_required'), { statusCode: 401, data: { code: 'session_required' } }); throw error } } }))
vi.mock('h3', async importOriginal => ({ ...await importOriginal<typeof import('h3')>(), sendWebResponse: vi.fn(), sendProxy: (...args: unknown[]) => proxyMock(...args), getProxyRequestHeaders: () => ({}) }))

afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs() })

async function setup() {
  const proxy = proxyMock; proxy.mockClear()
  vi.stubGlobal('defineEventHandler', (handler: unknown) => handler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: 'http://guard:8080' }))
  vi.stubGlobal('proxyRequest', proxy)
  const { default: handler } = await import('../../routes/api/v1/[...path]')
  return { proxy, handler }
}

describe('API proxy tenancy mode separation', () => {
  it('selects the bounded dedicated adapter without registry access', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    const { proxy, handler } = await setup()
    const event = { path: '/api/v1/me', method: 'GET', node: { req: { headers: { cookie: 'session_id=synthetic' } } } }
    await handler(event as never)
    expect(proxy).toHaveBeenCalledExactlyOnceWith(event, 'http://guard:8080', '/api/v1/me', { method: 'GET', body: undefined, headers: { 'x-liwan-ui-locale': 'ar' } })
  })

  it('shared explicitly forwards trusted host, token and per-tenant revision', async () => {
    const path = join(mkdtempSync(join(tmpdir(), 'liwan-proxy-fixture-')), 'registry.json')
    writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 9, targets: [{ tenantId: 'tenant_a', host: 'alpha.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 3 }] }))
    const token = 'synthetic-private-token-'.repeat(3)
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token)
    vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
    const headers = { host: 'alpha.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '3', cookie: 'session_id=synthetic' }
    const event = { path: '/api/v1/me', method: 'GET', node: { req: { headers } } }
    const { proxy, handler } = await setup()
    await handler(event as never)
    expect(proxy).not.toHaveBeenCalled()
    expect(transport).toHaveBeenCalledWith(event, 'http://guard:8080', '/api/v1/me', { method: 'GET', body: undefined })
    proxy.mockClear()
    event.node.req.headers['x-liwan-tenant-revision'] = '2'
    await expect(handler(event as never)).rejects.toThrow('tenant_boundary_rejected')
    expect(proxy).not.toHaveBeenCalled()
  })

  it('unknown modes never fall back to dedicated forwarding', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'typo')
    const { proxy, handler } = await setup()
    await expect(handler({ path: '/api/v1/me' } as never)).rejects.toThrow('invalid_tenancy_mode')
    expect(proxy).not.toHaveBeenCalled()
  })

  it('rejects anonymous requests before reading the body or holding a slot', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    transport.mockClear()
    const { proxy, handler } = await setup()
    const event = { path: '/api/v1/me', method: 'GET', node: { req: { headers: {} } } }
    let caught: unknown
    try { await handler(event as never) } catch (error) { caught = error }
    expect(caught).toHaveProperty('data.code', 'session_required')
    // The identity middleware recognizes 401 as logged out and must still render /login.
    expect(caught).toHaveProperty('statusCode', 401)
    expect(proxy).not.toHaveBeenCalled()
    expect(transport).not.toHaveBeenCalled()
  })

  it('still serves the public api paths without a session cookie', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    const { proxy, handler } = await setup()
    const event = { path: '/api/v1/branding', method: 'GET', node: { req: { headers: {} } } }
    await handler(event as never)
    expect(proxy).toHaveBeenCalledExactlyOnceWith(event, 'http://guard:8080', '/api/v1/branding', { method: 'GET', body: undefined, headers: { 'x-liwan-ui-locale': 'ar' } })
  })
})

describe('server-only API routes', () => {
  it.each(['POST', 'GET', 'PATCH'])('refuses a browser %s to the server-only /api/v1/ai/usage/service, even carrying an Authorization header', async (method) => {
    // Issue #557: this route takes the tenant's derived recorder bearer and is for the Nuxt server alone.
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    transport.mockClear()
    proxyMock.mockClear()
    const { proxy, handler } = await setup()
    for (const path of ['/api/v1/ai/usage/service', '/api/v1/ai/usage/service/', '/api/v1/ai/usage/service?x=1', '/api/v1/ai/usage/%73ervice']) {
      const event = { path, method, node: { req: { headers: { cookie: 'session_id=synthetic', authorization: `Bearer ${'a1'.repeat(20)}` } } } }
      await expect(handler(event as never)).rejects.toMatchObject({ statusCode: 404, data: { code: 'not_found' } })
    }
    expect(proxy).not.toHaveBeenCalled()
    expect(transport).not.toHaveBeenCalled()
  })

  it.each(['POST', 'GET', 'PATCH'])('refuses a browser %s to the server-only /api/v1/ai/audit, which only this server writes', async (method) => {
    // Issue #556: the browser posts no audit row at all any more — an approval is recorded by the run's own resume — so a
    // client that could still reach the route could count messages or claim an approval it never made.
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    transport.mockClear()
    proxyMock.mockClear()
    const { proxy, handler } = await setup()
    for (const path of ['/api/v1/ai/audit', '/api/v1/ai/audit/', '/api/v1/ai/audit?x=1', '/api/v1/ai/%61udit']) {
      const event = { path, method, node: { req: { headers: { cookie: 'session_id=synthetic' } } } }
      await expect(handler(event as never)).rejects.toMatchObject({ statusCode: 404, data: { code: 'not_found' } })
    }
    expect(proxy).not.toHaveBeenCalled()
    expect(transport).not.toHaveBeenCalled()
  })
})

describe('public API namespace', () => {
  function sharedEvent(path: string, method: string, cookie?: string) {
    const registry = join(mkdtempSync(join(tmpdir(), 'liwan-proxy-public-')), 'registry.json')
    writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 9, targets: [{ tenantId: 'tenant_a', host: 'alpha.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 3 }] }))
    const token = 'synthetic-private-token-'.repeat(3)
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token)
    vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registry)
    const headers: Record<string, string> = { host: 'alpha.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '3' }
    if (cookie) headers.cookie = cookie
    return { path, method, node: { req: { headers }, res: { setHeader: vi.fn(), getHeader: vi.fn() } } }
  }

  it('forwards without a session and without the browser cookie', async () => {
    transport.mockClear()
    const event = sharedEvent('/api/v1/public/payments/invoices/7?access_token=t', 'GET', 'session_id=staff')
    const { handler } = await setup()
    await handler(event as never)
    expect(transport).toHaveBeenCalledExactlyOnceWith(event, 'http://guard:8080', '/api/v1/public/payments/invoices/7?access_token=t', { method: 'GET', body: undefined, headers: { cookie: '' } })
  })

  it('drops any cookie Odoo sets on a public answer', async () => {
    transport.mockResolvedValueOnce(new Response('{}', { headers: { 'set-cookie': 'session_id=fresh; Path=/' } }))
    const { sendWebResponse } = await import('h3')
    const send = vi.mocked(sendWebResponse); send.mockClear()
    const { handler } = await setup()
    await handler(sharedEvent('/api/v1/public/payments/invoices/7?access_token=t', 'GET') as never)
    expect(send.mock.calls[0]![1].headers.get('set-cookie')).toBeNull()
  })

  it.each([['/api/v1/inbox/hooks/whatsapp', 'POST'], ['/api/v1/inbox/hooks/tiktok', 'POST'], ['/api/v1/branding', 'GET']])('forwards %s without the browser cookie and drops any cookie Odoo sets', async (path, method) => {
    transport.mockClear()
    transport.mockResolvedValueOnce(new Response('{}', { headers: { 'set-cookie': 'session_id=fresh; Path=/' } }))
    const { sendWebResponse } = await import('h3')
    const send = vi.mocked(sendWebResponse); send.mockClear()
    const event = sharedEvent(path, method, 'session_id=staff')
    const { handler } = await setup()
    await handler(event as never)
    expect(transport).toHaveBeenCalledExactlyOnceWith(event, 'http://guard:8080', path, { method, body: undefined, headers: { cookie: '' } })
    expect(send.mock.calls[0]![1].headers.get('set-cookie')).toBeNull()
  })

  it('accepts only GET, HEAD and POST', async () => {
    transport.mockClear()
    const { handler } = await setup()
    await expect(handler(sharedEvent('/api/v1/public/payments/invoices/7', 'PATCH') as never)).rejects.toMatchObject({ statusCode: 405 })
    expect(transport).not.toHaveBeenCalled()
  })

  it('does not treat a lookalike prefix as public', async () => {
    transport.mockClear()
    const { handler } = await setup()
    await expect(handler(sharedEvent('/api/v1/publicity', 'GET') as never)).rejects.toMatchObject({ statusCode: 401 })
    expect(transport).not.toHaveBeenCalled()
  })

  it('gives the booking-link routes their own admission pool, apart from the rest of the public surface', async () => {
    scopes.length = 0
    const { handler } = await setup()
    await handler(sharedEvent('/api/v1/public/appointments/bookings/7?access_token=t', 'GET') as never)
    await handler(sharedEvent('/api/v1/public/appointments/bookings/7/slots', 'GET') as never)
    await handler(sharedEvent('/api/v1/public/payments/invoices/7?access_token=t', 'GET') as never)
    await handler(sharedEvent('/api/v1/branding', 'GET') as never)
    expect(scopes).toEqual(['booking', 'booking', 'public', 'public'])
  })
})

describe('cross-site write defence', () => {
  const post = (headers: Record<string, string>, path = '/api/v1/tasks/5/archive') => ({ path, method: 'POST', node: { req: { headers: { cookie: 'session_id=synthetic', host: 'alpha.example.test', ...headers } } } })

  it.each([
    ['a body-less form post with no fetch metadata', {}],
    ['Sec-Fetch-Site: cross-site', { 'sec-fetch-site': 'cross-site' }],
    ['Sec-Fetch-Site: same-site', { 'sec-fetch-site': 'same-site' }],
    ['a foreign Origin', { origin: 'https://evil.example.test' }],
  ])('refuses %s with 403 cross_site_request before any session check or dispatch', async (_label, headers) => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    transport.mockClear()
    const { proxy, handler } = await setup()
    await expect(handler(post(headers) as never)).rejects.toMatchObject({ statusCode: 403, data: { code: 'cross_site_request' } })
    expect(proxy).not.toHaveBeenCalled()
    expect(transport).not.toHaveBeenCalled()
  })

  it.each([
    ['Sec-Fetch-Site: same-origin', { 'sec-fetch-site': 'same-origin' }],
    ['an exact Origin and no Sec-Fetch-Site', { origin: 'http://alpha.example.test' }],
  ])('forwards a write with %s', async (_label, headers) => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    const { proxy, handler } = await setup()
    const event = post(headers)
    await handler(event as never)
    expect(proxy).toHaveBeenCalledExactlyOnceWith(event, 'http://guard:8080', '/api/v1/tasks/5/archive', { method: 'POST', body: undefined, headers: { 'x-liwan-ui-locale': 'ar' } })
  })

  it('leaves a cross-site GET alone', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    const { proxy, handler } = await setup()
    await handler({ ...post({ 'sec-fetch-site': 'cross-site' }), method: 'GET' } as never)
    expect(proxy).toHaveBeenCalledOnce()
  })

  it.each(['/api/v1/inbox/hooks/whatsapp', '/api/v1/inbox/hooks/tiktok'])('lets the provider webhook %s through without browser metadata', async path => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    const { proxy, handler } = await setup()
    await handler({ path, method: 'POST', node: { req: { headers: {} } } } as never)
    expect(proxy).toHaveBeenCalledOnce()
  })
})
