import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { POOL_LIMITS } from '../../apps/web/server/utils/bufferAdmission.mjs'
import { createGuard } from './guard.mjs'

// Demo calls and tenant sign-in are admitted by separate queues of the same size: neither can use up the other's.
const { active: ACTIVE, queued: QUEUED } = POOL_LIMITS.session
const WAIT = 15_000
const token = 'synthetic-proxy-marker-'.repeat(3)
const keys = { test: 'synthetic-signing-marker-'.repeat(3) }
const PROSPECT = 'app.example.test'
const tenant = { host: 'acme.example.test', tenantId: 'tenant_acme', database: 'acme_db', filestore: 'acme_db', enabled: true, registryRevision: 1 }
const demoHex = 'a'.repeat(12)
const demo = { host: `demo-${demoHex}.example.test`, tenantId: `demo_${demoHex}`, database: `liwan_demo_${demoHex}`, filestore: `liwan_demo_${demoHex}`, enabled: true, registryRevision: 1 }

const address = { 'x-liwan-client-ip': '192.0.2.9' }
const demoCalls = [
  ...['start', 'resend', 'verify', 'status'].map(action => ({ host: PROSPECT, path: `/api/commercial/demo/${action}`, headers: address })),
  { host: PROSPECT, path: '/api/commercial/demo/start', method: 'OPTIONS' },
  ...['enter', 'quote'].map(action => ({ host: demo.host, path: `/api/commercial/demo/${action}`, headers: address })),
]
const [demoStart] = demoCalls
const signIn = { host: tenant.host, path: '/api/auth/login' }
const trustedSignIn = { host: tenant.host, path: '/web/session/authenticate', headers: { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' } }

const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
/** Turns the event loop until `done`; the tests mock setTimeout, so the deadline reads the clock. */
const until = async done => {
  const deadline = Date.now() + 5000
  while (!done()) { if (Date.now() > deadline) throw Error('test_timeout'); await new Promise(resolve => setImmediate(resolve)) }
}

/** A running guard whose upstream holds every call sent by `hang` until `answerHung`, and answers every other one at once. */
async function slowGuard(t) {
  const root = mkdtempSync(join(tmpdir(), 'liwan-guard-demo-admission-'))
  const publish = (name, target) => {
    writeFileSync(join(root, name), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [target] }))
    return join(root, name)
  }
  const hung = []
  const backend = http.createServer((req, res) => {
    req.resume()
    req.once('end', () => { if (req.headers['x-test-hang']) hung.push(res); else res.end('ok') })
  })
  const backendUrl = await listen(backend)
  const guard = createGuard({ registryPath: publish('registry.json', tenant), demoRegistryPath: publish('demo-registry.json', demo), proxyToken: token, prospectHost: PROSPECT, keys, activeKid: 'test', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl })
  const url = await listen(guard)
  t.after(() => { mock.timers.reset(); for (const server of [guard, backend]) { server.closeAllConnections(); server.close() } })
  const send = ({ host, path, headers, method = 'POST' }, { hang = false, timeout = 0 } = {}) => new Promise((resolve, reject) => {
    const request = http.request(new URL(path, url), { method, headers: { host, 'content-type': 'application/json', ...headers, ...(hang ? { 'x-test-hang': '1' } : {}) } }, reply => {
      let text = ''
      reply.on('data', chunk => { text += chunk }); reply.on('end', () => resolve({ status: reply.statusCode, text })); reply.on('error', reject)
    })
    request.setTimeout(timeout, () => request.destroy(Error('test_timeout'))); request.on('error', reject); request.end(method === 'POST' ? '{}' : undefined)
  })
  return {
    /** A call the guard must answer without waiting for a hung one. */
    call: request => send(request, { timeout: 2000 }),
    /** A call that may wait in a queue. */
    queue: request => send(request),
    /** Uses up the active places of a queue; resolves once the upstream holds every call. */
    hang: async requests => {
      const answers = requests.map(request => send(request, { hang: true }))
      // The calls still open when the test ends are cut by its cleanup.
      for (const answer of answers) answer.catch(() => {})
      await until(() => hung.length === requests.length)
      return answers
    },
    answerHung: () => { for (const res of hung.splice(0)) res.end('late') },
  }
}
const repeat = (count, requests) => Array.from({ length: count }, (_, index) => requests[index % requests.length])
const assertRefused = answer => assert.deepEqual([answer.status, JSON.parse(answer.text).code], [502, 'tenant_upstream_unavailable'])

test('slow demo calls that fill their own admission never delay a tenant sign-in on either hop', async t => {
  const guard = await slowGuard(t)
  for (const demoCall of demoCalls) {
    const slow = await guard.hang(repeat(ACTIVE, [demoCall]))
    for (const request of [signIn, trustedSignIn, { ...signIn, host: demo.host }]) {
      assert.deepEqual(await guard.call(request), { status: 200, text: 'ok' }, `${request.path} behind ${demoCall.path}`)
    }
    guard.answerHung()
    await Promise.all(slow)
  }
})

test('demo calls beyond their bound get the existing refusal: at once when the queue is full, else after the existing wait', async t => {
  const guard = await slowGuard(t)
  mock.timers.enable({ apis: ['setTimeout'] })
  const admitted = await guard.hang(repeat(ACTIVE, demoCalls))
  const refused = []
  const waiting = repeat(QUEUED + 1, demoCalls).map(request => guard.queue(request).then(answer => { refused.push(answer) }))
  // One more call than the queue holds: its refusal proves that all the others are waiting.
  await until(() => refused.length > 0)
  mock.timers.tick(WAIT - 1)
  assert.equal((await guard.call(signIn)).status, 200)
  assert.equal(refused.length, 1)
  mock.timers.tick(1)
  await Promise.all(waiting)
  assert.equal(refused.length, QUEUED + 1)
  refused.forEach(assertRefused)
  // The admitted calls were not cut, and the end of their relay gives the places back.
  guard.answerHung()
  for (const answer of await Promise.all(admitted)) assert.deepEqual(answer, { status: 200, text: 'late' })
  assert.equal((await guard.call(demoStart)).status, 200)
})

test('tenant sign-in keeps its own bound and wait, and a full one never delays a demo call', async t => {
  const guard = await slowGuard(t)
  mock.timers.enable({ apis: ['setTimeout'] })
  await guard.hang(repeat(ACTIVE, [signIn]))
  const refused = []
  const waiting = repeat(QUEUED + 1, [signIn]).map(request => guard.queue(request).then(answer => { refused.push(answer) }))
  await until(() => refused.length > 0)
  for (const request of [...demoCalls, trustedSignIn]) assert.equal((await guard.call(request)).status, 200, request.path)
  assert.equal(refused.length, 1)
  mock.timers.tick(WAIT)
  await Promise.all(waiting)
  refused.forEach(assertRefused)
})
