import assert from 'node:assert/strict'
import http from 'node:http'
import { existsSync, mkdtempSync, mkdirSync, writeFileSync, readdirSync, realpathSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { once } from 'node:events'
import net from 'node:net'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import test, { mock } from 'node:test'
import { createDedicatedGuard } from './dedicated_guard.mjs'
import { DEFAULT_ONLY_HEADERS, DOCUMENT_SECURITY_HEADERS, applyDocumentHeaders } from './securityHeaders.mjs'
import { loadDedicatedConfig } from './start_dedicated.mjs'

const token = 'synthetic-local-token-'.repeat(3)
const binding = { tenantId: 'tenant_a', database: 'liwan_scratch_dedicated', filestore: 'liwan_scratch_dedicated', identityRevision: 4, host: 'tenant.test', commercialMode: 'non_saas' }
const route = { schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 4, routeRevision: 2, poolId: 'blue', releaseId: 'release_one', fence: 8, state: 'serving' }
const listen = async (server, host = '127.0.0.1') => { server.listen(0, host); await once(server, 'listening'); return `http://127.0.0.1:${server.address().port}` }
function call(url, path = '/', headers = {}, body) {
  return new Promise((resolve, reject) => {
    const target = new URL(url)
    const req = http.request({ hostname: target.hostname.replace(/^\[|\]$/g, ''), port: target.port, path, method: body === undefined ? 'GET' : 'POST', headers: { host: binding.host, ...headers } }, res => {
      const chunks = []; res.on('data', c => chunks.push(c)); res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString() }))
    })
    req.on('error', reject); req.end(body)
  })
}
async function fixture(t, { listenHost, binding: bindingOverride, ...guardOptions } = {}) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-dedicated-guard-')))
  const bindingPath = join(root, 'binding.json'); writeFileSync(bindingPath, JSON.stringify({ ...binding, ...bindingOverride }))
  const observed = [], control = { hung: [], closed: 0 }
  control.admitted = new Promise(resolve => { control.mark = resolve })
  const target = kind => http.createServer((req, res) => {
    const chunks = []; req.on('data', c => chunks.push(c)); req.on('end', () => {
      observed.push({ kind, headers: req.headers, path: req.url, body: Buffer.concat(chunks).toString() })
      if (kind === 'web' && req.url === '/bff-two-hop' && control.bffHop) { control.bffHop(req, res); return }
      if (req.url === '/hang') { control.hung.push(res); res.once('close', () => { control.closed++ }); return }
      if (req.url === '/slow') { control.reply = res; control.mark(); return }
      if (kind === 'web' && req.url === '/pay/token') res.setHeader('referrer-policy', 'no-referrer')
      if (kind === 'web' && req.url === '/weak-headers') {
        res.setHeader('x-frame-options', 'SAMEORIGIN')
        res.setHeader('content-security-policy', 'upstream-policy')
      }
      res.setHeader('set-cookie', 'session_id=raw-odoo-session; Path=/; HttpOnly'); res.end(kind)
    })
  })
  const odoo = target('odoo'), web = target('web')
  const servers = [odoo, web], sockets = new Set()
  const track = server => server.on('connection', socket => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)) })
  servers.forEach(track)
  t.after(async () => { for (const socket of sockets) socket.destroy(); for (const server of servers) await new Promise(resolve => server.close(resolve)) })
  odoo.on('upgrade', (req, socket) => {
    observed.push({ kind: 'ws', headers: req.headers, path: req.url })
    socket.write('HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n')
    socket.on('data', bytes => socket.write('echo:' + bytes.toString()))
  })
  const odooUrl = await listen(odoo), webUrl = await listen(web)
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify(route))
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { blue: { poolId: 'blue', releaseId: 'release_one', odooUrl, webUrl, wsUrl: odooUrl } } }))
  const guard = createDedicatedGuard({ bindingPath, releaseRoutesDir: root, proxyToken: token, ...guardOptions })
  servers.push(guard); track(guard)
  // A caller can see a Content-Length response complete before the guard has released its lease and ended that
  // response. `ended(path)` waits for the guard's own end of that response, which follows the awaited release.
  const finishes = new Map()
  guard.on('request', (req, res) => { if (!finishes.has(req.url)) finishes.set(req.url, new Promise(resolve => res.once('finish', resolve))) })
  const ended = path => {
    assert.ok(finishes.has(path), `no ${path} response reached the guard`)
    let timer
    return Promise.race([finishes.get(path), new Promise((_, reject) => { timer = setTimeout(() => reject(Error(`the guard did not end ${path}`)), LEASE_DEADLINE); timer.unref() })]).finally(() => clearTimeout(timer))
  }
  const url = await listen(guard, listenHost)
  return { root, bindingPath, guard, url, observed, control, ended }
}
const internal = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '4' }
// How long a response may take to end, or a released lease to be gone, before the test reports a leak.
const LEASE_DEADLINE = 2000

// The explicit Odoo routes a browser may reach on both edges (guard.mjs `admitOdooRoute`).
const odooImagePaths = ['/web/image/res.company/1/logo/32x32?v=0123456789ab', '/web/image/hr.employee/3/avatar_128', '/web/binary/company_logo?company=1&v=0123456789ab']
test('dedicated edge routes the explicit Odoo paths, hands Odoo its own cookie names and the browser the __Host- ones', async t => {
  const f = await fixture(t)
  for (const path of odooImagePaths) {
    const response = await call(f.url, path, { cookie: '__Host-session_id=existing-raw-cookie; preference=x' })
    assert.equal(response.status, 200); assert.equal(response.body, 'odoo')
    assert.equal(f.observed.at(-1).headers.cookie, 'session_id=existing-raw-cookie')
    assert.equal(response.headers['set-cookie'][0], '__Host-session_id=raw-odoo-session; Path=/; HttpOnly; Secure; SameSite=Lax')
  }
  assert.equal((await call(f.url, '/projects')).body, 'web')
  const cookie = '__Host-session_id=existing-raw-cookie; __Host-liwan_device=synthetic-device-token-0123456789; preference=x'
  assert.equal((await call(f.url, '/api/v1/me', { cookie })).body, 'web')
  assert.equal(f.observed.at(-1).headers.cookie, 'session_id=existing-raw-cookie; liwan_device=synthetic-device-token-0123456789; preference=x')
  assert.equal(f.observed.at(-1).headers['x-liwan-proxy-token'], token)
  // A pair planted without the prefix reaches no hop, alone or beside the real one.
  await call(f.url, '/api/v1/me', { cookie: 'session_id=planted; liwan_device=planted-device-token-0123456789; __Host-session_id=existing-raw-cookie' })
  assert.equal(f.observed.at(-1).headers.cookie, 'session_id=existing-raw-cookie')
  await call(f.url, odooImagePaths[0], { cookie: 'session_id=planted' })
  assert.equal(f.observed.at(-1).headers.cookie, undefined)
  // The web server's trusted hop keeps Odoo's names both ways.
  const trusted = await call(f.url, '/api/v1/me', { ...internal, cookie: 'session_id=existing-raw-cookie' })
  assert.equal(f.observed.at(-1).headers.cookie, 'session_id=existing-raw-cookie')
  assert.equal(trusted.headers['set-cookie'][0], 'session_id=raw-odoo-session; Path=/; HttpOnly')
  assert.equal(trusted.body, 'odoo')
  assert.equal(f.observed.at(-1).headers['x-liwan-proxy-token'], undefined)
})

