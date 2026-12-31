import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createGuard, requestPlan, sessionCodec } from './guard.mjs'

const target = { host: 'customer.example.test', tenantId: 'customer', database: 'customer_db', filestore: 'customer_db', enabled: true, registryRevision: 1 }
const registry = { schemaVersion: 1, snapshotRevision: 1, targets: [target] }
const proxyToken = 'synthetic-support-proxy-token-'.repeat(3)
const keys = { test: 'synthetic-support-session-key-'.repeat(3) }
const codec = sessionCodec(keys, 'test')
const browserPath = '/api/auth/support/enter'
const internalPath = '/api/v1/auth/support/enter'
const ticket = 'kid.payload.signature'
const browserHeaders = { 'content-type': 'application/x-www-form-urlencoded', origin: 'https://vendor.example.test', 'sec-fetch-site': 'same-site', 'sec-fetch-mode': 'navigate', 'sec-fetch-dest': 'document' }
const internalHeaders = { 'content-type': 'application/json', 'x-liwan-proxy-token': proxyToken, 'x-liwan-tenant-revision': '1', 'x-liwan-support-entry': 'server-to-server' }
const request = (path, headers, method = 'POST') => ({ url: path, method, headers: { host: target.host, ...headers } })
// Assemble raw fields without encoding, so malformed escapes and duplicates survive unchanged.
const rawForm = (...fields) => fields.map(([name, value]) => [name, value].join('=')).join('&')
const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
const call = (url, path, headers, body) => new Promise((resolve, reject) => {
  const req = http.request({ hostname: '127.0.0.1', port: new URL(url).port, path, method: 'POST', headers: { host: target.host, ...headers } }, res => {
    let body = ''; res.on('data', chunk => { body += chunk }); res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body }))
  }); req.on('error', reject); req.end(body)
})
async function fixture(t, answer = {}) {
  const root = mkdtempSync(join(tmpdir(), 'support-entry-guard-'))
  const registryPath = join(root, 'registry.json'); writeFileSync(registryPath, JSON.stringify(registry))
  const seen = []
  const backend = http.createServer(async (req, res) => {
    let body = ''; for await (const chunk of req) body += chunk
    seen.push({ path: req.url, headers: req.headers, body })
    res.writeHead(answer.status ?? 200, { 'content-type': 'application/json', 'cache-control': 'public, max-age=60', 'set-cookie': answer.cookies ?? ['session_id=rotated_support_sid; Path=/; HttpOnly'], ...(answer.headers ?? {}) })
    res.end(answer.body ?? '{"ok":true}')
  })
  const upstream = await listen(backend)
  const guard = createGuard({ registryPath, proxyToken, keys, activeKid: 'test', odooUrl: upstream, webUrl: upstream, wsUrl: upstream })
  const url = await listen(guard)
  t.after(() => { guard.closeAllConnections(); guard.close(); backend.closeAllConnections(); backend.close(); rmSync(root, { recursive: true, force: true }) })
  return { url, seen }
}

test('support entry permits only its exact anonymous browser and authenticated internal hops', () => {
  assert.equal(requestPlan(request(browserPath, browserHeaders), registry, proxyToken, codec).odoo, false)
  const plan = requestPlan(request(internalPath, { ...internalHeaders, authorization: 'Bearer customer-credential', 'proxy-authorization': 'Basic customer-credential', 'x-api-key': 'customer-credential', 'user-agent': 'customer-browser', cookie: 'locale=ar', origin: 'https://customer.example.test', referer: 'https://customer.example.test/', 'sec-fetch-site': 'same-origin' }), registry, proxyToken, codec)
  assert.equal(plan.odoo, true)
  assert.equal(plan.sealSession, true)
  assert.equal(plan.headers['x-liwan-support-entry'], 'server-to-server')
  for (const name of ['authorization', 'proxy-authorization', 'x-api-key', 'user-agent', 'cookie', 'origin', 'referer', 'sec-fetch-site']) assert.equal(plan.headers[name], undefined, name)
  for (const [path, headers, method] of [
    [browserPath, { ...browserHeaders, 'x-liwan-support-entry': 'server-to-server' }], [internalPath, browserHeaders],
    [internalPath, { ...internalHeaders, 'x-liwan-support-entry': undefined }], [browserPath, internalHeaders],
    [browserPath, browserHeaders, 'GET'], [internalPath, internalHeaders, 'GET'],
    ...[browserPath, internalPath].flatMap(path => ['/', '?x=1', '#x'].map(suffix => [path + suffix, path === browserPath ? browserHeaders : internalHeaders])),
    ['/api/auth/support/%65nter', browserHeaders], ['/API/V1/auth/support/enter', internalHeaders], ['/api/auth/x/../support/enter', browserHeaders],
  ]) assert.throws(() => requestPlan(request(path, headers, method), registry, proxyToken, codec), undefined, `${method ?? 'POST'} ${path}`)
})

test('support entry refuses existing, empty, invalid, foreign and ambiguous sessions before either hop', () => {
  for (const [path, base, name] of [[browserPath, browserHeaders, '__Host-session_id'], [internalPath, internalHeaders, 'session_id']]) {
    for (const cookie of [`${name}=${codec.seal('customer_sid', target)}`, `${name}=`, `${name}=invalid`, `${name}=a; ${name}=b`, `session_id=planted`]) {
      assert.throws(() => requestPlan(request(path, { ...base, cookie }), registry, proxyToken, codec), undefined, cookie)
    }
  }
  for (const host of ['demo-0123456789ab.example.test', 'r' + '1'.repeat(32) + '.restore.example.test']) {
    const changed = { ...target, host }
    for (const [path, headers] of [[browserPath, browserHeaders], [internalPath, internalHeaders]]) assert.throws(() => requestPlan({ ...request(path, headers), headers: { host, ...headers } }, { ...registry, targets: [changed] }, proxyToken, codec))
  }
})

