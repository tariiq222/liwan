import { it, expect, vi } from 'vitest'
import http from 'node:http'
import { EventEmitter } from 'node:events'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { tenantTransport } from '../tenantTransport'

it('strict receiving socket sees tenant Host/token/revision for API and all session flows', async () => {
  const token = 'synthetic-wire-token'.repeat(3)
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-wire-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
  const calls: http.IncomingHttpHeaders[] = []; let destroyed = false
  let sawAbortRequest: () => void = () => {}
  let sawAbortClose: () => void = () => {}
  const abortRequest = new Promise<void>(resolve => { sawAbortRequest = resolve })
  const abortClose = new Promise<void>(resolve => { sawAbortClose = resolve })
  const server = http.createServer((req, res) => {
    calls.push(req.headers)
    if (req.headers.host !== 'a.example.test' || req.headers['x-liwan-proxy-token'] !== token || req.headers['x-liwan-tenant-revision'] !== '1') { res.writeHead(403); res.end(); return }
    req.resume()
    if (req.url === '/api/v1/abort') { res.once('close', sawAbortClose); sawAbortRequest(); return }
    if (req.url === '/api/v1/redirect') { res.writeHead(302, { location: 'http://forbidden.invalid' }); res.end(); return }
    if (req.url === '/web/session/destroy') destroyed = true
    res.setHeader('set-cookie', ['session_id=synthetic; HttpOnly', 'second=fixture; HttpOnly'])
    res.setHeader('content-type', 'application/octet-stream')
    res.statusCode = req.url === '/api/v1/missing' ? 404 : 200
    res.end(Buffer.from([0, 1, 255, 128]))
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const req = Object.assign(new EventEmitter(), { headers: { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', cookie: 'session_id=signed-envelope' } })
  const event = { node: { req, res: new EventEmitter() } } as never
  try {
    for (const route of ['/api/v1/me', '/api/v1/branding', '/web/session/authenticate', '/api/v1/auth/totp', '/web/session/destroy']) {
      const response = await tenantTransport(event, base, route, { method: route.includes('session') || route.includes('totp') ? 'POST' : 'GET', body: route.includes('session') || route.includes('totp') ? '{}' : undefined })
      expect(response.status).toBe(200)
      expect(Buffer.from(await response.arrayBuffer())).toEqual(Buffer.from([0, 1, 255, 128]))
      expect(response.headers.getSetCookie()).toHaveLength(2)
    }
    expect(destroyed).toBe(true)
    expect((await tenantTransport(event, base, '/api/v1/me', { method: 'HEAD' })).body).toBeNull()
    expect((await tenantTransport(event, base, '/api/v1/missing')).status).toBe(404)
    await expect(tenantTransport(event, base, '/api/v1/redirect')).rejects.toThrow('tenant_upstream_unavailable')
    for (const headers of calls) {
      expect(headers.host).toBe('a.example.test'); expect(headers['x-liwan-proxy-token']).toBe(token); expect(headers['x-liwan-tenant-revision']).toBe('1')
    }
    const pending = tenantTransport(event, base, '/api/v1/abort')
    const rejected = expect(pending).rejects.toThrow('tenant_upstream_unavailable')
    await abortRequest
    req.emit('aborted')
    await rejected
    await abortClose
    expect(req.listenerCount('aborted')).toBe(0)
    // Another completed request after cancellation is unaffected.
    expect((await tenantTransport(event, base, '/api/v1/me')).status).toBe(200)
    const count = calls.length
    for (const route of ['https://forbidden.invalid/api/v1/me', '//forbidden.invalid/api/v1/me', '/api/v1/../../web']) await expect(tenantTransport(event, base, route)).rejects.toThrow()
    req.headers.host = 'foreign.example.test'
    await expect(tenantTransport(event, base, '/api/v1/me')).rejects.toThrow('tenant_boundary_rejected')
    req.headers.host = 'a.example.test'; req.headers['x-liwan-proxy-token'] = ''
    await expect(tenantTransport(event, base, '/api/v1/me')).rejects.toThrow('tenant_boundary_rejected')
    expect(calls).toHaveLength(count)
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); vi.unstubAllEnvs() }
})

// The two expected-context headers are a comparison value for any API call (the fiscal writes state their own), never client authority:
// bound transport forwards them and keeps every other client-declared identity header out.
it('forwards the expected context in bound mode and never invents or accepts authority from it', async () => {
  const token = 'synthetic-wire-token'.repeat(3)
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-context-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
  const seen: http.IncomingHttpHeaders[] = []
  const server = http.createServer((req, res) => { seen.push(req.headers); req.resume(); res.statusCode = 200; res.end('{}') })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const requestEvent = (headers: Record<string, string>) => ({
    node: { req: Object.assign(new EventEmitter(), { headers }), res: new EventEmitter() },
  } as never)
  const binding: Record<string, string> = {
    host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', cookie: 'session_id=signed-envelope',
    // Client-declared hop identity that must never reach Odoo from a caller.
    'x-liwan-release-fence': 'forged',
  }
  const stating: Record<string, string> = { ...binding, 'x-liwan-expected-user-id': '7', 'x-liwan-expected-company-id': '3' }
  const silent: Record<string, string> = { ...binding }
  const lastHeaders = () => seen[seen.length - 1] ?? {}
  const write = (event: never) => tenantTransport(event, base, '/api/v1/finance/setup/fiscal', { method: 'PATCH', body: '{}' })
  try {
    expect((await write(requestEvent(stating))).status).toBe(200)
    expect(lastHeaders()['x-liwan-expected-user-id']).toBe('7')
    expect(lastHeaders()['x-liwan-expected-company-id']).toBe('3')
    expect(lastHeaders()['x-liwan-release-fence']).toBeUndefined()
    expect(lastHeaders()['x-liwan-proxy-token']).toBe(token)
    // Every /api/v1 route passes the company the tab states, not only the finance one.
    seen.length = 0
    const other = await tenantTransport(requestEvent(stating) as never, base, '/api/v1/hr/leave/types?mine=1')
    expect(other.status).toBe(200)
    expect(lastHeaders()['x-liwan-expected-company-id']).toBe('3')
    // A caller that states nothing forwards nothing: the precondition is never filled in for it.
    seen.length = 0
    expect((await write(requestEvent(silent))).status).toBe(200)
    expect(lastHeaders()['x-liwan-expected-user-id']).toBeUndefined()
    expect(lastHeaders()['x-liwan-expected-company-id']).toBeUndefined()
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); vi.unstubAllEnvs() }
})

// Odoo counts wrong passwords by the visitor's address: the caller states it for the password step and for nothing else.
it('forwards a caller\'s visitor address on the password step alone', async () => {
  const token = 'synthetic-wire-token'.repeat(3)
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-address-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
  const seen: (string | string[] | undefined)[] = []
  const server = http.createServer((req, res) => { seen.push(req.headers['x-liwan-client-ip']); req.resume(); res.end('{}') })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  // The browser's own copy of the header is never read here.
  const event = {
    node: { req: Object.assign(new EventEmitter(), { headers: { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', 'x-liwan-client-ip': '198.51.100.7' } }), res: new EventEmitter() },
  } as never
  const send = (route: string, method: string, headers: Record<string, string>) => tenantTransport(event, base, route, { method, headers, body: method === 'POST' ? '{}' : undefined })
  const stated = { 'x-liwan-client-ip': '203.0.113.9' }
  try {
    await send('/web/session/authenticate', 'POST', stated)
    await send('/web/session/authenticate', 'POST', {})
    for (const [route, method] of [['/web/session/authenticate', 'GET'], ['/web/session/destroy', 'POST'], ['/api/v1/auth/verify', 'POST'], ['/api/v1/me', 'GET']] as const) await send(route, method, stated)
    expect(seen).toEqual(['203.0.113.9', undefined, undefined, undefined, undefined, undefined])
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); vi.unstubAllEnvs() }
})

// Odoo's finance `idempotent` decorator reads this header; dropping it in bound mode silently disables duplicate protection.
it('forwards the Idempotency-Key of a browser write to Odoo', async () => {
  const token = 'synthetic-wire-token'.repeat(3)
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-idem-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
  const seen: http.IncomingHttpHeaders[] = []
  const server = http.createServer((req, res) => { seen.push(req.headers); req.resume(); res.statusCode = 200; res.end('{}') })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const event = {
    node: { req: Object.assign(new EventEmitter(), { headers: { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', cookie: 'session_id=signed-envelope', 'idempotency-key': 'inv-0001-abcdef' } }), res: new EventEmitter() },
  } as never
  try {
    expect((await tenantTransport(event, base, '/api/v1/finance/invoices', { method: 'POST', body: '{}' })).status).toBe(200)
    expect(seen[seen.length - 1]?.['idempotency-key']).toBe('inv-0001-abcdef')
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); vi.unstubAllEnvs() }
})

// A service-authorized request is the server's own call, not a browser write: it carries its bearer key and nothing the browser sent for idempotency.
it('does not forward the Idempotency-Key on a service-authorized request', async () => {
  const token = 'synthetic-wire-token'.repeat(3)
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-idem-service-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
  const seen: http.IncomingHttpHeaders[] = []
  const server = http.createServer((req, res) => { seen.push(req.headers); req.resume(); res.statusCode = 200; res.end('{}') })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const event = {
    node: { req: Object.assign(new EventEmitter(), { headers: { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', cookie: 'session_id=signed-envelope', 'idempotency-key': 'inv-0001-abcdef' } }), res: new EventEmitter() },
  } as never
  try {
    expect((await tenantTransport(event, base, '/api/v1/ai/usage/service', { method: 'POST', body: '{}', authorization: 'Bearer ' + 'a'.repeat(40) })).status).toBe(200)
    const headers = seen[seen.length - 1]
    expect(headers?.authorization).toBe('Bearer ' + 'a'.repeat(40))
    expect(headers?.['idempotency-key']).toBeUndefined()
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); vi.unstubAllEnvs() }
})

it('forwards a caller-supplied user-agent on browser requests only, and omits it when absent or service-authorized', async () => {
  const token = 'synthetic-wire-token'.repeat(3)
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-ua-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', token); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', path)
  const seen: http.IncomingHttpHeaders[] = []
  const server = http.createServer((req, res) => { seen.push(req.headers); req.resume(); res.statusCode = 200; res.end('{}') })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const event = {
    node: { req: Object.assign(new EventEmitter(), { headers: { host: 'a.example.test', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', cookie: 'session_id=signed-envelope', 'user-agent': 'RawBrowser/1.0' } }), res: new EventEmitter() },
  } as never
  try {
    expect((await tenantTransport(event, base, '/api/v1/auth/verify', { method: 'POST', body: '{}', headers: { 'user-agent': 'Sanitized/2.0' } })).status).toBe(200)
    expect(seen[0]?.['user-agent']).toBe('Sanitized/2.0')
    expect((await tenantTransport(event, base, '/api/v1/auth/verify', { method: 'POST', body: '{}' })).status).toBe(200)
    expect(seen[1]?.['user-agent']).toBeUndefined()
    expect((await tenantTransport(event, base, '/api/v1/ai/usage/service', { method: 'POST', body: '{}', headers: { 'user-agent': 'Sanitized/2.0' }, authorization: 'Bearer ' + 'a'.repeat(40) })).status).toBe(200)
    expect(seen[2]?.['user-agent']).toBeUndefined()
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); vi.unstubAllEnvs() }
})
