import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, truncateSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createGuard, prospectPlan, readRegistries, requestPlan, sessionCodec } from './guard.mjs'

// Demo workspaces (`demo-<12 hex>.<domain>`): a third registry file, read for demo hosts only, that can never affect a paying tenant.
const IDLE = 8 * 60 * 60
const DAY = 86400
const EXPIRED_URL = 'https://site.example.test/demo-expired?from=workspace'
const token = 'synthetic-proxy-marker-'.repeat(3)
const keys = { test: 'synthetic-signing-marker-'.repeat(3) }
const codec = sessionCodec(keys, 'test')
const internal = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
const PROSPECT = 'app.example.test'
const address = { 'x-liwan-client-ip': '192.0.2.9' }
const json = { 'content-type': 'application/json' }

const tenant = { host: 'acme.example.test', tenantId: 'tenant_acme', database: 'acme_db', filestore: 'acme_db', enabled: true, registryRevision: 1 }
const hexOf = n => String(n).padStart(12, 'a')
const demo = (n = 1, over = {}) => ({ host: `demo-${hexOf(n)}.example.test`, tenantId: `demo_${hexOf(n)}`, database: `liwan_demo_${hexOf(n)}`, filestore: `liwan_demo_${hexOf(n)}`, enabled: true, registryRevision: 1, ...over })
const restoreHex = '1'.repeat(32)
const restore = (over = {}) => ({ host: `r${restoreHex}.restore.example.test`, tenantId: `r${restoreHex}`, database: 'liwan_scratch_one', filestore: 'liwan_scratch_one', enabled: true, registryRevision: 1, ...over })
const published = (...targets) => ({ schemaVersion: 1, snapshotRevision: targets.length, targets })
const write = (path, content) => writeFileSync(path, typeof content === 'string' ? content : JSON.stringify(content))

/** The three registry files of one stack; an undefined one is absent. */
function stack({ main = published(tenant), demos, restores } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-demo-'))
  for (const name of ['demo', 'restore']) mkdirSync(join(root, name))
  const paths = { registryPath: join(root, 'registry.json'), restoreRegistryPath: join(root, 'restore', 'registry.json'), demoRegistryPath: join(root, 'demo', 'registry.json') }
  write(paths.registryPath, main)
  if (demos !== undefined) write(paths.demoRegistryPath, demos)
  if (restores !== undefined) write(paths.restoreRegistryPath, restores)
  return paths
}
const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
const call = (url, path, headers, body, method = body === undefined ? 'GET' : 'POST') => new Promise((resolve, reject) => {
  const request = http.request(new URL(path, url), { method, headers: body === undefined ? headers : { ...headers, 'content-length': Buffer.byteLength(body) } }, res => { let text = ''; res.on('data', chunk => { text += chunk }); res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text })) })
  request.setTimeout(2000, () => request.destroy(Error('test_timeout'))); request.on('error', reject); request.end(body)
})
/** A running guard over `paths` with one echo server per upstream; `seen` records who answered and with which Host. */
async function serve(t, paths, { setCookie, ...options } = {}) {
  const seen = []
  const upstream = name => {
    const server = http.createServer((req, res) => {
      seen.push({ name, host: req.headers.host, url: req.url, headers: req.headers })
      if (setCookie) res.setHeader('set-cookie', setCookie(name, req))
      req.resume(); req.on('end', () => res.end(name))
    })
    server.on('upgrade', (req, socket) => {
      seen.push({ name, host: req.headers.host, url: req.url, headers: req.headers })
      socket.on('error', () => {}); socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
      socket.on('data', chunk => socket.write(chunk))
    })
    return server
  }
  const servers = ['odoo', 'web', 'restore-odoo'].map(upstream)
  const [odooUrl, webUrl, restoreOdooUrl] = await Promise.all(servers.map(listen))
  const guard = createGuard({ ...paths, proxyToken: token, prospectHost: PROSPECT, keys, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, restoreOdooUrl, restoreWsUrl: restoreOdooUrl, ...options })
  const url = await listen(guard)
  t.after(() => { for (const server of [guard, ...servers]) { server.closeAllConnections(); server.close() } })
  return { url, seen }
}
/** Every line the guard writes to its log while the test runs, parsed. */
function auditLog(t) {
  const lines = []
  const error = mock.method(console, 'error', line => lines.push(JSON.parse(line)))
  t.after(() => error.mock.restore())
  return lines
}
const openSocket = (url, host, cookie) => new Promise((resolve, reject) => {
  const request = http.request(new URL('/websocket', url), { headers: { host, cookie, origin: `https://${host}`, connection: 'Upgrade', upgrade: 'websocket' } })
  request.on('upgrade', (_reply, socket) => { socket.on('error', () => {}); resolve(socket) })
  request.on('response', reply => { reply.resume(); resolve(reply.statusCode) })
  request.on('error', reject); request.end()
})
const browserCookie = (target, sid = 'sid_a') => `__Host-session_id=${codec.seal(sid, target)}`