test('support browser form accepts percent-encoded maximum ticket and refuses malformed or excessive input before dispatch', async t => {
  const { url, seen } = await fixture(t, { status: 303, headers: { location: '/' }, cookies: [`session_id=${codec.seal('support_sid', target)}; Secure; HttpOnly; Path=/; SameSite=Lax`] })
  const maximum = 'kid.' + 'a'.repeat(2042) + '.s'
  assert.equal(maximum.length, 2048)
  const encoded = rawForm(['token', [...maximum].map(char => '%' + char.charCodeAt(0).toString(16)).join('')])
  const result = await call(url, browserPath, browserHeaders, encoded)
  assert.equal(result.status, 303)
  assert.equal(result.headers['cache-control'], 'no-store')
  assert.match(result.headers['set-cookie'][0], /^__Host-session_id=[\w-]+\.[\w-]{43}; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=(?:28800|2879\d)$/)
  assert.equal(codec.open(result.headers['set-cookie'][0].split(';')[0].slice(18), target).sid, 'support_sid')
  assert.equal(seen[0].body, encoded)
  for (const body of [rawForm(['token', '']), rawForm(['token', 'a']), rawForm(['token', ticket], ['extra', 'x']), rawForm(['token', ticket], ['token', ticket]), rawForm(['token', '%ZZ']), rawForm(['token', 'k.p.s%00']), rawForm(['token', 'a'.repeat(6145)])]) {
    const before = seen.length
    assert.ok([400, 413].includes((await call(url, browserPath, browserHeaders, body)).status), body.slice(0, 40))
    assert.equal(seen.length, before)
  }
})

test('support internal exchange seals the rotated sid exactly once without caller credentials or cacheability', async t => {
  const { url, seen } = await fixture(t)
  const result = await call(url, internalPath, { ...internalHeaders, authorization: 'Bearer customer-canary', cookie: 'locale=ar', origin: 'https://vendor.example.test', 'sec-fetch-mode': 'navigate' }, JSON.stringify({ token: ticket }))
  assert.equal(result.status, 200)
  assert.equal(seen[0].headers.host, 'customer_db')
  for (const name of ['authorization', 'cookie', 'origin', 'sec-fetch-mode']) assert.equal(seen[0].headers[name], undefined, name)
  assert.equal(result.headers['cache-control'], 'no-store')
  assert.equal(result.headers['set-cookie'].length, 1)
  assert.match(result.headers['set-cookie'][0], /^session_id=[\w-]+\.[\w-]{43}; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=(?:28800|2879\d)$/)
  assert.equal(codec.open(result.headers['set-cookie'][0].split(';')[0].slice(11), target).sid, 'rotated_support_sid')
})

test('support internal exchange rejects duplicate JSON fields and invalid token schemas without dispatch', async t => {
  const { url, seen } = await fixture(t)
  for (const body of ['', '{}', '[]', '{"token":"kid.p.s","token":"kid.p.s"}', '{"token":"kid.p.s","db":"customer_db"}', '{"token":42}', '{"token":"bad"}']) {
    assert.equal((await call(url, internalPath, internalHeaders, body)).status, 400, body)
    assert.equal(seen.length, 0)
  }
})

test('failed and malformed support answers never issue a cookie', async t => {
  for (const answer of [{ status: 403 }, { body: '{"ok":false}' }, { body: '{"ok":true,"extra":1}' }, { cookies: ['session_id=a', 'session_id=b'] }, { cookies: ['other=x'] }, { cookies: ['session_id=invalid.sid'] }]) {
    await t.test(JSON.stringify(answer), async t => {
      const { url } = await fixture(t, answer)
      const result = await call(url, internalPath, internalHeaders, JSON.stringify({ token: ticket }))
      assert.equal(result.headers['set-cookie'], undefined)
      assert.equal(result.headers['cache-control'], 'no-store')
    })
  }
})

test('browser support success requires the fixed redirect and exactly one live tenant-bound envelope', async t => {
  const envelope = codec.seal('support_sid', target)
  const foreign = codec.seal('support_sid', { ...target, tenantId: 'other' })
  for (const answer of [
    { status: 403 }, { status: 200 }, { headers: { location: 'https://evil.test/' } },
    { cookies: ['session_id=raw_odoo_sid'] }, { cookies: [`session_id=${foreign}`] },
    { cookies: [`session_id=${envelope}; Max-Age=0`] },
    { cookies: [`session_id=${envelope}`, 'other=x'] },
  ]) await t.test(JSON.stringify(answer).slice(0, 80), async t => {
    const { url } = await fixture(t, { status: 303, headers: { location: '/' }, ...answer })
    const result = await call(url, browserPath, browserHeaders, rawForm(['token', ticket]))
    assert.equal(result.headers['set-cookie'], undefined)
    assert.equal(result.headers['cache-control'], 'no-store')
  })
})

test('support answers are bounded and rejection logs contain no ticket or native session', async t => {
  const logs = []
  t.mock.method(console, 'error', (...args) => { logs.push(args) })
  const { url } = await fixture(t, { body: 'a'.repeat(4097) + ticket })
  const result = await call(url, internalPath, internalHeaders, JSON.stringify({ token: ticket }))
  assert.equal(result.status, 403)
  assert.equal(result.headers['set-cookie'], undefined)
  assert.equal(result.headers['cache-control'], 'no-store')
  assert.ok(logs.length > 0)
  for (const secret of [ticket, 'rotated_support_sid']) assert.equal(JSON.stringify(logs).includes(secret), false)
})
