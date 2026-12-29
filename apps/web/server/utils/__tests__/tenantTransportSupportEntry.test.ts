import { afterEach, describe, expect, it, vi } from 'vitest'
import http from 'node:http'
import { EventEmitter } from 'node:events'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { legacyTenantResponse, tenantTransport } from '../tenantTransport'

const ENTRY = '/api/v1/auth/support/enter'
const TOKEN = 'synthetic-private-proxy-token-'.repeat(2)

async function withUpstream(run: (fixture: { base: string; event: never; calls: http.IncomingHttpHeaders[]; registry: string }) => Promise<void>) {
  const root = mkdtempSync(join(tmpdir(), 'liwan-support-transport-'))
  const registry = join(root, 'registry.json')
  writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1, enabled: true }] }))
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_SHARED_PROXY_TOKEN', TOKEN); vi.stubEnv('LIWAN_TENANT_REGISTRY_PATH', registry); vi.stubEnv('LIWAN_RELEASE_ROUTES_DIR', '')
  const calls: http.IncomingHttpHeaders[] = []
  const server = http.createServer((req, res) => { calls.push(req.headers); req.resume(); res.end('{"ok":true}') })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const req = Object.assign(new EventEmitter(), { headers: { host: 'a.example.test', 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1', cookie: 'session_id=browser', authorization: 'Bearer browser', origin: 'https://browser.test', 'sec-fetch-site': 'cross-site', 'x-liwan-support-entry': 'forged', 'content-type': 'application/x-www-form-urlencoded', 'x-liwan-expected-user-id': '7', 'idempotency-key': 'browser-key' } })
  try { await run({ base: `http://127.0.0.1:${(server.address() as { port: number }).port}`, event: { node: { req, res: new EventEmitter() } } as never, calls, registry }) }
  finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); rmSync(root, { recursive: true, force: true }) }
}
afterEach(() => vi.unstubAllEnvs())

describe('support entry transport operation isolation', () => {
  it('injects the private marker only for the explicit exact POST and suppresses all browser session material', async () => {
    await withUpstream(async ({ base, event, calls }) => {
      await tenantTransport(event, base, ENTRY, { method: 'POST', body: '{"token":"one-use"}', supportEntry: true, headers: { cookie: 'session_id=option', origin: 'https://option.test', 'x-liwan-support-entry': 'option-forged', 'content-type': 'text/plain' } })
      expect(calls).toHaveLength(1)
      expect(calls[0]).toMatchObject({ host: 'a.example.test', 'x-liwan-proxy-token': TOKEN, 'x-liwan-tenant-revision': '1', 'x-liwan-support-entry': 'server-to-server', 'content-type': 'application/json' })
      for (const header of ['cookie', 'origin', 'sec-fetch-site', 'authorization', 'x-liwan-expected-user-id', 'idempotency-key', 'x-liwan-ui-locale']) expect(calls[0]![header], header).toBeUndefined()
    })
  })

  it('refuses direct calls and refuses attaching the support operation to any other method or path', async () => {
    await withUpstream(async ({ base, event, calls }) => {
      for (const path of [ENTRY, `${ENTRY}/`, '/api/v1/auth/support/%65nter', `${ENTRY}?token=x`]) {
        await expect(tenantTransport(event, base, path, { method: 'POST', body: '{}' })).rejects.toThrow()
      }
      for (const [method, path] of [['GET', ENTRY], ['DELETE', ENTRY], ['POST', `${ENTRY}/`], ['POST', `${ENTRY}?token=x`], ['POST', '/api/v1/me']] as const) {
        await expect(tenantTransport(event, base, path, { method, body: '{}', supportEntry: true })).rejects.toThrow()
      }
      expect(calls).toHaveLength(0)
    })
  })

  it('never forwards a spoofed support marker on ordinary shared or legacy proxy calls', async () => {
    await withUpstream(async ({ base, event, calls }) => {
      await tenantTransport(event, base, '/api/v1/me', { headers: { 'x-liwan-support-entry': 'server-to-server' } })
      vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
      await legacyTenantResponse(event, base, '/api/v1/me', { headers: { cookie: 'session_id=ordinary', 'x-liwan-support-entry': 'server-to-server' } })
      await expect(legacyTenantResponse(event, base, ENTRY, { method: 'POST', headers: { 'x-liwan-support-entry': 'server-to-server' } })).rejects.toThrow()
      expect(calls).toHaveLength(2)
      expect(calls.every(headers => headers['x-liwan-support-entry'] === undefined)).toBe(true)
      expect(calls[1]!.cookie).toBe('session_id=ordinary')
    })
  })

  it('retains ordinary cancellation and tenant revision refusal for the new operation', async () => {
    await withUpstream(async ({ base, event, calls, registry }) => {
      const abort = new AbortController(); abort.abort()
      await expect(tenantTransport(event, base, ENTRY, { method: 'POST', body: '{}', supportEntry: true, signal: abort.signal })).rejects.toThrow()
      writeFileSync(registry, JSON.stringify({ schemaVersion: 1, snapshotRevision: 2, targets: [{ host: 'a.example.test', tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 2, enabled: false }] }))
      await expect(tenantTransport(event, base, ENTRY, { method: 'POST', body: '{}', supportEntry: true })).rejects.toThrow()
      expect(calls).toHaveLength(0)
    })
  })
})
