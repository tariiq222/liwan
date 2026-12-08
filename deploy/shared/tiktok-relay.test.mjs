import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createHmac } from 'node:crypto'
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createTiktokRelay, SIGNATURE_MAX_AGE_SECONDS } from './tiktok-relay.mjs'

const NOW = 1_700_000_000
const SECRET = 'test-only-tiktok-client-secret'
const PROXY_TOKEN = 'test-only-relay-proxy-token-'.repeat(2)
const MAX_BODY = 1024 * 1024
const TIKTOK_ADAPTER = fileURLToPath(new URL('../../odoo-addons/liwan_inbox/adapters/tiktok.py', import.meta.url))

/** The tenant's own window, read from the Python constant that enforces it (`SIGNATURE_MAX_AGE_RELAY` in
 * `odoo-addons/liwan_inbox/adapters/tiktok.py`) so a change there cannot leave this stand-in tenant judging
 * deliveries against a window the real one no longer uses. */
function pythonConstant(source, name) {
  const match = new RegExp(`^${name} = (\\d+)$`, 'm').exec(source)
  assert.ok(match, `${name} is not a plain integer constant in ${TIKTOK_ADAPTER}`)
  return Number(match[1])
}
const TENANT_WINDOW_SECONDS = pythonConstant(readFileSync(TIKTOK_ADAPTER, 'utf8'), 'SIGNATURE_MAX_AGE_RELAY')

const targets = [
  { host: 'acme.example.test', tenantId: 'acme', database: 'liwan_scratch_acme', filestore: 'liwan_scratch_acme', enabled: true, registryRevision: 1 },
  { host: 'beta.example.test', tenantId: 'beta', database: 'liwan_scratch_beta', filestore: 'liwan_scratch_beta', enabled: true, registryRevision: 2 },
]
const bindings = { schemaVersion: 1, bindings: { openid_acme: 'acme', openid_beta: 'beta', openid_gone: 'gone' } }

const listen = server => new Promise(resolve => {
  server.listen(0, '127.0.0.1', () => resolve(server.address().port))
})
const close = server => new Promise(resolve => {
  server.close(resolve)
  server.closeAllConnections?.()
})

function registryFile(dir, snapshot = { schemaVersion: 1, snapshotRevision: 1, targets }) {
  const path = join(dir, 'registry.json')
  writeFileSync(path, JSON.stringify(snapshot))
  return path
}

function bindingsFile(dir, value = bindings) {
  const path = join(dir, 'bindings.json')
  writeFileSync(path, JSON.stringify(value))
  return path
}

function sign(raw, at = NOW) {
  const timestamp = String(at)
  return `t=${timestamp},s=${createHmac('sha256', SECRET).update(`${timestamp}.`).update(raw).digest('hex')}`
}

function delivery(openId, at = NOW) {
  const raw = Buffer.from(JSON.stringify({ event: 'im_receive_msg', user_openid: openId, content: 'hello' }))
  return { raw, signature: sign(raw, at) }
}

/** The exact state `controllers/tiktok_oauth.py: encode_state` produces: compact JSON with sorted
 * keys, unpadded base64url, and the HMAC-SHA256 hex of that payload with the client secret. */
function signState(fields) {
  const sorted = Object.fromEntries(Object.keys(fields).sort().map(key => [key, fields[key]]))
  const payload = Buffer.from(JSON.stringify(sorted)).toString('base64url')
  return `${payload}.${createHmac('sha256', SECRET).update(payload).digest('hex')}`
}

/** A stand-in tenant origin that records exactly what the relay forwarded. */
async function startTenant({ signatureAgeSeconds = null, clock = () => NOW } = {}) {
  const requests = []
  let status = 200
  let body = 'ok'
  const server = http.createServer(async (req, res) => {
    const chunks = []
    for await (const chunk of req) chunks.push(chunk)
    const raw = Buffer.concat(chunks)
    requests.push({ method: req.method, url: req.url, headers: req.headers, body: raw })
    // The tenant hop as `odoo-addons/liwan_inbox/adapters/tiktok.py: verify_signature` decides it: the same
    // `{timestamp}.{raw}` HMAC and a symmetric window, applied to its own clock rather than the relay's.
    const answer = signatureAgeSeconds === null || tenantAccepts(raw, req.headers['tiktok-signature'], clock(), signatureAgeSeconds)
    res.writeHead(answer ? status : 403, { 'content-type': 'application/json' })
    res.end(answer ? body : 'invalid_signature')
  })
  const port = await listen(server)
  return {
    requests,
    respond(nextStatus, nextBody = 'ok') { status = nextStatus; body = nextBody },
    origin: () => `http://127.0.0.1:${port}`,
    close: () => close(server),
  }
}