const leaseFiles = f => { const directory = join(f.root, 'leases', 'tenant_a'); return existsSync(directory) ? readdirSync(directory) : [] }
const synthetic = 'liwan_device=synthetic-device-token-0123456789'

test('a request with more than one session pair is refused on both hops, before any upstream call or lease', async t => {
  const f = await fixture(t)
  const refused = async (path, headers, body) => {
    const reply = await call(f.url, path, headers, body)
    assert.deepEqual([reply.status, reply.body], [403, 'dedicated_boundary_rejected'], `${path} ${headers.cookie}`)
    // A lease is on disk before its request reaches an upstream, so an immediate look also catches one that is released later.
    assert.deepEqual(leaseFiles(f), [], path)
  }
  for (const pairs of [['a', 'b'], ['a', 'a'], ['a', ''], ['', 'b']]) {
    const browser = pairs.map(value => `__Host-session_id=${value}`).join('; preference=x; ')
    for (const path of ['/projects', '/login', '/api/v1/me', odooImagePaths[0], '/api/v1/admin/tenant-export/7/download']) await refused(path, { cookie: browser })
    await refused('/api/auth/login', { cookie: browser, 'content-type': 'application/json' }, '{}')
    const trusted = pairs.map(value => `session_id=${value}`).join('; ')
    for (const path of ['/api/v1/me', '/projects']) await refused(path, { ...internal, cookie: trusted })
    await refused('/web/session/destroy', { ...internal, cookie: trusted, 'content-type': 'application/json' }, '{}')
  }
  assert.equal(f.observed.length, 0)
  assert.equal(existsSync(join(f.root, 'leases', 'tenant_a')), false, 'no lease was ever taken')
  // The integration namespace takes no cookie, so a doubled session there is ignored like any other.
  for (const [headers, kind] of [[{ cookie: '__Host-session_id=a; __Host-session_id=b' }, 'web'], [{ ...internal, cookie: 'session_id=a; session_id=b' }, 'odoo']]) {
    assert.equal((await call(f.url, '/api/v1/integration/crm/leads', headers)).status, 200)
    assert.deepEqual([f.observed.at(-1).kind, f.observed.at(-1).headers.cookie], [kind, undefined])
  }
})

test('a private header spelled with underscores is refused from a browser and from the trusted hop', async t => {
  const f = await fixture(t)
  const spellings = { X_Liwan_Proxy_Token: token, 'X-Liwan_Proxy-Token': token, X_Liwan_Client_Ip: '192.0.2.5', x_liwan_client_host: binding.host, x_liwan_tenant_revision: '4', 'x_liwan-release-pool': 'blue', x_liwan_csrf: 'c', x_liwan_ui_locale: 'ar', x_liwan_expected_user_id: '7', x_liwan_anything: '1' }
  for (const [name, value] of Object.entries(spellings)) {
    for (const [path, headers] of [['/projects', {}], [odooImagePaths[0], {}], ['/api/v1/me', internal], ['/projects', internal]]) {
      assert.equal((await call(f.url, path, { ...headers, [name]: value })).status, 403, `${name} ${path}`)
    }
  }
  assert.equal(f.observed.length, 0)
  assert.deepEqual(leaseFiles(f), [])
})

// Every spelling of a guarded name but the exact `__Host-` one. `\u00a0` leaves as one latin1 byte, `\u00c2\u00a0` as its two UTF-8 bytes.
const lookalikes = name => [`${name} `, `${name}\t`, `${name}\u00a0`, `${name}\u00c2\u00a0`, `\u00a0${name}`, `"${name}"`,
  `__Host-${name} `, `__Host-${name}\t`, `\u00a0__Host-${name}`, `\u00c2\u00a0__Host-${name}`, `"__Host-${name}"`]
const plantedPairs = [...lookalikes('session_id').map(name => `${name}=planted`), 'session_id', '__Host-session_id',
  ...lookalikes('liwan_device').map(name => `${name}=planted-device-token-0123456789`), 'liwan_device', '__Host-liwan_device']
test('a look-alike spelling of the session or device cookie reaches neither dedicated hop and never counts as a second session', async t => {
  const f = await fixture(t)
  const seen = async (path, headers) => { assert.equal((await call(f.url, path, headers)).status, 200, `${path} ${JSON.stringify(headers.cookie)}`); return f.observed.at(-1).headers.cookie }
  const exact = `__Host-session_id=raw; __Host-${synthetic}`
  for (const pair of [...plantedPairs, 'session_id=planted', 'liwan_device=planted-device-token-0123456789']) {
    const label = JSON.stringify(pair)
    assert.equal(await seen('/projects', { cookie: `${pair}; locale=ar` }), 'locale=ar', label)
    assert.equal(await seen(odooImagePaths[0], { cookie: pair }), undefined, label)
    for (const cookie of [`${pair}; ${exact}`, `${exact}; ${pair}`]) {
      assert.equal(await seen('/projects', { cookie }), `session_id=raw; ${synthetic}`, label)
      assert.equal(await seen(odooImagePaths[0], { cookie }), `session_id=raw; ${synthetic}`, label)
    }
  }
  // The trusted hop's cookies are not renamed, but only the exact names go on to Odoo.
  for (const pair of plantedPairs) {
    const label = JSON.stringify(pair)
    assert.equal(await seen('/api/v1/me', { ...internal, cookie: pair }), undefined, label)
    for (const cookie of [`${pair}; session_id=raw; ${synthetic}`, `session_id=raw; ${synthetic}; ${pair}`]) assert.equal(await seen('/api/v1/me', { ...internal, cookie }), `session_id=raw; ${synthetic}`, label)
  }
})

test('Odoo gets the session and device pairs alone, so a quoted value around them cannot hide the session', async t => {
  const f = await fixture(t)
  // werkzeug reads `a="x; session_id=raw; b="` as one cookie `a`: a sibling domain could plant that pair of halves and sign the user out.
  for (const [open, close] of [['a="x', 'b="'], ['a="x', 'b=y"'], ['preference=x', 'liwan-locale=ar']]) {
    await call(f.url, odooImagePaths[0], { cookie: `${open}; __Host-session_id=raw; ${close}` })
    assert.equal(f.observed.at(-1).headers.cookie, 'session_id=raw')
    await call(f.url, '/api/v1/me', { ...internal, cookie: `${open}; ${synthetic}; session_id=raw; ${close}` })
    assert.deepEqual([f.observed.at(-1).kind, f.observed.at(-1).headers.cookie], ['odoo', `session_id=raw; ${synthetic}`])
    await call(f.url, '/api/v1/me', { ...internal, cookie: `${open}; ${close}` })
    assert.equal(f.observed.at(-1).headers.cookie, undefined)
    // The Nuxt hop keeps the browser's other cookies: the app reads its language and CSRF ones there.
    await call(f.url, '/projects', { cookie: `${open}; __Host-session_id=raw; ${close}` })
    assert.deepEqual([f.observed.at(-1).kind, f.observed.at(-1).headers.cookie], ['web', `${open}; session_id=raw; ${close}`])
  }
  // The bus upgrade takes the same rebuilt header.
  assert.match(await upgradeAttempt(f.url, { headers: ['Cookie: a="x; __Host-session_id=raw-ws; b="'] }), /^HTTP\/1\.1 101 /)
  assert.deepEqual([f.observed.at(-1).kind, f.observed.at(-1).headers.cookie], ['ws', 'session_id=raw-ws'])
  // A malformed or repeated device pair names no device; the session beside it stays.
  for (const devices of ['liwan_device="planted', 'liwan_device=short', `${synthetic}; ${synthetic}`]) {
    await call(f.url, '/api/v1/me', { ...internal, cookie: `${devices}; session_id=raw` })
    assert.equal(f.observed.at(-1).headers.cookie, 'session_id=raw', devices)
  }
})