test('a published demo host is served by the shared Odoo from its own database, on the browser hop and the trusted hop', async t => {
  const paths = stack({ demos: published(demo(1), demo(2)) })
  const { url, seen } = await serve(t, paths)
  assert.equal((await call(url, '/dashboard', { host: demo(1).host })).text, 'web')
  assert.equal((await call(url, '/api/v1/me', { host: demo(1).host, ...internal })).text, 'odoo')
  assert.equal((await call(url, '/api/v1/me', { host: tenant.host, ...internal })).text, 'odoo')
  assert.deepEqual(seen.map(({ name, host }) => [name, host]), [['web', demo(1).host], ['odoo', demo(1).database], ['odoo', tenant.database]])
  // A demo is a tenant to every other rule: no closed route opens, and one demo's session never opens another workspace.
  for (const path of ['/web/database/list', '/jsonrpc']) assert.equal((await call(url, path, { host: demo(1).host })).status, 403)
  for (const host of [demo(2).host, tenant.host]) assert.equal((await call(url, '/dashboard', { host, cookie: browserCookie(demo(1)) })).status, 403)
})

test('an absent, unset or empty demo registry blocks nothing: tenants and restore hosts are served as before', () => {
  const absent = stack({ restores: published(restore()) })
  for (const paths of [absent, { ...absent, demoRegistryPath: '' }, stack({ demos: published(), restores: published(restore()) })]) {
    assert.equal(requestPlan({ headers: { host: tenant.host }, url: '/dashboard' }, readRegistries(paths, tenant.host).registry, token, codec).tenant.database, tenant.database)
    assert.deepEqual([...readRegistries(paths, restore().host).restoreTenantIds], [restore().tenantId])
    assert.equal(readRegistries(paths, demo(1).host).expiredDemo, true)
    assert.throws(() => requestPlan({ headers: { host: demo(1).host }, url: '/dashboard' }, readRegistries(paths, demo(1).host).registry, token, codec), /tenant_host_unavailable/)
  }
})

test('a broken or clashing demo registry denies demo hosts and never a paying tenant or a restore host', () => {
  const one = demo(1)
  const cases = {
    not_json: '{ not json',
    wrong_schema: { ...published(one), schemaVersion: 2 },
    targets_at_revision_zero: { ...published(one), snapshotRevision: 0 },
    host_of_another_shape: published({ ...one, host: 'other.example.test' }),
    tenant_id_of_another_demo: published({ ...one, tenantId: demo(2).tenantId }),
    database_of_another_demo: published({ ...one, database: demo(2).database, filestore: demo(2).database }),
    a_tenant_database: published({ ...one, database: tenant.database, filestore: tenant.database }),
    one_bad_row_beside_a_good_one: published(one, { ...demo(2), tenantId: 'tenant_other' }),
  }
  for (const [name, demos] of Object.entries(cases)) {
    const paths = stack({ demos, restores: published(restore()) })
    assert.throws(() => readRegistries(paths, one.host), /demo_registry_unavailable/, name)
    assert.equal(readRegistries(paths, tenant.host).registry.targets.length, 1, name)
    assert.equal(readRegistries(paths, restore().host).registry.targets.length, 2, name)
  }
  const pending = stack({ demos: published(one) })
  writeFileSync(`${pending.demoRegistryPath}.pending`, '')
  assert.throws(() => readRegistries(pending, one.host), /demo_registry_unavailable/)
  assert.equal(readRegistries(pending, tenant.host).registry.targets.length, 1)
})