/** The tenant's half of TikTok's signature check: the header's timestamp within a symmetric window. */
function tenantAccepts(raw, header, now, windowSeconds) {
  const match = /^t=(\d{1,12}),s=([0-9a-f]{64})$/.exec(typeof header === 'string' ? header : '')
  if (!match || Math.abs(now - Number(match[1])) > windowSeconds) return false
  const digest = createHmac('sha256', SECRET).update(`${match[1]}.`).update(raw).digest()
  return digest.equals(Buffer.from(match[2], 'hex'))
}

async function startRelay({ tenant, dir, registry, bindings: seed = bindings, ...options }) {
  const server = createTiktokRelay({
    clientSecret: SECRET,
    proxyToken: PROXY_TOKEN,
    registryPath: registryFile(dir, registry),
    // `false` starts on the file an earlier relay instance already wrote, as a container restart does.
    bindingsPath: seed === false ? join(dir, 'bindings.json') : bindingsFile(dir, seed),
    tenantOrigin: tenant.origin,
    now: () => NOW,
    ...options,
  })
  return { server, port: await listen(server) }
}

function post(port, raw, signature) {
  return fetch(`http://127.0.0.1:${port}/tiktok/webhook`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...(signature === undefined ? {} : { 'tiktok-signature': signature }) },
    body: raw,
  })
}

/** One internal binding call, with the relay token unless the test omits or replaces it.
 * Both methods name the caller's tenant; `body: null` sends no body at all. */
async function bind(port, openId, { method = 'PUT', tenantId, token = PROXY_TOKEN, body = JSON.stringify({ tenant_id: tenantId }) } = {}) {
  const headers = { 'content-type': 'application/json' }
  if (token !== null) headers['x-liwan-proxy-token'] = token
  const response = await fetch(`http://127.0.0.1:${port}/internal/tiktok/bindings/${openId}`, { method, headers, body })
  return { status: response.status, body: await response.text() }
}

const storedBindings = dir => JSON.parse(readFileSync(join(dir, 'bindings.json'), 'utf8'))

async function fixture(options = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'tiktok-relay-'))
  // `tenant` here is the stand-in tenant's own behaviour, not the server the relay dials.
  const { tenant: tenantOptions, ...relayOptions } = options
  const tenant = await startTenant(tenantOptions)
  const { server, port } = await startRelay({ tenant, dir, ...relayOptions })
  return {
    dir,
    tenant,
    port,
    async close() {
      await close(server)
      await tenant.close()
      rmSync(dir, { recursive: true, force: true })
    },
  }
}

test('the first-hop window matches the Python constant the channel documents', () => {
  // The relay's own replay window and the tenant's wider one are decided together (see the comments in both
  // sources). The tenant's window is read from Python above, so this only has to keep the JS hop honest: a
  // change to one without the other fails here instead of silently diverging.
  const source = readFileSync(TIKTOK_ADAPTER, 'utf8')
  assert.equal(SIGNATURE_MAX_AGE_SECONDS, pythonConstant(source, 'SIGNATURE_MAX_AGE'))
  assert.ok(TENANT_WINDOW_SECONDS > SIGNATURE_MAX_AGE_SECONDS, 'the second hop admits a forward the first accepted')
})

