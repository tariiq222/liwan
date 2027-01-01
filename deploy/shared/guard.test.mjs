import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createHmac } from 'node:crypto'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRetiredSessions, hopCookies, sessionCodec, requestPlan, prospectPlan, createGuard, readRegistries, isIntegrationApiRequest } from './guard.mjs'
import { validateRegistry, mutateRegistry } from '../../apps/web/server/utils/tenantRegistry.ts'
const targets = Array.from({ length: 10 }, (_, i) => ({ host: `t${i}.example.test`, tenantId: `tenant_${i}`, database: `db_${i}`, filestore: `db_${i}`, enabled: true, registryRevision: 1 }))
const registry = { schemaVersion: 1, snapshotRevision: 1, targets }
const token = 'synthetic-proxy-marker-'.repeat(3)
const keys = { test: 'synthetic-signing-marker-'.repeat(3) }
const codec = sessionCodec(keys, 'test')
const req = (i = 0, headers = {}, url = '/api/v1/me') => ({ headers: { host: targets[i].host, ...headers }, url })
test('10 tenants positive plus 90 foreign session pairs reject before dispatch', () => {
  for (let i = 0; i < 10; i++) {
    const sealed = `session_id=${codec.seal(`sid_${i}`, targets[i])}`
    const cookie = `__Host-${sealed}`
    const browser = requestPlan(req(i, { cookie }), registry, token, codec)
    assert.equal(browser.odoo, false)
    assert.equal(browser.headers.cookie, sealed)
    assert.equal(browser.headers.host, targets[i].host)
    const internal = requestPlan(req(i, { cookie: sealed, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }), registry, token, codec)
    assert.equal(internal.odoo, true)
    assert.equal(internal.headers.cookie, `session_id=sid_${i}`)
    assert.equal(internal.headers.host, targets[i].database)
    for (let j = 0; j < 10; j++) if (i !== j) assert.throws(() => requestPlan(req(j, { cookie }), registry, token, codec))
  }
})
test('raw/tampered/expired/revoked sessions, selectors, header and route bypass deny', () => {
  const signed = codec.seal('sid_a', targets[0])
  assert.throws(() => requestPlan(req(0, { cookie: `__Host-session_id=${signed}; __Host-session_id=${signed}` }), registry, token, codec), /ambiguous_session/)
  for (const cookie of ['__Host-session_id=raw', `__Host-session_id=${signed}x`, `__Host-session_id=${signed}; __Host-session_id=${signed}`]) assert.throws(() => requestPlan(req(0, { cookie }), registry, token, codec))
  for (const header of ['x-odoo-database', 'x-openerp-session-id', 'x-liwan-proxy-token']) assert.throws(() => requestPlan(req(0, { [header]: 'forged' }), registry, token, codec))
  for (const forwarding of ['x-forwarded-for', 'x-forwarded-host', 'x-forwarded-proto', 'x-forwarded-port', 'x-forwarded-server', 'x-forwarded-prefix', 'x-forwarded-ssl', 'forwarded']) {
    const plan = requestPlan(req(0, { [forwarding]: 'forged' }), registry, token, codec)
    assert.deepEqual(Object.keys(plan.headers).filter(name => /^(forwarded$|x-forwarded-)/i.test(name)), [], forwarding)
  }
  for (const path of ['/web/database/list', '/web/session/authenticate', '/jsonrpc', '/xmlrpc/2/object', '/api/v1/me?%64b=db_1', '/websocket?session_id=raw']) assert.throws(() => requestPlan(req(0, {}, path), registry, token, codec))
  // Reports embed their QR inline, so the stock barcode route is closed in every shape (AUDIT-098).
  const qr = 'barcode_type=QR&value=x&width=200&height=200'
  for (const path of [`/report/barcode/?${qr}`, `/report/barcode?${qr}`, '/report/barcode/?barcode_type=QR&value=x', '/report/barcode/QR/x', '/report/pdf/x', '/report/barcode/x/']) {
    assert.throws(() => requestPlan(req(0, {}, path), registry, token, codec), /forbidden_route/)
  }
  assert.throws(() => codec.open(signed, { ...targets[0], registryRevision: 2 }))
  const expired = sessionCodec(keys, 'test', () => 0).seal('sid_a', targets[0])
  assert.throws(() => codec.open(expired, targets[0]))
  const rotated = sessionCodec({ ...keys, next: 'next-test-key-'.repeat(4) }, 'next')
  assert.equal(rotated.open(signed, targets[0]).sid, 'sid_a')
  assert.throws(() => sessionCodec({ next: 'next-test-key-'.repeat(4) }, 'next').open(signed, targets[0]))
})
test('a session or device cookie planted without the __Host- prefix never reaches a hop and never locks a valid session', () => {
  const sealed = `session_id=${codec.seal('sid_a', targets[0])}`
  const planted = 'session_id=planted-on-the-parent-domain; liwan_device=planted-device-token-0123456789'
  for (const cookie of [`${planted}; __Host-${sealed}`, `__Host-${sealed}; ${planted}`]) {
    const web = requestPlan(req(0, { cookie: `${cookie}; locale=ar` }, '/dashboard'), registry, token, codec)
    assert.equal(web.headers.cookie, `${sealed}; locale=ar`)
    const image = requestPlan({ ...req(0, { cookie }, '/web/image/hr.employee/9/avatar_128'), method: 'GET' }, registry, token, codec)
    assert.equal(image.headers.cookie, 'session_id=sid_a')
  }
  // Alone, the planted pair is no session at all: the page loads signed out and sign-in stays reachable.
  for (const [url, method] of [['/login', 'GET'], ['/api/auth/login', 'POST'], ['/dashboard', 'GET']]) {
    const plan = requestPlan({ ...req(0, { cookie: planted }, url), method }, registry, token, codec)
    assert.equal(plan.headers.cookie, undefined)
    assert.equal(plan.clearSession, false)
  }
  // The web server's trusted hop speaks Odoo's own name; a prefixed pair there is not a session.
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  assert.equal(requestPlan(req(0, { ...trusted, cookie: sealed }), registry, token, codec).headers.cookie, 'session_id=sid_a')
  assert.equal(requestPlan(req(0, { ...trusted, cookie: `__Host-${sealed}` }), registry, token, codec).headers.cookie, '')
})
// Every spelling of a guarded name but the exact `__Host-` one. Header bytes arrive as latin1, so a no-break space is one byte or its two UTF-8 bytes.
const lookalikes = name => [name, `${name} `, `${name}\t`, `${name}\u00a0`, `${name}\u00c2\u00a0`, `\u00a0${name}`, `"${name}"`, name.replace('_', '\t_'), name.replace('_', ' _'),
  ...[`__Host-${name} `, `__Host-${name}\u00c2\u00a0`, `\u00a0__Host-${name}`, `\u00c2\u00a0__Host-${name}`, `"__Host-${name}"`, `__Host-\t${name}`]]
test('a look-alike spelling of the session or device cookie reaches no hop and never locks a valid pair sent with it', () => {
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  const plan = (url, method, headers) => requestPlan({ ...req(0, headers, url), method }, registry, token, codec)
  const sealed = `session_id=${codec.seal('sid_a', targets[0])}`
  const device = 'liwan_device=synthetic-device-token-0123456789'
  const avatar = '/web/image/hr.employee/9/avatar_128'
  // The planted values would be accepted under the real names: only the spelling refuses them.
  const planted = [...lookalikes('session_id').map(name => `${name}=${codec.seal('sid_planted', targets[0])}`), 'session_id', '__Host-session_id',
    ...lookalikes('liwan_device').map(name => `${name}=planted-device-token-0123456789`), 'liwan_device', '__Host-liwan_device']
  for (const pair of planted) {
    const label = JSON.stringify(pair)
    const alone = plan('/login', 'GET', { cookie: `${pair}; locale=ar` })
    assert.deepEqual([alone.headers.cookie, alone.signedIn, alone.clearSession], ['locale=ar', false, false], label)
    assert.equal(plan(avatar, 'GET', { cookie: pair }).headers.cookie, '', label)
    for (const cookie of [`${pair}; __Host-${sealed}; __Host-${device}`, `__Host-${sealed}; __Host-${device}; ${pair}`]) {
      assert.deepEqual(hopCookies(cookie, false), [sealed, device], label)
      assert.equal(plan('/dashboard', 'GET', { cookie }).headers.cookie, sealed, label)
      assert.equal(plan('/api/auth/device', 'POST', { cookie }).headers.cookie, `${sealed}; ${device}`, label)
      assert.equal(plan(avatar, 'GET', { cookie }).headers.cookie, 'session_id=sid_a', label)
    }
  }
  // Odoo's hop is rebuilt from the exact names, so a look-alike the web server would forward stops there too.
  for (const pair of planted.filter(value => !/^(?:session_id|liwan_device)=/.test(value))) {
    assert.equal(plan('/api/v1/auth/device', 'POST', { ...trusted, cookie: pair }).headers.cookie, '', JSON.stringify(pair))
    assert.equal(plan('/api/v1/auth/device', 'POST', { ...trusted, cookie: `${pair}; ${sealed}; ${device}` }).headers.cookie, `session_id=sid_a; ${device}`, JSON.stringify(pair))
  }
})
test('a guarded name in another letter case is an ordinary cookie: no parser behind the guard reads it as the session or the device', () => {
  const envelope = codec.seal('sid_planted', targets[0])
  for (const pair of [`Session_ID=${envelope}`, `SESSION_ID=${envelope}`, `__host-session_id=${envelope}`, 'Liwan_Device=planted-device-token-0123456789']) {
    // werkzeug (Odoo) and cookie-es (Nuxt) compare names exactly, so the Nuxt hop may carry the pair; the Odoo hop is rebuilt without it.
    const web = requestPlan({ ...req(0, { cookie: pair }, '/api/auth/device'), method: 'POST' }, registry, token, codec)
    assert.deepEqual([web.headers.cookie, web.signedIn], [pair, false])
    const image = requestPlan({ ...req(0, { cookie: pair }, '/web/image/hr.employee/9/avatar_128'), method: 'GET' }, registry, token, codec)
    assert.deepEqual([image.headers.cookie, image.signedIn], ['', false])
  }
})
test('rejected sessions recover only on exact public auth routes without forwarding identity', () => {
  const current = { ...registry, targets: [{ ...targets[0], registryRevision: 2 }] }
  const live = codec.seal('live_sid', { ...targets[0], registryRevision: 2 })
  // A repeated session pair is recovered like a rejected envelope, even when each copy would open on its own.
  const invalid = [codec.seal('old_sid', targets[0]), codec.seal('foreign_sid', targets[1]), 'raw', `${codec.seal('sid', targets[0])}x`, sessionCodec(keys, 'test', () => 0).seal('expired', targets[0]), `${live}; __Host-session_id=${live}`, `raw; __Host-session_id=${live}`]
  for (const value of invalid) {
    const cookie = `__Host-session_id=${value}; locale=ar`
    for (const [url, method] of [['/login', 'GET'], ['/login?next=%2Fdashboard', 'HEAD'], ['/api/auth/login', 'POST'], ['/api/auth/logout', 'POST']]) {
      const plan = requestPlan({ ...req(0, { cookie }, url), method }, current, token, codec)
      assert.equal(plan.clearSession, true)
      assert.equal(plan.headers.cookie, 'locale=ar')
    }
    for (const url of ['/dashboard', '/api/v1/me', '/api/auth/login/extra', '/api/auth/login/', '/login/', '/other/../api/auth/login', '/api/auth/login#ignored']) {
      assert.throws(() => requestPlan({ ...req(0, { cookie }, url), method: 'POST' }, current, token, codec))
    }
    assert.throws(() => requestPlan({ ...req(0, { cookie }, '/api/auth/login'), method: 'GET' }, current, token, codec))
    const disabled = { ...current, targets: [{ ...current.targets[0], enabled: false }] }
    assert.throws(() => requestPlan({ ...req(0, { cookie }, '/login'), method: 'GET' }, disabled, token, codec))
    assert.throws(() => requestPlan({ ...req(0, { cookie, 'x-liwan-client-ip': 'forged' }, '/login'), method: 'GET' }, current, token, codec))
  }
})
test('registry revisions, authority, immutable binding and conflicts', () => {
  assert.equal(validateRegistry(registry).schemaVersion, 1)
  assert.throws(() => validateRegistry({ ...registry, targets: [{ ...targets[0], filestore: 'other' }] }))
  for (const field of ['host', 'database', 'filestore', 'tenantId']) assert.throws(() => validateRegistry({ ...registry, targets: [targets[0], { ...targets[1], [field]: targets[0][field] }] }))
  const update = { ...targets[0], enabled: false, registryRevision: 2 }
  assert.throws(() => mutateRegistry(registry, update, { actor: 'operator', canManageRegistry: false }, 1))
  assert.throws(() => mutateRegistry(registry, { ...update, database: 'other' }, { actor: 'operator', canManageRegistry: true }, 1))
  const changed = mutateRegistry(registry, update, { actor: 'operator', canManageRegistry: true }, 1)
  assert.equal(changed.audit.action, 'disable')
  assert.equal(changed.registry.targets.find(t => t.tenantId === 'tenant_1').registryRevision, 1)
  assert.throws(() => requestPlan(req(), changed.registry, token, codec))
})
const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
const call = (url, path, headers, body, method = body ? 'POST' : 'GET') => new Promise((resolve, reject) => {
  const r = http.request(new URL(path, url), { method, headers }, res => { let text = ''; res.on('data', b => { text += b }); res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text })) }); r.setTimeout(2000, () => r.destroy(Error('test_timeout'))); r.on('error', reject); r.end(body)
})
test('remembered device cookies are scoped on both shared HTTP hops', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-device-'))
  const path = join(root, 'registry.json')
  writeFileSync(path, JSON.stringify(registry))
  const device = 'liwan_device=synthetic-device-token-0123456789'
  const calls = []
  const backend = http.createServer((req, res) => {
    calls.push(req.headers.cookie)
    const deviceCookie = req.url.endsWith('/device') ? 'liwan_device=; Max-Age=0' : device
    res.setHeader('set-cookie', [deviceCookie + '; Domain=example.test; Path=/untrusted', 'other=value'])
    res.end('ok')
  })
  const upstream = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: upstream, webUrl: upstream, wsUrl: upstream })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const signed = 'session_id=' + codec.seal('sid', targets[0])
  const internal = { host: targets[0].host, 'content-type': 'application/json', cookie: signed + '; ' + device + '; other=value', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  const external = { host: targets[0].host, 'content-type': 'application/json', cookie: '__Host-' + signed + '; __Host-' + device + '; other=value' }

  for (const [headers, verify, remember, forget, sid] of [
    [external, '/api/auth/verify', '/api/auth/device', '/api/auth/device', signed],
    [internal, '/api/v1/auth/verify', '/api/v1/auth/device', '/api/v1/me/devices', 'session_id=sid'],
  ]) {
    let response = await call(url, verify, headers, '{}')
    assert.equal(response.status, 200)
    const prefix = headers === external ? '__Host-' : ''
    assert.ok(response.headers['set-cookie'].includes(prefix + device + '; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=2592000'))
    assert.ok(!calls.at(-1).includes(device))
    response = await call(url, remember, headers, '{}')
    assert.equal(response.status, 200)
    assert.ok(response.headers['set-cookie'].includes(prefix + 'liwan_device=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0'))
    assert.equal(calls.at(-1), sid + '; ' + device + (headers === external ? '; other=value' : ''))
    response = await call(url, forget, headers, undefined, 'DELETE')
    assert.equal(response.status, 200)
    assert.ok(calls.at(-1).includes(device))
    response = await call(url, remember + '/', headers, '{}')
    assert.ok(!calls.at(-1).includes(device))
    assert.ok(!(response.headers['set-cookie'] ?? []).some(cookie => cookie.includes('liwan_device=')))
    response = await call(url, '/api/v1/me', headers)
    assert.ok(!calls.at(-1).includes(device))
    assert.ok(!(response.headers['set-cookie'] ?? []).some(cookie => cookie.includes('liwan_device=')))
  }
})