test('dedicated edge takes the UI language header only from the trusted hop, as ar or en', async t => {
  const f = await fixture(t)
  for (const value of ['ar', 'en']) {
    assert.equal((await call(f.url, '/api/v1/me', { ...internal, 'x-liwan-ui-locale': value })).status, 200)
    assert.equal(f.observed.at(-1).headers['x-liwan-ui-locale'], value)
  }
  for (const value of ['fr', 'ar_001', '']) assert.equal((await call(f.url, '/api/v1/me', { ...internal, 'x-liwan-ui-locale': value })).status, 403)
  assert.equal((await call(f.url, '/api/v1/me', { 'x-liwan-ui-locale': 'ar' })).status, 403)
})

test('dedicated edge passes the expected user and company ids as plain bounded integers and reaches Odoo only on /api/v1/', async t => {
  const f = await fixture(t)
  const expected = { 'x-liwan-expected-user-id': '7', 'x-liwan-expected-company-id': '9007199254740991' }
  assert.equal((await call(f.url, '/api/finance/fiscal-setup', expected)).status, 200)
  for (const [name, value] of Object.entries(expected)) assert.equal(f.observed.at(-1).headers[name], value)
  assert.equal((await call(f.url, '/api/v1/finance/fiscal-setup', { ...internal, ...expected })).body, 'odoo')
  for (const [name, value] of Object.entries(expected)) assert.equal(f.observed.at(-1).headers[name], value)
  assert.equal((await call(f.url, '/web/session/destroy', { ...internal, ...expected }, '{}')).body, 'odoo')
  for (const name of Object.keys(expected)) assert.equal(f.observed.at(-1).headers[name], undefined)
  for (const name of Object.keys(expected)) {
    for (const value of ['', '0', '-1', '01', '1.5', '1e3', '+1', '9007199254740992', '12345678901234567', '1, 2']) {
      assert.equal((await call(f.url, '/api/v1/finance/fiscal-setup', { ...internal, [name]: value })).status, 403)
      assert.equal((await call(f.url, '/api/finance/fiscal-setup', { [name]: value })).status, 403)
    }
  }
  assert.equal((await call(f.url, '/api/finance/fiscal-setup', { 'x-liwan-expected-tenant-id': '1' })).status, 403)
})

test('dedicated Nuxt hop preserves browser CSRF while private and Odoo headers stay isolated', async t => {
  const f = await fixture(t)
  const csrf = 'synthetic-browser-csrf-value'
  const headers = { cookie: `__Host-session_id=raw; __Host-liwan_csrf=${csrf}`, 'x-liwan-csrf': csrf }
  assert.equal((await call(f.url, '/api/commercial/subscription', headers, '{}')).status, 200)
  const forwarded = f.observed.at(-1)
  assert.equal(forwarded.kind, 'web')
  assert.equal(forwarded.headers['x-liwan-csrf'], csrf)
  assert.equal(forwarded.headers.cookie, `session_id=raw; __Host-liwan_csrf=${csrf}`)
  assert.equal((await call(f.url, '/api/v1/me', headers)).status, 200)
  assert.equal(f.observed.at(-1).kind, 'web')
  assert.equal(f.observed.at(-1).headers['x-liwan-csrf'], csrf)
  assert.equal((await call(f.url, '/api/v1/me', { ...headers, ...internal })).status, 200)
  assert.equal(f.observed.at(-1).kind, 'odoo')
  assert.equal(f.observed.at(-1).headers['x-liwan-csrf'], undefined)
  assert.equal((await call(f.url, '/', { ...headers, 'x-liwan-release-pool': 'green' })).status, 403)
})

test('other Host, browser selectors and private release headers cannot choose a pool or DB', async t => {
  const f = await fixture(t)
  for (const [path, headers] of [['/', { host: 'other.test' }], ['/?db=foreign', {}], ['/', { 'x-liwan-release-pool': 'blue' }]]) {
    assert.equal((await call(f.url, path, headers)).status, 403)
  }
  assert.equal(f.observed.length, 0)
})

test('client forwarding headers are served and never reach upstream', async t => {
  const f = await fixture(t)
  const forwarding = { 'x-forwarded-for': '192.0.2.99', 'x-forwarded-host': 'other.test', 'x-forwarded-proto': 'http', forwarded: 'for=192.0.2.99' }
  assert.equal((await call(f.url, '/', forwarding)).status, 200)
  assert.equal(f.observed.length, 1)
  for (const name of Object.keys(forwarding)) assert.notEqual(f.observed.at(-1).headers[name], forwarding[name])
})

test('token and identity revision guard internal pin and auth DB parameter', async t => {
  const f = await fixture(t)
  const body = JSON.stringify({ jsonrpc: '2.0', params: { db: binding.database, login: 'synthetic', password: 'synthetic-test-only' } })
  assert.equal((await call(f.url, '/web/session/authenticate', { 'content-type': 'application/json' }, body)).status, 403)
  assert.equal((await call(f.url, '/web/session/authenticate', { ...internal, 'content-type': 'application/json' }, body)).status, 200)
  assert.equal((await call(f.url, '/web/session/authenticate', { ...internal, 'content-type': 'application/json' }, body.replace(binding.database, 'foreign'))).status, 403)
  assert.equal((await call(f.url, '/', { ...internal, 'x-liwan-tenant-revision': '3' })).status, 403)
  assert.equal((await call(f.url, '/', { ...internal, 'x-liwan-release-pool': 'green', 'x-liwan-release-revision': '1', 'x-liwan-release-fence': '1' })).status, 403)
  assert.equal((await call(f.url, '/', { ...internal, 'x-liwan-release-pool': 'blue', 'x-liwan-release-revision': '2', 'x-liwan-release-fence': '8' })).status, 200)
})

