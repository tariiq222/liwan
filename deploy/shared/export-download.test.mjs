import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { existsSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createExportDownloads, createGuard, sessionCodec } from './guard.mjs'
import { createDedicatedGuard } from './dedicated_guard.mjs'
import { connect } from 'node:net'

// Offline: the guards are real, Odoo's worker port, its evented port and Nuxt are loopback servers.
const token = 'synthetic-download-proxy-'.repeat(3)
const keys = { first: 'synthetic-download-key-'.repeat(3) }
const tenant = letter => ({ tenantId: `tenant_${letter}`, host: `${letter}.example.test`, database: `db_${letter}`, filestore: `db_${letter}`, enabled: true, registryRevision: 1 })
const tenants = ['a', 'b', 'c'].map(tenant)
const DOWNLOAD = '/api/v1/admin/tenant-export/7/download'
const DEADLINE = 2000

const wait = ms => new Promise(resolve => setTimeout(resolve, ms))
async function until(condition, message) {
  const deadline = Date.now() + DEADLINE
  while (!condition()) { assert.ok(Date.now() < deadline, message); await wait(5) }
}

/** One guard of each kind over the same three upstreams. `reply` answers the evented port, `worker` the worker port. */
async function fixture(t, kind, { reply, worker, timings } = {}) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-export-download-')))
  const seen = []
  const upstream = (name, answer) => http.createServer((req, res) => {
    seen.push({ name, method: req.method, url: req.url, headers: req.headers })
    if (answer) answer(req, res); else res.end(name)
  })
  const servers = { odoo: upstream('odoo', worker), web: upstream('web'), evented: upstream('evented', reply) }
  const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
  const [odooUrl, webUrl, wsUrl] = [await listen(servers.odoo), await listen(servers.web), await listen(servers.evented)]
  const route = ({ tenantId, registryRevision }) => ({ schemaVersion: 1, tenantId, identityRevision: registryRevision, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' })
  const publish = targets => writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets }))
  publish(tenants)
  for (const one of tenants) writeFileSync(join(root, `${one.tenantId}.json`), JSON.stringify(route(one)))
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { blue: { poolId: 'blue', releaseId: 'r1', odooUrl, webUrl, wsUrl } } }))
  let guard
  if (kind === 'dedicated') {
    const { tenantId, database, filestore, host } = tenants[0]
    writeFileSync(join(root, 'binding.json'), JSON.stringify({ tenantId, database, filestore, identityRevision: 1, host, commercialMode: 'non_saas' }))
    guard = createDedicatedGuard({ bindingPath: join(root, 'binding.json'), releaseRoutesDir: root, proxyToken: token, exportDownload: timings })
  } else {
    guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl, webUrl, wsUrl, exportDownload: timings, ...(kind === 'shared' ? { releaseRoutesDir: root } : {}) })
  }
  const url = await listen(guard)
  t.after(() => { for (const server of [guard, ...Object.values(servers)]) { server.closeAllConnections(); server.close() }; rmSync(root, { recursive: true, force: true }) })
  const cookieOf = one => `__Host-session_id=${kind === 'dedicated' ? 'raw_sid' : sessionCodec(keys, 'first').seal('raw_sid', one)}`
  /** Opens a request and resolves at its head; `ended` tells how its body ended. The path is sent as written. */
  const open = (path = DOWNLOAD, { method = 'GET', headers = {}, of = tenants[0], signedIn = true, body } = {}) => new Promise((resolve, reject) => {
    const { hostname, port } = new URL(url)
    const req = http.request({ hostname, port, path, method, agent: false, headers: { host: of.host, ...(signedIn ? { cookie: cookieOf(of) } : {}), ...headers } }, res => {
      const reply = { status: res.statusCode, headers: res.headers, body: '', res, req }
      res.on('data', chunk => { reply.body += chunk })
      reply.ended = new Promise(done => { res.on('end', () => done('complete')); res.on('error', () => done('cut')) })
      resolve(reply)
    })
    req.on('error', reject); req.end(body)
  })
  const leases = () => tenants.flatMap(({ tenantId }) => existsSync(join(root, 'leases', tenantId)) ? readdirSync(join(root, 'leases', tenantId)) : [])
  const trusted = { 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', cookie: cookieOf(tenants[0]).replace('__Host-', '') }
  return { root, seen, url, cookie: cookieOf(tenants[0]), open, leases, publish, trusted }
}
const finished = async reply => { assert.equal(await reply.ended, 'complete'); return reply }
const kinds = ['shared', 'shared without release routes', 'dedicated']