test('invitation accept never writes or reads a remembered device cookie, on any hop or method', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-accept-device-'))
  const path = join(root, 'registry.json')
  writeFileSync(path, JSON.stringify(registry))
  const device = 'liwan_device=invited-device-token-0123456789'
  const calls = []
  const backend = http.createServer((req, res) => {
    calls.push({ url: req.url, cookie: req.headers.cookie })
    res.setHeader('set-cookie', [device + '; Path=/; HttpOnly; Secure; SameSite=Lax'])
    res.end(JSON.stringify({ signed_in: false }))
  })
  const upstream = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: upstream, webUrl: upstream, wsUrl: upstream })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })

  const external = {
    host: targets[0].host,
    'content-type': 'application/json',
    'x-liwan-client-ip': '203.0.113.7',
    cookie: '__Host-' + device + '; other=value',
  }
  const internal = { host: targets[0].host, 'content-type': 'application/json', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  for (const [targetPath, headers, method, body] of [
    ['/api/invitations/accept', external, 'POST', '{}'],
    ['/api/invitations/accept/', external, 'POST', '{}'],
    ['/api/invitations/accept', { host: targets[0].host }, 'GET', undefined],
    ['/api/invitations/accept', internal, 'POST', '{}'],
  ]) {
    const res = await call(url, targetPath, headers, body, method)
    assert.ok(!(res.headers['set-cookie'] ?? []).some(cookie => cookie.includes('liwan_device=')), `${method} ${targetPath}`)
    assert.ok(!(calls.at(-1).cookie ?? '').includes('liwan_device='), `${method} ${targetPath}`)
  }
})