const rawUpgrade = (url, host) => new Promise((resolve, reject) => {
  const target = new URL(url); const socket = net.connect(Number(target.port), target.hostname); let raw = ''
  socket.on('connect', () => socket.write(`GET /websocket HTTP/1.1\r\nHost: ${host}\r\nOrigin: https://${binding.host}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n`))
  socket.on('data', b => { raw += b }); socket.on('error', reject); socket.on('close', () => resolve(raw))
})
test('maintenance answers exactly like a wrong host', async t => {
  const f = await fixture(t)
  const seen = async host => { const r = await call(f.url, '/api/v1/me', { host }); const { date, ...headers } = r.headers; return { status: r.status, body: r.body, headers } }
  const wrong = await seen('other.test')
  assert.equal(wrong.status, 403)
  assert.equal(wrong.body, 'dedicated_boundary_rejected')
  writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}')
  assert.deepEqual(await seen(binding.host), wrong)
  // WebSocket upgrade: the same raw 403 for a wrong host and for maintenance.
  const wrongUpgrade = await rawUpgrade(f.url, 'other.test')
  assert.match(wrongUpgrade, /^HTTP\/1\.1 403 Forbidden\r\n/)
  assert.equal(await rawUpgrade(f.url, binding.host), wrongUpgrade)
})

test('maintenance denies every exposed path while privileged status observes current route', async t => {
  const f = await fixture(t)
  writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}')
  for (const path of ['/', '/api/v1/me', '/api/v1/tasks/1/attachments/1/download', '/web/session/authenticate', '/websocket', '/base/static/a.js']) assert.equal((await call(f.url, path, { origin: 'https://' + binding.host })).status, 403)
  assert.equal((await call(f.url, '/_liwan/release-status')).status, 403)
  const status = await call(f.url, '/_liwan/release-status', internal)
  assert.equal(status.status, 200)
  assert.deepEqual(JSON.parse(status.body), { routeRevision: 2, fence: 8, poolId: 'blue', releaseId: 'release_one', maintenance: true, leases: [] })
  assert.equal(f.observed.length, 0)
})

test('trusted socket edge client authority is retained for BFF and overwritten downstream', async t => {
  const f = await fixture(t)
  const response = await call(f.url, '/', { 'x-liwan-client-ip': '192.0.2.5', 'x-liwan-client-host': binding.host, 'x-liwan-client-proto': 'https' })
  assert.equal(response.status, 200)
  const headers = f.observed.at(-1).headers
  assert.equal(headers['x-liwan-client-ip'], '192.0.2.5')
  assert.equal(headers['x-liwan-client-host'], binding.host)
  assert.equal(headers['x-liwan-release-pool'], 'blue')
  assert.equal(headers['x-liwan-proxy-token'], token)
  assert.equal((await call(f.url, '/', { 'x-liwan-client-ip': 'bad', 'x-liwan-client-host': binding.host, 'x-liwan-client-proto': 'https' })).status, 403)
})

test('WebSocket upgrade tunnel holds its lease and carries the raw cookie', async t => {
  const f = await fixture(t)
  const target = new URL(f.url)
  await new Promise((resolve, reject) => {
    const req = http.request({ hostname: target.hostname, port: target.port, path: '/websocket', headers: { host: binding.host, origin: 'https://' + binding.host, connection: 'Upgrade', upgrade: 'websocket', cookie: '__Host-session_id=raw-ws' } })
    const timeout = setTimeout(() => { req.destroy(); reject(Error('upgrade tunnel timed out')) }, 3000)
    req.on('error', error => { clearTimeout(timeout); reject(error) })
    req.on('upgrade', (res, socket) => {
      assert.equal(res.statusCode, 101)
      assert.equal(f.observed.at(-1).headers.cookie, 'session_id=raw-ws')
      const leases = readdirSync(join(f.root, 'leases', 'tenant_a')).filter(name => name.endsWith('.json'))
      assert.equal(leases.length, 1)
      socket.on('data', data => { assert.equal(data.toString(), 'echo:ping'); socket.destroy(); clearTimeout(timeout); resolve() })
      socket.write('ping')
    })
    req.on('response', res => reject(Error('upgrade rejected ' + res.statusCode))); req.end()
  })
})

test('startup reads only local binding, token and release files with no vendor network', async t => {
  const f = await fixture(t)
  const tokenPath = join(f.root, 'proxy-token'); writeFileSync(tokenPath, token, { mode: 0o600 })
  const config = loadDedicatedConfig({ LIWAN_DEDICATED_BINDING_PATH: f.bindingPath, LIWAN_RELEASE_ROUTES_DIR: f.root, LIWAN_DEDICATED_PROXY_TOKEN_FILE: tokenPath })
  assert.equal(config.proxyToken, token)
  assert.equal(config.bindingPath, f.bindingPath)
  assert.throws(() => loadDedicatedConfig({ LIWAN_DEDICATED_BINDING_PATH: f.bindingPath, LIWAN_RELEASE_ROUTES_DIR: f.root, LIWAN_DEDICATED_PROXY_TOKEN: 'short' }))
})

test('running HTTP lease remains visible to maintenance status until response completion', async t => {
  const f = await fixture(t)
  const pending = call(f.url, '/slow')
  await f.control.admitted
  writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}')
  const status = JSON.parse((await call(f.url, '/_liwan/release-status', internal)).body)
  assert.deepEqual(status.leases, [{ poolId: 'blue', operation: 'http' }])
  f.control.reply.end('finished-on-old-pool')
  assert.equal((await pending).body, 'finished-on-old-pool')
  await f.ended('/slow')
  assert.deepEqual(JSON.parse((await call(f.url, '/_liwan/release-status', internal)).body).leases, [])
})

test('untrusted socket peer cannot supply client authority and symlink binding fails startup', async t => {
  const f = await fixture(t, { trustedEdgeAddresses: ['192.0.2.1'] })
  assert.equal((await call(f.url, '/', { 'x-liwan-client-ip': '192.0.2.5', 'x-liwan-client-host': binding.host, 'x-liwan-client-proto': 'https' })).status, 403)
  const link = join(f.root, 'binding-link.json'); symlinkSync(f.bindingPath, link)
  assert.throws(() => createDedicatedGuard({ bindingPath: link, releaseRoutesDir: f.root, proxyToken: token }))
  assert.equal(f.observed.length, 0)
})


// An asset response releases its lease after it ended, off the event loop: the maintenance status is read once none remains.
async function drained(f) {
  const directory = join(f.root, 'leases', 'tenant_a')
  const deadline = Date.now() + LEASE_DEADLINE
  while (existsSync(directory) && readdirSync(directory).length) {
    assert.ok(Date.now() < deadline, 'a finished response must release its lease')
    await new Promise(resolve => setImmediate(resolve))
  }
}