test('a side registry that is no regular file of a sane size denies its own hosts at once and never holds a paying tenant', () => {
  const plant = {
    fifo: path => execFileSync('mkfifo', [path]), // an ordinary read of it would wait for a writer and freeze every tenant
    directory: path => mkdirSync(path),
    device_link: path => symlinkSync('/dev/zero', path),
    link_to_a_good_registry: path => { write(`${path}.elsewhere`, published(demo(1))); symlinkSync(`${path}.elsewhere`, path) },
    huge: path => { write(path, published(demo(1))); truncateSync(path, 2 ** 40) }, // sparse: refused by its size, before any read
  }
  for (const [name, make] of Object.entries(plant)) {
    const paths = stack()
    make(paths.demoRegistryPath)
    make(paths.restoreRegistryPath)
    // In a child with a deadline: a blocking read would hang this process and its test runner with it.
    const script = `import { readRegistries } from ${JSON.stringify(new URL('./guard.mjs', import.meta.url).href)}
      const [paths, ...hosts] = JSON.parse(process.argv[1])
      const answer = host => { try { return readRegistries(paths, host).registry.targets.length } catch (error) { return error.message } }
      process.stdout.write(JSON.stringify(hosts.map(answer)))`
    const answers = execFileSync(process.execPath, ['--input-type=module', '-e', script, JSON.stringify([paths, demo(1).host, restore().host, tenant.host])],
      { timeout: 20_000, killSignal: 'SIGKILL', encoding: 'utf8' })
    assert.deepEqual(JSON.parse(answers), ['demo_registry_unavailable', 'restore_registry_unavailable', 1], name)
  }
})

test('a linked or oversized demo registry is refused although its content would serve the demo, and the paying tenant still answers', async t => {
  const valid = JSON.stringify(published(demo(1)))
  const linkTo = content => path => { write(`${path}.elsewhere`, content); symlinkSync(`${path}.elsewhere`, path) }
  const sized = bytes => path => write(path, valid.padEnd(bytes)) // JSON allows the trailing blanks
  const limit = 2 ** 20
  const visits = async plant => {
    const paths = stack()
    plant(paths.demoRegistryPath)
    const { url } = await serve(t, paths)
    return [(await call(url, '/dashboard', { host: demo(1).host })).status, (await call(url, '/dashboard', { host: tenant.host })).status]
  }
  assert.deepEqual(await visits(sized(limit)), [200, 200]) // the same content in a regular file of the largest size is served
  assert.deepEqual(await visits(linkTo(valid)), [403, 200])
  assert.deepEqual(await visits(sized(limit + 1)), [403, 200])
})

test('a demo target that a tenant or a restore target already binds is refused', () => {
  const one = demo(1)
  // A tenant that holds one of the demo's names, even a disabled one: the demo is refused, the tenant keeps its row.
  for (const taken of [{ tenantId: one.tenantId }, { database: one.database, filestore: one.filestore }, { tenantId: one.tenantId, enabled: false }]) {
    const paths = stack({ main: published({ ...tenant, ...taken }), demos: published(one) })
    assert.throws(() => readRegistries(paths, one.host), /demo_registry_unavailable/)
    assert.equal(readRegistries(paths, tenant.host).registry.targets.length, 1)
  }
  const restoreClash = stack({ demos: published(one), restores: published(restore({ database: one.database, filestore: one.filestore })) })
  assert.throws(() => readRegistries(restoreClash, one.host), /demo_registry_unavailable/)
  // A restore registry that cannot be read cannot be compared, so the demo is refused; without a demo target there is nothing to compare.
  assert.throws(() => readRegistries(stack({ demos: published(one), restores: '{ not json' }), one.host), /demo_registry_unavailable/)
  assert.equal(readRegistries(stack({ demos: published(), restores: '{ not json' }), one.host).expiredDemo, true)
  // A host both files name belongs to the tenant: the demo target is never consulted, broken or not, and the tenant is no expired demo.
  const holder = { ...tenant, host: one.host }
  for (const demos of [published(one), '{ not json']) {
    const { registry, expiredDemo } = readRegistries(stack({ main: published(holder), demos }), one.host)
    const plan = requestPlan({ headers: { host: one.host }, url: '/dashboard' }, registry, token, codec)
    assert.deepEqual([plan.tenant.database, plan.demo, expiredDemo], [tenant.database, false, false])
  }
})