// Both ways an upstream dies after its headers: the connection drops, or the body stops being HTTP.
const deaths = { dropped: res => res.socket.destroy(), malformed: res => res.socket.end('not-a-chunk\r\n') }
for (const kind of kinds) for (const [name, die] of Object.entries(deaths)) for (const length of [undefined, 1000]) {
  test(`${kind}: an upstream ${name} mid-body (${length ? 'known length' : 'chunked'}) cuts the caller and gives the lease back`, async t => {
    let answer
    const f = await fixture(t, kind, { worker: (_req, res) => { if (length) res.setHeader('content-length', length); res.write('first part'); answer = res } })
    const reply = await f.open('/api/v1/me', { headers: f.trusted, signedIn: false })
    await until(() => reply.body === 'first part', 'the first part must arrive')
    die(answer)
    const outcome = await Promise.race([reply.ended, wait(DEADLINE).then(() => 'hanging')])
    assert.equal(outcome, 'cut')
    await until(() => !f.leases().length, 'the lease must close with the reply')
  })
}

const streamed = { 'content-type': 'application/zip', 'content-disposition': 'attachment; filename="export.zip"', 'accept-ranges': 'bytes', etag: '"file-1"', 'cache-control': 'private, no-store' }
/** Odoo's evented port as `Stream` answers: whole, a range, or the head alone. */
const file = (req, res) => {
  const headers = req.headers.range ? { ...streamed, 'content-length': '4', 'content-range': 'bytes 2-5/10' } : { ...streamed, 'content-length': '10' }
  res.writeHead(req.headers.range ? 206 : 200, headers); res.end(req.headers.range ? '2345' : '0123456789')
}
/** A download that sends its first bytes and stays open; `replies` holds the open upstream responses. */
const held = replies => (_req, res) => { res.writeHead(200, streamed); res.write('first part'); replies.push(res) }
/** An upstream that always has more to send; `replies` holds the open upstream responses. */
const endless = replies => (_req, res) => {
  res.writeHead(200, streamed)
  const chunk = Buffer.alloc(1 << 16), more = () => { while (!res.destroyed && res.write(chunk)); }
  res.on('drain', more); replies.push(res); more()
}
/** A browser that takes bytes only when told: `take(limit)` reads up to `limit` bytes the kernel holds and returns how many there were. */
function reader(t, f) {
  const socket = connect(Number(new URL(f.url).port), '127.0.0.1')
  socket.on('error', () => {}); socket.on('readable', () => {}); t.after(() => socket.destroy())
  socket.write(`GET ${DOWNLOAD} HTTP/1.1\r\nHost: ${tenants[0].host}\r\nCookie: ${f.cookie}\r\n\r\n`)
  return { take: limit => { const bytes = socket.read(Math.min(limit, socket.readableLength)); return bytes ? bytes.length : 0 } }
}
/** Every slot of the tenant is free and none was given back twice: exactly two downloads fit. */
async function assertAllSlotsFree(f, { moving = false } = {}) {
  const open = [await f.open(), await f.open()]
  assert.deepEqual(open.map(reply => reply.status), [200, 200])
  if (moving) await until(() => open.every(reply => reply.body.length > 0 && !reply.res.destroyed && !reply.res.readableEnded), 'both downloads must be moving and stay open')
  assert.equal((await f.open()).status, 429)
  for (const reply of open) reply.req.destroy()
  await until(() => !f.leases().length, 'the leases must close with their downloads')
}