test('dedicated retained assets survive pool switch, latest follows active web and maintenance still gates', async t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-dedicated-assets-')))
  const store = join(root, 'assets')
  const source = (name, files) => {
    const path = join(root, name); mkdirSync(path)
    for (const [filename, bytes] of Object.entries(files)) {
      const target = join(path, filename); mkdirSync(join(target, '..'), { recursive: true }); writeFileSync(target, bytes)
    }
    return path
  }
  const publish = (path, release) => {
    const done = spawnSync('python3', ['-B', '-c', 'from deploy.shared.assets import publish_assets; import sys; publish_assets(*sys.argv[1:])', path, store, release], { cwd: fileURLToPath(new URL('../..', import.meta.url)), encoding: 'utf8' })
    assert.equal(done.status, 0, 'actual asset publication failed')
  }
  const meta = '/_nuxt/builds/meta/11111111-1111-4111-8111-111111111111.json'
  publish(source('old', { '_nuxt/Old12345.js': 'old-bytes', [meta.slice(1)]: '{"id":"old-meta"}', '_nuxt/builds/latest.json': '{"id":"old"}' }), 'release_one')
  publish(source('new', { '_nuxt/New12345.js': 'new-bytes', '_nuxt/builds/latest.json': '{"id":"new"}' }), 'release_two')
  const f = await fixture(t, { releaseAssetsDir: store })
  const green = http.createServer((req, res) => res.end(req.url === '/_nuxt/builds/latest.json' ? '{"id":"green-live"}' : 'green'))
  const greenUrl = await listen(green)
  t.after(() => { green.closeAllConnections(); green.close() })
  writeFileSync(join(f.root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { green: { poolId: 'green', releaseId: 'release_two', odooUrl: greenUrl, webUrl: greenUrl, wsUrl: greenUrl } } }))
  writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify({ ...route, routeRevision: 3, fence: 9, poolId: 'green', releaseId: 'release_two' }))
  for (const [path, expected] of [['/_nuxt/Old12345.js', 'old-bytes'], [meta, '{"id":"old-meta"}']]) {
    const result = await call(f.url, path)
    assert.equal(result.status, 200); assert.equal(result.body, expected)
    assert.match(result.headers['cache-control'], /immutable/)
    assert.equal(result.headers['x-liwan-proxy-token'], undefined); assert.equal(result.headers['set-cookie'], undefined)
    const head = await new Promise((resolve, reject) => {
      const url = new URL(f.url)
      const req = http.request({ hostname: url.hostname, port: url.port, path, method: 'HEAD', headers: { host: binding.host } }, res => { let body = ''; res.on('data', bytes => { body += bytes }); res.on('end', () => resolve({ status: res.statusCode, body })) })
      req.on('error', reject); req.end()
    })
    assert.deepEqual(head, { status: 200, body: '' })
  }
  assert.equal((await call(f.url, '/_nuxt/Missing1.js')).status, 404)
  assert.equal((await call(f.url, '/_nuxt/builds/latest.json')).body, '{"id":"green-live"}')
  await drained(f)
  assert.deepEqual(JSON.parse((await call(f.url, '/_liwan/release-status', internal)).body).leases, [])
  writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}')
  assert.equal((await call(f.url, '/_nuxt/Old12345.js')).status, 403)
  assert.equal(f.observed.length, 0)
})

test('dedicated asset store startup is explicit and rejects symlink roots', async t => {
  const f = await fixture(t)
  const store = join(f.root, 'assets'); mkdirSync(store)
  const config = loadDedicatedConfig({ LIWAN_DEDICATED_BINDING_PATH: f.bindingPath, LIWAN_RELEASE_ROUTES_DIR: f.root, LIWAN_DEDICATED_PROXY_TOKEN: token, LIWAN_RELEASE_ASSETS_DIR: store })
  assert.equal(config.releaseAssetsDir, store)
  const alias = join(f.root, 'asset-alias'); symlinkSync(store, alias)
  assert.throws(() => createDedicatedGuard({ bindingPath: f.bindingPath, releaseRoutesDir: f.root, proxyToken: token, releaseAssetsDir: alias }))
})


test('authenticated BFF hop preserves original edge authority while an untrusted public peer cannot spoof it', async t => {
  const f = await fixture(t, { trustedEdgeAddresses: ['::ffff:127.0.0.1'], listenHost: '::' })
  const edge = { 'x-liwan-client-ip': '198.51.100.9', 'x-liwan-client-host': binding.host, 'x-liwan-client-proto': 'https' }
  const bffUrl = f.url.replace('127.0.0.1', '[::1]')
  f.control.bffHop = async (req, res) => {
    try {
      const headers = Object.fromEntries(['x-liwan-proxy-token', 'x-liwan-tenant-revision', 'x-liwan-release-pool', 'x-liwan-release-revision', 'x-liwan-release-fence', 'x-liwan-release-admission', ...Object.keys(edge)].filter(name => req.headers[name] !== undefined).map(name => [name, req.headers[name]]))
      const response = await call(bffUrl, '/api/v1/me', headers)
      res.writeHead(response.status); res.end(response.body)
    } catch { res.writeHead(500); res.end('bff_test_failed') }
  }
  const result = await call(f.url, '/bff-two-hop', edge)
  assert.equal(result.status, 200); assert.equal(result.body, 'odoo')
  const downstream = f.observed.at(-1)
  assert.equal(downstream.kind, 'odoo')
  assert.equal(downstream.headers['x-forwarded-for'], edge['x-liwan-client-ip'])
  assert.equal(downstream.headers['x-forwarded-host'], binding.host)
  assert.equal(downstream.headers['x-forwarded-proto'], 'https')
  assert.equal(downstream.headers['x-liwan-client-ip'], undefined)
  assert.equal(downstream.headers['x-liwan-proxy-token'], undefined)
  const count = f.observed.length
  for (const headers of [edge, { ...edge, 'x-liwan-proxy-token': 'invalid' },
    { ...edge, ...internal, 'x-liwan-tenant-revision': '3' },
    { ...edge, ...internal, 'x-liwan-client-ip': '198.51.100.9, 127.0.0.1' },
    { ...edge, ...internal, 'x-liwan-client-host': 'foreign.test' },
    { ...edge, ...internal, 'x-liwan-client-proto': 'ftp' },
    { ...internal, 'x-liwan-client-ip': edge['x-liwan-client-ip'] }]) {
    assert.equal((await call(bffUrl, '/api/v1/me', headers)).status, 403)
  }
  assert.equal(f.observed.length, count)
  await f.ended('/bff-two-hop')
  assert.deepEqual(JSON.parse((await call(f.url, '/_liwan/release-status', internal)).body).leases, [])
})

// Body credits are four per hop pool: four hung forwards would admit nothing else if a departed caller kept them.
const BODY_CREDITS = 4
const settle = async () => { for (let turn = 0; turn < 50; turn++) await new Promise(resolve => setImmediate(resolve)) }
async function hang(t, f, headers) {
  t.after(() => mock.timers.reset())
  const clients = Array.from({ length: BODY_CREDITS }, () => {
    const client = http.request(new URL('/hang', f.url), { method: 'POST', headers: { host: binding.host, 'content-type': 'application/json', ...headers } })
    client.on('error', () => {})
    client.end('{}')
    return client
  })
  while (f.control.hung.length < BODY_CREDITS) await new Promise(resolve => setImmediate(resolve))
  return clients
}

test('a departed external caller cannot pin body credits behind a hung target', async t => {
  const f = await fixture(t)
  for (const client of await hang(t, f, {})) client.destroy()
  const next = await call(f.url, '/', {}, '{}')
  assert.equal(next.status, 200)
  await settle()
  assert.equal(f.control.closed, BODY_CREDITS)
})