test('a demo session lives one day and a paying tenant\'s eight idle hours, in the envelope, its upper bound and the cookie', async t => {
  const now = 1_800_000_000
  const at = seconds => sessionCodec(keys, 'test', () => now + seconds)
  const expiry = envelope => JSON.parse(Buffer.from(envelope.split('.')[0], 'base64url').toString())[5] - now
  assert.equal(expiry(at(0).seal('sid', demo(1))), DAY)
  assert.equal(expiry(at(0).seal('sid', tenant)), IDLE)
  assert.equal(at(DAY - 1).open(at(0).seal('sid', demo(1)), demo(1)).sid, 'sid')
  assert.throws(() => at(DAY).open(at(0).seal('sid', demo(1)), demo(1)), /invalid_session/)
  // The absolute limit of a tenant is not a demo's: an extended workspace keeps its visitor.
  assert.equal(expiry(at(0).seal('sid', demo(1), now - 8 * DAY)), DAY)
  assert.equal(at(IDLE - 1).open(at(0).seal('sid', tenant), tenant).sid, 'sid')
  assert.throws(() => at(IDLE).open(at(0).seal('sid', tenant), tenant), /invalid_session/)
  // The upper bound of an envelope that claims more than its workspace may have: one second is already too much.
  assert.throws(() => at(0).open(at(1).seal('sid', tenant), tenant), /invalid_session/)
  assert.throws(() => at(0).open(at(1).seal('sid', demo(1)), demo(1)), /invalid_session/)
  // The whole demo identity decides, not the host's shape or one of the names.
  for (const almost of [{ ...tenant, host: demo(1).host }, { ...tenant, tenantId: demo(1).tenantId }, { ...demo(1), database: 'acme_db', filestore: 'acme_db' }, { ...demo(1), host: demo(2).host }]) {
    assert.equal(expiry(at(0).seal('sid', almost)), IDLE)
  }

  t.mock.timers.enable({ apis: ['Date'], now: Date.now() })
  const { url } = await serve(t, stack({ demos: published(demo(1)) }), { setCookie: () => 'session_id=odoo_sid; Path=/; HttpOnly; Max-Age=604800' })
  const signIn = host => call(url, '/web/session/authenticate', { host, ...internal, ...json }, '{}')
  for (const [target, maxAge] of [[demo(1), DAY], [tenant, IDLE]]) {
    const [cookie] = (await signIn(target.host)).headers['set-cookie']
    assert.match(cookie, new RegExp(`^session_id=[\\w.-]+; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${maxAge}$`))
  }
})

test('a demo session is not renewed by use, as a tenant\'s is past half its idle life', async t => {
  const { url } = await serve(t, stack({ demos: published(demo(1)) }))
  const old = sessionCodec(keys, 'test', () => Math.floor(Date.now() / 1000) - 5 * 60 * 60)
  const visit = target => call(url, '/dashboard', { host: target.host, cookie: `__Host-session_id=${old.seal('sid', target)}` })
  const [demoReply, tenantReply] = [await visit(demo(1)), await visit(tenant)]
  assert.deepEqual([demoReply.status, demoReply.headers['set-cookie']], [200, undefined])
  assert.deepEqual([tenantReply.status, tenantReply.headers['set-cookie'].length], [200, 1])
})

test('the envelope the web server relays to the browser keeps the workspace\'s own lifetime', async t => {
  t.mock.timers.enable({ apis: ['Date'], now: Date.now() })
  const targets = { [demo(1).host]: demo(1), [tenant.host]: tenant }
  const { url } = await serve(t, stack({ demos: published(demo(1)) }), { setCookie: (_name, req) => `session_id=${codec.seal('sid', targets[req.headers.host])}` })
  for (const [target, maxAge] of [[demo(1), DAY], [tenant, IDLE]]) {
    const [cookie] = (await call(url, '/api/auth/login', { host: target.host, ...json }, '{}')).headers['set-cookie']
    assert.match(cookie, new RegExp(`^__Host-session_id=.*; Max-Age=${maxAge}$`))
  }
})