for (const kind of kinds) {
  test(`${kind}: the export file goes from Odoo's evented port to the browser with its range and file headers`, async t => {
    const f = await fixture(t, kind, { reply: file })
    const whole = await finished(await f.open(DOWNLOAD, { headers: { cookie: `${kind === 'dedicated' ? '__Host-session_id=raw_sid' : f.trusted.cookie.replace('session_id', '__Host-session_id')}; __Host-liwan_device=synthetic-device-token-0123456789; preference=x`, authorization: 'Bearer forged', 'x-liwan-csrf': 'c', 'x-forwarded-host': 'evil.test', 'x-liwan-expected-company-id': '1', 'sec-fetch-site': 'same-origin' }, signedIn: false }))
    assert.equal(whole.status, 200); assert.equal(whole.body, '0123456789')
    assert.equal(whole.headers['x-accel-buffering'], 'no')
    for (const [name, value] of Object.entries({ ...streamed, 'content-length': '10' })) assert.equal(whole.headers[name], value, name)
    const { name, url, headers } = f.seen.at(-1)
    assert.deepEqual([name, url, headers.cookie], ['evented', DOWNLOAD, 'session_id=raw_sid'])
    assert.equal(headers.host, kind === 'dedicated' ? tenants[0].host : tenants[0].database)
    for (const dropped of ['authorization', 'x-liwan-csrf', 'x-liwan-expected-company-id', 'x-liwan-proxy-token']) assert.equal(headers[dropped], undefined, dropped)
    assert.notEqual(headers['x-forwarded-host'], 'evil.test')
    const part = await finished(await f.open(DOWNLOAD, { headers: { range: 'bytes=2-5', 'if-range': '"file-1"' } }))
    assert.deepEqual([part.status, part.body, part.headers['content-range'], part.headers['x-accel-buffering']], [206, '2345', 'bytes 2-5/10', 'no'])
    assert.deepEqual([f.seen.at(-1).headers.range, f.seen.at(-1).headers['if-range']], ['bytes=2-5', '"file-1"'])
    const head = await finished(await f.open(DOWNLOAD, { method: 'HEAD' }))
    assert.deepEqual([head.status, head.body, head.headers['content-length'], f.seen.at(-1).method], [200, '', '10', 'HEAD'])
    assert.ok(f.seen.every(request => request.name === 'evented'))
  })

  test(`${kind}: an alias, another method, a body, another site and the web server's hop are refused before any upstream`, async t => {
    const f = await fixture(t, kind, { reply: file })
    const aliases = [`${DOWNLOAD}/`, `${DOWNLOAD}?x=1`, `${DOWNLOAD}?`, DOWNLOAD.replace('/7/', '/0/'), DOWNLOAD.replace('/7/', '/07/'), DOWNLOAD.replace('/7/', '/-7/'), DOWNLOAD.replace('/7/', '/7a/'),
      DOWNLOAD.replace('/7/', '/12345678901/'), DOWNLOAD.replace('/7/', '//7/'), DOWNLOAD.replace('/7/', '/./7/'), DOWNLOAD.replace('/7/', '/7/x/../'), DOWNLOAD.replace('/7/', '%2f7/'), DOWNLOAD.replace('/7/', '/7%2F'),
      DOWNLOAD.replace('/7/', '/%37/'), DOWNLOAD.replace('download', '%64ownload'), DOWNLOAD.replace('download', 'Download'), DOWNLOAD.replace('/api/', '/API/'), `/x/..${DOWNLOAD}`, `/api//v1/admin/tenant-export/7/download`, `${DOWNLOAD}/more`, `${DOWNLOAD}%20`, DOWNLOAD.replace('/7/', '/7%0a/')]
    for (const path of aliases) assert.equal((await f.open(path)).status, 403, path)
    for (const path of aliases) assert.equal((await f.open(path, { headers: f.trusted, signedIn: false })).status, 403, `trusted ${path}`)
    for (const method of ['POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']) assert.equal((await f.open(DOWNLOAD, { method })).status, 403, method)
    assert.equal((await f.open(DOWNLOAD, { headers: { 'content-length': '2' }, body: '{}' })).status, 403)
    for (const site of ['cross-site', 'same-site']) assert.equal((await f.open(DOWNLOAD, { headers: { 'sec-fetch-site': site } })).status, 403, site)
    assert.equal((await f.open(DOWNLOAD, { headers: f.trusted, signedIn: false })).status, 403)
    assert.equal((await f.open(DOWNLOAD, { headers: { 'x-liwan-proxy-token': 'forged' } })).status, 403)
    assert.deepEqual(f.seen, [])
    // The list beside it stays Nuxt's.
    assert.equal((await finished(await f.open('/api/v1/admin/tenant-export'))).body, 'web')
    await until(() => !f.leases().length, 'a refused request must leave no lease')
  })

  test(`${kind}: a download needs this tenant's own session`, async t => {
    const f = await fixture(t, kind, { reply: file })
    for (const headers of [{}, { cookie: 'session_id=planted' }]) {
      const reply = await finished(await f.open(DOWNLOAD, { headers, signedIn: false }))
      assert.deepEqual([reply.status, JSON.parse(reply.body).code, reply.headers['cache-control']], [401, 'unauthorized', 'no-store'])
    }
    if (kind !== 'dedicated') assert.equal((await f.open(DOWNLOAD, { headers: { cookie: `__Host-session_id=${sessionCodec(keys, 'first').seal('sid', tenants[1])}` }, signedIn: false })).status, 403)
    assert.deepEqual(f.seen, [])
  })

  test(`${kind}: a third download of a tenant is told to come back in a minute, and a place opens when one ends`, async t => {
    const replies = []
    const f = await fixture(t, kind, { reply: (req, res) => { if (req.method === 'HEAD') file(req, res); else held(replies)(req, res) } })
    const first = await f.open()
    // The page asks with HEAD and then GETs: the HEAD's place is free again before its answer ends.
    for (let round = 0; round < 5; round++) assert.equal((await finished(await f.open(DOWNLOAD, { method: 'HEAD' }))).status, 200)
    const second = await f.open()
    for (const method of ['GET', 'HEAD']) {
      const refused = await finished(await f.open(DOWNLOAD, { method }))
      assert.deepEqual([refused.status, refused.headers['retry-after']], [429, '60'])
      if (method === 'GET') assert.equal(JSON.parse(refused.body).code, 'rate_limited')
    }
    replies[0].end(' and the rest')
    assert.equal((await finished(first)).body, 'first part and the rest')
    second.req.destroy()
    await until(() => replies[1].destroyed, 'a caller that left must take its upstream with it')
    await assertAllSlotsFree(f)
  })

  test(`${kind}: only a file reply passes; whatever else Odoo answers is replaced, and the place is free again`, async t => {
    let answer
    const f = await fixture(t, kind, { reply: (req, res) => answer(req, res) })
    const internalPage = 'odoo-internal-page'
    for (const [status, seen, code] of [[400, 502, 'export_download_unavailable'], [401, 401, 'unauthorized'], [403, 403, 'forbidden'], [404, 404, 'not_found'], [412, 412, 'precondition_failed'], [416, 416, 'range_not_satisfiable'], [429, 429, 'rate_limited'], [500, 502, 'export_download_unavailable'], [303, 502, 'export_download_unavailable']]) {
      answer = (_req, res) => { res.writeHead(status, { 'content-type': 'text/html', 'x-odoo-trace': internalPage, location: `http://db_a/${internalPage}`, 'content-range': 'bytes */10', 'set-cookie': `session_id=${internalPage}` }); res.end(internalPage.repeat(5000)) }
      const reply = await finished(await f.open())
      assert.deepEqual([reply.status, JSON.parse(reply.body).code], [seen, code], String(status))
      assert.ok(!JSON.stringify([reply.headers, reply.body]).includes(internalPage), String(status))
      assert.equal(reply.headers['content-range'], status === 416 ? 'bytes */10' : undefined)
    }
    // A resume of a file that was replaced: Odoo judges the condition the browser sent, and the browser learns that the file changed.
    answer = (req, res) => { res.writeHead(req.headers['if-match'] === '"file-1"' ? 200 : 412); res.end(internalPage) }
    for (const condition of [{ 'if-match': '"file-0"' }, { 'if-unmodified-since': 'Wed, 21 Oct 2015 07:28:00 GMT' }]) for (const method of ['GET', 'HEAD']) {
      const reply = await finished(await f.open(DOWNLOAD, { method, headers: { range: 'bytes=2-', ...condition } }))
      const [[name, value]] = Object.entries(condition)
      assert.deepEqual([reply.status, f.seen.at(-1).name, f.seen.at(-1).headers[name]], [412, 'evented', value], `${method} ${name}`)
      assert.equal(reply.body, method === 'HEAD' ? '' : '{"code":"precondition_failed","message":"The export file changed. Start the download again."}')
    }
    assert.equal((await finished(await f.open(DOWNLOAD, { headers: { 'if-match': '"file-1"' } }))).status, 200)
    // Odoo gone before it answered.
    answer = req => req.socket.destroy()
    assert.equal((await finished(await f.open())).status, 502)
    answer = held([])
    await assertAllSlotsFree(f)
  })

  test(`${kind}: a download ends when no byte moves, whichever side stalls, and never for its age`, async t => {
    let answer
    const f = await fixture(t, kind, { reply: (req, res) => answer(req, res), timings: { idleMs: 150 } })
    // Odoo never answers.
    answer = () => {}
    assert.equal((await finished(await f.open())).status, 502)
    // Odoo stops in the middle.
    const stalled = []; answer = held(stalled)
    const cut = await f.open()
    assert.equal(await cut.ended, 'cut')
    await until(() => stalled[0].destroyed, 'the stalled upstream must close')
    // The browser stops reading.
    const unsent = []; answer = endless(unsent)
    const unread = await f.open()
    unread.res.pause()
    await until(() => unsent[0].destroyed, 'a download nobody reads must end')
    unread.req.destroy()
    // A slow one lives on while bytes move.
    answer = (_req, res) => { res.writeHead(200, streamed); let sent = 0; const timer = setInterval(() => { res.write('.'); if (++sent === 8) { clearInterval(timer); res.end() } }, 50) }
    assert.equal((await finished(await f.open())).body, '........')
    // Recount while bytes move: an idle fixture may correctly lose its slot within this test's 150ms limit.
    answer = endless([])
    await assertAllSlotsFree(f, { moving: true })
  })
}