test('actual HTTP guard login/MFA/content/BFF, cookie propagation and fresh disable (mock upstream only)', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-test-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const calls = []
  const backend = http.createServer((req, res) => { calls.push({ url: req.url, headers: req.headers }); res.setHeader('set-cookie', ['session_id=odoo_sid; Path=/; HttpOnly']); if (req.url.startsWith('/web/image/')) res.setHeader('content-type', 'application/octet-stream'); res.end(req.url.startsWith('/web/image/') ? `MOCK_IMAGE_BYTES:${req.headers.host}:${req.url}` : 'ok') })
  backend.on('upgrade', (req, socket) => {
    calls.push({ url: req.url, headers: req.headers })
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
    socket.on('data', chunk => socket.write(chunk))
    socket.on('error', () => {})
  })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const trusted = { host: targets[0].host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', 'content-type': 'application/json' }
  let result = await call(url, '/web/session/authenticate', trusted, JSON.stringify({ params: { db: 'db_0', login: 'user', password: 'not-secret-fixture' } }))
  assert.equal(result.status, 200); assert.equal(calls[0].headers.host, 'db_0')
  const cookie = result.headers['set-cookie'][0].split(';')[0]
  assert.match(result.headers['set-cookie'][0], /HttpOnly; Secure; SameSite=Lax/)
  assert.equal(codec.open(cookie.slice(11), targets[0]).sid, 'odoo_sid')
  const browserCookie = `__Host-${cookie}`
  result = await call(url, '/api/v1/me', { host: targets[0].host, cookie: browserCookie })
  assert.equal(result.status, 200); assert.equal(calls.at(-1).headers.cookie, cookie)
  assert.equal(calls.at(-1).headers.host, targets[0].host)
  result = await call(url, '/api/v1/me', { ...trusted, cookie })
  assert.equal(result.status, 200); assert.equal(calls.at(-1).headers.cookie, 'session_id=odoo_sid')
  // Attachments are served only by the owning /api/v1 routes: stock /web/content never reaches Odoo.
  const beforeContent = calls.length
  result = await call(url, '/web/content/1', { host: targets[0].host, cookie: browserCookie })
  assert.equal(result.status, 403); assert.equal(calls.length, beforeContent)
  for (const image of ['/web/image/res.company/7/logo/32x32?v=abcdef123456', '/web/image/hr.employee/9/avatar_128']) {
    result = await call(url, image, { host: targets[0].host, cookie: browserCookie })
    assert.deepEqual(result.headers['set-cookie'].map(value => value.split('=')[0]), ['__Host-session_id'])
    assert.match(result.headers['set-cookie'][0], /; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=(?:28800|2879\d)$/)
    assert.equal(result.status, 200)
    assert.equal(result.text, `MOCK_IMAGE_BYTES:db_0:${image}`)
    assert.equal(calls.at(-1).headers.cookie, 'session_id=odoo_sid')
    const count = calls.length
    result = await call(url, image, { host: targets[1].host, cookie: browserCookie })
    assert.equal(result.status, 403); assert.equal(calls.length, count)
    await new Promise((resolve, reject) => {
      const request = http.request(new URL(image, url), { method: 'HEAD', headers: { host: targets[0].host, cookie: browserCookie } }, response => {
        let body = ''; response.on('data', chunk => { body += chunk }); response.on('end', () => { assert.equal(response.statusCode, 200); assert.equal(response.headers['content-type'], 'application/octet-stream'); assert.equal(body, ''); resolve() })
      }); request.setTimeout(2000, () => request.destroy(Error('test_timeout'))); request.on('error', reject); request.end()
    })
  }
  await new Promise((resolve, reject) => {
    const ws = http.request(new URL('/websocket', url), { headers: { host: targets[0].host, cookie: browserCookie, origin: `https://${targets[0].host}`, connection: 'Upgrade', upgrade: 'websocket' } })
    ws.on('upgrade', (reply, socket) => {
      assert.equal(reply.statusCode, 101)
      assert.equal(calls.at(-1).headers.host, 'db_0')
      assert.equal(calls.at(-1).headers.cookie, 'session_id=odoo_sid')
      socket.write('ping')
      socket.once('data', chunk => { assert.equal(chunk.toString(), 'ping'); socket.destroy(); resolve() })
      socket.on('error', reject)
    })
    ws.on('error', reject); ws.end()
  })
  const before = calls.length
  result = await call(url, '/web/session/authenticate', trusted, JSON.stringify({ params: { db: 'db_1' } }))
  assert.equal(result.status, 400); assert.equal(calls.length, before)
  result = await call(url, '/api/auth/login', { host: targets[0].host, 'content-type': 'application/json' }, JSON.stringify({ db: 'db_1' }))
  assert.equal(result.status, 400)
  result = await call(url, '/dashboard', { host: targets[0].host, cookie: browserCookie })
  assert.equal(result.status, 200); assert.equal(calls.at(-1).headers.cookie, cookie); assert.equal(calls.at(-1).headers['x-liwan-proxy-token'], token)
  writeFileSync(path, JSON.stringify({ ...registry, targets: targets.map((x, i) => i ? x : { ...x, enabled: false, registryRevision: 2 }) }))
  result = await call(url, '/api/v1/me', { host: targets[0].host, cookie: browserCookie })
  assert.equal(result.status, 403)
})
/** A running guard whose one upstream answers every request, as Odoo does, with a session of its own beside the reply `answer` writes. */
async function serveIssuing(t, issued, answer = (_req, res) => res.end('ok')) {
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-guard-seal-')), 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const seen = []
  const backend = http.createServer((req, res) => { seen.push(req.url); req.resume(); res.setHeader('set-cookie', issued); answer(req, res) })
  backend.on('upgrade', (req, socket) => { seen.push(req.url); socket.on('error', () => {}); socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n${issued.map(cookie => `Set-Cookie: ${cookie}\r\n`).join('')}\r\n`) })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  return { url, seen }
}
const issuedSession = 'session_id=issued_sid; Path=/; HttpOnly; Max-Age=604800'
const trustedJson = { host: targets[0].host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', 'content-type': 'application/json' }
const browserJson = { host: targets[0].host, 'content-type': 'application/json' }
const companyLogo = '/web/binary/company_logo?company=1&v=abcdef123456'
/** The session id each session cookie of a reply opens to, by the name its caller sees. */
const openedSessions = reply => (reply.headers['set-cookie'] ?? []).filter(cookie => cookie.includes('session_id=')).map(cookie => {
  const [name, value] = cookie.split(';')[0].split('=')
  return [name, codec.open(value, targets[0]).sid]
})
test('an Odoo reply to a request without a session carries no session cookie, whatever its status', async t => {
  for (const status of [200, 401]) {
    const { url, seen } = await serveIssuing(t, [issuedSession], (_req, res) => { res.statusCode = status; res.end('ok') })
    const requests = [[companyLogo, 'GET'], ...['channels', 'code', 'verify', 'device'].map(action => [`/api/v1/auth/${action}`, 'POST']), ['/api/v1/me', 'GET']]
    for (const headers of [browserJson, trustedJson]) for (const [path, method] of requests) {
      const reply = await call(url, path, headers, method === 'POST' ? '{}' : undefined, method)
      assert.deepEqual([reply.status, reply.headers['set-cookie']], [status, undefined], path)
    }
    // A planted raw id is no session either.
    assert.equal((await call(url, companyLogo, { ...browserJson, cookie: 'session_id=planted' })).headers['set-cookie'], undefined)
    assert.equal(seen.length, requests.length * 2 + 1)
  }
})
test('the session Odoo rotates is sealed again on every kind of request that held one', async t => {
  const { url } = await serveIssuing(t, [issuedSession])
  const sealed = `session_id=${codec.seal('sid_a', targets[0])}`
  const browser = { host: targets[0].host, cookie: `__Host-${sealed}` }
  for (const path of [companyLogo, '/web/image/res.company/7/logo/32x32?v=abcdef123456', '/web/image/hr.employee/9/avatar_128', '/api/v1/admin/tenant-export/7/download']) {
    const reply = await call(url, path, browser)
    assert.equal(reply.status, 200, path)
    assert.deepEqual(openedSessions(reply), [['__Host-session_id', 'issued_sid']], path)
  }
  for (const [path, body] of [[companyLogo], ['/api/v1/me'], ['/api/v1/auth/verify', '{}'], ['/api/v1/auth/device', '{}']]) {
    assert.deepEqual(openedSessions(await call(url, path, { ...trustedJson, cookie: sealed }, body)), [['session_id', 'issued_sid']], path)
  }
  const upgraded = await new Promise((resolve, reject) => {
    const ws = http.request(new URL('/websocket', url), { headers: { ...browser, origin: `https://${targets[0].host}`, connection: 'Upgrade', upgrade: 'websocket' } })
    ws.on('upgrade', (reply, socket) => { socket.on('error', () => {}); socket.destroy(); resolve(reply) }); ws.on('error', reject); ws.end()
  })
  assert.equal(upgraded.statusCode, 101)
  assert.deepEqual(openedSessions(upgraded), [['__Host-session_id', 'issued_sid']])
})
test('without a session only the trusted hop\'s POST of the exact sign-in route gets one sealed', async t => {
  const { url } = await serveIssuing(t, [issuedSession])
  const signIn = '/web/session/authenticate'
  assert.deepEqual(openedSessions(await call(url, signIn, trustedJson, '{}')), [['session_id', 'issued_sid']])
  const held = `session_id=${codec.seal('sid_a', targets[0])}`
  assert.deepEqual(openedSessions(await call(url, signIn, { ...trustedJson, cookie: held }, '{}')), [['session_id', 'issued_sid']])
  for (const [path, headers, method, status] of [
    [signIn, trustedJson, 'GET', 200], [signIn, trustedJson, 'PUT', 200], [`${signIn}?x=1`, trustedJson, 'POST', 200],
    [`${signIn}/`, trustedJson, 'POST', 403], ['/web/session/Authenticate', trustedJson, 'POST', 403], [signIn, browserJson, 'POST', 403],
  ]) {
    const reply = await call(url, path, headers, method === 'GET' ? undefined : '{}', method)
    assert.deepEqual([reply.status, reply.headers['set-cookie']], [status, undefined], `${method} ${path}`)
  }
  // An alias a URL parser folds into the route is not the exact target.
  for (const alias of [`${signIn}?`, '/web/./session/authenticate', '/web/x/../session/authenticate', `${signIn}#x`]) {
    assert.equal(requestPlan({ ...req(0, trustedJson, alias), method: 'POST' }, registry, token, codec).sealSession, false, alias)
  }
})
test('an encoded alias of the sign-in route is refused or goes to the web server, never a session starter', () => {
  const trusted = { host: targets[0].host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  for (const alias of ['/web/session%2fauthenticate', '/web/session%2Fauthenticate', '/web/session/%61uthenticate', '/web%2fsession/authenticate', '/WEB/session/authenticate', '/web/session/authenticate%3F', '/web/session/authenticate;x', '/web/session/authenticate%00']) {
    let admitted
    try { admitted = requestPlan({ ...req(0, trusted, alias), method: 'POST' }, registry, token, codec) } catch (error) { assert.equal(error.message, 'forbidden_route', alias); continue }
    assert.equal(admitted.sealSession, false, alias)
  }
})
test('sign-out answers only the cleared cookie, and one with a rejected envelope never reaches Odoo', async t => {
  const { url, seen } = await serveIssuing(t, [issuedSession, 'other=value'])
  const signOut = '/web/session/destroy'
  const cleared = ['session_id=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0']
  for (const headers of [trustedJson, { ...trustedJson, cookie: `session_id=${codec.seal('sid_a', targets[0])}` }]) {
    const reply = await call(url, signOut, headers, '{}')
    assert.deepEqual([reply.status, reply.headers['set-cookie']], [200, cleared])
  }
  assert.equal(seen.length, 2)
  for (const envelope of [sessionCodec(keys, 'test', () => 0).seal('sid_a', targets[0]), codec.seal('sid_b', targets[1])]) {
    assert.equal((await call(url, signOut, { ...trustedJson, cookie: `session_id=${envelope}` }, '{}')).status, 403)
  }
  assert.equal(seen.length, 2)
})
test('a session Odoo clears is cleared for a caller without one too', async t => {
  const { url } = await serveIssuing(t, ['session_id=; Path=/; Max-Age=0'])
  assert.deepEqual((await call(url, companyLogo, browserJson)).headers['set-cookie'], ['__Host-session_id=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0'])
  assert.deepEqual((await call(url, '/api/v1/me', trustedJson)).headers['set-cookie'], ['session_id=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0'])
})
test('the bus admits only a signed-in session\'s GET upgrade', () => {
  const cookie = `__Host-session_id=${codec.seal('sid_a', targets[0])}`
  const upgrade = { cookie, origin: `https://${targets[0].host}`, connection: 'Upgrade', upgrade: 'websocket' }
  const plan = requestPlan({ ...req(0, upgrade, '/websocket'), method: 'GET' }, registry, token, codec)
  assert.equal(plan.websocket, true); assert.equal(plan.odoo, true); assert.equal(plan.headers.cookie, 'session_id=sid_a')
  assert.equal(requestPlan({ ...req(0, { ...upgrade, upgrade: 'WebSocket' }, '/websocket'), method: 'GET' }, registry, token, codec).websocket, true)
  const { upgrade: _upgrade, ...plain } = upgrade
  const { cookie: _cookie, ...anonymous } = upgrade
  for (const [headers, method] of [[upgrade, 'POST'], [upgrade, 'HEAD'], [plain, 'GET'], [{ ...upgrade, upgrade: 'h2c' }, 'GET'], [anonymous, 'GET'], [{ ...anonymous, cookie: 'session_id=sid_a' }, 'GET']]) {
    assert.throws(() => requestPlan({ ...req(0, headers, '/websocket'), method }, registry, token, codec), /forbidden_websocket/)
  }
  assert.throws(() => requestPlan({ ...req(0, { ...upgrade, cookie: `__Host-session_id=${codec.seal('sid_b', targets[1])}` }, '/websocket'), method: 'GET' }, registry, token, codec), /invalid_session/)
  assert.equal(requestPlan(req(0, { cookie }, '/api/v1/me'), registry, token, codec).websocket, false)
})
test('an open socket outlives the recheck while its admission holds and ends when the tenant is disabled', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-socket-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  let requests = 0
  const backend = http.createServer((_req, res) => { requests++; res.end('ok') })
  backend.on('upgrade', (_req, socket) => {
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
    socket.on('data', chunk => socket.write(chunk))
    socket.on('error', () => {})
  })
  const backendUrl = await listen(backend)
  const recheck = 40
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl, socketRecheckMs: recheck })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const cookie = `__Host-session_id=${codec.seal('sid_a', targets[0])}`
  const headers = { host: targets[0].host, cookie, origin: `https://${targets[0].host}` }
  // A request that did not upgrade, another method and an anonymous upgrade never reach Odoo.
  assert.equal((await call(url, '/websocket', headers)).status, 403)
  assert.equal((await call(url, '/websocket', { ...headers, upgrade: 'websocket' })).status, 403)
  assert.equal((await call(url, '/websocket', { ...headers, 'content-type': 'application/json' }, '{}')).status, 403)
  const refused = await new Promise((resolve, reject) => {
    const ws = http.request(new URL('/websocket', url), { headers: { host: targets[0].host, origin: headers.origin, connection: 'Upgrade', upgrade: 'websocket' } })
    ws.on('response', reply => { reply.resume(); resolve(reply.statusCode) })
    ws.on('upgrade', () => reject(Error('anonymous_upgrade_admitted'))); ws.on('error', reject); ws.end()
  })
  assert.equal(refused, 403)
  assert.equal(requests, 0)
  const socket = await new Promise((resolve, reject) => {
    const ws = http.request(new URL('/websocket', url), { headers: { ...headers, connection: 'Upgrade', upgrade: 'websocket' } })
    ws.on('upgrade', (_reply, upgraded) => resolve(upgraded)); ws.on('error', reject); ws.end()
  })
  socket.on('error', () => {})
  const closed = new Promise(resolve => socket.once('close', resolve))
  const echo = text => new Promise(resolve => { socket.once('data', chunk => resolve(chunk.toString())); socket.write(text) })
  await new Promise(resolve => setTimeout(resolve, recheck * 4))
  assert.equal(socket.destroyed, false)
  assert.equal(await echo('still-open'), 'still-open')
  writeFileSync(path, JSON.stringify({ ...registry, targets: targets.map((x, i) => i ? x : { ...x, enabled: false, registryRevision: 2 }) }))
  await closed
  // A peer that only half-closes (FIN) while the upstream keeps its side open (this backend never ends one) must not leave the pair behind.
  writeFileSync(path, JSON.stringify(registry))
  const { connect } = await import('node:net')
  const open = () => new Promise(resolve => guard.getConnections((_error, count) => resolve(count)))
  const before = await open()
  const half = connect(Number(new URL(url).port), '127.0.0.1')
  half.on('error', () => {})
  await new Promise(resolve => {
    half.once('data', () => { half.end(); resolve() })
    half.write(`GET /websocket HTTP/1.1\r\nHost: ${targets[0].host}\r\nCookie: ${cookie}\r\nOrigin: ${headers.origin}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n`)
  })
  const deadline = Date.now() + 2000
  while (await open() > before) {
    assert.ok(Date.now() < deadline, 'the guard must drop a socket whose peer finished')
    await new Promise(resolve => setTimeout(resolve, 10))
  }
})
test('a browser that leaves during the Odoo handshake leaves no upstream socket and no recheck timer', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-handshake-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const pending = []
  let reached
  const backend = http.createServer((_req, res) => res.end('ok'))
  // Odoo is slow to answer: the upgrade stays pending until the test lets it go.
  backend.on('upgrade', (_req, socket) => { socket.on('error', () => {}); socket.on('end', () => socket.destroy()); pending.push(socket); reached?.() })
  const backendUrl = await listen(backend)
  const recheck = 12345
  const intervals = mock.method(globalThis, 'setInterval')
  const cleared = mock.method(globalThis, 'clearInterval')
  t.after(() => { intervals.mock.restore(); cleared.mock.restore() })
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl, socketRecheckMs: recheck })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const { connect } = await import('node:net')
  const handshake = `GET /websocket HTTP/1.1\r\nHost: ${targets[0].host}\r\nCookie: __Host-session_id=${codec.seal('sid_a', targets[0])}\r\nOrigin: https://${targets[0].host}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n`
  const open = () => new Promise(resolve => guard.getConnections((_error, count) => resolve(count)))
  for (const leave of [browser => browser.destroy(), browser => browser.end()]) {
    const arrived = new Promise(resolve => { reached = resolve })
    const browser = connect(Number(new URL(url).port), '127.0.0.1')
    browser.on('error', () => {})
    browser.write(handshake)
    await arrived
    const upstream = pending.pop()
    const closed = new Promise(resolve => upstream.once('close', resolve))
    leave(browser)
    // Odoo answers after the browser has gone: the guard must not pair, time or keep that socket.
    await new Promise(resolve => setTimeout(resolve, 20))
    if (!upstream.destroyed) upstream.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
    await closed
    const deadline = Date.now() + 2000
    while (await open()) {
      assert.ok(Date.now() < deadline, 'the guard must drop the browser socket that left')
      await new Promise(resolve => setTimeout(resolve, 10))
    }
  }
  // A reset leaves before any pairing, so it never starts a recheck; a half-close that Odoo answers anyway starts one and stops it with the pair.
  const started = intervals.mock.calls.filter(call => call.arguments[1] === recheck).map(call => call.result)
  assert.ok(started.length <= 1)
  const stopped = new Set(cleared.mock.calls.map(call => call.arguments[0]))
  for (const timer of started) assert.ok(stopped.has(timer), 'a recheck timer outlived its socket pair')
})
test('public auth bodies other than login stop at one kibibyte', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-auth-body-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const seen = []
  const backend = http.createServer((req, res) => { seen.push(req.url); req.resume(); res.end('ok') })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const headers = { host: targets[0].host, 'content-type': 'application/json' }
  const body = bytes => JSON.stringify({ code: 'x'.repeat(bytes - 11) })
  for (const route of ['/api/auth/verify', '/api/auth/code', '/api/auth/device', '/api/auth/logout', '/api/auth/verify/']) {
    assert.equal((await call(url, route, headers, body(1024))).status, 200, route)
    const refused = await call(url, route, headers, body(1025))
    assert.equal(refused.status, 413, route)
    assert.equal(JSON.parse(refused.text).code, 'payload_too_large')
  }
  assert.equal(seen.length, 5)
  assert.equal((await call(url, '/api/auth/login', headers, body(64 * 1024))).status, 200)
  assert.equal((await call(url, '/api/auth/login', headers, body(64 * 1024 + 1))).status, 413)
})
test('HTTP recovery clears rejected cookies and preserves a newly issued session', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-recovery-'))
  const path = join(root, 'registry.json')
  const current = { ...targets[0], registryRevision: 2 }
  writeFileSync(path, JSON.stringify({ ...registry, targets: [current] }))
  const calls = []
  const freshCookie = `session_id=${codec.seal('fresh_sid', current)}; Path=/; HttpOnly; Secure; SameSite=Lax`
  const backend = http.createServer((req, res) => {
    calls.push({ url: req.url, cookie: req.headers.cookie })
    if (req.url === '/api/auth/login') res.setHeader('set-cookie', [freshCookie])
    res.end('ok')
  })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const headers = { host: current.host, cookie: `__Host-session_id=${codec.seal('old_sid', targets[0])}; locale=ar`, 'content-type': 'application/json' }
  for (const route of ['/login', '/api/auth/logout']) {
    const reply = await call(url, route, headers, route.startsWith('/api/') ? '{}' : undefined)
    assert.equal(reply.status, 200)
    assert.equal(calls.at(-1).cookie, 'locale=ar')
    assert.match(reply.headers['set-cookie'].join(';'), /__Host-session_id=; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=0/)
    assert.equal(reply.headers['cache-control'], 'no-store')
  }
  const login = await call(url, '/api/auth/login', headers, '{}')
  assert.equal(login.status, 200)
  const issued = login.headers['set-cookie'].filter(value => value.includes('session_id='))
  assert.equal(issued.length, 1)
  assert.match(issued[0].replace(`__Host-${freshCookie}; `, ''), /^Max-Age=(?:28800|2879\d)$/)
  const me = await call(url, '/api/v1/me', { host: current.host, cookie: issued[0].split(';')[0] })
  assert.equal(me.status, 200)
  assert.equal(calls.at(-1).cookie, freshCookie.split(';')[0])
  await call(url, '/api/v1/me', { host: current.host, cookie: freshCookie.split(';')[0], 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '2' })
  assert.equal(calls.at(-1).cookie, 'session_id=fresh_sid')
  const before = calls.length
  assert.equal((await call(url, '/api/v1/me', headers)).status, 403)
  assert.equal(calls.length, before)
})
test('the web CSRF header passes to the Nuxt hop only; other x-liwan headers stay forbidden', () => {
  const web = requestPlan(req(0, { 'x-liwan-csrf': 'c'.repeat(48) }, '/api/commercial/v1/branch-quotes'), registry, token, codec)
  assert.equal(web.odoo, false); assert.equal(web.headers['x-liwan-csrf'], 'c'.repeat(48))
  const odoo = requestPlan(req(0, { 'x-liwan-csrf': 'c'.repeat(48), 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }), registry, token, codec)
  assert.equal(odoo.odoo, true); assert.equal(odoo.headers['x-liwan-csrf'], undefined)
  for (const header of ['x-liwan-principal', 'x-liwan-tenant-revision', 'x-liwan-csrf-other']) assert.throws(() => requestPlan(req(0, { [header]: 'forged' }, '/api/commercial/v1/branch-quotes'), registry, token, codec))
})
test('the UI language header passes only on the trusted hop with ar or en and reaches Odoo', () => {
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  for (const value of ['ar', 'en']) {
    const plan = requestPlan(req(0, { ...trusted, 'x-liwan-ui-locale': value }, '/api/v1/me'), registry, token, codec)
    assert.equal(plan.odoo, true)
    assert.equal(plan.headers['x-liwan-ui-locale'], value)
  }
  for (const value of ['fr', 'ar_001', '', 'AR']) assert.throws(() => requestPlan(req(0, { ...trusted, 'x-liwan-ui-locale': value }, '/api/v1/me'), registry, token, codec), /forbidden_header/)
  assert.throws(() => requestPlan(req(0, { 'x-liwan-ui-locale': 'ar' }, '/api/v1/me'), registry, token, codec), /forbidden_header/)
})
test('the visitor address the edge sets reaches the web server on every route, unchanged', () => {
  const cookie = `__Host-session_id=${codec.seal('sid_a', targets[0])}`
  const signedIn = ['/api/v1/me', '/api/v1/leads?q=x', '/api/v1/integrations/x', '/dashboard', '/']
  const open = ['/login', '/api/auth/login', '/api/v1/public/account/x', '/api/invitations/check', '/api/invitations/accept', '/api/commercial/payment-callback?attempt=x', '/api/commercial/v1/deletion/request']
  for (const [paths, headers] of [[signedIn, { cookie }], [open, {}]]) for (const path of paths) {
    for (const address of ['203.0.113.7', '2001:db8::7', '::ffff:203.0.113.7']) {
      const plan = requestPlan(req(0, { ...headers, 'x-liwan-client-ip': address }, path), registry, token, codec)
      assert.deepEqual([plan.odoo, plan.headers['x-liwan-client-ip']], [false, address], path)
    }
    const without = requestPlan(req(0, headers, path), registry, token, codec)
    assert.deepEqual([without.odoo, 'x-liwan-client-ip' in without.headers], [false, false], path)
  }
})
test('no hop to Odoo carries the visitor address, the integration namespace and the sign-in excepted', () => {
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  const sealed = `session_id=${codec.seal('sid_a', targets[0])}`
  const browser = { cookie: `__Host-${sealed}` }
  const hops = [
    ['/api/v1/me', { ...trusted, cookie: sealed }], ['/api/v1/public/account/x', trusted], ['/api/v1/integrations/x', trusted],
    ...['code', 'verify', 'device'].map(action => [`/api/v1/auth/${action}`, trusted, 'POST']), ['/web/session/destroy', { ...trusted, cookie: sealed }, 'POST'],
    ['/api/v1/admin/tenant-export/7/download', browser], ['/web/binary/company_logo?company=1&v=0123456789ab', browser],
    ['/web/image/res.company/1/logo/32x32?v=0123456789ab', browser], ['/web/image/hr.employee/1/avatar_128', browser],
    ['/websocket', { ...browser, upgrade: 'websocket', origin: `https://${targets[0].host}` }],
  ]
  for (const [path, headers, method = 'GET'] of hops) {
    const plan = requestPlan({ ...req(0, { ...headers, 'x-liwan-client-ip': '203.0.113.7' }, path), method }, registry, token, codec)
    assert.deepEqual([plan.odoo, 'x-liwan-client-ip' in plan.headers], [true, false], path)
  }
  const integration = requestPlan(req(0, { ...trusted, 'x-liwan-client-ip': '203.0.113.7' }, '/api/v1/integration/crm/leads'), registry, token, codec)
  assert.deepEqual([integration.odoo, integration.headers['x-liwan-client-ip']], [true, '203.0.113.7'])
})
const signInRoute = '/web/session/authenticate'
const visitorAddress = '203.0.113.7'
const rememberedDevice = 'liwan_device=synthetic-device-token-0123456789'
const sealedSession = () => `session_id=${codec.seal('sid_a', targets[0])}`
/** What one POST of a sign-in hop leaves with: whether it goes to Odoo, its address and its cookies. */
const forwarded = (url, headers, method = 'POST') => {
  const plan = requestPlan({ ...req(0, headers, url), method }, registry, token, codec)
  return [plan.odoo, plan.headers['x-liwan-client-ip'], plan.headers.cookie]
}
test('the trusted sign-in gives Odoo the visitor address, the session it replaces and the remembered device', () => {
  const sealed = sealedSession()
  for (const address of [visitorAddress, '2001:db8::7']) {
    const headers = { ...trustedJson, 'x-liwan-client-ip': address }
    assert.deepEqual(forwarded(signInRoute, { ...headers, cookie: `locale=ar; ${rememberedDevice}; ${sealed}; other=value` }), [true, address, `session_id=sid_a; ${rememberedDevice}`])
    assert.deepEqual(forwarded(signInRoute, { ...headers, cookie: rememberedDevice }), [true, address, rememberedDevice])
  }
})
test('the browser\'s login call gives the web server the visitor address and the remembered device', () => {
  const sealed = sealedSession()
  const headers = { ...browserJson, 'x-liwan-client-ip': visitorAddress }
  assert.deepEqual(forwarded('/api/auth/login', { ...headers, cookie: `__Host-${sealed}; __Host-${rememberedDevice}; locale=ar` }), [false, visitorAddress, `${sealed}; ${rememberedDevice}; locale=ar`])
  assert.deepEqual(forwarded('/api/auth/login', { ...headers, cookie: `__Host-${rememberedDevice}` }), [false, visitorAddress, rememberedDevice])
})
test('another method or spelling of a sign-in hop gets neither the remembered device nor, toward Odoo, the address', () => {
  const sealed = sealedSession()
  const trusted = { ...trustedJson, 'x-liwan-client-ip': visitorAddress, cookie: `${sealed}; ${rememberedDevice}` }
  for (const [url, method] of [[signInRoute, 'GET'], [signInRoute, 'PUT'], [signInRoute, 'DELETE'], [`${signInRoute}?x=1`, 'POST'], [`${signInRoute}?`, 'POST'], [`${signInRoute}#x`, 'POST'],
    ['/web/./session/authenticate', 'POST'], ['/web/x/../session/authenticate', 'POST'], ['/web/session/destroy', 'POST'], ['/api/v1/me', 'POST'], ['/api/v1/auth/verify', 'POST'], ['/api/v1/auth/code', 'POST']]) {
    assert.deepEqual(forwarded(url, trusted, method), [true, undefined, 'session_id=sid_a'], `${method} ${url}`)
  }
  const browser = { ...browserJson, cookie: `__Host-${sealed}; __Host-${rememberedDevice}` }
  for (const [url, method] of [['/api/auth/login', 'GET'], ['/api/auth/login', 'PUT'], ['/api/auth/login/', 'POST'], ['/api/auth/login/extra', 'POST'], ['/api/auth/./login', 'POST'], ['/api/auth/x/../login', 'POST'],
    ['/api/auth/%6cogin', 'POST'], ['/API/auth/login', 'POST'], ['/api/auth/login#x', 'POST'], ['/login', 'POST'], ['/login', 'GET'], ['/api/auth/code', 'POST'], ['/api/auth/verify', 'POST']]) {
    assert.deepEqual(forwarded(url, browser, method), [false, undefined, sealed], `${method} ${url}`)
  }
  // Each hop has its own route: neither side reaches the other's.
  assert.throws(() => forwarded(signInRoute, browser), /forbidden_route/)
  assert.deepEqual(forwarded('/api/auth/login', { ...trustedJson, cookie: rememberedDevice }), [false, undefined, undefined])
})
test('two, malformed or planted device pairs give a sign-in hop no device', () => {
  const sealed = sealedSession()
  const other = 'liwan_device=another-device-token-0123456789'
  const malformed = ['liwan_device=', 'liwan_device=short', `liwan_device=${'a'.repeat(257)}`, 'liwan_device="synthetic-device-token-0123456789"']
  for (const devices of [[rememberedDevice, other], [rememberedDevice, rememberedDevice], [rememberedDevice, 'liwan_device=short'], ...malformed.map(pair => [pair])]) {
    assert.deepEqual(forwarded(signInRoute, { ...trustedJson, cookie: [sealed, ...devices].join('; ') }), [true, undefined, 'session_id=sid_a'], devices.join('; '))
    assert.deepEqual(forwarded('/api/auth/login', { ...browserJson, cookie: [sealed, ...devices].map(pair => `__Host-${pair}`).join('; ') }), [false, undefined, sealed], devices.join('; '))
  }
  for (const name of lookalikes('liwan_device')) {
    const planted = `${name}=planted-device-token-0123456789`
    assert.deepEqual(forwarded('/api/auth/login', { ...browserJson, cookie: planted }), [false, undefined, undefined], JSON.stringify(name))
    assert.deepEqual(forwarded('/api/auth/login', { ...browserJson, cookie: `${planted}; __Host-${rememberedDevice}` }), [false, undefined, rememberedDevice], JSON.stringify(name))
  }
  // The trusted hop speaks Odoo's own name only.
  assert.deepEqual(forwarded(signInRoute, { ...trustedJson, cookie: `__Host-${rememberedDevice}` }), [true, undefined, ''])
})
test('a dead session on the login call is cleared without losing the remembered device', () => {
  const dead = [codec.seal('sid_b', targets[1]), sessionCodec(keys, 'test', () => 0).seal('sid_a', targets[0]), 'raw', `${codec.seal('sid_a', targets[0])}; __Host-session_id=raw`]
  for (const envelope of dead) {
    const cookie = `__Host-session_id=${envelope}; __Host-${rememberedDevice}; locale=ar`
    const plan = requestPlan({ ...req(0, { ...browserJson, 'x-liwan-client-ip': visitorAddress, cookie }, '/api/auth/login'), method: 'POST' }, registry, token, codec)
    assert.deepEqual([plan.clearSession, plan.signedIn, plan.headers.cookie, plan.headers['x-liwan-client-ip']], [true, false, `${rememberedDevice}; locale=ar`, visitorAddress])
  }
})
test('on the wire a sign-in hop forwards no client forwarding header, works without address or device, and its reply sets no device cookie', async t => {
  const received = []
  const { url } = await serveIssuing(t, [issuedSession, `${rememberedDevice}; Path=/; Max-Age=2592000`], (request, res) => { received.push(request.headers); res.end('ok') })
  const forged = { 'X-Forwarded-For': '198.51.100.9', 'X-Forwarded-Host': 'evil.test', 'X-Forwarded-Proto': 'http', Forwarded: 'for=198.51.100.9' }
  for (const [path, base, prefix] of [['/api/auth/login', browserJson, '__Host-'], [signInRoute, trustedJson, '']]) {
    for (const identity of [{}, { 'X-Liwan-Client-Ip': visitorAddress, cookie: `${prefix}${rememberedDevice}` }]) {
      const reply = await call(url, path, { ...base, ...forged, ...identity }, '{}')
      assert.equal(reply.status, 200, path)
      const headers = received.pop()
      assert.deepEqual(Object.keys(headers).filter(name => /^(?:forwarded$|x-forwarded-)/.test(name)), [], path)
      assert.deepEqual([headers['x-liwan-client-ip'], headers.cookie || undefined], identity.cookie ? [visitorAddress, rememberedDevice] : [undefined, undefined], path)
      assert.ok(!(reply.headers['set-cookie'] ?? []).some(cookie => cookie.includes('liwan_device=')), path)
    }
  }
  assert.deepEqual(openedSessions(await call(url, signInRoute, trustedJson, '{}')), [['session_id', 'issued_sid']])
})
test('a visitor address that is not one plain address is refused on the wire, in every spelling of the header, and reaches no hop', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-address-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const seen = []
  const backend = http.createServer((request, res) => { seen.push(request.headers); res.end('ok') })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, prospectHost: 'app.liwan.test', keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close(); rmSync(root, { recursive: true }) })
  const address = '203.0.113.7'
  const refused = [
    ...['', 'not-an-ip', `${address}:443`, '[2001:db8::7]', `${address}, 127.0.0.1`, `${address} 127.0.0.1`, '203.0.113.07', '203.0.113.0/24', 'fe80::1%eth0', `fe80::1%${'a'.repeat(4096)}`, '1'.repeat(4096)]
      .map(value => ({ 'X-Liwan-Client-Ip': value })),
    { 'X-Liwan-Client-Ip': [address, address] }, { 'X-LIWAN-CLIENT-IP': [address, '127.0.0.1'] },
    ...['X_Liwan_Client_Ip', 'x-liwan_client-ip', 'X_LIWAN-CLIENT-IP', 'X-Liwan-Client-Ip-2', 'X-Liwan-Client'].map(name => ({ 'X-Liwan-Client-Ip': address, [name]: '127.0.0.1' })),
  ]
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  const requests = [['/api/v1/me'], ['/dashboard'], ['/web/image/hr.employee/1/avatar_128'], ['/api/auth/login', {}, '{}'], ['/web/session/authenticate', trusted, '{}']]
  for (const headers of refused) for (const [target, hop, body] of requests) {
    const response = await call(url, target, { host: targets[0].host, 'content-type': 'application/json', ...hop, ...headers }, body)
    assert.deepEqual([response.status, response.text], [403, 'tenant_boundary_rejected'], `${target} ${JSON.stringify(headers).slice(0, 120)}`)
  }
  assert.equal(seen.length, 0)
  // Any casing of the one real header is the same header.
  assert.equal((await call(url, '/api/v1/me', { host: targets[0].host, 'X-LIWAN-CLIENT-IP': address })).status, 200)
  assert.equal(seen.pop()['x-liwan-client-ip'], address)
  // The common host: a page takes no address, so it answers without one; a lookalike name is refused there as well.
  for (const value of [address, 'not-an-ip', [address, address]]) {
    assert.equal((await call(url, '/find-workspace', { host: 'app.liwan.test', 'X-Liwan-Client-Ip': value })).status, 200)
    assert.equal('x-liwan-client-ip' in seen.pop(), false)
  }
  assert.equal((await call(url, '/find-workspace', { host: 'app.liwan.test', X_Liwan_Client_Ip: address })).status, 403)
  assert.equal(seen.length, 0)
})
test('the expected user and company headers pass as plain bounded ids and reach Odoo only on /api/v1/', () => {
  const expected = { 'x-liwan-expected-user-id': '7', 'x-liwan-expected-company-id': '9007199254740991' }
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
  const web = requestPlan(req(0, expected, '/api/finance/fiscal-setup'), registry, token, codec)
  assert.equal(web.odoo, false)
  for (const [name, value] of Object.entries(expected)) assert.equal(web.headers[name], value)
  const odoo = requestPlan(req(0, { ...trusted, ...expected }, '/api/v1/finance/fiscal-setup'), registry, token, codec)
  assert.equal(odoo.odoo, true)
  for (const [name, value] of Object.entries(expected)) assert.equal(odoo.headers[name], value)
  const session = requestPlan(req(0, { ...trusted, ...expected }, '/web/session/destroy'), registry, token, codec)
  assert.equal(session.odoo, true)
  for (const name of Object.keys(expected)) assert.equal(session.headers[name], undefined)
  for (const name of Object.keys(expected)) {
    for (const value of ['', '0', '-1', '01', '1.5', '1e3', ' 1', '1 ', '+1', '9007199254740992', '12345678901234567', '1, 2']) {
      assert.throws(() => requestPlan(req(0, { ...trusted, [name]: value }, '/api/v1/finance/fiscal-setup'), registry, token, codec), /forbidden_header/)
      assert.throws(() => requestPlan(req(0, { [name]: value }, '/api/finance/fiscal-setup'), registry, token, codec), /forbidden_header/)
    }
  }
  assert.throws(() => requestPlan(req(0, { 'x-liwan-expected-tenant-id': '1' }, '/api/finance/fiscal-setup'), registry, token, codec), /forbidden_header/)
})
test('guard denies bootstrap hosts and serves the first publication without restart', async t => {
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-guard-empty-')), 'registry.json')
  const bootstrap = { schemaVersion: 1, snapshotRevision: 0, targets: [] }
  writeFileSync(path, JSON.stringify(bootstrap))
  const backend = http.createServer((_req, res) => res.end('first tenant'))
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  for (const host of [targets[0].host, 'unknown.example.test']) {
    const result = await call(url, '/api/v1/me', { host })
    assert.equal(result.status, 403)
  }
  const published = mutateRegistry(bootstrap, targets[0], { actor: 'operator', canManageRegistry: true }, 0)
  writeFileSync(path, JSON.stringify(published.registry))
  const result = await call(url, '/api/v1/me', { host: targets[0].host })
  assert.equal(result.status, 200)
  assert.equal(result.text, 'first tenant')
})