test('sibling demo sessions and sockets survive another demo starting or dropping, and a dropped demo ends its socket', async t => {
  const paths = stack({ demos: published(demo(1), demo(2)) })
  const recheck = 30
  const { url } = await serve(t, paths, { socketRecheckMs: recheck, demoExpiredUrl: EXPIRED_URL })
  const visit = target => call(url, '/dashboard', { host: target.host, cookie: browserCookie(target) })
  const echo = (socket, text) => new Promise(resolve => { socket.once('data', chunk => resolve(chunk.toString())); socket.write(text) })
  const kept = await openSocket(url, demo(1).host, browserCookie(demo(1)))
  const dropped = await openSocket(url, demo(2).host, browserCookie(demo(2)))
  const closed = new Promise(resolve => dropped.once('close', resolve))
  write(paths.demoRegistryPath, { ...published(demo(1), demo(2), demo(3)), snapshotRevision: 7 })
  for (const target of [demo(1), demo(2), demo(3)]) assert.equal((await visit(target)).status, 200)
  await new Promise(resolve => setTimeout(resolve, recheck * 4))
  assert.equal(await echo(dropped, 'open'), 'open')
  write(paths.demoRegistryPath, { ...published(demo(1), demo(3)), snapshotRevision: 8 })
  await closed
  assert.equal((await visit(demo(2))).status, 302)
  for (const target of [demo(1), demo(3)]) assert.equal((await visit(target)).status, 200)
  await new Promise(resolve => setTimeout(resolve, recheck * 4))
  assert.equal(await echo(kept, 'still'), 'still')
  kept.destroy()
})

test('a visit to an ended demo host goes to the configured site page, exactly as configured, uncached and unaudited', async t => {
  const lines = auditLog(t)
  const absent = await serve(t, stack(), { demoExpiredUrl: EXPIRED_URL })
  const disabled = await serve(t, stack({ demos: published(demo(1, { enabled: false }), demo(2)) }), { demoExpiredUrl: EXPIRED_URL })
  for (const { url, seen } of [absent, disabled]) {
    for (const [path, method] of [['/', 'GET'], ['/crm/leads?next=https://evil.test&x=1', 'GET'], ['/demo/enter', 'HEAD'], ['/api/v1/me', 'GET']]) {
      const answer = await call(url, path, { host: demo(1).host, cookie: browserCookie(demo(1)) }, undefined, method)
      assert.deepEqual([answer.status, answer.headers.location, answer.headers['cache-control'], answer.text], [302, EXPIRED_URL, 'no-store', ''], path)
    }
    assert.equal((await call(url, '/', { host: demo(1).host.toUpperCase() })).status, 302)
    assert.deepEqual(seen, [])
  }
  assert.deepEqual(lines, [])
  assert.equal((await call(disabled.url, '/', { host: demo(2).host })).text, 'web')
})

test('everything else on an ended demo host, and every other unknown host, keeps the 403 of an unknown host', async t => {
  const lines = auditLog(t)
  const { url, seen } = await serve(t, stack({ demos: published(demo(2)) }), { demoExpiredUrl: EXPIRED_URL })
  const host = demo(1).host
  const refused = answer => assert.deepEqual([answer.status, answer.text, answer.headers.location], [403, 'tenant_boundary_rejected', undefined])
  for (const method of ['POST', 'PUT', 'DELETE', 'OPTIONS']) refused(await call(url, '/api/auth/login', { host, ...json }, '{}', method))
  refused(await call(url, '/api/v1/me', { host, ...internal }))
  refused(await call(url, '/', { host, 'x-liwan-proxy-token': 'forged' }))
  assert.equal(await openSocket(url, host, browserCookie(demo(1))), 403)
  const shaped = ['demo-short.example.test', `demo-${'g'.repeat(12)}.example.test`, `demo-${hexOf(1)}a.example.test`, `x.demo-${hexOf(1)}.example.test`, `demo-${hexOf(1)}`, `${host}:443`, 'unknown.example.test', `r${restoreHex}.restore.example.test`]
  for (const other of shaped) refused(await call(url, '/', { host: other }))
  assert.deepEqual(seen, [])
  assert.deepEqual([...new Set(lines.map(line => `${line.event}:${line.reason}`))], ['tenant_boundary_rejected:tenant_host_unavailable'])
  assert.equal(lines.length, 7 + shaped.length)
})

