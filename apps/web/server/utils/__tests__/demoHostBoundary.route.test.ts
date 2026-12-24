import http from 'node:http'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, eventHandler, toNodeListener } from 'h3'

// The real boundary over real registry files: the pages and calls of a demo workspace exist on a demo host and nowhere else.
const TOKEN = 'p'.repeat(40)
const id = '0a1b2c3d4e5f'
const demo = { host: `demo-${id}.liwan.example`, tenantId: `demo_${id}`, database: `liwan_demo_${id}`, filestore: `liwan_demo_${id}`, enabled: true, registryRevision: 1 }
const tenant = { host: 'acme.liwan.example', tenantId: 'acme', database: 'acme_db', filestore: 'acme_db', enabled: true, registryRevision: 1 }
const DEMO_PATHS = ['/demo/enter', '/demo/quote', '/api/commercial/demo/enter', '/api/commercial/demo/quote']
let app: http.Server
let port = 0

const publish = (...targets: object[]) => {
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-demo-boundary-')), 'registry.json')
  writeFileSync(path, JSON.stringify({ schemaVersion: 1, snapshotRevision: targets.length, targets }))
  return path
}
const visit = (path: string, host: string, method = 'GET') => new Promise<number>((resolve, reject) => {
  const headers = { host, 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1' }
  const request = http.request({ host: '127.0.0.1', port, path, method, headers }, res => { res.resume(); res.on('end', () => resolve(res.statusCode!)) })
  request.on('error', reject)
  request.end()
})

beforeAll(async () => {
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ customerCommercialEnabled: true, customerCommercialPublicOrigin: 'https://app.liwan.example' }))
  const boundary = (await import('../../middleware/tenant-boundary')).default
  const h3 = createApp()
  h3.use(boundary)
  h3.use(eventHandler(() => 'reached'))
  app = http.createServer(toNodeListener(h3))
  await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve))
  port = (app.address() as { port: number }).port
})
afterAll(async () => { await new Promise<void>(resolve => app.close(() => resolve())); vi.unstubAllGlobals() })
beforeEach(() => {
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', publish(tenant))
  vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', publish(demo))
})
afterEach(() => vi.unstubAllEnvs())

describe('the paths of a demo workspace', () => {
  it.each(DEMO_PATHS)('serves %s on a live demo host and answers 404 on a tenant and on the common host', async path => {
    expect(await visit(path, demo.host)).toBe(200)
    for (const host of [tenant.host, 'app.liwan.example']) for (const method of ['GET', 'POST']) expect(await visit(path, host, method)).toBe(404)
  })
  it('leaves every other path of both hosts alone, and the public demo calls on the common host only', async () => {
    for (const host of [demo.host, tenant.host]) expect(await visit('/dashboard', host)).toBe(200)
    expect(await visit('/api/commercial/demo/start', 'app.liwan.example', 'POST')).toBe(200)
  })
  it('needs a demo workspace behind the host, not its shape alone', async () => {
    vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', publish({ ...tenant, host: demo.host }))
    expect(await visit('/dashboard', demo.host)).toBe(200)
    for (const path of DEMO_PATHS) expect(await visit(path, demo.host)).toBe(404)
    vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', publish(tenant))
    vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', '')
    for (const path of DEMO_PATHS) expect(await visit(path, demo.host)).toBe(403)
  })
  it('does not exist in a dedicated deployment, whatever its host is called', async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
    for (const path of DEMO_PATHS) for (const host of ['erp.customer.example', demo.host]) expect(await visit(path, host)).toBe(404)
    expect(await visit('/dashboard', 'erp.customer.example')).toBe(200)
  })
})