test('the healthcheck route answers GET and HEAD without touching a tenant', async () => {
  const f = await fixture()
  try {
    for (const method of ['GET', 'HEAD']) {
      const response = await fetch(`http://127.0.0.1:${f.port}/healthz`, { method })
      assert.equal(response.status, 200, method)
    }
    assert.equal((await fetch(`http://127.0.0.1:${f.port}/healthz`, { method: 'POST' })).status, 404)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('a valid delivery reaches the tenant unchanged and the answer waits for it', async () => {
  const f = await fixture()
  try {
    const { raw, signature } = delivery('openid_acme')
    f.tenant.respond(202, '{"code":0,"message":"stored"}')
    const response = await post(f.port, raw, signature)
    assert.equal(response.status, 202)
    assert.equal(await response.text(), '{"code":0,"message":"stored"}')
    assert.equal(f.tenant.requests.length, 1)
    const forwarded = f.tenant.requests[0]
    assert.equal(forwarded.method, 'POST')
    assert.equal(forwarded.url, '/api/v1/inbox/hooks/tiktok')
    assert.deepEqual(forwarded.body, raw)
    assert.equal(forwarded.headers['tiktok-signature'], signature)
    assert.equal(forwarded.headers['content-type'], 'application/json')
    // The public tenant hop never carries the relay token or a registry revision: the shared
    // edge refuses any inbound X-Liwan-Proxy-Token (403), and the tenant's guard strips both on the
    // public hop anyway. The relay presents that secret only to its internal binding API.
    assert.equal(forwarded.headers['x-liwan-proxy-token'], undefined)
    assert.equal(forwarded.headers['x-liwan-tenant-revision'], undefined)
  } finally { await f.close() }
})

test('the signature age window is five seconds', async () => {
  const f = await fixture()
  try {
    const stale = delivery('openid_acme', NOW - 6)
    assert.equal((await post(f.port, stale.raw, stale.signature)).status, 403)
    assert.equal(f.tenant.requests.length, 0)
    const fresh = delivery('openid_acme', NOW - 4)
    assert.equal((await post(f.port, fresh.raw, fresh.signature)).status, 200)
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('a signature dated in the future is refused like a stale one', async () => {
  // A future timestamp escapes the replay window as the clock advances, so the window is symmetric.
  const f = await fixture()
  try {
    const ahead = delivery('openid_acme', NOW + 6)
    assert.equal((await post(f.port, ahead.raw, ahead.signature)).status, 403)
    assert.equal(f.tenant.requests.length, 0)
    const near = delivery('openid_acme', NOW + 5)
    assert.equal((await post(f.port, near.raw, near.signature)).status, 200)
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('both hops accept a delivery the relay forwards late, and the tenant still refuses one beyond its window', async () => {
  // One delivery end to end through both real checks. TikTok signs at T0 and the relay receives it at T0, so the
  // first hop sees a fresh timestamp; the forward then takes 6-12 seconds, and the tenant judges the same
  // untouched timestamp against its own clock with its wider window. That delay used to be refused at the
  // second hop while the first had already accepted it (A09-F4 / #499).
  for (const delay of [6, 8, 12]) {
    const signedAt = NOW
    const f = await fixture({
      now: () => signedAt,
      tenant: { signatureAgeSeconds: TENANT_WINDOW_SECONDS, clock: () => signedAt + delay },
    })
    try {
      const { raw, signature } = delivery('openid_acme', signedAt)
      const response = await post(f.port, raw, signature)
      assert.equal(response.status, 200, `a forward of ${delay}s is inside the tenant window`)
      assert.equal(await response.text(), 'ok')
      assert.equal(f.tenant.requests.length, 1, `the tenant received the ${delay}s-late delivery`)
    } finally { await f.close() }
  }
})

test('a delivery beyond the tenant window is refused by the tenant through the relay', async () => {
  // The relay's own forward budget is ten seconds, so a tenant that sees more than thirty seconds has a wrong
  // clock or a replay; the tenant's 403 is a settled answer the relay passes through unchanged.
  const signedAt = NOW
  const f = await fixture({
    now: () => signedAt,
    tenant: { signatureAgeSeconds: TENANT_WINDOW_SECONDS, clock: () => signedAt + TENANT_WINDOW_SECONDS + 1 },
  })
  try {
    const { raw, signature } = delivery('openid_acme', signedAt)
    const response = await post(f.port, raw, signature)
    assert.equal(response.status, 403)
    assert.equal(await response.text(), 'invalid_signature')
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('a missing, truncated or forged signature is refused', async () => {
  const f = await fixture()
  try {
    const { raw, signature } = delivery('openid_acme')
    assert.equal((await post(f.port, raw)).status, 403)
    assert.equal((await post(f.port, raw, signature.slice(0, -1))).status, 403)
    assert.equal((await post(f.port, raw, signature.replace(/.$/, c => (c === '0' ? '1' : '0')))).status, 403)
    assert.equal((await post(f.port, Buffer.from(`${raw.toString()} `), signature)).status, 403)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('an unknown open id answers 200 and forwards nothing', async () => {
  const f = await fixture()
  try {
    const unknown = delivery('openid_unknown')
    assert.equal((await post(f.port, unknown.raw, unknown.signature)).status, 200)
    const bare = Buffer.from(JSON.stringify({ event: 'im_receive_msg' }))
    assert.equal((await post(f.port, bare, sign(bare))).status, 200)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('a binding whose tenant left the registry is ignored, and a disabled tenant too', async () => {
  const f = await fixture()
  try {
    const gone = delivery('openid_gone')
    assert.equal((await post(f.port, gone.raw, gone.signature)).status, 200)
    assert.equal(f.tenant.requests.length, 0)
    registryFile(f.dir, { schemaVersion: 1, snapshotRevision: 2, targets: [{ ...targets[0], enabled: false }, targets[1]] })
    const disabled = delivery('openid_acme')
    assert.equal((await post(f.port, disabled.raw, disabled.signature)).status, 200)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('a tenant that answers 5xx turns into 502 so TikTok retries', async () => {
  const f = await fixture()
  try {
    f.tenant.respond(500, 'boom')
    const { raw, signature } = delivery('openid_acme')
    assert.equal((await post(f.port, raw, signature)).status, 502)
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('a malformed bindings file fails closed instead of forwarding', async () => {
  const f = await fixture()
  try {
    bindingsFile(f.dir, { schemaVersion: 2, bindings: {} })
    const { raw, signature } = delivery('openid_acme')
    assert.equal((await post(f.port, raw, signature)).status, 500)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('an oversized delivery is refused before the body is read or forwarded', async () => {
  const f = await fixture()
  try {
    const status = await new Promise((resolve, reject) => {
      const request = http.request({
        port: f.port,
        path: '/tiktok/webhook',
        method: 'POST',
        headers: { 'content-type': 'application/json', 'content-length': String(MAX_BODY + 1), 'tiktok-signature': sign(Buffer.alloc(0)) },
      }, response => { response.resume(); resolve(response.statusCode) })
      request.on('error', reject)
      request.end('{}')
    })
    assert.equal(status, 413)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('the OAuth callback bounces the unchanged query to the tenant host', async () => {
  const f = await fixture()
  try {
    const state = signState({ c: 'acme', u: 7, ch: 0, n: 'Acme', d: 0, h: 'acme.example.test', x: NOW + 600 })
    const query = `?code=code_123&state=${state}`
    const response = await fetch(`http://127.0.0.1:${f.port}/tiktok/oauth/callback${query}`, { redirect: 'manual' })
    assert.equal(response.status, 302)
    assert.equal(response.headers.get('location'), `https://acme.example.test/api/v1/integrations/oauth/tiktok/callback${query}`)
  } finally { await f.close() }
})

test('an Odoo state naming the tenant database bounces to its public host', async () => {
  // In shared hosting the guard rewrites the Odoo hop's Host to the tenant database, so the
  // request host Odoo signs into `h` is the database identifier, never the public host.
  const f = await fixture()
  try {
    const state = signState({ c: 'acme', u: 7, ch: 0, n: 'Acme', d: 0, h: 'liwan_scratch_acme', x: NOW + 600 })
    const query = `?code=code_123&state=${state}`
    const response = await fetch(`http://127.0.0.1:${f.port}/tiktok/oauth/callback${query}`, { redirect: 'manual' })
    assert.equal(response.status, 302)
    assert.equal(response.headers.get('location'), `https://acme.example.test/api/v1/integrations/oauth/tiktok/callback${query}`)
  } finally { await f.close() }
})

test('a tampered state or an unknown host answers 400 without echoing the input', async () => {
  const f = await fixture()
  try {
    const state = signState({ c: 'acme', u: 7, ch: 0, n: 'NAME_MUST_NOT_ECHO', d: 0, h: 'acme.example.test', x: NOW + 600 })
    const tampered = `${state.slice(0, -1)}${state.at(-1) === '0' ? '1' : '0'}`
    const unknownHost = signState({ c: 'acme', u: 7, ch: 0, n: 'NAME_MUST_NOT_ECHO', d: 0, h: 'evil.example.test', x: NOW + 600 })
    const unknownDatabase = signState({ c: 'acme', u: 7, ch: 0, n: 'NAME_MUST_NOT_ECHO', d: 0, h: 'liwan_scratch_unknown', x: NOW + 600 })
    for (const value of [tampered, unknownHost, unknownDatabase, 'not-a-state', '', signState({ h: 'acme.example.test' }).slice(0, 10)]) {
      const response = await fetch(`http://127.0.0.1:${f.port}/tiktok/oauth/callback?code=code_123&state=${value}`, { redirect: 'manual' })
      assert.equal(response.status, 400)
      const body = await response.text()
      assert.ok(!body.includes('NAME_MUST_NOT_ECHO'))
      assert.ok(!body.includes('acme.example.test'))
      assert.ok(!body.includes('code_123'))
    }
  } finally { await f.close() }
})

// The internal binding API is how a tenant's Odoo registers

test('a binding registers the account and routes its events to that tenant', async () => {
  const f = await fixture({ bindings: { schemaVersion: 1, bindings: {} } })
  try {
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'acme' })).status, 200)
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_new: 'acme' } })
    const { raw, signature } = delivery('openid_new')
    assert.equal((await post(f.port, raw, signature)).status, 200)
    assert.equal(f.tenant.requests.length, 1)
    assert.equal(f.tenant.requests[0].url, '/api/v1/inbox/hooks/tiktok')
  } finally { await f.close() }
})

test('a binding survives a relay restart', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'tiktok-relay-'))
  const tenant = await startTenant()
  try {
    const first = await startRelay({ tenant, dir, bindings: { schemaVersion: 1, bindings: {} } })
    assert.equal((await bind(first.port, 'openid_new', { tenantId: 'acme' })).status, 200)
    // The file is replaced atomically: no temporary sibling stays behind and the file is the contract.
    assert.deepEqual(readdirSync(dir).filter(name => name.endsWith('.tmp')), [])
    assert.deepEqual(storedBindings(dir), { schemaVersion: 1, bindings: { openid_new: 'acme' } })
    await close(first.server)
    const second = await startRelay({ tenant, dir, bindings: false })
    try {
      const { raw, signature } = delivery('openid_new')
      assert.equal((await post(second.port, raw, signature)).status, 200)
      assert.equal(tenant.requests.length, 1)
    } finally { await close(second.server) }
  } finally { await tenant.close(); rmSync(dir, { recursive: true, force: true }) }
})

test('a tenant resends its own binding idempotently', async () => {
  const f = await fixture({ bindings: { schemaVersion: 1, bindings: {} } })
  try {
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'acme' })).status, 200)
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'acme' })).status, 200)
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_new: 'acme' } })
  } finally { await f.close() }
})

test('an account bound to another active tenant answers 409 and keeps its routing', async () => {
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_acme', { tenantId: 'beta' })).status, 409)
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('a binding whose tenant left the registry is replaced, and its events now reach the new tenant', async () => {
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_gone', { tenantId: 'acme' })).status, 200)
    assert.equal(storedBindings(f.dir).bindings.openid_gone, 'acme')
    const { raw, signature } = delivery('openid_gone')
    assert.equal((await post(f.port, raw, signature)).status, 200)
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('the tenant database identifier binds the registry target it belongs to', async () => {
  // Shared hosting hands Odoo its database, not the registry tenant id.
  const f = await fixture({ bindings: { schemaVersion: 1, bindings: {} } })
  try {
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'liwan_scratch_beta' })).status, 200)
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_new: 'beta' } })
    const { raw, signature } = delivery('openid_new')
    assert.equal((await post(f.port, raw, signature)).status, 200)
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('a wrong, missing or truncated proxy token is refused before anything changes', async () => {
  const f = await fixture()
  try {
    for (const token of [null, 'wrong-token-wrong-token-wrong-token!', `${PROXY_TOKEN}x`]) {
      assert.equal((await bind(f.port, 'openid_new', { tenantId: 'acme', token })).status, 403)
      assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', token })).status, 403)
    }
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('a binding names an active registry target and nothing else', async () => {
  const f = await fixture()
  try {
    const disabled = { schemaVersion: 1, snapshotRevision: 2, targets: [{ ...targets[0], enabled: false }, targets[1]] }
    registryFile(f.dir, disabled)
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'acme' })).status, 422)
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'nobody' })).status, 422)
    assert.equal((await bind(f.port, 'openid_new', { tenantId: 'liwan_scratch_acme' })).status, 422)
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('a malformed binding request is refused and the file keeps its contract', async () => {
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_new', { body: '{' })).status, 400)
    assert.equal((await bind(f.port, 'openid_new', { body: '{}' })).status, 400)
    assert.equal((await bind(f.port, 'openid_new', { body: '{"tenant_id": 7}' })).status, 400)
    assert.equal((await bind(f.port, 'not/a/single/segment', { tenantId: 'acme' })).status, 400)
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('the owning tenant removes its binding idempotently and its events stop', async () => {
  const f = await fixture()
  try {
    const removed = await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'acme' })
    assert.equal(removed.status, 200)
    assert.deepEqual(JSON.parse(removed.body), { open_id: 'openid_acme', removed: true })
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_beta: 'beta', openid_gone: 'gone' } })
    const again = await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'acme' })
    assert.equal(again.status, 200)
    assert.deepEqual(JSON.parse(again.body), { open_id: 'openid_acme', removed: false })
    const { raw, signature } = delivery('openid_acme')
    assert.equal((await post(f.port, raw, signature)).status, 200)
    assert.equal(f.tenant.requests.length, 0)
  } finally { await f.close() }
})

test('the tenant database identifier removes the binding it owns', async () => {
  // Shared hosting hands Odoo its database, so the delete names the same identifier the put does.
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'liwan_scratch_acme' })).status, 200)
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_beta: 'beta', openid_gone: 'gone' } })
  } finally { await f.close() }
})