test('a publication barrier answers 503 with a machine-readable code, not a boundary refusal', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-barrier-'))
  const path = join(root, 'registry.json')
  writeFileSync(path, JSON.stringify(registry))
  writeFileSync(`${path}.pending`, 'registry publication pending\n')
  const backend = http.createServer((_req, res) => res.end('must not be reached'))
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  const lines = []
  const error = mock.method(console, 'error', line => lines.push(line))
  t.after(() => { error.mock.restore(); guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const response = await call(url, '/api/v1/me', { host: targets[0].host })
  assert.equal(response.status, 503)
  assert.match(response.headers['content-type'], /^application\/json/)
  assert.deepEqual(JSON.parse(response.text), {
    code: 'tenant_registry_unavailable',
    message: 'The tenant registry is not currently published. The service is unavailable, not refusing this tenant.',
  })
  // The stuck barrier is logged once with its own reason code, so a monitor can tell it from a tenant refusal.
  assert.deepEqual(lines.map(line => JSON.parse(line)), [{ event: 'tenant_boundary_rejected', reason: 'tenant_registry_unavailable', method: 'GET', path: '/api/v1/me', host: targets[0].host }])
  // The barrier is not a per-host decision: every host is unavailable, not refused.
  for (const host of [targets[1].host, 'unknown.example.test']) assert.equal((await call(url, '/api/v1/me', { host })).status, 503)
  rmSync(`${path}.pending`)
  assert.equal((await call(url, '/api/v1/me', { host: targets[0].host })).status, 200)
})

test('unknown hosts and forged headers stay 403 tenant_boundary_rejected', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-refusal-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const backend = http.createServer((_req, res) => res.end('ok'))
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  for (const headers of [{ host: 'unknown.example.test' }, { host: targets[0].host, 'x-liwan-client-ip': 'forged' }, { host: targets[0].host, 'x-odoo-database': 'db_1' }]) {
    const response = await call(url, '/api/v1/me', headers)
    assert.equal(response.status, 403)
    assert.match(response.headers['content-type'], /^text\/plain/)
    assert.equal(response.text, 'tenant_boundary_rejected')
  }
})

