// Actual guard and leases, Python route publication, synthetic loopback services only.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, readdirSync, realpathSync, rmSync, unlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createGuard, sessionCodec } from './guard.mjs'
import { withReleaseLease, currentReleaseWrite } from '../../apps/web/server/utils/releaseRouting.ts'
import { validateRegistry } from '../../apps/web/server/utils/tenantRegistry.ts'

const repo = fileURLToPath(new URL('../../', import.meta.url))
const token = randomBytes(32).toString('hex')
const keys = { lab: randomBytes(32).toString('hex') }
const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${server.address().port}`)))
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done }); return { promise, resolve } }
const pin = route => Object.fromEntries(['releaseId', 'poolId', 'routeRevision', 'fence'].map(key => [key, route[key]]))
function request(base, path, headers = {}, method = 'GET') {
  return new Promise((resolve, reject) => {
    const req = http.request(new URL(path, base), { method, headers }, res => {
      let body = ''
      res.on('data', chunk => { body += chunk })
      res.on('error', reject)
      res.on('end', () => resolve({ status: res.statusCode, body }))
    })
    req.setTimeout(5000, () => req.destroy(Error('lab request timeout')))
    req.on('error', reject)
    req.end(method === 'POST' ? '{}' : undefined)
  })
}
const release = (releaseId, digit) => ({
  releaseId, liwanCommit: digit.repeat(40), odooCommit: 'a'.repeat(40),
  images: { odoo: `lab/odoo@sha256:${'a'.repeat(64)}`, web: `lab/web@sha256:${digit.repeat(64)}` },
  assetsId: releaseId, moduleVersions: { liwan_core: '19.0.1.0.0' }, upgradeModules: [], installModules: [],
  mode: 'online', affectedServices: ['web'], aiStateVersion: 'ai1',
  compatibilityEvidence: { reviewer: 'lab_reviewer', reference: 'lab_review', apiCompatible: true,
    sessionCompatible: true, concurrentWritesCompatible: true, jobsCompatible: true },
  rollbackPolicy: { oldWritesCompatible: true },
})
function python(args, input) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.env.PYTHON || 'python3', ['-B', ...args], { cwd: repo, stdio: ['pipe', 'pipe', 'pipe'], timeout: 5000 })
    let out = '', error = ''
    child.stdout.on('data', data => { out += data })
    child.stderr.on('data', data => { error += data })
    child.on('error', reject)
    child.on('close', code => { if (code !== 0) reject(Error(`lab transition failed (${code}): ${error}`)); else { try { resolve(JSON.parse(out)) } catch (e) { reject(e) } } })
    child.stdin.on('error', reject)
    child.stdin.end(JSON.stringify(input))
  })
}
async function transition(input, action = 'switch') {
  const result = await python(['deploy/release/release.py', 'rehearse-web', '--environment', 'lab', '--action', action], input)
  assert.equal(result.action, action)
  return action === 'retire' ? result.retired : result.route
}
// This independent schema parity check has no route or environment dispatch.
const checkIdentity = input => python(['-c', 'import json,sys; from deploy.release.web_handover import _identity; p=json.load(sys.stdin); print(json.dumps(_identity(**p)))'], input)
async function retainAssets(root) {
  for (const releaseId of ['r1', 'r2']) {
    const source = join(root, `public-${releaseId}`)
    mkdirSync(join(source, '_nuxt'), { recursive: true })
    writeFileSync(join(source, '_nuxt', `${releaseId}.abcdefgh.js`), `synthetic ${releaseId}`)
    await python(['-c', 'import json,sys; from deploy.shared.assets import publish_assets; p=json.load(sys.stdin); print(json.dumps(publish_assets(**p)))'],
      { sourcePublicDir: source, assetStoreDir: join(root, 'assets'), releaseId })
  }
}

test('lab registry validation matches the real guard on host and resource boundary fixtures', { timeout: 20000 }, async () => {
  const tenant = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a',
    filestore: 'db_a', enabled: true, registryRevision: 1 }
  const cases = [
    ['host', 'INVALID', false], ['host', 'A.EXAMPLE.TEST', false], ['host', 'a..test', false],
    ['host', 'a.test.', false], ['host', 'a.-b.test', false], ['host', 'ä.example.test', false],
    ['host', `${'a'.repeat(64)}.test`, false],
    ['host', ['a'.repeat(63), 'b'.repeat(63), 'c'.repeat(63), 'd'.repeat(62)].join('.'), false],
    ['host', ['a'.repeat(63), 'b'.repeat(63), 'c'.repeat(63), 'd'.repeat(61)].join('.'), true],
    ['host', 'a.b', true], ['host', `${'a'.repeat(63)}.test`, true],
    ['database', 'bad/name', false], ['database', 'db-invalid', false],
    ['database', 'a'.repeat(64), false], ['database', '1db', false],
    ['database', 'a'.repeat(63), true], ['database', 'db_valid_1', true],
  ]
  for (const selected of [true, false]) {
    for (const [field, value, valid] of cases) {
      const row = { ...(selected ? tenant : { ...tenant, tenantId: 'tenant_b', host: 'b.example.test',
        database: 'db_b', filestore: 'db_b', enabled: false }), [field]: value }
      if (field === 'database') row.filestore = value
      const registry = { schemaVersion: 1, snapshotRevision: 1, targets: selected ? [row] : [tenant, row] }
      const input = { tenant: selected ? row : tenant, registry }
      if (valid) {
        assert.doesNotThrow(() => validateRegistry(registry))
        assert.equal(await checkIdentity(input), null)
      } else {
        assert.throws(() => validateRegistry(registry))
        await assert.rejects(checkIdentity(input), /web_rehearsal_refused/)
      }
    }
  }
})

test('web rehearsal preserves admitted writes downloads and sockets through forward and reverse', { timeout: 20000 }, async t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-web-handover-guard-')))
  const servers = [], pauses = new Map(), ledger = [], seenWeb = [], files = [], sockets = [], peers = []
  let badProbe = false, deadProbePool, pulse = 0
  const received = new Map()
  t.after(() => {
    for (const hold of pauses.values()) hold.resume.resolve()
    for (const socket of [...sockets, ...peers]) socket.destroy()
    for (const server of servers) { server.closeAllConnections(); server.close() }
    rmSync(root, { recursive: true, force: true })
  })
  const tenants = ['a', 'b'].map(letter => ({ tenantId: `tenant_${letter}`, host: `${letter}.example.test`,
    database: `db_${letter}`, filestore: `db_${letter}`, enabled: true, registryRevision: 1 }))
  const [tenant, other] = tenants
  const cookie = target => `__Host-session_id=${sessionCodec(keys, 'lab').seal(`lab_session_${target.tenantId}`, target)}`
  const initial = { schemaVersion: 1, tenantId: tenant.tenantId, identityRevision: 1,
    routeRevision: 1, fence: 1, releaseId: 'r1', poolId: 'blue', state: 'serving' }
  const save = (name, value) => writeFileSync(join(root, name), JSON.stringify(value))
  writeFileSync(join(root, '.web-handover-lab'), 'isolated-loopback-only\n')
  save('registry.json', { schemaVersion: 1, snapshotRevision: 1, targets: tenants })
  save('tenant_a.json', initial)
  save('tenant_b.json', { ...initial, tenantId: other.tenantId })
  const odoo = http.createServer((req, res) => {
    if (req.url === '/api/v1/admin/tenant-export/7/download') {
      res.writeHead(200, { 'content-type': 'application/zip', 'content-disposition': 'attachment; filename="lab.zip"' })
      res.write('file-start:')
      files.push(res)
      return
    }
    const record = { operation: new URL(req.url, 'http://lab.invalid').searchParams.get('operation'),
      database: req.headers.host, cookie: req.headers.cookie }
    ledger.push(record)
    res.end(JSON.stringify(record))
  })
  odoo.on('upgrade', (_req, socket) => {
    socket.on('error', () => {})
    peers.push(socket)
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
  })
  servers.push(odoo)
  const odooUrl = await listen(odoo)
  let base
  const web = poolId => http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://lab.invalid')
      if (url.pathname === '/.well-known/liwan-web-readiness') {
        assert.equal(req.method, 'POST')
        if (deadProbePool === poolId) return
        const fixture = JSON.parse(readFileSync(join(root, '.web-readiness-session.json')))
        assert.equal(req.headers['content-type'], 'application/json')
        assert.equal(req.headers['transfer-encoding'], undefined)
        assert.ok(/^[0-9]{1,3}$/.test(req.headers['content-length']))
        const expectedLength = Number(req.headers['content-length'])
        assert.ok(expectedLength > 0 && expectedLength <= 128)
        assert.ok(!Object.keys(req.headers).some(name => /^(x-liwan-|x-odoo-|x-openerp-)/.test(name)))
        const chunks = []
        let length = 0
        for await (const chunk of req) {
          length += chunk.length
          assert.ok(length <= expectedLength && length <= 128)
          chunks.push(chunk)
        }
        assert.equal(length, expectedLength)
        assert.deepEqual(JSON.parse(Buffer.concat(chunks).toString('utf8')), { challenge: fixture.challenge })
        const valid = !req.headers.cookie || req.headers.cookie === `liwan_lab_session=${fixture.sessionId}`
        const body = JSON.stringify({ challenge: fixture.challenge, tenantId: tenant.tenantId,
          identityRevision: 1, releaseId: poolId === 'blue' ? 'r1' : 'r2', poolId,
          sessionIdentity: valid && !badProbe ? fixture.sessionIdentity : 'wrong' })
        res.setHeader('Content-Type', 'application/json')
        res.setHeader('Content-Length', Buffer.byteLength(body))
        res.setHeader('Set-Cookie', `liwan_lab_session=${fixture.sessionId}`)
        res.end(body)
        return
      }
      const operation = url.searchParams.get('operation')
      const boundTenant = tenants.find(target => target.host === req.headers.host)
      assert.ok(boundTenant)
      const admitted = { poolId: req.headers['x-liwan-release-pool'],
        routeRevision: Number(req.headers['x-liwan-release-revision']), fence: Number(req.headers['x-liwan-release-fence']) }
      assert.equal(admitted.poolId, poolId)
      seenWeb.push({ operation, ...admitted, tenantId: boundTenant.tenantId })
      const hold = pauses.get(operation)
      if (hold) { hold.entered.resolve(); await hold.resume.promise }
      const result = await withReleaseLease(root, boundTenant, admitted, () => request(base,
        `/api/v1/lab-save?operation=${operation}`, { host: boundTenant.host, cookie: req.headers.cookie,
          'content-type': 'application/json', 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1',
          'x-liwan-release-pool': admitted.poolId, 'x-liwan-release-revision': String(admitted.routeRevision),
          'x-liwan-release-fence': String(admitted.fence), 'x-liwan-release-admission': currentReleaseWrite().admissionId },
        'POST'), req.headers['x-liwan-release-admission'])
      assert.equal(result.status, 200)
      res.end(JSON.stringify({ ...JSON.parse(result.body), ...admitted }))
    } catch (error) { res.statusCode = 500; res.end(String(error)) }
  })
  const blue = web('blue'), green = web('green')
  servers.push(blue, green)
  const blueUrl = await listen(blue), greenUrl = await listen(green)
  save('pools.json', { schemaVersion: 1, pools: Object.fromEntries([
    ['blue', 'r1', blueUrl], ['green', 'r2', greenUrl],
  ].map(([poolId, releaseId, webUrl]) => [poolId, { poolId, releaseId, webUrl, odooUrl, wsUrl: odooUrl }])) })
  await retainAssets(root)
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys,
    activeKid: 'lab', odooUrl, webUrl: blueUrl, wsUrl: odooUrl, releaseRoutesDir: root, releaseAssetsDir: join(root, 'assets'),
    socketRecheckMs: 25, exportDownload: { recheckMs: 25, idleMs: 5000 } })
  servers.push(guard)
  base = await listen(guard)
  const openDownload = () => new Promise((resolve, reject) => {
    const req = http.request(new URL('/api/v1/admin/tenant-export/7/download', base),
      { headers: { host: tenant.host, cookie: cookie(tenant) } }, res => {
        assert.equal(res.statusCode, 200)
        const download = { res, body: '', outcome: undefined }
        res.on('data', data => { download.body += data })
        download.ended = new Promise(done => {
          res.on('end', () => { download.outcome = 'complete'; done() })
          res.on('error', () => { download.outcome = 'cut'; done() })
        })
        resolve(download)
      })
    req.setTimeout(5000, () => req.destroy(Error('lab download timeout')))
    req.on('error', reject); req.end()
  })
  const openSocket = () => new Promise((resolve, reject) => {
    const req = http.request(new URL('/websocket', base), { headers: { host: tenant.host,
      cookie: cookie(tenant), origin: `https://${tenant.host}`, connection: 'Upgrade', upgrade: 'websocket' } })
    req.setTimeout(2000, () => req.destroy(Error('lab upgrade timeout')))
    req.on('upgrade', (_reply, socket) => {
      socket.on('error', () => {})
      received.set(socket, '')
      socket.on('data', data => received.set(socket, received.get(socket) + data.toString()))
      sockets.push(socket)
      resolve(socket)
    })
    req.on('response', res => { res.resume(); reject(Error(`upgrade refused ${res.statusCode}`)) })
    req.on('error', reject); req.end()
  })
  const assertStreamsOpen = async downloads => {
    // Four rechecks must pass, not merely the interval between two polls.
    await new Promise(resolve => setTimeout(resolve, 100))
    for (const download of downloads) {
      assert.equal(download.res.destroyed, false, 'admitted file must keep its original connection')
      assert.equal(download.outcome, undefined)
    }
    const marker = `pulse-${++pulse}`
    for (const [index, socket] of sockets.entries()) {
      assert.equal(socket.destroyed, false, 'admitted socket must retain its pin')
      peers[index].write(marker)
    }
    const deadline = Date.now() + 1000
    while (!sockets.every(socket => received.get(socket).includes(marker))) {
      assert.ok(Date.now() < deadline, 'existing websocket must still deliver bytes')
      await new Promise(resolve => setTimeout(resolve, 5))
    }
  }
  const accepted = []
  const operation = async (id, target = tenant) => {
    const response = await request(base, `/api/lab-save?operation=${id}`, { host: target.host,
      cookie: cookie(target), 'content-type': 'application/json' }, 'POST')
    assert.equal(response.status, 200, response.body)
    const result = JSON.parse(response.body)
    assert.equal(result.operation, id)
    assert.equal(result.database, target.database)
    assert.equal(result.cookie, `session_id=lab_session_${target.tenantId}`)
    accepted.push(id)
    return result
  }
  const hold = id => { const value = { entered: deferred(), resume: deferred() }; pauses.set(id, value); return value }
  const source = release('r1', 'b'), target = release('r2', 'c')
  const ready = (expected, reverse = false) => ({ tenantId: tenant.tenantId, identityRevision: 1,
    releaseId: reverse ? 'r1' : 'r2', poolId: reverse ? 'blue' : 'green',
    routeRevision: expected.routeRevision, fence: expected.fence,
    sampledAtMs: Date.now(), memoryTotalBytes: 1000, memoryAvailableBytes: 250,
    diskAvailableBytes: 1000, rollbackBytes: 500, cpuPercent: 80, cpuWindowSeconds: 120,
    activeTrials: 0, queuedTrials: 0, sessionIdentity: 'lab_subject_a' })
  const change = (expected, reverse = false, action, readiness = ready(expected, reverse)) =>
    transition({ root, tenant, source: reverse ? target : source, target: reverse ? source : target,
      expected: pin(expected), target_pool: reverse ? 'blue' : 'green', readiness }, action || (reverse ? 'reverse' : 'switch'))
  const unchanged = readFileSync(join(root, 'tenant_a.json'), 'utf8')
  assert.equal((await change(initial, false, 'preflight')).routeRevision, 2)
  assert.equal(readFileSync(join(root, 'tenant_a.json'), 'utf8'), unchanged)
  badProbe = true
  await assert.rejects(change(initial), /web_rehearsal_refused/)
  badProbe = false
  for (const invalid of [{ activeTrials: 1 }, { queuedTrials: 1 }, { memoryAvailableBytes: 249 }, { sampledAtMs: Date.now() - 16000 }]) {
    await assert.rejects(change(initial, false, 'switch', { ...ready(initial), ...invalid }), /web_rehearsal_refused/)
  }
  writeFileSync(join(root, '.web-readiness-session.json'), '{}')
  await assert.rejects(change(initial), /web_rehearsal_refused/)
  assert.equal(readFileSync(join(root, '.web-readiness-session.json'), 'utf8'), '{}')
  unlinkSync(join(root, '.web-readiness-session.json'))
  const retained = join(root, 'assets', '_nuxt', 'r1.abcdefgh.js')
  const retainedBytes = readFileSync(retained)
  writeFileSync(retained, 'tampered')
  await assert.rejects(change(initial), /web_rehearsal_refused/)
  writeFileSync(retained, retainedBytes)
  assert.equal(readFileSync(join(root, 'tenant_a.json'), 'utf8'), unchanged)
  assert.equal((await operation('before')).poolId, 'blue')
  const oldHold = hold('old-inflight'), oldRequest = operation('old-inflight')
  oldRequest.catch(() => {}) // Teardown on an earlier assertion can close this held request before its final await.
  await oldHold.entered.promise
  const oldFile = await openDownload()
  await openSocket()
  const forward = change(initial)
  const duringForward = await Promise.all(['forward-1', 'forward-2', 'forward-3'].map(id => operation(id)))
  const next = await forward
  assert.equal(next.drainMode, 'web-only')
  await assertStreamsOpen([oldFile])
  for (const response of duringForward) assert.ok(['blue:1', 'green:2'].includes(`${response.poolId}:${response.routeRevision}`))
  assert.equal((await operation('after-forward')).poolId, 'green')
  const oldAsset = await request(base, '/_nuxt/r1.abcdefgh.js', { host: tenant.host, cookie: cookie(tenant) })
  assert.equal(oldAsset.status, 200)
  assert.equal(oldAsset.body, 'synthetic r1')
  const greenHold = hold('green-inflight'), greenRequest = operation('green-inflight')
  greenRequest.catch(() => {}) // Its original promise is still asserted after the hold is released.
  await greenHold.entered.promise
  const greenFile = await openDownload()
  await openSocket()
  deadProbePool = 'green' // Recovery must not depend on a fresh response from the failed candidate.
  const reverse = change(next, true)
  const duringReverse = await Promise.all(['reverse-1', 'reverse-2', 'reverse-3'].map(id => operation(id)))
  const back = await reverse
  deadProbePool = undefined
  assert.equal(back.drainMode, 'web-only')
  await assertStreamsOpen([oldFile, greenFile])
  for (const response of duringReverse) assert.ok(['green:2', 'blue:3'].includes(`${response.poolId}:${response.routeRevision}`))
  assert.equal((await operation('after-reverse')).routeRevision, 3)
  const candidateAsset = await request(base, '/_nuxt/r2.abcdefgh.js', { host: tenant.host, cookie: cookie(tenant) })
  assert.equal(candidateAsset.status, 200)
  assert.equal(candidateAsset.body, 'synthetic r2')
  assert.equal((await operation('other-tenant', other)).routeRevision, 1)
  assert.deepEqual(back.draining, [pin(initial), pin(next)])
  const retire = generation => transition({ root, tenant, expected: pin(back), generation: pin(generation) }, 'retire')
  assert.equal(await retire(initial), false, 'the actual old in-flight lease prevents retirement')
  assert.equal(await retire(next), false, 'the actual candidate in-flight lease prevents retirement')
  await assert.rejects(change(back), /web_rehearsal_refused/)
  for (const file of files) file.end('file-end')
  await Promise.all([oldFile.ended, greenFile.ended])
  for (const download of [oldFile, greenFile]) {
    assert.equal(download.outcome, 'complete')
    assert.equal(download.body, 'file-start:file-end')
  }
  for (const socket of sockets) socket.destroy()
  oldHold.resume.resolve(); greenHold.resume.resolve()
  const [oldResult, greenResult] = await Promise.all([oldRequest, greenRequest])
  assert.deepEqual([oldResult.poolId, oldResult.routeRevision, oldResult.fence], ['blue', 1, 1])
  assert.deepEqual([greenResult.poolId, greenResult.routeRevision, greenResult.fence], ['green', 2, 2])
  const deadline = Date.now() + 2000
  while (readdirSync(join(root, 'leases', tenant.tenantId)).length) {
    assert.ok(Date.now() < deadline, 'accepted operations must naturally release their leases')
    await new Promise(resolve => setImmediate(resolve))
  }
  assert.equal(await retire(initial), true)
  assert.equal(JSON.parse(readFileSync(join(root, 'tenant_a.json'))).drainMode, 'web-only')
  await assert.rejects(change(back), /web_rehearsal_refused/)
  assert.equal(await retire(next), true)
  assert.equal(JSON.parse(readFileSync(join(root, 'tenant_a.json'))).drainMode, undefined)
  assert.equal((await change(back)).routeRevision, 4)
  assert.equal((await operation('after-drain')).routeRevision, 4)
  const crossed = await request(base, '/api/lab-save?operation=crossed', { host: other.host, cookie: cookie(tenant) }, 'POST')
  assert.equal(crossed.status, 403)
  assert.equal(ledger.length, accepted.length)
  assert.equal(seenWeb.length, accepted.length)
  const expectedOperations = ['before', 'old-inflight', 'forward-1', 'forward-2', 'forward-3',
    'after-forward', 'green-inflight', 'reverse-1', 'reverse-2', 'reverse-3', 'after-reverse', 'other-tenant', 'after-drain']
  assert.deepEqual([...accepted].sort(), [...expectedOperations].sort())
  assert.deepEqual(ledger.map(item => item.operation).sort(), [...expectedOperations].sort())
  assert.equal(new Set(ledger.map(item => item.operation)).size, accepted.length)
  assert.equal(ledger.filter(item => item.database === other.database).length, 1)
  assert.equal(accepted.length, 13)
  assert.deepEqual(JSON.parse(readFileSync(join(root, 'tenant_b.json'))), { ...initial, tenantId: other.tenantId })
})
