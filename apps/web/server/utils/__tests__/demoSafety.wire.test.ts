import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, defineEventHandler, toNodeListener } from 'h3'
import { boundedTenantBody } from '../tenantTransport'

const TOKEN = 'fixture-proxy-token-'.repeat(3)
const demo = { host: 'demo-123456abcdef.example.test', tenantId: 'demo_123456abcdef', database: 'liwan_demo_123456abcdef', filestore: 'liwan_demo_123456abcdef', enabled: true, registryRevision: 1 }
const tenant = { host: 'tenant.example.test', tenantId: 'tenant', database: 'tenant_db', filestore: 'tenant_db', enabled: true, registryRevision: 1 }
let caseId = 0
let root: string
let server: http.Server
let url: string
let reached: string[] = []

beforeAll(async () => {
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({}))
  const boundary = (await import('../../middleware/tenant-boundary')).default
  const app = createApp()
  app.use(boundary)
  app.use(defineEventHandler(async event => {
    reached.push(event.path)
    const body = await boundedTenantBody(event)
    return { bytes: body?.length ?? 0 }
  }))
  server = http.createServer(toNodeListener(app))
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  url = `http://127.0.0.1:${(server.address() as { port: number }).port}`
})
afterAll(async () => {
  server.closeAllConnections()
  await new Promise<void>(resolve => server.close(() => resolve()))
  vi.unstubAllGlobals()
})
beforeEach(() => {
  const hex = (++caseId).toString(16).padStart(12, '0')
  Object.assign(demo, { host: `demo-${hex}.example.test`, tenantId: `demo_${hex}`, database: `liwan_demo_${hex}`, filestore: `liwan_demo_${hex}` })
  root = mkdtempSync(join(tmpdir(), 'liwan-demo-policy-'))
  for (const [name, targets] of [['tenant', [tenant]], ['demo', [demo]]] as const) {
    writeFileSync(join(root, `${name}.json`), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets }))
  }
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN)
  vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', join(root, 'tenant.json'))
  vi.stubEnv('LIWAN_DEMO_REGISTRY_PATH', join(root, 'demo.json'))
  reached = []
})
afterEach(() => { vi.unstubAllEnvs(); rmSync(root, { recursive: true }); vi.restoreAllMocks() })