test('another active tenant cannot remove a binding, which keeps routing', async () => {
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'beta' })).status, 409)
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'liwan_scratch_beta' })).status, 409)
    assert.deepEqual(storedBindings(f.dir), bindings)
    const { raw, signature } = delivery('openid_acme')
    assert.equal((await post(f.port, raw, signature)).status, 200)
    assert.equal(f.tenant.requests.length, 1)
  } finally { await f.close() }
})

test('a deletion names an active registry target', async () => {
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'nobody' })).status, 422)
    registryFile(f.dir, { schemaVersion: 1, snapshotRevision: 2, targets: [{ ...targets[0], enabled: false }, targets[1]] })
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'acme' })).status, 422)
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', tenantId: 'liwan_scratch_acme' })).status, 422)
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('a deletion without a tenant body is refused and keeps the file', async () => {
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', body: null })).status, 400)
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', body: '{' })).status, 400)
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', body: '{}' })).status, 400)
    assert.equal((await bind(f.port, 'openid_acme', { method: 'DELETE', body: '{"tenant_id": 7}' })).status, 400)
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('an active tenant drops a binding whose own tenant is no longer active', async () => {
  // A binding of a tenant that left the registry routes nothing (Review Focus 5): any active
  // tenant's removal may drop that stale record instead of answering a conflict.
  const f = await fixture()
  try {
    assert.equal((await bind(f.port, 'openid_gone', { method: 'DELETE', tenantId: 'acme' })).status, 200)
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_acme: 'acme', openid_beta: 'beta' } })
  } finally { await f.close() }
})

