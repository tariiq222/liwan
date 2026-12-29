import http from 'node:http'
import { mkdtempSync, realpathSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createApp, defineEventHandler, toNodeListener } from 'h3'
import { afterEach, expect, it, vi } from 'vitest'
import { makeSupportTransport } from '../server/utils/supportBroker/transport'
const clean: (() => Promise<void>)[] = []
afterEach(async () => {
  for (const stop of clean.splice(0).reverse()) await stop()
  vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules()
})
const listen = (server: http.Server) => new Promise<string>(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(server.address() as { port: number }).port}`)))

it('opens sealed references only via the real external shared guard, Nuxt tenant proxy and authenticated Odoo hop', async () => {
  vi.resetModules()
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'support-guard-')))
  clean.push(async () => rmSync(root, { recursive: true, force: true }))
  const token = 'test-guard-proxy-token-'.repeat(3)
  const keys = { fixture: 'test-guard-sealing-key-'.repeat(3) }
  const tenant = { tenantId: 'vendor_a', host: 'vendor.example.test', database: 'vendor_db', filestore: 'vendor_db', registryRevision: 1, enabled: true }
  const registryPath = join(root, 'registry.json')
  writeFileSync(registryPath, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [tenant] }))
  writeFileSync(join(root, 'vendor_a.json'), JSON.stringify({ schemaVersion: 1, tenantId: tenant.tenantId, identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }))
  for (const [key, value] of Object.entries({ LIWAN_TENANCY_MODE: 'shared', LIWAN_SHARED_PROXY_TOKEN: token, LIWAN_TENANT_REGISTRY_PATH: registryPath, LIWAN_RELEASE_ROUTES_DIR: root, LIWAN_RELEASE_POOL_ID: 'blue' })) vi.stubEnv(key, value)
  const observed: { path: string; cookie?: string; host?: string }[] = []
  const principal = { actor_user_id: 42, actor_subject: '44444444-4444-4444-8444-444444444444', employee_name: 'Sara', staff_grant: 'a'.repeat(64) }
  const odoo = http.createServer((req, res) => {
    observed.push({ path: req.url!, cookie: req.headers.cookie, host: req.headers.host })
    res.setHeader('content-type', 'application/json')
    if (req.headers.cookie !== 'session_id=original-raw-session') { res.statusCode = 401; res.end('{}'); return }
    res.end(JSON.stringify(req.url === '/api/v1/me' ? { id: 42, company: { id: 1 } } : principal))
  })
  const odooUrl = await listen(odoo)
  let guardUrl = ''
  vi.stubGlobal('defineEventHandler', defineEventHandler)
  vi.stubGlobal('useRuntimeConfig', () => ({ odooUrl: guardUrl, authProxyClientIpHeader: '' }))
  const boundary = (await import('~~/server/middleware/tenant-boundary')).default
  const api = (await import('~~/server/routes/api/v1/[...path]')).default
  const app = createApp(); app.use(boundary); app.use(api)
  const web = http.createServer(toNodeListener(app)); const webUrl = await listen(web)
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { blue: { poolId: 'blue', releaseId: 'r1', odooUrl, webUrl, wsUrl: odooUrl } } }))
  const shared = await import('../../../deploy/shared/guard.mjs')
  const guard = shared.createGuard({ registryPath, proxyToken: token, keys, activeKid: 'fixture', odooUrl, webUrl, wsUrl: odooUrl, releaseRoutesDir: root }) as http.Server
  // The fixture binds the fixed vendor DNS origin to its ephemeral loopback listener; no caller controls this binding.
  const guardedListener = guard.listeners('request')[0] as http.RequestListener
  guard.removeAllListeners('request'); guard.on('request', (req, res) => { req.headers.host = tenant.host; guardedListener(req, res) })
  guardUrl = await listen(guard)
  clean.push(async () => { for (const server of [guard, web, odoo]) { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())) } })
  const sealed = shared.sessionCodec(keys, 'fixture').seal('original-raw-session', tenant)
  const transport = makeSupportTransport({ vendorSourceUrl: guardUrl, controlUrl: 'http://127.0.0.1', issuer: 'vendor', key: 'k'.repeat(32) })
  expect(await transport.principal(sealed)).toEqual(principal)
  const principalCalls = observed.filter(call => call.path === '/api/v1/platform-center/support-principal')
  expect(principalCalls).toEqual([{ path: '/api/v1/platform-center/support-principal', cookie: 'session_id=original-raw-session', host: 'vendor_db' }])
  expect(observed.every(call => !call.cookie?.includes(sealed))).toBe(true)
  const foreign = shared.sessionCodec(keys, 'fixture').seal('original-raw-session', { ...tenant, tenantId: 'foreign_vendor' })
  await expect(transport.principal(foreign)).rejects.toThrow('support_denied')
  expect(observed.filter(call => call.path === '/api/v1/platform-center/support-principal')).toHaveLength(1)
  await expect(transport.principal('original-raw-session')).rejects.toThrow('support_denied')
})