// The kernel buffers up to a few MiB before the guard sees a reader move, so both readers take more than that within one limit.
const SLOW_LIMIT = 800
for (const kind of ['shared', 'dedicated']) {
  test(`${kind}: a steady slow reader and one that pauses and resumes keep their download, one that stays away loses it`, async t => {
    const replies = []
    const f = await fixture(t, kind, { reply: endless(replies), timings: { idleMs: SLOW_LIMIT } })
    const steady = reader(t, f), pausing = reader(t, f)
    const started = Date.now()
    let taken = 0
    for (let turn = 0; Date.now() - started < 4 * SLOW_LIMIT; turn++) {
      taken += steady.take(1 << 16)
      // Away for half the limit, then back for as long.
      if (Math.floor((Date.now() - started) / (SLOW_LIMIT / 2)) % 2) pausing.take(Infinity)
      await wait(5)
    }
    assert.ok(taken > 0); assert.equal(replies.length, 2)
    assert.deepEqual(replies.map(reply => reply.destroyed), [false, false])
    // Both stop reading: each is cut within two limits.
    await wait(2 * SLOW_LIMIT)
    await until(() => replies.every(reply => reply.destroyed), 'a reader that stays away must lose its download')
    await until(() => !f.leases().length, 'the leases must close with their downloads')
  })

  test(`${kind}: a maintenance barrier or a new route generation cuts an open download at the next recheck`, async t => {
    const f = await fixture(t, kind, { reply: held([]), timings: { recheckMs: 30 } })
    const routeFile = join(f.root, 'tenant_a.json')
    const serving = JSON.stringify({ schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' })
    const changes = {
      barrier: () => writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}'),
      generation: () => writeFileSync(routeFile, serving.replace('"routeRevision":1', '"routeRevision":2').replace('"fence":1', '"fence":2')),
    }
    for (const [name, change] of Object.entries(changes)) {
      const reply = await f.open()
      await wait(120)
      assert.equal(reply.res.destroyed, false, 'a served tenant keeps its download')
      change()
      assert.equal(await reply.ended, 'cut', name)
      rmSync(join(f.root, 'tenant_a.maintenance'), { force: true }); writeFileSync(routeFile, serving)
    }
    await assertAllSlotsFree(f)
  })
}

test('shared: a disabled or republished tenant loses its download, a neighbour and an expired envelope do not', async t => {
  const f = await fixture(t, 'shared without release routes', { reply: held([]), timings: { recheckMs: 30 } })
  const neighbour = await f.open(DOWNLOAD, { of: tenants[1] })
  for (const change of [{ enabled: false }, { registryRevision: 2 }]) {
    f.publish(tenants)
    const reply = await f.open()
    f.publish([{ ...tenants[0], ...change }, ...tenants.slice(1)])
    assert.equal(await reply.ended, 'cut', JSON.stringify(change))
  }
  f.publish(tenants)
  // Sealed eight hours ago but for two seconds: admitted now, expired while the file still moves.
  const ageing = sessionCodec(keys, 'first', () => Math.floor(Date.now() / 1000) - 8 * 60 * 60 + 2).seal('raw_sid', tenants[0])
  const long = await f.open(DOWNLOAD, { headers: { cookie: `__Host-session_id=${ageing}` }, signedIn: false })
  assert.equal(long.status, 200)
  await wait(2200)
  assert.equal((await f.open(DOWNLOAD, { headers: { cookie: `__Host-session_id=${ageing}` }, signedIn: false })).status, 403)
  assert.equal(long.res.destroyed, false); assert.equal(neighbour.res.destroyed, false)
})

test('shared: four downloads run at once in one guard, and a tenant at its limit never blocks another', async t => {
  const f = await fixture(t, 'shared', { reply: held([]) })
  const running = []
  for (const of of [tenants[0], tenants[0], tenants[1]]) running.push(await f.open(DOWNLOAD, { of }))
  assert.equal((await f.open(DOWNLOAD, { of: tenants[0] })).status, 429)
  running.push(await f.open(DOWNLOAD, { of: tenants[2] }))
  assert.deepEqual(running.map(reply => reply.status), [200, 200, 200, 200])
  assert.equal((await f.open(DOWNLOAD, { of: tenants[1] })).status, 429)
  assert.equal(f.leases().length, 4)
  running[3].req.destroy()
  await until(() => f.leases().length === 3, 'the lease of a caller that left must close')
  assert.equal((await f.open(DOWNLOAD, { of: tenants[1] })).status, 200)
})


test('shared: verified web-only forward switch and reversal preserve a real file transfer and its slot until completion', { timeout: 8000 }, async t => {
  const replies = []
  const f = await fixture(t, 'shared', { reply: held(replies), timings: { recheckMs: 20, idleMs: 4000 } })
  const pools = JSON.parse(readFileSync(join(f.root, 'pools.json')))
  pools.pools.green = { ...pools.pools.blue, poolId: 'green', releaseId: 'r2', webUrl: 'http://127.0.0.1:1' }
  writeFileSync(join(f.root, 'pools.json'), JSON.stringify(pools))
  const first = JSON.parse(readFileSync(join(f.root, 'tenant_a.json')))
  const forward = { ...first, poolId: 'green', releaseId: 'r2', routeRevision: 2, fence: 2, drainMode: 'web-only', draining: [{ poolId: 'blue', releaseId: 'r1', routeRevision: 1, fence: 1 }] }
  const publish = route => writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify(route))
  const old = await f.open()
  publish(forward); writeFileSync(join(f.root, 'tenant_a.blue.1.retired'), '{}')
  await wait(100)
  assert.equal(old.res.destroyed, false, 'the admitted transfer must survive the forward switch')
  replies[0].write(' forward')
  await until(() => old.body === 'first part forward', 'file bytes must still pass after switch')
  const green = await f.open()
  publish({ ...first, routeRevision: 3, fence: 3, drainMode: 'web-only', draining: [...forward.draining, { poolId: 'green', releaseId: 'r2', routeRevision: 2, fence: 2 }] })
  writeFileSync(join(f.root, 'tenant_a.green.2.retired'), '{}')
  await wait(100)
  assert.equal(old.res.destroyed, false); assert.equal(green.res.destroyed, false)
  assert.equal(f.leases().length, 2)
  assert.equal((await f.open()).status, 429, 'old transfers keep their metered places across reversal')
  replies[0].end(' reverse done'); replies[1].end(' green done')
  assert.equal((await finished(old)).body, 'first part forward reverse done')
  assert.equal((await finished(green)).body, 'first part green done')
  await until(() => !f.leases().length, 'completed transfers must release every generation lease')
  await assertAllSlotsFree(f)
})