test('a demo registry that cannot be trusted refuses the visit instead of calling the demo ended', async t => {
  const lines = auditLog(t)
  const paths = stack({ demos: published(demo(1)) })
  const { url } = await serve(t, paths, { demoExpiredUrl: EXPIRED_URL })
  const visit = async host => (await call(url, '/', { host })).status
  writeFileSync(`${paths.demoRegistryPath}.pending`, '')
  assert.deepEqual([await visit(demo(1).host), await visit(demo(2).host), await visit(tenant.host)], [403, 403, 200])
  rmSync(`${paths.demoRegistryPath}.pending`)
  write(paths.demoRegistryPath, '{ not json')
  assert.deepEqual([await visit(demo(1).host), await visit(tenant.host)], [403, 200])
  assert.deepEqual([...new Set(lines.map(line => line.reason))], ['demo_registry_unavailable'])
  // A tenant registry that is not published is still the unavailable service it was, for a demo host too.
  writeFileSync(`${paths.registryPath}.pending`, '')
  assert.deepEqual([await visit(demo(1).host), await visit(tenant.host)], [503, 503])
})

test('without a usable absolute https page an ended demo keeps the 403, and a bad value is logged once and stops nobody', async t => {
  const bad = ['http://site.example.test/x', '/demo-expired', 'site.example.test', 'https://', 'https://site.example.test/a b', 'https://site.example.test/\r\nset-cookie: x=1', 'javascript:alert(1)']
  for (const demoExpiredUrl of ['', undefined, ...bad]) {
    const lines = auditLog(t)
    const { url } = await serve(t, stack(), { demoExpiredUrl })
    for (let i = 0; i < 2; i++) assert.equal((await call(url, '/', { host: demo(1).host })).status, 403)
    assert.equal((await call(url, '/', { host: tenant.host })).status, 200)
    const events = lines.map(line => line.event)
    assert.equal(events.filter(event => event === 'demo_expired_url_invalid').length, demoExpiredUrl ? 1 : 0, String(demoExpiredUrl))
    assert.equal(events.filter(event => event === 'tenant_boundary_rejected').length, 2)
    if (demoExpiredUrl) assert.ok(!JSON.stringify(lines).includes(demoExpiredUrl))
    mock.restoreAll()
  }
})

test('with release routing on, a live demo host is refused instead of leased', async t => {
  const lines = auditLog(t)
  const { url } = await serve(t, stack({ demos: published(demo(1)) }), { releaseRoutesDir: mkdtempSync(join(tmpdir(), 'liwan-guard-routes-')) })
  assert.equal((await call(url, '/', { host: demo(1).host })).status, 403)
  assert.deepEqual(lines.map(line => line.reason), ['demo_release_routes_unsupported'])
})

test('the entry of a demo works over a stale session and may write the device cookie; a tenant host gets neither', async t => {
  const device = 'liwan_device=synthetic-device-token-0123456789'
  const paths = stack({ demos: published(demo(1)) })
  const { url, seen } = await serve(t, paths, { setCookie: () => [device, 'locale=ar'] })
  const stale = `__Host-session_id=${sessionCodec(keys, 'test', () => 0).seal('sid', demo(1))}`
  const enter = host => call(url, '/api/commercial/demo/enter', { host, ...json, ...address, cookie: stale }, '{"token":"one-time"}')
  const page = await call(url, '/demo/enter', { host: demo(1).host, cookie: stale })
  assert.equal(page.status, 200)
  assert.match(page.headers['set-cookie'].join('\n'), /__Host-session_id=; .*Max-Age=0/)
  const entered = await enter(demo(1).host)
  assert.equal(entered.status, 200)
  assert.ok(entered.headers['set-cookie'].includes(`__Host-${device}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${DAY}`))
  assert.deepEqual([seen.at(-1).name, seen.at(-1).headers['x-liwan-client-ip'], seen.at(-1).headers.cookie], ['web', '192.0.2.9', undefined])
  // Only the entry: any other demo page or call still refuses the stale envelope, and the device cookie is written nowhere else.
  assert.equal((await call(url, '/dashboard', { host: demo(1).host, cookie: stale })).status, 403)
  assert.equal((await call(url, '/api/commercial/demo/quote', { host: demo(1).host, ...json, ...address, cookie: stale }, '{}')).status, 403)
  const quote = await call(url, '/api/commercial/demo/quote', { host: demo(1).host, ...json, ...address }, '{}')
  assert.deepEqual([quote.status, seen.at(-1).headers['x-liwan-client-ip'], quote.headers['set-cookie']], [200, '192.0.2.9', ['locale=ar']])
  assert.equal((await enter(tenant.host)).status, 403)
  const onTenant = await call(url, '/api/commercial/demo/enter', { host: tenant.host, ...json, ...address }, '{}')
  assert.deepEqual(onTenant.headers['set-cookie'], ['locale=ar'])
})

