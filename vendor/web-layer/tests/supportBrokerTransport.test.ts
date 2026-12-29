import http from 'node:http'
import { mkdtemp, realpath, stat, writeFile, readFile, rm, chmod } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { makeSupportTransport } from '../server/utils/supportBroker/transport'
import { listenSupportSocket } from '../server/utils/supportBroker/socket'
import { startSupportRuntime, currentSupportRuntime } from '../server/utils/supportBroker/runtime'
import { SupportBroker } from '../server/utils/supportBroker/broker'

const clean: (() => Promise<unknown>)[] = []
afterEach(async () => { for (const fn of clean.splice(0).reverse()) await fn() })
async function upstream(handler: http.RequestListener) {
  const server = http.createServer(handler)
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  clean.push(() => new Promise<void>(resolve => { server.closeAllConnections(); server.close(() => resolve()) }))
  return `http://127.0.0.1:${(server.address() as { port: number }).port}`
}
function socketPost(socketPath: string, body: unknown, path = '/check', method = 'POST'): Promise<{ status: number; body: unknown; headers: http.IncomingHttpHeaders }> {
  return new Promise((resolve, reject) => {
    const req = http.request({ socketPath, path, method, headers: { 'content-type': 'application/json' } }, res => {
      let raw = ''; res.on('data', chunk => { raw += chunk }); res.on('end', () => resolve({ status: res.statusCode!, body: JSON.parse(raw), headers: res.headers }))
    }); req.on('error', reject); req.end(JSON.stringify(body))
  })
}
const workspace = '11111111-1111-4111-8111-111111111111'
const entry = '22222222-2222-4222-8222-222222222222'
const principal = { actor_user_id: 42, actor_subject: '44444444-4444-4444-8444-444444444444', employee_name: 'Sara', staff_grant: 'a'.repeat(64) }
const pin = { entry_id: entry, workspace_id: workspace, host: 'customer.example.test', database: 'customer_db', grant_id: '33333333-3333-4333-8333-333333333333' }