/** The control plane's purge of a deleted workspace: every binding of the tenant, enabled or not. */
async function purge(port, tenantId, { method = 'DELETE', token = PROXY_TOKEN } = {}) {
  const headers = token === null ? {} : { 'x-liwan-proxy-token': token }
  const response = await fetch(`http://127.0.0.1:${port}/internal/tiktok/tenants/${tenantId}`, { method, headers })
  return { status: response.status, body: await response.text() }
}

test('the purge route removes every binding of a tenant that is disabled or left the registry, and keeps the others', async () => {
  const disabled = targets.map(target => target.tenantId === 'acme' ? { ...target, enabled: false, retired: true } : target)
  const f = await fixture({
    registry: { schemaVersion: 1, snapshotRevision: 2, targets: disabled },
    bindings: { schemaVersion: 1, bindings: { openid_a1: 'acme', openid_a2: 'acme', openid_beta: 'beta', openid_gone: 'gone' } },
  })
  try {
    const first = await purge(f.port, 'acme')
    assert.equal(first.status, 200)
    assert.deepEqual(JSON.parse(first.body), { removed: 2 })
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_beta: 'beta', openid_gone: 'gone' } })
    // A tenant that left the registry entirely is purged the same way.
    assert.deepEqual(JSON.parse((await purge(f.port, 'gone')).body), { removed: 1 })
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_beta: 'beta' } })
  } finally { await f.close() }
})