function request(path: string, method = 'GET', options: { host?: string; body?: string; headers?: Record<string, string> } = {}): Promise<{ status: number; body: { data?: { code?: string; message?: string } } }> {
  return new Promise((resolve, reject) => {
    const call = http.request(new URL(path, url), { method, headers: { host: options.host ?? demo.host, 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1', 'content-type': 'application/json', ...(options.body === undefined ? {} : { 'content-length': String(Buffer.byteLength(options.body)) }), ...options.headers } }, response => {
      const chunks: Buffer[] = []
      response.on('data', chunk => chunks.push(Buffer.from(chunk)))
      response.on('error', reject)
      response.on('end', () => {
        try { resolve({ status: response.statusCode!, body: JSON.parse(Buffer.concat(chunks).toString()) }) }
        catch (error) { reject(error) }
      })
    })
    call.on('error', reject)
    call.end(options.body)
  })
}

const restricted: Array<[string, string]> = [
  ['GET', '/api/v1/admin/users'], ['PATCH', '/api/v1/admin/roles/7'],
  ['POST', '/api/feedback'], ['POST', '/api/invitations/accept'], ['PATCH', '/api/me/profile'],
  ['GET', '/api/v1/me/devices'], ['POST', '/api/v1/me/password'], ['DELETE', '/api/auth/device'], ['POST', '/api/auth/code'],
  ['GET', '/api/ai/config'], ['PUT', '/api/ai/config/key'],
  ['GET', '/api/commercial/v1/subscription'], ['GET', '/payment/code/return'],
  ['POST', '/api/v1/crm/imports'], ['GET', '/api/v1/sales/reports/export'],
  ['GET', '/api/v1/inbox/conversations/export.csv'], ['POST', '/api/v1/finance/invoices/bulk/post'],
  ['POST', '/api/v1/sales/orders/7/share-link'], ['POST', '/api/v1/documents/7/share'], ['POST', '/api/v1/meetings/7/public-link'],
  ['POST', '/api/v1/documents/7/files'], ['POST', '/api/v1/projects/7/attachments'], ['POST', '/api/v1/inbox/media'],
  ['GET', '/api/v1/inbox/hooks/whatsapp'], ['GET', '/api/v1/integrations/oauth/provider/callback'], ['GET', '/api/v1/integrations/keys'], ['GET', '/api/v1/integrations/sites'], ['GET', '/api/v1/integrations/site-components'], ['POST', '/api/v1/public/sales/quotations/7/accept'],
  ['POST', '/api/v1/integration/crm/leads'], ['PATCH', '/api/v1/hr/settings'],
]

describe('verified demo gateway', () => {
  it.each(restricted)('refuses %s %s before handler/body work', async (method, path) => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const result = await request(path, method, { body: method === 'GET' ? undefined : '{}' })
    expect(result.status).toBe(403)
    expect(result.body.data?.code).toMatch(/^demo_(action|upload)_disabled$/)
    expect(reached).toEqual([])
  })
  it.each([
    ['GET', '/'], ['GET', '/login'], ['GET', '/demo/enter'], ['GET', '/_nuxt/build.js'],
    ['GET', '/api/v1/integrations/connections'], ['POST', '/api/v1/chat/conversations/7/messages'],
    ['GET', '/api/v1/me'], ['GET', '/api/v1/tasks'], ['POST', '/api/v1/tasks'],
    ['GET', '/api/v1/hr/settings'], ['GET', '/api/v1/inbox/channels'], ['POST', '/api/v1/me/company'],
    ['GET', '/api/commercial/csrf'], ['POST', '/api/commercial/demo/enter'], ['POST', '/api/commercial/demo/quote'],
    ['POST', '/api/auth/logout'], ['POST', '/api/auth/device'],
    ['PATCH', '/api/v1/me/appearance'], ['GET', '/api/v1/projects/7/attachments/8/download'],
  ])('preserves %s %s for ordinary demo use', async (method, path) => {
    expect((await request(path, method, { body: method === 'GET' ? undefined : '{}' })).status).toBe(200)
    expect(reached).toEqual([path])
  })
  it.each(restricted)('keeps regular workspace %s %s behavior', async (method, path) => {
    expect((await request(path, method, { host: tenant.host, body: method === 'GET' ? undefined : '{}' })).status).toBe(200)
  })
  it('classifies unreserved escapes before routing', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    expect((await request('/api/v1/%61dmin/users/')).status).toBe(403)
    expect((await request('/api/%69nvitations/accept', 'POST', { body: '{}' })).status).toBe(403)
    expect((await request('/%61pi/invitations/accept', 'POST', { body: '{}' })).status).toBe(403)
    expect((await request('/API/Invitations/accept', 'POST', { body: '{}' })).status).toBe(403)
    expect(reached).toEqual([])
  })
  it('requires authenticated registry binding, not a demo-shaped host', async () => {
    expect((await request('/api/v1/tasks', 'GET', { headers: { 'x-liwan-proxy-token': 'untrusted' } })).status).toBe(403)
    expect((await request('/api/v1/tasks', 'GET', { host: 'demo-000000000000.example.test' })).status).toBe(403)
    expect(reached).toEqual([])
  })
  it('bounds repeated refusal work and records no more than one event per category and minute', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const answers = []
    for (let i = 0; i < 12; i++) answers.push(await request('/api/v1/admin/users'))
    expect(answers.slice(0, 10).map(answer => answer.status)).toEqual(Array(10).fill(403))
    expect(answers.slice(10).map(answer => answer.status)).toEqual([429, 429])
    expect(warn).toHaveBeenCalledTimes(1)
    expect(reached).toEqual([])
  })
  it('budgets normal demo writes without exhausting regular workspace writes', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    for (let i = 0; i < 60; i++) expect((await request('/api/v1/tasks', 'POST', { body: '{}' })).status).toBe(200)
    expect((await request('/api/v1/tasks', 'POST', { body: '{}' })).status).toBe(429)
    expect((await request('/api/v1/tasks', 'POST', { host: tenant.host, body: '{}' })).status).toBe(200)
    expect((await request('/api/v1/tasks')).status).toBe(200)
    expect((await request('/api/auth/logout', 'POST', { body: '{}' })).status).toBe(200)
    expect((await request('/api/commercial/csrf')).status).toBe(200)
    expect((await request('/api/commercial/demo/quote', 'POST', { body: '{}' })).status).toBe(200)
  })
  it('audits a fixed category and opaque binding without path, query or body', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await request('/api/v1/admin/users?email=private@example.test', 'POST', { body: '{"password":"private-value"}' })
    expect(warn.mock.calls).toEqual([['[liwan.demo.refused]', { category: 'administration', tenantId: demo.tenantId }]])
  })
  it('bounds demo JSON and retains the regular workspace body budget', async () => {
    const body = JSON.stringify({ note: 'x'.repeat(256 * 1024) })
    expect((await request('/api/v1/tasks', 'POST', { body })).status).toBe(413)
    expect((await request('/api/v1/tasks', 'POST', { host: tenant.host, body })).status).toBe(200)
    expect((await request('/api/v1/tasks', 'POST', { body: '{"name":"بيانات نموذجية"}' })).status).toBe(200)
  })
  it('refuses unsupported file content types with a localized error', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const answer = await request('/api/v1/tasks', 'POST', { body: 'file', headers: { 'content-type': 'multipart/form-data; boundary=fixture', cookie: 'liwan-locale=ar' } })
    expect(answer.status).toBe(403)
    expect(answer.body.data?.code).toBe('demo_upload_disabled')
    expect(answer.body.data?.message).toContain('التجربة')
    expect(reached).toEqual([])
  })
})