const fileRevocations = {
  'unknown marker': f => { const route = JSON.parse(readFileSync(join(f.root, 'tenant_a.json'))); writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify({ ...route, drainMode: 'unknown' })) },
  'same-revision database rebind': f => f.publish([{ ...tenants[0], database: 'db_other', filestore: 'db_other' }, ...tenants.slice(1)]),
  'removed durable lease': f => rmSync(join(f.root, 'leases/tenant_a', f.leases()[0])),
  'changed evented endpoint': f => { const pools = JSON.parse(readFileSync(join(f.root, 'pools.json'))); pools.pools.green.wsUrl = 'http://127.0.0.1:1'; writeFileSync(join(f.root, 'pools.json'), JSON.stringify(pools)) },
  'maintenance': f => writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}'),
}
for (const [reason, revoke] of Object.entries(fileRevocations)) test(`shared: verified web-only file transfer closes on ${reason}`, { timeout: 5000 }, async t => {
  const f = await fixture(t, 'shared', { reply: held([]), timings: { recheckMs: 20 } })
  const pools = JSON.parse(readFileSync(join(f.root, 'pools.json')))
  pools.pools.green = { ...pools.pools.blue, poolId: 'green', releaseId: 'r2' }
  writeFileSync(join(f.root, 'pools.json'), JSON.stringify(pools))
  const route = JSON.parse(readFileSync(join(f.root, 'tenant_a.json')))
  const reply = await f.open()
  writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify({ ...route, poolId: 'green', releaseId: 'r2', routeRevision: 2, fence: 2, drainMode: 'web-only', draining: [{ poolId: 'blue', releaseId: 'r1', routeRevision: 1, fence: 1 }] }))
  revoke(f)
  assert.equal(await Promise.race([reply.ended, wait(DEADLINE).then(() => 'hanging')]), 'cut', reason)
  await until(() => !f.leases().length, 'a revoked file transfer must return its lease')
})