test('the purge route refuses a tenant that is still enabled in the registry and removes nothing', async () => {
  const f = await fixture({ bindings: { schemaVersion: 1, bindings: { openid_a1: 'acme', openid_beta: 'beta' } } })
  try {
    assert.equal((await purge(f.port, 'acme')).status, 409)
    assert.equal((await purge(f.port, 'beta')).status, 409)
    assert.deepEqual(storedBindings(f.dir), { schemaVersion: 1, bindings: { openid_a1: 'acme', openid_beta: 'beta' } })
  } finally { await f.close() }
})

test('the purge route is idempotent and leaves the file alone when there is nothing to remove', async () => {
  const disabled = targets.map(target => target.tenantId === 'acme' ? { ...target, enabled: false, retired: true } : target)
  const f = await fixture({ bindings: false, registry: { schemaVersion: 1, snapshotRevision: 2, targets: disabled } })
  try {
    // No bindings file at all, then a tenant with no binding: both are success.
    assert.deepEqual(JSON.parse((await purge(f.port, 'acme')).body), { removed: 0 })
    assert.equal((await purge(f.port, 'nobody')).status, 200)
  } finally { await f.close() }
})

test('the purge route needs the relay token, only DELETE, and a registry-format tenant id', async () => {
  const f = await fixture()
  try {
    assert.equal((await purge(f.port, 'acme', { token: null })).status, 403)
    assert.equal((await purge(f.port, 'acme', { token: 'x'.repeat(PROXY_TOKEN.length) })).status, 403)
    assert.equal((await purge(f.port, 'acme', { method: 'GET' })).status, 405)
    assert.equal((await purge(f.port, 'Acme')).status, 400)
    assert.equal((await purge(f.port, 'a.b')).status, 400)
    assert.equal((await purge(f.port, '%E0%A4%A')).status, 400)
    assert.equal((await purge(f.port, 'a'.repeat(64))).status, 400)
    assert.deepEqual(storedBindings(f.dir), bindings)
  } finally { await f.close() }
})