test('a demo entry signs in from an empty cookie and its second step carries that envelope on', async t => {
  const device = 'liwan_device=synthetic-device-token-0123456789'
  const issued = { '/web/session/authenticate': ['session_id=pending_sid; Path=/'], '/api/v1/auth/device': ['session_id=signed_in_sid; Path=/', device] }
  const { url, seen } = await serve(t, stack({ demos: published(demo(1)) }), { setCookie: (_name, req) => issued[req.url] })
  const hop = (path, cookie) => call(url, path, { host: demo(1).host, ...internal, ...json, cookie }, '{}')
  const sid = pair => codec.open(pair.slice('session_id='.length), demo(1)).sid
  const [pending] = (await hop('/web/session/authenticate', '')).headers['set-cookie'].map(cookie => cookie.split(';')[0])
  assert.equal(sid(pending), 'pending_sid')
  const [session, remembered] = (await hop('/api/v1/auth/device', pending)).headers['set-cookie'].map(cookie => cookie.split(';')[0])
  assert.deepEqual([sid(session), remembered, seen.at(-1).headers.cookie], ['signed_in_sid', device, 'session_id=pending_sid'])
  // The second step alone issues nothing: only the first one starts from no session.
  assert.ok(!(await hop('/api/v1/auth/device', '')).headers['set-cookie'].some(cookie => cookie.startsWith('session_id=')))
})

test('the common host serves the four public demo calls, with the address the edge supplied and no cookie, query or credential', () => {
  const plan = (path, { method = 'POST', ...headers } = {}) => prospectPlan({ method, url: path, headers: { host: PROSPECT, origin: 'https://site.example.test', ...headers } }, PROSPECT, token)
  for (const action of ['start', 'resend', 'verify', 'status']) {
    const path = `/api/commercial/demo/${action}`
    const post = plan(path, { ...address, cookie: 'session_id=forged', authorization: 'Bearer forged' })
    assert.deepEqual([post.path, post.headers['x-liwan-client-ip'], post.headers.origin, post.headers.cookie, post.headers.authorization], [path, '192.0.2.9', 'https://site.example.test', undefined, undefined])
    // The edge writes the address on the preflight as well; the guard drops it there.
    for (const headers of [{}, address]) assert.equal(plan(path, { method: 'OPTIONS', ...headers }).headers['x-liwan-client-ip'], undefined)
    for (const method of ['GET', 'HEAD', 'PUT', 'DELETE']) assert.throws(() => plan(path, { method, ...address }), /forbidden_route/)
    for (const headers of [{}, { 'x-liwan-client-ip': 'forged' }]) assert.throws(() => plan(path, headers), /forbidden_route/)
    for (const method of ['POST', 'OPTIONS']) assert.throws(() => plan(`${path}?a=1`, { method, ...address }), /forbidden_route/)
  }
  // The calls and pages of a demo workspace do not exist on the common host.
  for (const path of ['/api/commercial/demo/enter', '/api/commercial/demo/quote', '/api/commercial/demo', '/api/commercial/demo/start/x', '/api/commercial/demo/redeem']) assert.throws(() => plan(path, address), /forbidden_route/, path)
  for (const path of ['/demo', '/demo/enter', '/demo/quote', '/demo-expired']) assert.throws(() => plan(path, { method: 'GET' }), /forbidden_route/, path)
})