// Body credits are four per hop pool: four hung forwards would admit nothing else if a departed caller kept them.
const BODY_CREDITS = 4
const settle = async () => { for (let turn = 0; turn < 50; turn++) await new Promise(resolve => setImmediate(resolve)) }
async function hungGuard(t) {
  const path = join(mkdtempSync(join(tmpdir(), 'liwan-guard-hung-')), 'registry.json')
  writeFileSync(path, JSON.stringify(registry))
  const hung = []
  let closed = 0
  const backend = http.createServer((req, res) => {
    req.resume()
    req.once('end', () => { if (req.headers['x-test-hang']) { hung.push({ res }); res.once('close', () => { closed++ }) } else res.end('ok') })
  })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { mock.timers.reset(); guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const hang = async (route, headers) => {
    const clients = Array.from({ length: BODY_CREDITS }, () => {
      const client = http.request(new URL(route, url), { method: 'POST', headers: { host: targets[0].host, 'content-type': 'application/json', 'x-test-hang': '1', ...headers } })
      client.on('error', () => {})
      client.end('{}')
      return client
    })
    while (hung.length < BODY_CREDITS) await new Promise(resolve => setImmediate(resolve))
    return { clients, upstreamClosed: () => closed, hung }
  }
  return { url, hang }
}

test('a departed external caller cannot pin body credits behind a hung auth target', async t => {
  const { url, hang } = await hungGuard(t)
  const { clients, upstreamClosed } = await hang('/api/auth/login', {})
  for (const client of clients) client.destroy()
  const next = await call(url, '/api/auth/login', { host: targets[0].host, 'content-type': 'application/json' }, '{}')
  assert.equal(next.status, 200)
  await settle()
  assert.equal(upstreamClosed(), BODY_CREDITS)
})

test('a departed internal caller keeps its credit for one deadline, then the hung target is cancelled', async t => {
  const { url, hang } = await hungGuard(t)
  mock.timers.enable({ apis: ['setTimeout'] })
  const { clients, upstreamClosed } = await hang('/api/v1/hang', { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' })
  for (const client of clients) client.destroy()
  await settle()
  assert.equal(upstreamClosed(), 0)
  mock.timers.tick(15_000)
  mock.timers.reset()
  await settle()
  assert.equal(upstreamClosed(), BODY_CREDITS)
  const next = await call(url, '/api/v1/me', { host: targets[0].host, 'content-type': 'application/json', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }, '{}')
  assert.equal(next.status, 200)
})

test('a write whose caller stays connected is not cancelled', async t => {
  const { url, hang } = await hungGuard(t)
  const { clients, upstreamClosed, hung } = await hang('/api/auth/login', {})
  await settle()
  assert.equal(upstreamClosed(), 0)
  const replies = clients.map(client => new Promise(resolve => client.once('response', reply => { reply.resume(); resolve(reply.statusCode) })))
  for (const { res } of hung) res.end('late')
  assert.deepEqual(await Promise.all(replies), Array(BODY_CREDITS).fill(200))
})

const prospect = (url, headers = {}, method = 'GET', host = 'app.liwan.test') => ({ headers: { host, ...headers }, url, method })
test('the LiwanOS public host serves only the payment-done page, the payment relay and assets, with the token injected', () => {
  for (const [url, method] of [['/payment-done', 'GET'], ['/payment-done?result=paid', 'HEAD'], ['/api/commercial/payment-callback?attempt=x', 'GET'], ['/api/commercial/payment-callback?attempt=x', 'POST'], ['/_nuxt/entry.abc.js', 'GET'], ['/email/mark.png', 'GET'], ['/email/sadu-tile.png', 'HEAD']]) {
    const relay = url.startsWith('/api/commercial/payment-callback')
    const plan = prospectPlan(prospect(url, { cookie: 'session_id=raw', authorization: 'Bearer x', 'x-liwan-csrf': 'c', ...(relay ? { 'x-liwan-client-ip': '192.0.2.9' } : {}) }, method), 'app.liwan.test', token)
    assert.equal(plan.prospect, true); assert.equal(plan.tenant, null); assert.equal(plan.odoo, false); assert.equal(plan.internal, false)
    assert.equal(plan.headers['x-liwan-proxy-token'], token)
    for (const name of ['cookie', 'authorization', 'x-liwan-csrf']) assert.equal(plan.headers[name], undefined)
    // The payment return carries the visitor address the edge set, and no other route does.
    assert.equal(plan.headers['x-liwan-client-ip'], relay ? '192.0.2.9' : undefined)
    assert.equal(plan.headers.host, 'app.liwan.test'); assert.equal(plan.path, url)
  }
  for (const headers of [{}, { 'x-liwan-client-ip': 'nope' }]) assert.throws(() => prospectPlan(prospect('/api/commercial/payment-callback?attempt=x', headers), 'app.liwan.test', token), /forbidden_route/)
  assert.equal(prospectPlan(prospect('/payment-done', {}, 'GET', 'APP.liwan.test'), 'app.liwan.test', token).prospect, true)
})
test('the public host drops client forwarding headers and refuses the other forged routing headers', () => {
  const routes = [['/payment-done', {}, 'GET'], ['/api/commercial/public/human-check', {}, 'POST'], ['/api/invitations/find-workspace', { 'x-liwan-client-ip': '192.0.2.9' }, 'POST']]
  for (const [url, edge, method] of routes) {
    assert.equal(prospectPlan(prospect(url, edge, method), 'app.liwan.test', token).path, url)
    for (const forwarding of [{ 'x-forwarded-for': '192.0.2.99' }, { 'x-forwarded-host': 'evil' }, { 'x-forwarded-proto': 'https' }, { forwarded: 'for=192.0.2.99' }]) {
      const plan = prospectPlan(prospect(url, { ...edge, ...forwarding }, method), 'app.liwan.test', token)
      assert.equal(plan.path, url)
      assert.deepEqual(Object.keys(plan.headers).filter(name => /^(forwarded$|x-forwarded-)/i.test(name)), [], `${url} ${Object.keys(forwarding)}`)
    }
    for (const forged of [{ 'x-odoo-dbfilter': 'x' }, { 'x-openerp-session-id': 'x' }, { 'x-liwan-proxy-token': 'forged' }, { 'x-liwan-tenant-revision': '1' }]) {
      assert.throws(() => prospectPlan(prospect(url, { ...edge, ...forged }, method), 'app.liwan.test', token), /forbidden_header/, `${url} ${Object.keys(forged)}`)
    }
  }
  // The edge sets the visitor address on every request: a route that takes none drops it and still answers.
  for (const [url, method] of [['/payment-done', 'GET'], ['/login', 'GET'], ['/_nuxt/entry.abc.js', 'GET'], ['/api/commercial/public/human-check', 'POST']]) {
    const plan = prospectPlan(prospect(url, { 'x-liwan-client-ip': '192.0.2.9' }, method), 'app.liwan.test', token)
    assert.deepEqual([plan.path, 'x-liwan-client-ip' in plan.headers], [url, false])
  }
  // The retired sign-up client header is a forgery everywhere, on the routes that took it before and on the ones that never did.
  for (const [url, method, edge] of [['/api/invitations/find-workspace', 'POST', { 'x-liwan-client-ip': '192.0.2.9' }], ['/api/commercial/public/human-check', 'POST', {}], ['/payment-done', 'GET', {}]]) {
    assert.throws(() => prospectPlan(prospect(url, { ...edge, 'x-liwan-signup-client': '192.0.2.77' }, method), 'app.liwan.test', token), /forbidden_header/, url)
  }
})
test('the public host refuses everything else, and other hosts never take the prospect route', () => {
  for (const [url, method] of [['/api/v1/me', 'GET'], ['/logout', 'GET'], ['/api/commercial/v1/subscription', 'GET'], ['/payment-done', 'POST'], ['/api/commercial/payment-callback', 'PUT'], ['/_nuxt/', 'GET'], ['/_nuxt/../api/v1/me', 'GET'], ['/email/other.png', 'GET'], ['/email/mark.png', 'POST'], ['/payment-done/../logout', 'GET'], ['/payment-done?db=x', 'GET'], ['//evil.test/payment-done', 'GET'], ['/websocket', 'GET']]) {
    assert.throws(() => prospectPlan(prospect(url, {}, method), 'app.liwan.test', token), undefined, `${method} ${url}`)
  }
  assert.throws(() => prospectPlan(prospect('/payment-done'), 'app.liwan.test', 'short'), /invalid_proxy_token/)
  // Not the prospect host: null, so the tenant boundary decides (an unknown host is refused there).
  assert.equal(prospectPlan(prospect('/payment-done', {}, 'GET', 'acme.liwan.test'), 'app.liwan.test', token), null)
  assert.equal(prospectPlan(prospect('/payment-done'), undefined, token), null)
  assert.throws(() => requestPlan(prospect('/payment-done', {}, 'GET', 'unknown.test'), registry, token, codec))
  assert.throws(() => requestPlan(prospect('/payment-done'), registry, token, codec))
})
test('guard logs one structured line per refused route or header without secrets or query strings', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-audit-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const backend = http.createServer((_, res) => res.end('ok'))
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  const lines = []
  mock.method(console, 'error', line => lines.push(line))
  t.after(() => { mock.restoreAll(); guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const secret = 'synthetic-cookie-marker'
  assert.equal((await call(url, '/web/content/1?' + new URLSearchParams({ access_token: secret }), { host: targets[0].host, cookie: 'session_id=' + secret })).status, 403)
  assert.equal((await call(url, '/api/v1/me', { host: targets[0].host, 'x-liwan-db': secret, authorization: 'Bearer ' + secret })).status, 403)
  const events = lines.map(line => JSON.parse(line))
  assert.deepEqual(events.map(e => [e.event, e.reason, e.method, e.path, e.host]), [
    ['tenant_boundary_rejected', 'forbidden_route', 'GET', '/web/content/1', targets[0].host],
    ['tenant_boundary_rejected', 'forbidden_header', 'GET', '/api/v1/me', targets[0].host]
  ])
  assert.ok(!lines.join('\n').includes(secret))
})
test('guard logs the websocket upgrade refusal once and redacts token path segments', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-audit-ws-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const backend = http.createServer((_, res) => res.end('ok'))
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  const lines = []
  mock.method(console, 'error', line => lines.push(line))
  t.after(() => { mock.restoreAll(); guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const secret = 'synthetic-Token-Marker0123456789'
  await new Promise((resolve, reject) => {
    const ws = http.request(new URL('/api/v1/public/inbox/catalog/images/7/' + secret + '?x=' + secret, url), { headers: { host: targets[0].host, 'x-liwan-db': secret, connection: 'Upgrade', upgrade: 'websocket' } })
    ws.on('response', res => { assert.equal(res.statusCode, 403); res.resume(); res.on('end', resolve) })
    ws.on('upgrade', () => reject(Error('upgrade_must_be_refused')))
    ws.on('error', reject); ws.end()
  })
  const events = lines.map(line => JSON.parse(line))
  assert.deepEqual(events.map(e => [e.event, e.reason, e.method, e.path, e.host]), [
    ['tenant_boundary_rejected', 'forbidden_header', 'GET', '/api/v1/public/inbox/catalog/images/7/*', targets[0].host]
  ])
  assert.ok(!lines.join('\n').includes(secret))
})

// The restore registry: a separate file of restore targets, served by restore-odoo, read per request for restore hosts only.
const approvalHex = (n = 1) => String(n).padStart(32, '0')
const restoreTarget = (n = 1, over = {}) => ({ host: `r${approvalHex(n)}.restore.example.test`, tenantId: `r${approvalHex(n)}`, database: `liwan_scratch_${approvalHex(n)}`, filestore: `liwan_scratch_${approvalHex(n)}`, enabled: true, registryRevision: 1, ...over })
const restoreRegistry = (...list) => ({ schemaVersion: 1, snapshotRevision: list.length, targets: list })
function restoreStack({ main = registry, restore } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-restore-'))
  const registryPath = join(root, 'registry.json')
  const restoreRegistryPath = join(root, 'restore', 'registry.json')
  mkdirSync(join(root, 'restore'))
  writeFileSync(registryPath, JSON.stringify(main))
  if (restore !== undefined) writeFileSync(restoreRegistryPath, typeof restore === 'string' ? restore : JSON.stringify(restore))
  return { registryPath, restoreRegistryPath }
}
const restoreReq = (host, headers = {}, url = '/api/v1/me') => ({ headers: { host, ...headers }, url })
const internal = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }

test('a published restore host resolves to its own database and gets the same plan as a tenant host', () => {
  const restore = restoreTarget()
  const paths = restoreStack({ restore: restoreRegistry(restore) })
  const { registry: combined, restoreTenantIds } = readRegistries(paths, restore.host)
  assert.deepEqual([...restoreTenantIds], [restore.tenantId])
  const plan = requestPlan(restoreReq(restore.host, internal), combined, token, codec)
  assert.equal(plan.tenant.database, restore.database)
  assert.equal(plan.odoo, true)
  assert.equal(plan.headers.host, restore.database)
  // A tenant host keeps its own tenant and is not marked as a restore target.
  const tenant = readRegistries(paths, targets[0].host)
  assert.equal(tenant.restoreTenantIds.size, 0)
  assert.equal(requestPlan(req(0, internal), tenant.registry, token, codec).tenant.database, targets[0].database)
})

test('a restore host gets no route that a tenant host does not get', () => {
  const restore = restoreTarget()
  const { registry: combined } = readRegistries(restoreStack({ restore: restoreRegistry(restore) }), restore.host)
  for (const path of ['/web/database/list', '/web/session/authenticate', '/jsonrpc', '/xmlrpc/2/object', '/api/v1/me?db=other', '/websocket?session_id=raw', '/report/pdf/x', '/odoo']) {
    assert.throws(() => requestPlan(restoreReq(restore.host, {}, path), combined, token, codec), undefined, path)
  }
  for (const header of ['x-odoo-database', 'x-openerp-session-id', 'x-liwan-client-ip']) {
    assert.throws(() => requestPlan(restoreReq(restore.host, { [header]: 'forged' }), combined, token, codec), undefined, header)
  }
  // The proxy token is still required for the Odoo hop and a stale revision is still refused.
  assert.equal(requestPlan(restoreReq(restore.host), combined, token, codec).odoo, false)
  assert.throws(() => requestPlan(restoreReq(restore.host, { ...internal, 'x-liwan-tenant-revision': '2' }), combined, token, codec))
  assert.throws(() => requestPlan(restoreReq(restore.host, { cookie: `__Host-session_id=${codec.seal('sid', targets[0])}` }), combined, token, codec))
})

test('an absent restore registry means no restore targets and never touches the tenant registry', () => {
  const paths = restoreStack()
  const restore = restoreTarget()
  const { registry: combined, restoreTenantIds } = readRegistries(paths, restore.host)
  assert.equal(restoreTenantIds.size, 0)
  assert.throws(() => requestPlan(restoreReq(restore.host, internal), combined, token, codec), /tenant_host_unavailable/)
  assert.doesNotThrow(() => requestPlan(req(0, internal), readRegistries(paths, targets[0].host).registry, token, codec))
  assert.doesNotThrow(() => readRegistries({ registryPath: paths.registryPath }, targets[0].host))
})

test('a broken restore registry denies restore hosts and leaves every tenant host served', () => {
  const restore = restoreTarget()
  const other = restoreTarget(2)
  const clashes = {
    malformed: '{ not json',
    wrong_schema: JSON.stringify({ schemaVersion: 2, snapshotRevision: 1, targets: [restore] }),
    database_is_not_filestore: JSON.stringify(restoreRegistry({ ...restore, filestore: 'liwan_scratch_other' })),
    duplicate_host_inside: JSON.stringify({ schemaVersion: 1, snapshotRevision: 2, targets: [restore, { ...other, host: restore.host }] }),
    carries_a_tenant_host: JSON.stringify(restoreRegistry(restore, { ...targets[0] })),
    reuses_a_tenant_database: JSON.stringify(restoreRegistry({ ...restore, database: targets[0].database, filestore: targets[0].database })),
    reuses_a_tenant_id: JSON.stringify(restoreRegistry({ ...restore, tenantId: targets[0].tenantId })),
  }
  for (const [name, content] of Object.entries(clashes)) {
    const paths = restoreStack({ restore: content })
    assert.throws(() => readRegistries(paths, restore.host), /restore_registry_unavailable/, name)
    assert.throws(() => readRegistries(paths, other.host), /restore_registry_unavailable/, name)
    assert.equal(readRegistries(paths, targets[3].host).registry.targets.length, targets.length, name)
  }
  // A half-published file (barrier present) is unavailable even when the file itself is valid.
  const paths = restoreStack({ restore: restoreRegistry(restore) })
  writeFileSync(`${paths.restoreRegistryPath}.pending`, '')
  assert.throws(() => readRegistries(paths, restore.host), /restore_registry_unavailable/)
  assert.doesNotThrow(() => readRegistries(paths, targets[0].host))
  // The barrier also blocks an absent file: nothing is published, but the writer was interrupted.
  const barrierOnly = restoreStack()
  writeFileSync(`${barrierOnly.restoreRegistryPath}.pending`, '')
  assert.throws(() => readRegistries(barrierOnly, restore.host), /restore_registry_unavailable/)
})

test('a broken tenant registry still denies everything, restore hosts included', () => {
  const restore = restoreTarget()
  const paths = restoreStack({ main: { schemaVersion: 1, snapshotRevision: 1, targets: [targets[0], { ...targets[1], host: targets[0].host }] }, restore: restoreRegistry(restore) })
  assert.throws(() => readRegistries(paths, restore.host))
  assert.throws(() => readRegistries(paths, targets[0].host))
})

test('a host shared by both registries is refused for the restore host only', () => {
  const restore = restoreTarget()
  const shared = { ...targets[0], host: restore.host }
  const paths = restoreStack({ main: { ...registry, targets: [shared, ...targets.slice(1)] }, restore: restoreRegistry(restore) })
  assert.throws(() => readRegistries(paths, restore.host), /restore_registry_unavailable/)
  assert.equal(readRegistries(paths, targets[1].host).registry.targets.length, targets.length)
})

test('the guard sends a restore host to restore-odoo and tenant hosts to the tenant Odoo, re-reading the file per request', async t => {
  const restore = restoreTarget()
  const paths = restoreStack({ restore: restoreRegistry(restore) })
  const seen = []
  const backend = name => http.createServer((request, res) => { seen.push([name, request.headers.host]); res.end(name) })
  const odoo = backend('odoo'), web = backend('web'), restoreOdoo = backend('restore-odoo')
  const [odooUrl, webUrl, restoreOdooUrl] = [await listen(odoo), await listen(web), await listen(restoreOdoo)]
  const guard = createGuard({ ...paths, proxyToken: token, keys, activeKid: 'test', odooUrl, webUrl, wsUrl: odooUrl, restoreOdooUrl, restoreWsUrl: restoreOdooUrl })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); for (const server of [odoo, web, restoreOdoo]) { server.closeAllConnections(); server.close() } })
  assert.equal((await call(url, '/api/v1/me', { host: restore.host, ...internal })).text, 'restore-odoo')
  assert.equal((await call(url, '/login', { host: restore.host })).text, 'web')
  assert.equal((await call(url, '/api/v1/me', { host: targets[0].host, ...internal })).text, 'odoo')
  assert.deepEqual(seen, [['restore-odoo', restore.database], ['web', restore.host], ['odoo', targets[0].database]])
  for (const path of ['/web/database/list', '/jsonrpc']) assert.equal((await call(url, path, { host: restore.host })).status, 403)
  // A republished file is seen by the next request; an emptied or broken file denies the restore host at once.
  writeFileSync(paths.restoreRegistryPath, JSON.stringify(restoreRegistry(restore, restoreTarget(2))))
  assert.equal((await call(url, '/api/v1/me', { host: restoreTarget(2).host, ...internal })).text, 'restore-odoo')
  writeFileSync(paths.restoreRegistryPath, '{ not json')
  assert.equal((await call(url, '/api/v1/me', { host: restore.host, ...internal })).status, 403)
  assert.equal((await call(url, '/api/v1/me', { host: targets[0].host, ...internal })).text, 'odoo')
  rmSync(paths.restoreRegistryPath)
  assert.equal((await call(url, '/api/v1/me', { host: restore.host, ...internal })).status, 403)
  assert.equal((await call(url, '/api/v1/me', { host: targets[0].host, ...internal })).text, 'odoo')
})

test('a guard starts only with its private upstreams, the evented ports among them and never replaced by a worker port', () => {
  const paths = restoreStack()
  const upstreams = { odooUrl: 'http://odoo:8069', webUrl: 'http://web:3000', wsUrl: 'http://odoo:8072' }
  for (const wsUrl of [undefined, '']) assert.throws(() => createGuard({ registryPath: paths.registryPath, proxyToken: token, keys, activeKid: 'test', ...upstreams, wsUrl }), /evented_upstream_required: set LIWAN_GUARD_WS_URL /)
  assert.throws(() => createGuard({ ...paths, proxyToken: token, keys, activeKid: 'test', ...upstreams, restoreOdooUrl: 'http://restore-odoo:8069' }), /evented_upstream_required: set LIWAN_GUARD_RESTORE_WS_URL /)
  assert.throws(() => createGuard({ ...paths, proxyToken: token, keys, activeKid: 'test', ...upstreams }), /restore_upstream_required/)
  assert.throws(() => createGuard({ ...paths, proxyToken: token, keys, activeKid: 'test', ...upstreams, restoreOdooUrl: 'https://restore-odoo:8069', restoreWsUrl: 'http://restore-odoo:8072' }), /private_http_upstreams_required/)
  assert.doesNotThrow(() => createGuard({ registryPath: paths.registryPath, proxyToken: token, keys, activeKid: 'test', ...upstreams }))
})

test('the common host serves the marketing site contact form with the address the edge supplied, and no public price read', () => {
  const pricing = '/api/commercial/public/pricing'
  const contact = '/api/commercial/public/contact'
  const form = prospectPlan(prospect(contact, { 'x-liwan-client-ip': '192.0.2.9', cookie: 'session_id=forged' }, 'POST'), 'app.liwan.test', token)
  assert.equal(form.headers['x-liwan-client-ip'], '192.0.2.9')
  assert.equal(form.headers.cookie, undefined)
  // The browser's preflight carries no body and needs no address: the one the edge sets is dropped.
  for (const edge of [{}, { 'x-liwan-client-ip': '192.0.2.9' }]) {
    const preflight = prospectPlan(prospect(contact, { origin: 'https://site.example', ...edge }, 'OPTIONS'), 'app.liwan.test', token)
    assert.equal(preflight.path, contact)
    assert.equal(preflight.headers['x-liwan-client-ip'], undefined)
  }
  for (const [target, headers, method] of [[contact, {}, 'POST'], [contact, { 'x-liwan-client-ip': 'nope' }, 'POST'], [`${contact}?a=1`, { 'x-liwan-client-ip': '192.0.2.9' }, 'POST'],
    [contact, { 'x-liwan-client-ip': '192.0.2.9' }, 'GET'], [pricing, {}, 'GET'], [pricing, {}, 'POST'], [`${pricing}/x`, {}, 'GET'], ['/api/commercial/public/other', {}, 'GET']]) {
    assert.throws(() => prospectPlan(prospect(target, headers, method), 'app.liwan.test', token))
  }
})

test('the common host serves the find-workspace page, its /login redirect source and its relay with the address the edge supplied', () => {
  for (const page of ['/find-workspace', '/find-workspace/', '/login']) assert.equal(prospectPlan(prospect(page), 'app.liwan.test', token).path, page)
  assert.throws(() => prospectPlan(prospect('/find-workspace', {}, 'POST'), 'app.liwan.test', token))
  assert.throws(() => prospectPlan(prospect('/login', {}, 'POST'), 'app.liwan.test', token))
  const path = '/api/invitations/find-workspace'
  const plan = prospectPlan(prospect(path, { 'x-liwan-client-ip': '192.0.2.9', cookie: 'session_id=forged' }, 'POST'), 'app.liwan.test', token)
  assert.equal(plan.headers['x-liwan-client-ip'], '192.0.2.9')
  assert.equal(plan.headers.cookie, undefined)
  // No address from the edge, a malformed one, a query string or another method: refused, never passed on without an address.
  for (const [target, headers, method] of [[path, {}, 'POST'], [path, { 'x-liwan-client-ip': 'nope' }, 'POST'], [`${path}?a=1`, { 'x-liwan-client-ip': '192.0.2.9' }, 'POST'], [path, { 'x-liwan-client-ip': '192.0.2.9' }, 'GET']]) {
    assert.throws(() => prospectPlan(prospect(target, headers, method), 'app.liwan.test', token))
  }
})

test('the common host serves the widget settings of the find-workspace page by POST, with no address, no cookie, no query and a bounded body', () => {
  const path = '/api/commercial/public/human-check'
  const plan = prospectPlan(prospect(path, { origin: 'https://app.liwan.test', cookie: 'session_id=forged' }, 'POST'), 'app.liwan.test', token)
  assert.equal(plan.path, path)
  assert.equal(plan.headers.cookie, undefined)
  assert.equal(plan.headers['x-liwan-client-ip'], undefined)
  assert.equal(plan.headers['x-liwan-proxy-token'], token)
  for (const [target, method] of [[path, 'GET'], [path, 'OPTIONS'], [path, 'PUT'], [`${path}?a=1`, 'POST'], [`${path}/x`, 'POST'], ['/api/commercial/public/human-check.json', 'POST']]) {
    assert.throws(() => prospectPlan(prospect(target, {}, method), 'app.liwan.test', token), undefined, `${method} ${target}`)
  }
})

test('the widget settings are served on the common host only: any other host never takes the prospect route, and an unknown host is refused', async t => {
  const path = '/api/commercial/public/human-check'
  assert.equal(prospectPlan(prospect(path, {}, 'POST', 'evil.test'), 'app.liwan.test', token), null)
  assert.equal(prospectPlan(prospect(path, {}, 'POST', targets[0].host), 'app.liwan.test', token), null)
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-human-check-'))
  const registryFile = join(root, 'registry.json')
  writeFileSync(registryFile, JSON.stringify(registry))
  const calls = []
  const backend = http.createServer((req, res) => { calls.push(req.url); res.end('ok') })
  const upstream = await listen(backend)
  const guard = createGuard({ registryPath: registryFile, proxyToken: token, keys, activeKid: 'test', odooUrl: upstream, webUrl: upstream, wsUrl: upstream, prospectHost: 'app.liwan.test' })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const res = await call(url, path, { host: 'evil.test', 'content-type': 'application/json' }, '{}')
  assert.notEqual(res.status, 200)
  assert.deepEqual(calls, [])
})

test('with release routing on, a restore host is refused instead of leased', async t => {
  const restore = restoreTarget()
  const paths = restoreStack({ restore: restoreRegistry(restore) })
  const backend = http.createServer((_request, res) => res.end('backend'))
  const backendUrl = await listen(backend)
  const guard = createGuard({ ...paths, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl, restoreOdooUrl: backendUrl, restoreWsUrl: backendUrl, releaseRoutesDir: mkdtempSync(join(tmpdir(), 'liwan-guard-routes-')) })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const lines = []
  const error = mock.method(console, 'error', line => lines.push(line))
  t.after(() => error.mock.restore())
  assert.equal((await call(url, '/api/v1/me', { host: restore.host, ...internal })).status, 403)
  assert.deepEqual(lines.map(line => JSON.parse(line).reason), ['restore_release_routes_unsupported'])
})

test('the common host has no sign-up page or route, and serves its assets and no cookie to any prospect route', () => {
  for (const asset of ['/fonts/IBMPlexSansArabic-Regular.woff2', '/favicon.svg', '/_i18n/0123456789ab/en/messages.json']) {
    assert.equal(prospectPlan(prospect(asset), 'app.liwan.test', token).path, asset)
  }
  assert.throws(() => prospectPlan(prospect('/fonts/LICENSE.txt'), 'app.liwan.test', token))
  const retired = [['/register', 'GET'], ['/register/', 'HEAD'], ['/api/commercial/signup-reset', 'POST'], ['/api/commercial/public/pricing', 'GET'],
    ...['terms', 'offer', 'check-slug', 'check-email', 'start', 'resend', 'verify', 'complete', 'status', 'setup-draft'].map(action => [`/api/commercial/signup/${action}`, 'POST'])]
  for (const [target, method] of retired) {
    assert.throws(() => prospectPlan(prospect(target, { 'x-liwan-signup-client': '192.0.2.9' }, method), 'app.liwan.test', token), /forbidden_route/, `${method} ${target}`)
    assert.throws(() => prospectPlan(prospect(target, {}, method), 'app.liwan.test', token), /forbidden_route/, `${method} ${target}`)
  }
  const cookie = '__Host-liwan_signup=00000000-0000-4000-8000-0000000000aa.' + 's'.repeat(43)
  for (const [target, method, edge] of [['/api/commercial/public/human-check', 'POST', {}], ['/api/invitations/find-workspace', 'POST', { 'x-liwan-client-ip': '192.0.2.9' }], ['/payment-done', 'GET', {}]]) {
    assert.equal(prospectPlan(prospect(target, { ...edge, cookie: `session_id=forged; ${cookie}` }, method), 'app.liwan.test', token).headers.cookie, undefined, target)
  }
})
const recorderKey = 'a1'.repeat(20)
const trusted = (headers = {}) => ({ 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', ...headers })
const usageTarget = '/api/v1/ai/usage/service'
test('the recorder bearer passes only on the trusted hop, to the exact AI usage report, as POST', () => {
  const plan = requestPlan({ ...req(0, trusted({ authorization: `Bearer ${recorderKey}` }), usageTarget), method: 'POST' }, registry, token, codec)
  assert.equal(plan.odoo, true)
  assert.equal(plan.headers.authorization, `Bearer ${recorderKey}`)
  assert.equal(plan.headers.host, targets[0].database)
})
test('the recorder bearer is stripped on every other path, method, spelling and hop (issue #557)', () => {
  const authorization = `Bearer ${recorderKey}`
  const near = [usageTarget + '/', usageTarget.toUpperCase(), usageTarget + '?x=1', usageTarget + '#f', usageTarget + '/x', usageTarget + '/../x', '/api/v1/ai/usage/./service', '/api/v1/ai//usage/service',
    '/api/v1/ai/usage', '/api/v1/ai/audit', '/api/v1/ai/tools', '/api/v1/me', '/api/v1/ai/usage/service%2f', '/api/v1/ai/usage%2fservice', '/api/v1/ai/usage/servic%65',
    '/json/2/liwan.ai.usage/create', '/web/dataset/call_kw', '/jsonrpc', '/xmlrpc/2/object', '//api/v1/ai/usage/service']
  for (const target of near) {
    for (const method of ['POST', 'GET', 'PUT', 'PATCH', 'DELETE']) {
      let plan
      try { plan = requestPlan({ ...req(0, trusted({ authorization }), target), method }, registry, token, codec) } catch { continue }
      assert.equal(plan.headers.authorization, undefined, `${method} ${target}`)
    }
  }
  for (const method of ['GET', 'PUT', 'PATCH', 'DELETE', 'HEAD', undefined]) {
    assert.equal(requestPlan({ ...req(0, trusted({ authorization }), usageTarget), method }, registry, token, codec).headers.authorization, undefined, String(method))
  }
  // A browser, which cannot hold the proxy token, never gets its header through, even on the exact target.
  const browser = requestPlan({ ...req(0, { authorization }, usageTarget), method: 'POST' }, registry, token, codec)
  assert.equal(browser.odoo, false)
  assert.equal(browser.headers.authorization, undefined)
  // Nor a credential that is not an Odoo API key.
  for (const bad of ['Bearer x', 'Basic ' + recorderKey, `Bearer ${recorderKey} extra`, `bearer ${recorderKey}`, '']) {
    assert.equal(requestPlan({ ...req(0, trusted({ authorization: bad }), usageTarget), method: 'POST' }, registry, token, codec).headers.authorization, undefined, bad)
  }
})
for (const hook of ['/api/v1/public/integrations/hooks/twilio/7/message-status', '/api/v1/inbox/hooks/whatsapp']) {
  test(`signed form callbacks preserve bytes and inspect keys on ${hook}`, async t => {
    const root = mkdtempSync(join(tmpdir(), 'liwan-guard-formhook-'))
    const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
    const seen = []
    const backend = http.createServer((req, res) => { const chunks = []; req.on('data', c => chunks.push(c)); req.on('end', () => { seen.push({ url: req.url, headers: req.headers, body: Buffer.concat(chunks) }); res.end('ok') }) })
    const backendUrl = await listen(backend)
    const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
    const url = await listen(guard)
    t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
    const form = 'MessageSid=SM1&MessageStatus=delivered&To=%2B966500000000&Body=a+b%20c'
    const headers = (type = 'application/x-www-form-urlencoded') => ({ host: targets[0].host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', 'content-type': type, 'x-twilio-signature': 'synthetic-signature=' })
    for (const type of ['application/x-www-form-urlencoded', 'application/x-www-form-urlencoded; charset=utf-8']) {
      const result = await call(url, hook, headers(type), form)
      assert.equal(result.status, 200)
      assert.equal(seen.at(-1).body.toString(), form)
      assert.equal(seen.at(-1).headers['content-type'], type)
      assert.equal(seen.at(-1).headers['x-twilio-signature'], 'synthetic-signature=')
      assert.equal(seen.at(-1).headers['x-liwan-proxy-token'], undefined)
    }
    const count = seen.length
    for (const bad of ['%24where=1', '$where=1', 'a.b=1', 'MessageSid=SM1&%64b=x', 'sid=1']) {
      const result = await call(url, hook, headers(), bad)
      assert.equal(result.status, 400, bad); assert.equal(result.text, 'invalid_upstream_body')
    }
    for (const other of ['/api/v1/tasks', '/api/v1/inbox/hooks/whatsapp/extra', '/api/v1/inbox/hooks/tiktok', '/api/v1/public/other/thing', '/api/v1/public/integrations/hooks/twilio/x/message-status', '/api/v1/public/integrations/hooks/twilio/7/message-status/extra']) {
      const result = await call(url, other, headers(), form)
      assert.equal(result.status, 400, other)
    }
    for (const type of ['text/plain', 'multipart/form-data; boundary=x']) {
      const result = await call(url, hook, headers(type), form)
      assert.equal(result.status, 400, type)
    }
    // The existing 16 MiB cap closes the connection once crossed; a reset is as final as the 400.
    const oversized = await call(url, hook, headers(), 'a=' + 'x'.repeat(16 * 1024 * 1024 + 1)).catch(error => ({ status: error.code }))
    assert.ok([400, 'ECONNRESET', 'EPIPE'].includes(oversized.status), String(oversized.status))
    assert.equal(seen.length, count)
  })
}

// The integration namespace (`/api/v1/integration/`, singular): a bearer key and no cookie pass both hops; every lookalike is stripped or refused.
const integrationKey = 'Bearer lwk_0123456789abcdefABCDEF-._~+/='
const integrationTarget = '/api/v1/integration/crm/leads'
const hopTrust = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }
// The edge sets the visitor address on every request of the namespace; the browser-facing hop refuses one without it.
const visitor = { 'x-liwan-client-ip': '203.0.113.9' }
const sessionPair = () => `__Host-session_id=${codec.seal('sid_a', targets[0])}; __Host-liwan_device=synthetic-device-token-0123456789; locale=ar`
test('an integration key reaches Odoo through both guard hops, with the visitor address and without any cookie', () => {
  for (const target of [integrationTarget, `${integrationTarget}?page=2&q=%D8%B9`, '/api/v1/integration/x/', '/api/v1/integration/a.b/c-d_e']) {
    const hop = requestPlan({ ...req(0, { authorization: integrationKey, origin: 'https://site.example', 'x-liwan-client-ip': '203.0.113.9' }, target), method: 'POST' }, registry, token, codec)
    assert.equal(hop.odoo, false, target)
    assert.equal(hop.headers.authorization, integrationKey)
    assert.equal(hop.headers.origin, 'https://site.example')
    assert.equal(hop.headers['x-liwan-client-ip'], '203.0.113.9')
    assert.equal(hop.headers['x-liwan-proxy-token'], token)
    const odoo = requestPlan({ ...req(0, { ...hopTrust, authorization: integrationKey, origin: 'https://site.example', 'x-liwan-client-ip': '2001:db8::7' }, target), method: 'POST' }, registry, token, codec)
    assert.equal(odoo.odoo, true, target)
    assert.equal(odoo.headers.authorization, integrationKey)
    assert.equal(odoo.headers.origin, 'https://site.example')
    assert.equal(odoo.headers['x-liwan-client-ip'], '2001:db8::7')
    assert.equal(odoo.headers.host, targets[0].database)
    assert.equal(odoo.headers['x-liwan-proxy-token'], undefined)
    assert.equal(odoo.path, target)
  }
  const preflight = requestPlan({ ...req(0, { ...visitor, origin: 'https://site.example', 'access-control-request-method': 'POST', 'access-control-request-headers': 'authorization,content-type' }, integrationTarget), method: 'OPTIONS' }, registry, token, codec)
  assert.equal(preflight.headers.origin, 'https://site.example')
  assert.equal(preflight.headers.authorization, undefined)
})
test('the strict integration predicate accepts the exact raw prefix and nothing looser', () => {
  for (const ok of [integrationTarget, '/api/v1/integration/x', '/api/v1/integration/x?y=%2F', '/api/v1/integration/a/b/']) assert.equal(isIntegrationApiRequest(ok), true, ok)
  for (const bad of ['/api/v1/integration', '/api/v1/integration/', '/api/v1/integration/?x=1', '/api/v1/integrations/x', '/api/v1/integration//x', '/api/v1/integration/../auth/x', '/api/v1/integration/%2e%2e/x',
    '/api/v1/integration/%2F', '/api/v1/integration/x%00', '/api/v1/integration/.', '/api/v1/integration/x/./y', '/api/v1/integration/x\\y', '/api/v1/integration/x#f', '/api/v1/integration/x\u0001',
    '/api/v1/integration/\u0639', '/api/v1/integration/x y', '/API/V1/INTEGRATION/x', '/api/v1/Integration/x', '/api/v1/integration%2Fx', '/api/v1/%69ntegration/x', '//api/v1/integration/x', '/api/v1/me', '', undefined]) {
    assert.equal(isIntegrationApiRequest(bad), false, String(bad))
  }
})
test('the integration key is stripped on every other path and hop shape', () => {
  for (const target of ['/api/v1/integrations/x', '/api/v1/integration', '/api/v1/ai/usage/service', '/api/v1/leads', '/api/v1/me', '/dashboard', '/api/auth/login', '/']) {
    for (const method of ['GET', 'POST', 'OPTIONS']) {
      for (const extra of [{}, hopTrust]) {
        const plan = requestPlan({ ...req(0, { ...extra, authorization: integrationKey }, target), method }, registry, token, codec)
        assert.equal(plan.headers.authorization, undefined, `${method} ${target}`)
      }
    }
  }
})
test('a lookalike of the integration namespace is refused and never forwards a key', () => {
  for (const target of ['/api/v1/integration/../auth/x', '/api/v1/integration//x', '/api/v1/integration/%2e%2e/x', '/api/v1/integration/%2F', '/api/v1/integration/x%00', '/api/v1/integration/.', '/api/v1/integration/x\\y',
    '/API/V1/INTEGRATION/x', '/api/v1/Integration/x', '/api/v1/integration%2Fx', '/api/v1/%69ntegration/x', '/api/v1/integration/', '/api/v1/x/../integration/y', '/api/v1//integration/x', '/api/v1/integration/x#f']) {
    for (const extra of [{}, hopTrust]) {
      assert.throws(() => requestPlan(req(0, { ...extra, authorization: integrationKey }, target), registry, token, codec), /invalid_path/, target)
    }
  }
})
test('a malformed or repeated Authorization header is dropped on the integration namespace', () => {
  for (const authorization of ['Bearer short', 'Basic lwk_0123456789abcdef', `bearer ${integrationKey.slice(7)}`, `${integrationKey} extra`, `${integrationKey}, ${integrationKey}`, 'Bearer lwk_0123456789abcdef\r\nX: y', `Bearer ${'a'.repeat(513)}`, 'Bearer ', '']) {
    for (const extra of [visitor, hopTrust]) assert.equal(requestPlan(req(0, { ...extra, authorization }, integrationTarget), registry, token, codec).headers.authorization, undefined, authorization)
  }
  assert.equal(requestPlan(req(0, { ...visitor, authorization: `Bearer ${'a'.repeat(512)}` }, integrationTarget), registry, token, codec).headers.authorization, `Bearer ${'a'.repeat(512)}`)
  assert.equal(requestPlan(req(0, { ...visitor, authorization: `Bearer ${'a'.repeat(16)}` }, integrationTarget), registry, token, codec).headers.authorization, `Bearer ${'a'.repeat(16)}`)
  const raw = ['Host', targets[0].host, 'Authorization', integrationKey, 'authorization', integrationKey]
  const repeated = requestPlan({ headers: { host: targets[0].host, authorization: integrationKey, ...visitor }, rawHeaders: raw, url: integrationTarget }, registry, token, codec)
  assert.equal(repeated.headers.authorization, undefined)
  const single = requestPlan({ headers: { host: targets[0].host, authorization: integrationKey, ...visitor }, rawHeaders: raw.slice(0, 4), url: integrationTarget }, registry, token, codec)
  assert.equal(single.headers.authorization, integrationKey)
})
test('no cookie reaches either hop of the integration namespace, and a stale session never fails it', () => {
  const stale = [`${sessionPair()}; __Host-session_id=raw`, '__Host-session_id=raw', `session_id=${codec.seal('x', targets[1])}`, 'liwan_device=planted-device-token-0123456789']
  for (const cookie of [sessionPair(), ...stale]) {
    const hop = requestPlan(req(0, { ...visitor, cookie, authorization: integrationKey }, integrationTarget), registry, token, codec)
    assert.equal(hop.headers.cookie, undefined, cookie)
    assert.equal(hop.clearSession, false)
    const odoo = requestPlan(req(0, { ...hopTrust, cookie: `session_id=${codec.seal('sid_a', targets[0])}; liwan_device=synthetic-device-token-0123456789`, authorization: integrationKey }, integrationTarget), registry, token, codec)
    assert.equal(odoo.headers.cookie, undefined)
  }
  // Another API path still fails on a stale session, so only the namespace is exempt.
  assert.throws(() => requestPlan(req(0, { cookie: '__Host-session_id=raw' }, '/api/v1/me'), registry, token, codec))
})
test('the visitor address on the integration namespace must be an address, and the browser-facing hop refuses a request without one', () => {
  for (const bad of ['', 'not-an-ip', '203.0.113.9, 127.0.0.1', '203.0.113.9:80']) {
    for (const extra of [{}, hopTrust]) assert.throws(() => requestPlan(req(0, { ...extra, 'x-liwan-client-ip': bad }, integrationTarget), registry, token, codec), /forbidden_header/, bad)
  }
  // The edge always sets it, so a missing one was stripped (a Connection-header nomination): refused on the hop a browser reaches, optional on the trusted hop.
  for (const method of ['POST', 'OPTIONS']) assert.throws(() => requestPlan({ ...req(0, { authorization: integrationKey }, integrationTarget), method }, registry, token, codec), /forbidden_header/, method)
  assert.equal(requestPlan(req(0, hopTrust, integrationTarget), registry, token, codec).headers['x-liwan-client-ip'], undefined)
  assert.equal(requestPlan(req(0, visitor, integrationTarget), registry, token, codec).headers['x-liwan-client-ip'], '203.0.113.9')
})
test('the prospect origin never forwards an integration key or cookie', () => {
  const prospect = 'app.liwan.test'
  assert.throws(() => prospectPlan({ method: 'POST', url: integrationTarget, headers: { host: prospect, authorization: integrationKey, cookie: 'a=b' } }, prospect, token), /forbidden_route/)
  const contact = prospectPlan({ method: 'POST', url: '/api/commercial/public/contact', headers: { host: prospect, authorization: integrationKey, cookie: 'a=b', 'x-liwan-client-ip': '203.0.113.9' } }, prospect, token)
  assert.equal(contact.headers.authorization, undefined)
  assert.equal(contact.headers.cookie, undefined)
})
test('the guard adds no CORS header of its own and passes Odoo\'s through; a refusal never logs the key', async t => {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-integration-'))
  const path = join(root, 'registry.json'); writeFileSync(path, JSON.stringify(registry))
  const seen = []
  const backend = http.createServer((req, res) => {
    seen.push({ url: req.url, headers: req.headers })
    res.setHeader('access-control-allow-origin', 'https://site.example'); res.setHeader('access-control-allow-headers', 'authorization, content-type'); res.setHeader('access-control-max-age', '600')
    res.setHeader('vary', 'Origin'); res.setHeader('retry-after', '30'); res.writeHead(429); res.end('slow')
  })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: path, proxyToken: token, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  const logged = []
  t.mock.method(console, 'error', (...args) => { logged.push(args.join(' ')) })
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close() })
  const odoo = await call(url, integrationTarget, { host: targets[0].host, ...hopTrust, 'content-type': 'application/json', authorization: integrationKey, origin: 'https://site.example', 'x-liwan-client-ip': '203.0.113.9' }, '{}')
  assert.equal(odoo.status, 429)
  assert.equal(odoo.headers['access-control-allow-origin'], 'https://site.example')
  assert.equal(odoo.headers['access-control-allow-headers'], 'authorization, content-type')
  assert.equal(odoo.headers['access-control-max-age'], '600')
  assert.equal(odoo.headers.vary, 'Origin')
  assert.equal(odoo.headers['retry-after'], '30')
  assert.equal(seen.at(-1).headers.authorization, integrationKey)
  assert.equal(seen.at(-1).headers['x-liwan-client-ip'], '203.0.113.9')
  assert.equal(seen.at(-1).headers.cookie, undefined)
  // The Nuxt hop gets the same key and address.
  await call(url, integrationTarget, { host: targets[0].host, 'content-type': 'application/json', authorization: integrationKey, origin: 'https://site.example', 'x-liwan-client-ip': '203.0.113.9' }, '{}')
  assert.equal(seen.at(-1).headers.authorization, integrationKey)
  const canary = 'Bearer lwk_canary0123456789canary'
  for (const bad of ['/api/v1/integration/../x', '/api/v1/integration/x%00', '/api/v1/integration//x']) {
    // `call` normalises its path through `new URL`; the raw target must reach the guard as written.
    const refused = await new Promise((resolve, reject) => {
      const r = http.request({ hostname: '127.0.0.1', port: new URL(url).port, path: bad, headers: { host: targets[0].host, authorization: canary, origin: 'https://site.example' } }, res => { res.resume(); res.on('end', () => resolve({ status: res.statusCode, headers: res.headers })) })
      r.on('error', reject); r.end()
    })
    assert.equal(refused.status, 403, bad)
    assert.equal(Object.keys(refused.headers).filter(name => name.startsWith('access-control-')).length, 0)
  }
  const wrongHost = await call(url, integrationTarget, { host: 'unknown.example.test', authorization: canary })
  assert.equal(wrongHost.status, 403)
  assert.ok(logged.length >= 4)
  assert.ok(!logged.join('\n').includes('canary'), 'a refusal log line must not contain the key')
})

// Session lifetimes: eight idle hours, seven days from the sign-in, renewed by use past half the idle life.
const HOUR = 60 * 60
const DAY = 24 * HOUR
const SIGNED_IN_AT = 1_800_000_000
/** The codec of a guard whose clock stands the given number of seconds after the sign-in. */
const codecAt = seconds => sessionCodec(keys, 'test', () => SIGNED_IN_AT + seconds)
const demoTarget = { host: 'demo-0a1b2c3d4e5f.example.test', tenantId: 'demo_0a1b2c3d4e5f', database: 'liwan_demo_0a1b2c3d4e5f', filestore: 'liwan_demo_0a1b2c3d4e5f', enabled: true, registryRevision: 1 }
/** An envelope of any payload, signed with the guard's own key. */
const signedEnvelope = fields => {
  const payload = Buffer.from(JSON.stringify(fields)).toString('base64url')
  return `${payload}.${createHmac('sha256', keys.test).update(payload).digest('base64url')}`
}
test('a sealed session ends after eight idle hours, and seven days after its sign-in whatever its use', () => {
  const signIn = codecAt(0).seal('sid_a', targets[0])
  assert.deepEqual(codecAt(8 * HOUR - 1).open(signIn, targets[0]), { sid: 'sid_a', startedAt: SIGNED_IN_AT, remaining: 1 })
  assert.throws(() => codecAt(8 * HOUR).open(signIn, targets[0]), /invalid_session/)
  const last = codecAt(7 * DAY - HOUR).seal('sid_b', targets[0], SIGNED_IN_AT)
  assert.deepEqual(codecAt(7 * DAY - 1).open(last, targets[0]), { sid: 'sid_b', startedAt: SIGNED_IN_AT, remaining: 1 })
  assert.throws(() => codecAt(7 * DAY).open(last, targets[0]), /invalid_session/)
  assert.throws(() => codecAt(7 * DAY).open(codecAt(7 * DAY).seal('sid_b', targets[0], SIGNED_IN_AT), targets[0]), /invalid_session/)
})
test('a session is renewed past half its idle life, keeps its sign-in time and never passes the absolute limit', () => {
  const renewAt = (seconds, sealedAt = 0) => {
    const codec = codecAt(seconds)
    const renewed = codec.renew(codec.open(codecAt(sealedAt).seal('sid_a', targets[0], SIGNED_IN_AT), targets[0]), targets[0])
    return renewed && codec.open(renewed, targets[0])
  }
  for (const early of [0, HOUR, 4 * HOUR]) assert.equal(renewAt(early), null, `${early} seconds`)
  for (const late of [4 * HOUR + 1, 5 * HOUR]) assert.deepEqual(renewAt(late), { sid: 'sid_a', startedAt: SIGNED_IN_AT, remaining: 8 * HOUR }, `${late} seconds`)
  // Near the end the renewed envelope stops at the limit, and one that already reaches it is not renewed again.
  assert.deepEqual(renewAt(7 * DAY - 4 * HOUR, 7 * DAY - 9 * HOUR), { sid: 'sid_a', startedAt: SIGNED_IN_AT, remaining: 4 * HOUR })
  assert.equal(renewAt(7 * DAY - HOUR, 7 * DAY - 4 * HOUR), null)
  // A demo keeps its one day: it is never renewed.
  assert.equal(codecAt(23 * HOUR).renew(codecAt(23 * HOUR).open(codecAt(0).seal('sid_a', demoTarget), demoTarget), demoTarget), null)
})
test('an envelope of the old shape, of a tampered sign-in time or of times out of bounds is refused', () => {
  const now = SIGNED_IN_AT
  const { tenantId } = targets[0]
  const open = envelope => codecAt(0).open(envelope, targets[0])
  const envelope = (startedAt, expiresAt) => signedEnvelope([2, 'test', tenantId, 1, startedAt, expiresAt, 'sid_a'])
  assert.equal(open(envelope(now, now + HOUR)).sid, 'sid_a')
  const refused = {
    'the old shape': signedEnvelope([1, 'test', tenantId, 1, now + HOUR, 'sid_a']),
    'the old version number': signedEnvelope([1, 'test', tenantId, 1, now, now + HOUR, 'sid_a']),
    'the new version number on the old shape': signedEnvelope([2, 'test', tenantId, 1, now + HOUR, 'sid_a']),
    'a sign-in in the future': envelope(now + 1, now + HOUR),
    'a sign-in that is no whole number': envelope(now - 0.5, now + HOUR),
    'a missing sign-in': envelope(null, now + HOUR),
    'an expiry beyond the idle life': envelope(now, now + 8 * HOUR + 1),
    'an expiry beyond the absolute limit': envelope(now - 7 * DAY + HOUR, now + HOUR + 1),
    'an expiry that is no whole number': envelope(now, now + 0.5),
    'an expired one': envelope(now - HOUR, now),
  }
  for (const [name, value] of Object.entries(refused)) assert.throws(() => open(value), /invalid_session/, name)
  // The sign-in time is under the signature: moving it forward to outlive the absolute limit breaks the envelope.
  const [payload, signature] = codecAt(-DAY).seal('sid_a', targets[0], now - 6 * DAY).split('.')
  const fields = JSON.parse(Buffer.from(payload, 'base64url').toString())
  assert.equal(fields[4], now - 6 * DAY)
  fields[4] = now - DAY; fields[5] = now + HOUR
  assert.throws(() => open(`${Buffer.from(JSON.stringify(fields)).toString('base64url')}.${signature}`), /invalid_session/)
})
/** The session cookies of a reply as `[opened session, Max-Age]`; a cleared one opens to null. */
const issuedSessions = (reply, codec) => (reply.headers['set-cookie'] ?? []).filter(cookie => cookie.startsWith('__Host-session_id=')).map(cookie => {
  const value = cookie.split(';')[0].slice('__Host-session_id='.length)
  return [value ? codec.open(value, targets[0]) : null, Number(/; Max-Age=(\d+)$/.exec(cookie)[1])]
})
/** A guard on a frozen clock: `sealedCookie` is a browser's cookie sealed that many seconds ago. */
async function serveFrozen(t, answer) {
  t.mock.timers.enable({ apis: ['Date'], now: SIGNED_IN_AT * 1000 })
  const served = await serveIssuing(t, [], answer)
  const sealedCookie = (age, startedAt = SIGNED_IN_AT - age) => `__Host-session_id=${codecAt(-age).seal('sid_a', targets[0], startedAt)}`
  return { ...served, sealedCookie, visit: (path, cookie, headers = {}) => call(served.url, path, { host: targets[0].host, cookie, ...headers }) }
}
test('an admitted browser request past half the idle life is answered with a renewed cookie, an earlier one is not', async t => {
  const { url, sealedCookie, visit } = await serveFrozen(t)
  for (const path of ['/dashboard', '/api/v1/me', companyLogo]) {
    assert.deepEqual(issuedSessions(await visit(path, sealedCookie(HOUR)), codecAt(0)), [], path)
    assert.deepEqual(issuedSessions(await visit(path, sealedCookie(5 * HOUR)), codecAt(0)), [[{ sid: 'sid_a', startedAt: SIGNED_IN_AT - 5 * HOUR, remaining: 8 * HOUR }, 8 * HOUR]], path)
  }
  // The cookie ends with the envelope at the absolute limit, so the browser never holds one the guard refuses.
  const [[session, maxAge]] = issuedSessions(await visit('/dashboard', sealedCookie(5 * HOUR, SIGNED_IN_AT - 7 * DAY + 4 * HOUR)), codecAt(0))
  assert.deepEqual([session.remaining, maxAge], [4 * HOUR, 4 * HOUR])
  // The web server's own hop is not renewed: the browser's reply is.
  const internal = await call(url, '/api/v1/me', { ...trustedJson, cookie: sealedCookie(5 * HOUR).replace('__Host-', '') })
  assert.deepEqual([internal.status, internal.headers['set-cookie']], [200, undefined])
  // No session, nothing to renew.
  assert.equal((await visit('/dashboard', 'locale=ar')).headers['set-cookie'], undefined)
})
test('an idle session is refused after eight hours and any session on day seven', async t => {
  const { seen, sealedCookie, visit } = await serveFrozen(t)
  t.mock.method(console, 'error', () => {})
  assert.equal((await visit('/api/v1/me', sealedCookie(8 * HOUR - 1))).status, 200)
  assert.equal((await visit('/api/v1/me', sealedCookie(HOUR, SIGNED_IN_AT - 7 * DAY + 1))).status, 200)
  const dispatched = seen.length
  assert.equal((await visit('/api/v1/me', sealedCookie(8 * HOUR))).status, 403)
  assert.equal((await visit('/api/v1/me', sealedCookie(HOUR, SIGNED_IN_AT - 7 * DAY))).status, 403)
  assert.equal(seen.length, dispatched)
})
test('a renewal never replaces the session a reply sets or clears', async t => {
  let headers = {}
  const { sealedCookie, visit } = await serveFrozen(t, (_req, res) => { for (const [name, value] of Object.entries(headers)) res.setHeader(name, value); res.end('ok') })
  const old = sealedCookie(5 * HOUR)
  const relayed = codecAt(0).seal('sid_b', targets[0], SIGNED_IN_AT - 5 * HOUR)
  headers = { 'set-cookie': [`session_id=${relayed}; Path=/`] }
  assert.deepEqual(issuedSessions(await visit('/api/v1/me', old), codecAt(0)).map(([session]) => session.sid), ['sid_b'])
  headers = { 'set-cookie': ['session_id=; Path=/; Max-Age=0'] }
  assert.deepEqual(issuedSessions(await visit('/api/auth/logout', old), codecAt(0)), [[null, 0]])
  headers = { 'cache-control': 'private, no-cache', 'set-cookie': ['locale=ar; Path=/'] }
  const page = await visit('/dashboard', old)
  assert.equal(page.headers['set-cookie'][0], 'locale=ar; Path=/')
  assert.equal(issuedSessions(page, codecAt(0)).length, 1)
})
test('the sign-in time survives the session Odoo rotates, on the browser hop and the trusted one', async t => {
  t.mock.timers.enable({ apis: ['Date'], now: SIGNED_IN_AT * 1000 })
  const { url } = await serveIssuing(t, [issuedSession])
  const startedAt = SIGNED_IN_AT - 6 * DAY
  const sealed = `session_id=${codecAt(-HOUR).seal('sid_a', targets[0], startedAt)}`
  const rotated = { sid: 'issued_sid', startedAt, remaining: 8 * HOUR }
  assert.deepEqual(issuedSessions(await call(url, companyLogo, { host: targets[0].host, cookie: `__Host-${sealed}` }), codecAt(0)), [[rotated, 8 * HOUR]])
  const [cookie] = (await call(url, '/api/v1/me', { ...trustedJson, cookie: sealed })).headers['set-cookie']
  assert.deepEqual(codecAt(0).open(cookie.split(';')[0].slice('session_id='.length), targets[0]), rotated)
})
test('a sign-in starts a new life, over an open envelope too, and Odoo still gets the session it replaces', async t => {
  t.mock.timers.enable({ apis: ['Date'], now: SIGNED_IN_AT * 1000 })
  const received = []
  const old = codecAt(-HOUR).seal('sid_a', targets[0], SIGNED_IN_AT - 6 * DAY)
  // Odoo keeps the id it was given while the second step is pending, and gives a new one otherwise.
  for (const sid of ['sid_a', 'issued_sid']) {
    const { url } = await serveIssuing(t, [`session_id=${sid}; Path=/`], (req, res) => { received.push(req.headers.cookie); res.end('ok') })
    for (const cookie of ['', `session_id=${old}`]) {
      const [issued] = (await call(url, '/web/session/authenticate', { ...trustedJson, cookie }, '{}')).headers['set-cookie']
      assert.deepEqual(codecAt(0).open(issued.split(';')[0].slice('session_id='.length), targets[0]), { sid, startedAt: SIGNED_IN_AT, remaining: 8 * HOUR })
      assert.equal(received.at(-1), cookie && 'session_id=sid_a')
    }
    // Only that exact call: every other one continues the session it was sent with.
    const [continued] = (await call(url, '/api/v1/auth/verify', { ...trustedJson, cookie: `session_id=${old}` }, '{}')).headers['set-cookie']
    assert.equal(codecAt(0).open(continued.split(';')[0].slice('session_id='.length), targets[0]).startedAt, SIGNED_IN_AT - 6 * DAY)
  }
})
test('a session Odoo replaced or ended is not renewed again, until every request that held it is long over', async t => {
  let issued = []
  const { url, sealedCookie, visit } = await serveFrozen(t, (_req, res) => { res.setHeader('set-cookie', issued); res.end('ok') })
  const held = sid => `session_id=${codecAt(-5 * HOUR).seal(sid, targets[0])}`
  const renewals = async sid => { issued = []; return issuedSessions(await visit('/dashboard', `__Host-${held(sid)}`), codecAt(0)).map(([session]) => session.sid) }
  const odooHop = async (sid, path, cookies, body) => { issued = cookies; assert.equal((await call(url, path, { ...trustedJson, cookie: held(sid) }, body)).status, 200) }
  // A reply that repeats the id, or sets no session, replaces nothing.
  for (const cookies of [[], ['session_id=kept; Path=/'], ['frontend_lang=ar_001; Path=/']]) await odooHop('kept', '/api/v1/me', cookies)
  assert.deepEqual(await renewals('kept'), ['kept'])
  await odooHop('rotated', '/api/v1/me', [issuedSession])
  await odooHop('cleared', '/api/v1/me', ['session_id=; Path=/; Max-Age=0'])
  await odooHop('signed_out', '/web/session/destroy', [issuedSession], '{}')
  // The pending second step keeps the id under a new sign-in time, which a renewal of the old envelope would undo.
  await odooHop('signed_in_again', '/web/session/authenticate', ['session_id=signed_in_again; Path=/'], '{}')
  for (const sid of ['rotated', 'cleared', 'signed_out', 'signed_in_again']) assert.deepEqual(await renewals(sid), [], sid)
  // The browser's own hop to Odoo counts as well.
  issued = [issuedSession]
  await visit(companyLogo, sealedCookie(5 * HOUR))
  assert.deepEqual(await renewals('sid_a'), [])
  assert.deepEqual(await renewals('kept'), ['kept'])
  t.mock.timers.setTime(SIGNED_IN_AT * 1000 + 16 * 60 * 1000)
  issued = []
  const later = await visit('/dashboard', `__Host-${held('rotated')}`)
  assert.equal(later.headers['set-cookie'].length, 1)
})
test('the memory of replaced sessions forgets by age and by number, the oldest first', t => {
  t.mock.timers.enable({ apis: ['Date'], now: SIGNED_IN_AT * 1000 })
  const retired = createRetiredSessions({ limit: 2, ageMs: 1000 })
  retired.add('a'); retired.add('b')
  assert.deepEqual(['a', 'b', 'c'].map(retired.has), [true, true, false])
  retired.add('a'); retired.add('c')
  assert.deepEqual(['a', 'b', 'c'].map(retired.has), [true, false, true])
  t.mock.timers.tick(999)
  assert.equal(retired.has('a'), true)
  t.mock.timers.tick(1)
  assert.deepEqual(['a', 'c'].map(retired.has), [false, false])
})
test('a renewal rides only on a reply no shared cache may store', async t => {
  let headers = {}
  const { sealedCookie, visit } = await serveFrozen(t, (_req, res) => { for (const [name, value] of Object.entries(headers)) res.setHeader(name, value); res.end('ok') })
  const old = sealedCookie(5 * HOUR)
  const validators = { 'last-modified': 'Fri, 01 Jan 2027 00:00:00 GMT', etag: '"1"' }
  for (const [cacheControl, extra, expected] of [
    ['private', {}, 'private'], ['no-store', {}, 'no-store'], ['Private, max-age=60', validators, 'Private, max-age=60'], ['no-cache, no-store', {}, 'no-cache, no-store'],
    // A cache may store a reply that says nothing, by its validators or its status alone: with a session on it the guard says `private`.
    [undefined, {}, 'private'], [undefined, validators, 'private'],
  ]) {
    headers = { ...extra, ...(cacheControl === undefined ? {} : { 'cache-control': cacheControl }) }
    const reply = await visit('/favicon.svg', old)
    assert.deepEqual([issuedSessions(reply, codecAt(0)).length, reply.headers['cache-control']], [1, expected], `${cacheControl} ${Object.keys(extra)}`)
  }
  for (const cacheControl of ['public', 'public, max-age=31536000, immutable', 'max-age=600', 's-maxage=600', 'no-cache', 'must-revalidate', 'max-age=600, private="set-cookie"', 'x-private']) {
    headers = { 'cache-control': cacheControl }
    const reply = await visit('/favicon.svg', old)
    assert.deepEqual([reply.headers['set-cookie'], reply.headers['cache-control']], [undefined, cacheControl], cacheControl)
  }
  // A reply without a renewal keeps its caching as it was.
  headers = validators
  assert.equal((await visit('/favicon.svg', sealedCookie(HOUR))).headers['cache-control'], undefined)
})