test('a departed internal caller keeps its credit for one deadline, then the hung target is cancelled', async t => {
  const f = await fixture(t)
  mock.timers.enable({ apis: ['setTimeout'] })
  for (const client of await hang(t, f, internal)) client.destroy()
  await settle()
  assert.equal(f.control.closed, 0)
  mock.timers.tick(15_000)
  mock.timers.reset()
  await settle()
  assert.equal(f.control.closed, BODY_CREDITS)
  assert.equal((await call(f.url, '/', internal, '{}')).status, 200)
})

test('a write whose caller stays connected is not cancelled', async t => {
  const f = await fixture(t)
  const clients = await hang(t, f, {})
  await settle()
  assert.equal(f.control.closed, 0)
  const replies = clients.map(client => new Promise(resolve => client.once('response', reply => { reply.resume(); resolve(reply.statusCode) })))
  for (const res of f.control.hung) res.end('late')
  assert.deepEqual(await Promise.all(replies), Array(BODY_CREDITS).fill(200))
})

test('dedicated edge applies document security headers to Nuxt replies and omits them on Odoo replies', async t => {
  const f = await fixture(t)
  const page = await call(f.url, '/projects')
  assert.equal(page.status, 200)
  for (const [name, value] of Object.entries(DOCUMENT_SECURITY_HEADERS)) {
    if (DEFAULT_ONLY_HEADERS.has(name)) continue
    assert.equal(page.headers[name], value, name)
  }
  assert.equal(page.headers['referrer-policy'], 'strict-origin-when-cross-origin')

  // A stricter referrer policy set by the app survives; fixed headers always override weaker upstream values.
  const tokenPage = await call(f.url, '/pay/token')
  assert.equal(tokenPage.headers['referrer-policy'], 'no-referrer')
  const weak = await call(f.url, '/weak-headers')
  assert.equal(weak.headers['x-frame-options'], 'DENY')
  assert.equal(weak.headers['content-security-policy'], DOCUMENT_SECURITY_HEADERS['content-security-policy'])

  // An untrusted client `x-forwarded-proto: http` header is dropped and never strips HSTS.
  const spoofedProto = await call(f.url, '/projects', { 'x-forwarded-proto': 'http' })
  assert.equal(spoofedProto.status, 200)
  assert.equal(spoofedProto.headers['strict-transport-security'], DOCUMENT_SECURITY_HEADERS['strict-transport-security'])

  // A plain HTTP hop from a trusted edge omits HSTS while keeping the other document security headers.
  const httpPage = await call(f.url, '/projects', {
    'x-liwan-client-ip': '192.0.2.5', 'x-liwan-client-host': binding.host, 'x-liwan-client-proto': 'http',
  })
  assert.equal(httpPage.status, 200)
  assert.equal(httpPage.headers['strict-transport-security'], undefined)
  assert.equal(httpPage.headers['content-security-policy'], DOCUMENT_SECURITY_HEADERS['content-security-policy'])
  assert.equal(httpPage.headers['x-content-type-options'], 'nosniff')
  assert.equal(httpPage.headers['x-frame-options'], 'DENY')

  // Odoo answers (legacy paths, reports, internal API hops) never carry the document headers.
  for (const [path, headers] of [[odooImagePaths[0], {}], [odooImagePaths[1], {}], ['/api/v1/me', internal]]) {
    const odooReply = await call(f.url, path, headers)
    assert.equal(odooReply.status, 200)
    for (const name of Object.keys(DOCUMENT_SECURITY_HEADERS)) {
      assert.equal(odooReply.headers[name], undefined, `${path}: ${name}`)
    }
  }
})

test('dedicated edge keeps commercial CSP origins off in non_saas mode and matches shared guard in saas mode', async t => {
  const nonSaas = await fixture(t, { binding: { commercialMode: 'non_saas' } })
  for (const path of ['/find-workspace', '/subscription/pay/order-123']) {
    const res = await call(nonSaas.url, path)
    assert.equal(res.status, 200)
    assert.equal(res.headers['content-security-policy'], DOCUMENT_SECURITY_HEADERS['content-security-policy'], path)
  }

  const card = await call(nonSaas.url, '/pay/statement/3/card')
  assert.equal(card.headers['content-security-policy'], applyDocumentHeaders({}, '/pay/statement/3/card')['content-security-policy'])

  const saas = await fixture(t, { binding: { commercialMode: 'saas' } })
  for (const path of ['/find-workspace', '/subscription/pay/order-123', '/pay/statement/3/card']) {
    const res = await call(saas.url, path)
    assert.equal(res.status, 200)
    assert.equal(res.headers['content-security-policy'], applyDocumentHeaders({}, path)['content-security-policy'], path)
  }
})

// Every Odoo prefix outside the explicit list answers the shared edge's refusal (403, plain text, nothing reaches a hop).
const closedOdooPaths = ['/web/login', '/web/dataset/call_kw', '/web/database/manager', '/web/static/src/a.js', '/web/image/res.company/1/logo', '/web/image/res.company/1/logo/32x32', '/web/binary/company_logo',
  '/odoo', '/odoo/action', '/json/2/res.partner/search', '/jsonrpc', '/xmlrpc/2/common', '/report/pdf/x', '/bus/poll', '/mail/x', '/discuss/x', '/website/translations', '/base_setup/x',
  '/web//session/authenticate', '/web/session/authenticate/', '/web/session/authenticate.', '/web/session/%61uthenticate', '/web/./session/authenticate', '/web/%2e%2e/web/login', '/web/session/../login']
test('dedicated edge refuses every Odoo prefix outside the explicit list, on any method and from any hop', async t => {
  const f = await fixture(t)
  for (const path of closedOdooPaths) {
    for (const headers of [{}, internal]) {
      const get = await call(f.url, path, headers)
      assert.equal(get.status, 403, path); assert.equal(get.body, 'dedicated_boundary_rejected', path)
      assert.equal((await call(f.url, path, { ...headers, 'content-type': 'application/json' }, '{}')).status, 403, path)
    }
  }
  assert.equal(f.observed.length, 0)
  // The shared edge keeps /doc and the static folders with Nuxt, which owns no such route; neither edge reaches Odoo with them.
  for (const path of ['/doc/x', '/base/static/a.js', '/a/static/b.js']) { await call(f.url, path); assert.equal(f.observed.at(-1).kind, 'web', path) }
})

test('dedicated edge never reaches Odoo with a mixed-case, trailing-dot or query-string alias of a closed route', async t => {
  const f = await fixture(t)
  for (const path of ['/WEB/session/authenticate', '/Web/login', '/web%2fsession/authenticate', '/web/session/destroy/x', '/websocket.', '/websockets', '/api/v1', '/API/v1/me']) {
    await call(f.url, path, internal, '{}')
    assert.notEqual(f.observed.at(-1)?.kind, 'odoo', path)
  }
  const count = f.observed.length
  for (const path of ['/web/login?x=/web/session/authenticate', '/web/dataset?db=x', '/web/session/authenticate?db=liwan_scratch_dedicated']) {
    assert.equal((await call(f.url, path, internal, '{}')).status, 403, path)
  }
  assert.equal(f.observed.length, count)
})