test('an already transferred file completes while its own lease removal is settling', { timeout: 3000 }, async t => {
  const source = http.createServer((_req, res) => { res.writeHead(200, streamed); res.write('file bytes'); setTimeout(() => res.end(' complete'), 60) })
  const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
  const target = new URL(await listen(source))
  let held = true
  const serve = createExportDownloads({ idleMs: 2000, recheckMs: 10 })
  const edge = http.createServer((req, res) => serve(req, res, {
    tenantId: 'tenant_a', signedIn: true, target, headers: {}, replyHeaders: headers => headers,
    stillServed: () => held,
    // The durable removal can settle after unlink has already removed the admission record.
    closeLease: async () => { held = false; await wait(100) },
  }))
  const base = await listen(edge)
  t.after(() => { for (const server of [edge, source]) { server.closeAllConnections(); server.close() } })
  const reply = await new Promise((resolve, reject) => {
    const req = http.get(new URL(DOWNLOAD, base), res => {
      const reply = { body: '' }; res.on('data', chunk => { reply.body += chunk })
      reply.ended = new Promise(done => { res.on('end', () => done('complete')); res.on('error', () => done('cut')) }); resolve(reply)
    }); req.on('error', reject)
  })
  assert.equal((await finished(reply)).body, 'file bytes complete')
  assert.equal(held, false)
})