describe('private support transport', () => {
  it('reaches only the fixed source, sends only its cookie, and signs CP without cookies', async () => {
    const seen: { path: string; headers: http.IncomingHttpHeaders; body: unknown }[] = []
    const origin = await upstream(async (req, res) => {
      let raw = ''; for await (const chunk of req) raw += chunk
      seen.push({ path: req.url!, headers: req.headers, body: raw ? JSON.parse(raw) : null })
      res.setHeader('content-type', 'application/json')
      res.end(JSON.stringify(req.method === 'GET' ? principal : { ...pin, token: 'ticket', expires_at: Math.floor(Date.now() / 1000) + 60 }))
    })
    const transport = makeSupportTransport({ vendorSourceUrl: origin, controlUrl: origin, sourceMode: 'dedicated', issuer: 'vendor', key: 'k'.repeat(32) })
    const actor = await transport.principal('secret-session')
    await transport.control(`/v1/platform/workspaces/${workspace}/support/issue`, actor as typeof principal, { reason: 'Investigate', staff_grant: principal.staff_grant, employee_name: 'Sara' })
    expect(seen[0]!.path).toBe('/api/v1/platform-center/support-principal')
    expect(seen[0]!.headers.cookie).toBe('session_id=secret-session')
    expect(seen[1]!.headers.cookie).toBeUndefined()
    expect(seen[1]!.body).toEqual({ actor_user_id: 42, actor_subject: principal.actor_subject, input: { reason: 'Investigate', staff_grant: principal.staff_grant, employee_name: 'Sara' } })
    expect(JSON.stringify(seen[1])).not.toContain('secret-session')
    await expect(transport.control('https://foreign.test/issue', principal, {})).rejects.toThrow('support_denied')
  })
  it('refuses source redirects, oversized replies and timeouts without leaking upstream errors', async () => {
    let mode = 'redirect'
    const origin = await upstream((_req, res) => {
      if (mode === 'redirect') { res.writeHead(302, { location: 'http://foreign.test/secret' }); res.end() }
      if (mode === 'large') res.end('x'.repeat(20000))
    })
    const t = makeSupportTransport({ vendorSourceUrl: origin, controlUrl: origin, sourceMode: 'dedicated', issuer: 'vendor', key: 'k'.repeat(32), timeoutMs: 20 })
    await expect(t.principal('secret-session')).rejects.toThrow('support_denied')
    mode = 'large'; await expect(t.principal('secret-session')).rejects.toThrow('support_denied')
    mode = 'timeout'; await expect(t.principal('secret-session')).rejects.toThrow('support_denied')
  })
  it('serves only bounded private POST checks, with no-store, and denies after restart', async () => {
    const dir = await realpath(await mkdtemp(join(tmpdir(), 'support-broker-'))); clean.push(() => rm(dir, { recursive: true, force: true }))
    const path = join(dir, 'broker.sock')
    const broker = new SupportBroker({ issuer: 'vendor', principal: async () => principal, control: async route => route.endsWith('/issue') ? { ...pin, token: 'ticket', expires_at: Math.floor(Date.now() / 1000) + 60 } : pin })
    await broker.issue('secret-session', { workspace_id: workspace, reason: 'Investigate outage' })
    const socket = await listenSupportSocket(path, broker); clean.push(() => socket.close())
    expect((await stat(path)).mode & 0o777).toBe(0o600)
    const input = { entry_id: entry, workspace_id: workspace, database: 'customer_db' }
    const good = await socketPost(path, input)
    expect(good.status).toBe(200); expect(good.headers['cache-control']).toBe('no-store')
    expect(good.body).toEqual({ entry_id: entry, workspace_id: workspace, issuer: 'vendor', subject: principal.actor_subject, grant_id: pin.grant_id, employee_id: 42, employee_name: 'Sara', reason: 'Investigate outage' })
    expect((await socketPost(path, input, '/wrong')).status).toBe(403)
    expect((await socketPost(path, input, '/check', 'GET')).status).toBe(403)
    expect((await socketPost(path, { ...input, cookie: 'secret' })).status).toBe(403)
    expect((await socketPost(path, 'x'.repeat(10000))).status).toBe(403)
    await socket.close()
    const restarted = await listenSupportSocket(path, new SupportBroker({ issuer: 'vendor', principal: async () => principal, control: async () => pin }))
    clean.push(() => restarted.close())
    expect((await socketPost(path, input)).status).toBe(403)
  })
  it('rechecks real HTTP upstreams through the socket and makes source timeouts terminal', async () => {
    let revoked = false
    const origin = await upstream(async (req, res) => {
      if (req.method === 'GET' && revoked) return
      res.setHeader('content-type', 'application/json')
      res.end(JSON.stringify(req.method === 'GET' ? principal : req.url!.endsWith('/issue') ? { ...pin, token: 'ticket', expires_at: Math.floor(Date.now() / 1000) + 60 } : pin))
    })
    const transport = makeSupportTransport({ vendorSourceUrl: origin, controlUrl: origin, sourceMode: 'dedicated', issuer: 'vendor', key: 'k'.repeat(32), timeoutMs: 20 })
    const broker = new SupportBroker({ issuer: 'vendor', ...transport })
    const dir = await realpath(await mkdtemp(join(tmpdir(), 'support-broker-'))); clean.push(() => rm(dir, { recursive: true, force: true }))
    const path = join(dir, 'broker.sock'); const socket = await listenSupportSocket(path, broker); clean.push(() => socket.close())
    await broker.issue('raw-session', { workspace_id: workspace, reason: 'Investigate' })
    const input = { entry_id: entry, workspace_id: workspace, database: 'customer_db' }
    expect((await socketPost(path, input)).status).toBe(200)
    revoked = true
    const denial = await socketPost(path, input)
    expect(denial.status).toBe(403); expect(denial.body).toEqual({ code: 'support_denied' })
    revoked = false
    expect((await socketPost(path, input)).status).toBe(403)
  })
  it('starts from explicit server-only configuration and clears the active runtime on close', async () => {
    const origin = await upstream((_req, res) => res.end('{}'))
    const dir = await realpath(await mkdtemp(join(tmpdir(), 'support-broker-'))); clean.push(() => rm(dir, { recursive: true, force: true }))
    const env = { LIWAN_SUPPORT_BROKER_ENABLED: '1', LIWAN_SUPPORT_BROKER_COMMERCIAL_MODE: 'saas',
      LIWAN_SUPPORT_BROKER_SOCKET_PATH: join(dir, 'broker.sock'), LIWAN_SUPPORT_BROKER_BROWSER_ORIGIN: 'https://vendor.test',
      LIWAN_SUPPORT_BROKER_VENDOR_SOURCE_URL: origin, LIWAN_SUPPORT_BROKER_SOURCE_MODE: 'dedicated', NUXT_PLATFORM_CENTER_CONTROL_URL: origin,
      NUXT_PLATFORM_SERVICE_ISSUER: 'vendor', NUXT_PLATFORM_SERVICE_KEY: 'k'.repeat(32),
    }
    expect(await startSupportRuntime({ ...env, LIWAN_SUPPORT_BROKER_COMMERCIAL_MODE: 'non_saas' })).toBeNull()
    const runtime = await startSupportRuntime(env); clean.push(async () => { await runtime?.close() })
    expect(currentSupportRuntime()).toBe(runtime)
    expect((await socketPost(env.LIWAN_SUPPORT_BROKER_SOCKET_PATH, { entry_id: entry, workspace_id: workspace, database: 'customer_db' })).status).toBe(403)
    await runtime!.close()
    expect(currentSupportRuntime()).toBeNull()
  })
  it('uses only guarded prefixed sealed cookies unless raw dedicated mode is explicitly selected', async () => {
    const cookies: string[] = []
    const origin = await upstream((req, res) => { cookies.push(req.headers.cookie!); res.end(JSON.stringify(principal)) })
    const cfg = { vendorSourceUrl: origin, controlUrl: origin, issuer: 'vendor', key: 'k'.repeat(32) }
    const guarded = makeSupportTransport(cfg)
    await guarded.principal('opaque.payload')
    expect(cookies).toEqual(['__Host-session_id=opaque.payload'])
    await expect(guarded.principal('raw-session')).rejects.toThrow('support_denied')
    const dedicated = makeSupportTransport({ ...cfg, sourceMode: 'dedicated' })
    await dedicated.principal('raw-session')
    expect(cookies).toEqual(['__Host-session_id=opaque.payload', 'session_id=raw-session'])
    await expect(dedicated.principal('opaque.payload')).rejects.toThrow('support_denied')
  })
  it('never unlinks an existing file and refuses a shared parent directory', async () => {
    const dir = await realpath(await mkdtemp(join(tmpdir(), 'support-broker-'))); clean.push(() => rm(dir, { recursive: true, force: true }))
    const path = join(dir, 'broker.sock'); await writeFile(path, 'preserve')
    const broker = new SupportBroker({ issuer: 'vendor', principal: async () => principal, control: async () => pin })
    await expect(listenSupportSocket(path, broker)).rejects.toThrow('support_denied')
    expect(await readFile(path, 'utf8')).toBe('preserve')
    await rm(path); await chmod(dir, 0o777)
    await expect(listenSupportSocket(path, broker)).rejects.toThrow('support_denied')
  })
})