test('dedicated edge malformed company image and logo requests are refused as on the shared edge', async t => {
  const f = await fixture(t)
  for (const path of ['/web/image/res.company/1/logo/32x32', '/web/image/res.company/1/logo/32x32?v=short', '/web/image/res.company/0/logo/32x32?v=0123456789ab',
    '/web/image/hr.employee/3/avatar_128?v=0123456789ab', '/web/binary/company_logo?company=1', '/web/binary/company_logo?company=x&v=0123456789ab']) {
    assert.equal((await call(f.url, path)).status, 403, path)
  }
  for (const path of odooImagePaths) assert.equal((await call(f.url, path, {}, '{}')).status, 403, `POST ${path}`)
  assert.equal(f.observed.length, 0)
})

// `call` cannot set a method or a raw framing, so these requests go out as raw bytes.
const rawRequest = (url, head, body = '') => new Promise((resolve, reject) => {
  const target = new URL(url); const socket = net.connect(Number(target.port), target.hostname); let raw = ''
  socket.on('connect', () => socket.write(`${head}\r\nHost: ${binding.host}\r\nConnection: close\r\n\r\n${body}`))
  socket.on('data', b => { raw += b }); socket.on('error', reject); socket.on('close', () => resolve(raw))
})
const tokenLines = Object.entries(internal).map(([name, value]) => `${name}: ${value}`).join('\r\n')
test('dedicated edge refuses a GET or HEAD that carries a body, whatever the path or hop', async t => {
  const f = await fixture(t)
  const json = '{"jsonrpc":"2.0","params":{"db":"liwan_scratch_dedicated","login":"synthetic","password":"synthetic-test-only"}}'
  for (const method of ['GET', 'HEAD']) {
    for (const path of ['/web/session/authenticate', '/web/session/destroy', '/api/v1/me', '/projects', '/']) {
      for (const hop of ['', tokenLines + '\r\n']) {
        const framing = [`Content-Length: ${json.length}`, 'Transfer-Encoding: chunked', 'Content-Length: 1\r\nTransfer-Encoding: chunked']
        for (const lines of framing) {
          const body = lines.includes('chunked') ? '0\r\n\r\n' : json
          const reply = await rawRequest(f.url, `${method} ${path} HTTP/1.1\r\n${hop}Content-Type: application/json\r\n${lines}`, body)
          assert.match(reply, /^HTTP\/1\.1 (?:403|400) /, `${method} ${path} ${lines}`)
        }
      }
    }
  }
  assert.equal(f.observed.length, 0)
  // The refusal is the guard's own plain-text 403, the same shape as its other boundary refusals.
  const refused = await rawRequest(f.url, `GET /api/v1/inbox/hooks/tiktok HTTP/1.1\r\nContent-Length: ${json.length}`, json)
  assert.match(refused, /^HTTP\/1\.1 403 /)
  assert.match(refused, /\r\nconnection: close\r\n/i)
  assert.match(refused, /\r\n\r\n(?:[0-9a-f]+\r\n)?dedicated_boundary_rejected/)
  // An empty length is no body.
  assert.match(await rawRequest(f.url, 'GET /projects HTTP/1.1\r\nContent-Length: 0'), /^HTTP\/1\.1 200 /)
  assert.equal(f.observed.at(-1).kind, 'web')
})