test('a connection past the cap is closed on accept while the held ones keep answering', async t => {
  const { connect } = await import('node:net')
  const dir = mkdtempSync(join(tmpdir(), 'tiktok-relay-cap-'))
  const relay = createTiktokRelay({ clientSecret: SECRET, registryPath: registryFile(dir), bindingsPath: bindingsFile(dir), proxyToken: PROXY_TOKEN, maxConnections: 2 })
  const port = await listen(relay)
  t.after(async () => { await close(relay); rmSync(dir, { recursive: true, force: true }) })
  assert.equal(createTiktokRelay({ clientSecret: SECRET, registryPath: registryFile(dir), bindingsPath: bindingsFile(dir), proxyToken: PROXY_TOKEN }).maxConnections, 256)
  const open = () => new Promise((resolve, reject) => { const socket = connect(port, '127.0.0.1', () => resolve(socket)); socket.on('error', reject) })
  const held = [await open(), await open()]
  t.after(() => { for (const socket of held) socket.destroy() })
  const extra = await open()
  extra.on('error', () => {})
  const outcome = await new Promise(resolve => {
    let answer = ''
    extra.on('data', chunk => { answer += chunk })
    extra.on('close', () => resolve(answer))
    extra.write('GET /healthz HTTP/1.1\r\nHost: relay\r\nConnection: close\r\n\r\n')
  })
  assert.equal(outcome, '')
  const answer = await new Promise(resolve => {
    held[0].once('data', chunk => resolve(chunk.toString()))
    held[0].write('GET /healthz HTTP/1.1\r\nHost: relay\r\n\r\n')
  })
  assert.match(answer, /^HTTP\/1\.1 200 /)
})