test('session_id is accepted as the top-level field of the public demo status call and nowhere else', async t => {
  const { url, seen } = await serve(t, stack({ demos: published(demo(1)) }))
  const ask = async (path, body, host = PROSPECT) => (await call(url, path, { host, ...json, ...(path.startsWith('/api/commercial/demo/') ? address : {}) }, JSON.stringify(body))).status
  const status = '/api/commercial/demo/status'
  const question = { session_id: 'b0f5c1de-0000-4000-8000-000000000001', status_secret: 'secret' }
  assert.equal(await ask(status, question), 200)
  assert.equal(seen.length, 1)
  for (const selector of ['db', 'database', 'sid', 'SESSION_ID', 'Session_Id']) assert.equal(await ask(status, { ...question, [selector]: 'x' }), 400, selector)
  for (const nested of [{ a: question }, { '': question }, [question], { session_id: { session_id: 'x' } }, { session_id: { db: 'x' } }]) assert.equal(await ask(status, nested), 400, JSON.stringify(nested))
  for (const action of ['start', 'resend', 'verify']) assert.equal(await ask(`/api/commercial/demo/${action}`, question), 400, action)
  for (const path of ['/api/commercial/demo/enter', '/api/commercial/demo/quote', '/api/auth/login']) assert.equal(await ask(path, question, demo(1).host), 400, path)
  assert.equal(seen.length, 1)
})

test('every public demo call and the two demo-host calls stop at eight kibibytes', async t => {
  const { url, seen } = await serve(t, stack({ demos: published(demo(1)) }))
  const sized = bytes => JSON.stringify({ message: 'x'.repeat(bytes - '{"message":""}'.length) })
  const calls = [...['start', 'resend', 'verify', 'status'].map(action => [PROSPECT, action]), ...['enter', 'quote'].map(action => [demo(1).host, action])]
  for (const [host, action] of calls) {
    const send = bytes => call(url, `/api/commercial/demo/${action}`, { host, ...json, ...address }, sized(bytes))
    assert.equal((await send(8192)).status, 200, action)
    const refused = await send(8193)
    assert.deepEqual([refused.status, JSON.parse(refused.text).code], [413, 'payload_too_large'], action)
  }
  assert.equal(seen.length, calls.length)
})

// The provider callbacks on a demo host: the guard gives them no route of their own. They reach the demo's own database and no other,
// where Odoo's demo fences decide, and an ended demo has no hook endpoint at all.
test('a provider hook on a demo host reaches the web server and then only the demo\'s own database, and is refused once the demo ends', async t => {
  const paths = stack({ demos: published(demo(1)) })
  const { url, seen } = await serve(t, paths, { demoExpiredUrl: EXPIRED_URL })
  const hooks = [['/api/v1/inbox/hooks/whatsapp', 'application/json', '{"entry":[]}'], ['/api/v1/inbox/hooks/tiktok', 'application/json', '{"event":"x"}'],
    ['/api/v1/public/integrations/hooks/twilio/7/status', 'application/x-www-form-urlencoded', 'MessageSid=SM1']]
  for (const [path, type, body] of hooks) {
    assert.equal((await call(url, path, { host: demo(1).host, 'content-type': type }, body)).text, 'web')
    assert.equal((await call(url, path, { host: demo(1).host, ...internal, 'content-type': type }, body)).text, 'odoo')
    assert.deepEqual(seen.splice(0).map(({ name, host }) => [name, host]), [['web', demo(1).host], ['odoo', demo(1).database]])
  }
  write(paths.demoRegistryPath, published())
  for (const [path, type, body] of hooks) assert.equal((await call(url, path, { host: demo(1).host, 'content-type': type }, body)).status, 403)
  // The provider's verification is a GET, so it gets the visitor's redirect: never the challenge it asks for.
  assert.equal((await call(url, '/api/v1/inbox/hooks/whatsapp?hub.challenge=1', { host: demo(1).host })).headers.location, EXPIRED_URL)
  assert.deepEqual(seen, [])
})