test('dedicated edge session routes accept POST on the trusted hop only', async t => {
  const f = await fixture(t)
  const body = JSON.stringify({ jsonrpc: '2.0', params: { db: binding.database, login: 'synthetic', password: 'synthetic-test-only' } })
  for (const path of ['/web/session/authenticate', '/web/session/destroy']) {
    for (const method of ['GET', 'HEAD', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']) {
      const reply = await rawRequest(f.url, `${method} ${path} HTTP/1.1\r\n${tokenLines}`)
      assert.match(reply, /^HTTP\/1\.1 403 /, `${method} ${path}`)
    }
    assert.equal((await call(f.url, path, { 'content-type': 'application/json' }, body)).status, 403, `browser ${path}`)
    assert.equal((await call(f.url, path, { ...internal, 'x-liwan-tenant-revision': '3', 'content-type': 'application/json' }, body)).status, 403, `stale ${path}`)
  }
  assert.equal(f.observed.length, 0)
  for (const [path, payload] of [['/web/session/authenticate', body], ['/web/session/destroy', '{}']]) {
    assert.equal((await call(f.url, path, { ...internal, 'content-type': 'application/json' }, payload)).status, 200)
    assert.equal(f.observed.at(-1).kind, 'odoo')
  }
})

// A real upgrade attempt, as raw bytes: the first bytes of the answer (a 101 keeps the socket open, so it is not awaited to its end).
const upgradeAttempt = (url, { method = 'GET', path = '/websocket', headers = [], body = '', connection = 'Connection: Upgrade', origin = `Origin: https://${binding.host}` } = {}) => new Promise((resolve, reject) => {
  const target = new URL(url); const socket = net.connect(Number(target.port), target.hostname)
  const timer = setTimeout(() => { socket.destroy(); reject(Error('no answer to the upgrade attempt')) }, 3000)
  const settle = raw => { clearTimeout(timer); socket.destroy(); resolve(raw) }
  socket.once('data', bytes => settle(bytes.toString()))
  socket.once('error', reject); socket.once('close', () => settle(''))
  socket.on('connect', () => socket.write(`${method} ${path} HTTP/1.1\r\nHost: ${binding.host}\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==${[connection, origin, ...headers].filter(Boolean).map(line => '\r\n' + line).join('')}\r\n\r\n${body}`))
})
const session = '__Host-session_id=raw-ws'
test('dedicated edge bus socket is a signed-in browser GET upgrade of exactly /websocket', async t => {
  const f = await fixture(t)
  assert.match(await upgradeAttempt(f.url, { headers: ['Cookie: ' + session] }), /^HTTP\/1\.1 101 /)
  assert.equal(f.observed.at(-1).kind, 'ws')
  const count = f.observed.length
  // Not exactly /websocket: refused even as a real upgrade, so a startsWith match would show up as an Odoo hit.
  for (const path of ['/websocketx', '/websocket/', '/websocket/x', '/websocket.']) assert.match(await upgradeAttempt(f.url, { path, headers: ['Cookie: ' + session] }), /^HTTP\/1\.1 403 /, path)
  // A body on the upgrade, whatever the method, never reaches Odoo.
  for (const method of ['POST', 'PUT']) assert.match(await upgradeAttempt(f.url, { method, headers: ['Cookie: ' + session, 'Content-Length: 5'], body: 'HELLO' }), /^HTTP\/1\.1 403 /, method)
  assert.match(await upgradeAttempt(f.url, { headers: ['Cookie: ' + session, 'Content-Length: 5'], body: 'HELLO' }), /^HTTP\/1\.1 403 /)
  // No anonymous socket: no cookie, an empty, a planted unprefixed or a doubled session.
  for (const cookie of [undefined, '__Host-session_id=', 'session_id=planted', `${session}; __Host-session_id=second`]) {
    assert.match(await upgradeAttempt(f.url, { headers: cookie === undefined ? [] : ['Cookie: ' + cookie] }), /^HTTP\/1\.1 403 /, String(cookie))
  }
  assert.equal(f.observed.length, count)
  // A plain request to /websocket is refused with the edge's 403, never forwarded to Odoo.
  const plain = await call(f.url, '/websocket', { origin: 'https://' + binding.host, cookie: session })
  assert.equal(plain.status, 403); assert.equal(plain.body, 'dedicated_boundary_rejected')
  assert.equal((await call(f.url, '/websocket', { ...internal, cookie: 'session_id=raw' })).status, 403)
  assert.equal(f.observed.length, count)
  // The trusted hop is held to the same rules: an Origin and a session cookie (under Odoo's own name), then it upgrades.
  const hop = Object.entries(internal).map(([name, value]) => `${name}: ${value}`)
  for (const [name, options] of [['no cookie', { headers: hop }], ['no origin', { headers: [...hop, 'Cookie: session_id=raw'], origin: null }], ['foreign origin', { headers: [...hop, 'Cookie: session_id=raw'], origin: 'Origin: https://foreign.test' }], ['two sessions', { headers: [...hop, 'Cookie: session_id=a; session_id=b'] }]]) {
    assert.match(await upgradeAttempt(f.url, options), /^HTTP\/1\.1 403 /, name)
  }
  assert.equal(f.observed.length, count)
  assert.match(await upgradeAttempt(f.url, { headers: [...hop, 'Cookie: session_id=raw'] }), /^HTTP\/1\.1 101 /)
  assert.equal(f.observed.at(-1).headers.cookie, 'session_id=raw')
})

// Node hands a request to the upgrade handler only with `Connection: upgrade`; any other request to the bus is plain HTTP and must never be forwarded.
test('dedicated edge refuses a plain request to /websocket that only names the Upgrade header', async t => {
  const f = await fixture(t)
  const hop = Object.entries(internal).map(([name, value]) => `${name}: ${value}`)
  for (const connection of ['Connection: keep-alive', 'Connection: close', null]) {
    for (const [who, headers] of [['browser', ['Cookie: ' + session]], ['trusted hop', [...hop, 'Cookie: session_id=raw']], ['trusted hop without cookie', hop]]) {
      const reply = await upgradeAttempt(f.url, { connection, headers })
      assert.match(reply, /^HTTP\/1\.1 403 /, `${who} ${connection}`); assert.match(reply, /dedicated_boundary_rejected/, `${who} ${connection}`)
    }
  }
  assert.equal(f.observed.length, 0)
  await new Promise(resolve => setTimeout(resolve, 50))
  assert.deepEqual(readdirSync(join(f.root, 'leases', 'tenant_a')).filter(name => name.endsWith('.json')), [])
})

// The integration namespace on the dedicated edge (as on the shared one, deploy/shared/guard.test.mjs): a well-formed target keeps a bearer
// key and no cookie, the Odoo hop gets the visitor address, and a lookalike of the prefix is refused before a lease is taken.
test('the integration namespace keeps a bearer key and no cookie on both hops, and the Odoo hop gets the visitor address', async t => {
  const f = await fixture(t)
  const key = 'Bearer lwk_0123456789abcdefABCDEF-._~+/='
  const edge = { 'x-liwan-client-ip': '198.51.100.9', 'x-liwan-client-host': binding.host, 'x-liwan-client-proto': 'https' }
  const cookie = '__Host-session_id=existing-raw-cookie; __Host-liwan_device=synthetic-device-token-0123456789'
  const browser = await call(f.url, '/api/v1/integration/crm/leads?x=%2F', { ...edge, authorization: key, cookie, origin: 'https://site.example' })
  assert.equal(browser.body, 'web')
  let seen = f.observed.at(-1)
  assert.equal(seen.headers.authorization, key); assert.equal(seen.headers.cookie, undefined); assert.equal(seen.headers.origin, 'https://site.example')
  assert.equal(seen.headers['x-liwan-client-ip'], '198.51.100.9')
  const odoo = await call(f.url, '/api/v1/integration/crm/leads', { ...internal, ...edge, authorization: key, cookie: 'session_id=stale' })
  assert.equal(odoo.body, 'odoo')
  seen = f.observed.at(-1)
  assert.equal(seen.headers.authorization, key); assert.equal(seen.headers.cookie, undefined)
  assert.equal(seen.headers['x-liwan-client-ip'], '198.51.100.9')
  assert.equal(seen.headers['x-liwan-proxy-token'], undefined)
  // Another API path on the Odoo hop gets no visitor address.
  await call(f.url, '/api/v1/me', { ...internal, ...edge })
  assert.equal(f.observed.at(-1).headers['x-liwan-client-ip'], undefined)
  // A malformed key or a repeated header is dropped, never forwarded.
  for (const authorization of ['Bearer short', 'Basic lwk_0123456789abcdef', `${key}, ${key}`]) {
    await call(f.url, '/api/v1/integration/crm/leads', { ...internal, authorization })
    assert.equal(f.observed.at(-1).headers.authorization, undefined, authorization)
  }
  const count = f.observed.length
  for (const target of ['/api/v1/integration/%2e%2e/x', '/api/v1/integration/x%00', '/api/v1/integration%2Fx', '/api/v1/%69ntegration/x', '/API/V1/INTEGRATION/x', '/api/v1/Integration/x', '/api/v1/integration/', '/api/v1/integration//x', '/api/v1/integration/.']) {
    assert.equal((await call(f.url, target, { ...internal, authorization: key })).status, 403, target)
  }
  assert.equal(f.observed.length, count)
})

test('a bearer credential is stripped on every dedicated route but the integration namespace and the AI usage report', async t => {
  const f = await fixture(t)
  const key = 'Bearer lwk_0123456789abcdefABCDEF-._~+/='
  const recorder = `Bearer ${'a1'.repeat(20)}`
  for (const path of ['/api/v1/me', '/api/v1/integrations/x', '/api/v1/integration', '/dashboard', '/web/image/hr.employee/3/avatar_128']) {
    for (const headers of [{}, internal]) {
      await call(f.url, path, { ...headers, authorization: key })
      assert.equal(f.observed.at(-1).headers.authorization, undefined, path)
    }
  }
  // The AI usage report keeps its derived bearer on the trusted hop to Odoo, exactly as on the shared edge, and nowhere else.
  const json = { 'content-type': 'application/json' }
  const report = await call(f.url, '/api/v1/ai/usage/service', { ...internal, ...json, authorization: recorder }, '{}')
  assert.equal(report.body, 'odoo')
  assert.equal(f.observed.at(-1).headers.authorization, recorder)
  for (const [headers, path, authorization] of [[{}, '/api/v1/ai/usage/service', recorder], [internal, '/api/v1/ai/usage/service?x=1', recorder], [internal, '/api/v1/ai/usage/service', 'Bearer x'], [internal, '/api/v1/ai/usage/service', key]]) {
    await call(f.url, path, { ...headers, ...json, authorization }, '{}')
    assert.equal(f.observed.at(-1).headers.authorization, undefined, `${path} ${authorization}`)
  }
  // The namespace keeps its own key (asserted in full by the test above).
  await call(f.url, '/api/v1/integration/crm/leads', { ...internal, authorization: key })
  assert.equal(f.observed.at(-1).headers.authorization, key)
})
