import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import net from 'node:net'
import { createHash } from 'node:crypto'
import { mkdtempSync, writeFileSync, realpathSync, existsSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createGuard, sessionCodec } from './guard.mjs'
const token = 'release-proxy-token-'.repeat(3)
const keys = { first: 'release-session-key-'.repeat(3) }
const listen = s => new Promise(resolve => s.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${s.address().port}`)))
const call = (base, path, headers, method = 'GET') => new Promise((resolve, reject) => { const req = http.request(new URL(path, base), { method, headers }, res => { let body = ''; res.on('data', b => { body += b }); res.on('end', () => resolve({ status: res.statusCode, body, headers: res.headers })) }); req.on('error', reject); req.end() })
const rawUpgrade = (base, host, cookie = '', path = '/websocket') => new Promise((resolve, reject) => {
  const url = new URL(base); const socket = net.connect(Number(url.port), url.hostname); let raw = ''
  socket.on('connect', () => socket.write(`GET ${path} HTTP/1.1\r\nHost: ${host}\r\n${cookie ? `Cookie: ${cookie}\r\n` : ''}Origin: https://${host}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n`))
  socket.on('data', b => { raw += b }); socket.on('error', reject); socket.on('close', () => resolve(raw))
})
test('actual release routing keeps an old BFF request pinned across online cutover and fences it after drain', async t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-release-http-')))
  const tenant = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1 }
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [tenant] }))
  const blue = http.createServer((req, res) => res.end('blue'))
  const green = http.createServer((req, res) => res.end('green'))
  const blueUrl = await listen(blue); const greenUrl = await listen(green)
  const pools = { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl }, green: { poolId: 'green', releaseId: 'r2', odooUrl: greenUrl, webUrl: greenUrl, wsUrl: greenUrl } }
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools }))
  const initial = { schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify(initial))
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl, releaseRoutesDir: root })
  const base = await listen(guard)
  t.after(() => { for (const server of [guard, blue, green]) { server.closeAllConnections(); server.close() } })
  const sealed = `session_id=${sessionCodec(keys, 'first').seal('same_session', tenant)}`
  const cookie = `__Host-${sealed}`
  assert.equal((await call(base, '/api/v1/me', { host: tenant.host, cookie })).body, 'blue')
  const next = { ...initial, routeRevision: 2, releaseId: 'r2', poolId: 'green', fence: 2, draining: [{ releaseId: 'r1', poolId: 'blue', routeRevision: 1, fence: 1 }] }
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify(next))
  assert.equal((await call(base, '/api/v1/me', { host: tenant.host, cookie })).body, 'green')
  const pinned = { host: tenant.host, cookie: sealed, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', 'x-liwan-release-pool': 'blue', 'x-liwan-release-revision': '1', 'x-liwan-release-fence': '1' }
  assert.equal((await call(base, '/api/v1/me', pinned)).body, 'blue')
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify({ ...next, draining: [] }))
  assert.equal((await call(base, '/api/v1/me', pinned)).status, 403)
  assert.equal((await call(base, '/api/v1/me', { host: tenant.host, 'x-liwan-release-pool': 'blue' })).status, 403)
  writeFileSync(join(root, 'tenant_a.maintenance'), '{}')
  assert.equal((await call(base, '/api/v1/me', { host: tenant.host, cookie })).status, 403)
})

// AC-01: a tenant in maintenance must be indistinguishable from an unknown or disabled host.
test('a tenant in maintenance answers exactly like an unknown and a disabled host', async t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-release-ac01-')))
  const live = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1 }
  const off = { tenantId: 'tenant_b', host: 'b.example.test', database: 'db_b', filestore: 'db_b', enabled: false, registryRevision: 1 }
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [live, off] }))
  const up = http.createServer((req, res) => res.end('up'))
  const upUrl = await listen(up)
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: upUrl, webUrl: upUrl, wsUrl: upUrl } } }))
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify({ schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }))
  writeFileSync(join(root, 'tenant_a.maintenance'), '{}')
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl: upUrl, webUrl: upUrl, wsUrl: upUrl, releaseRoutesDir: root })
  const base = await listen(guard)
  t.after(() => { for (const server of [guard, up]) { server.closeAllConnections(); server.close() } })
  const seen = async host => { const r = await call(base, '/api/v1/me', { host }); const { date, ...headers } = r.headers; return { status: r.status, body: r.body, headers } }
  const unknown = await seen('unknown.example.test')
  assert.equal(unknown.status, 403)
  assert.equal(unknown.body, 'tenant_boundary_rejected')
  assert.deepEqual(await seen(off.host), unknown)
  assert.deepEqual(await seen(live.host), unknown)
  // The WebSocket upgrade refusal is the same raw answer for all three.
  const cookie = `__Host-session_id=${sessionCodec(keys, 'first').seal('same_session', live)}`
  const upgraded = await rawUpgrade(base, 'unknown.example.test', cookie)
  assert.match(upgraded, /^HTTP\/1\.1 403 Forbidden\r\n/)
  assert.equal(await rawUpgrade(base, off.host, cookie), upgraded)
  assert.equal(await rawUpgrade(base, live.host, cookie), upgraded)
})

test('a malformed release route is a silent 403 to the caller and one internal release_route_unavailable line', async t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-release-route-log-')))
  const live = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1 }
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [live] }))
  const up = http.createServer((req, res) => res.end('up'))
  const upUrl = await listen(up)
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: {} }))
  writeFileSync(join(root, 'tenant_a.json'), '{}')
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl: upUrl, webUrl: upUrl, wsUrl: upUrl, releaseRoutesDir: root })
  const base = await listen(guard)
  const lines = []
  const error = mock.method(console, 'error', line => lines.push(line))
  t.after(() => { error.mock.restore(); for (const server of [guard, up]) { server.closeAllConnections(); server.close() } })
  const response = await call(base, '/api/v1/me', { host: live.host })
  assert.equal(response.status, 403)
  assert.equal(response.body, 'tenant_boundary_rejected')
  assert.deepEqual(lines.map(line => JSON.parse(line)), [{ event: 'release_route_unavailable', reason: 'release_route_unavailable', method: 'GET', path: '/api/v1/me', host: live.host }])
})


test('a shielded old write finishes through its child lease after the browser disconnects during retirement', async t => {
  const { createReleaseLease, withReleaseLease, currentReleaseWrite } = await import('../../apps/web/server/utils/releaseRouting.ts')
  const { existsSync } = await import('node:fs')
  const root=realpathSync(mkdtempSync(join(tmpdir(),'liwan-release-shield-')))
  const tenant={tenantId:'tenant_a',host:'a.example.test',database:'db_a',filestore:'db_a',enabled:true,registryRevision:1}
  writeFileSync(join(root,'registry.json'),JSON.stringify({schemaVersion:1,snapshotRevision:1,targets:[tenant]}))
  const old={schemaVersion:1,tenantId:'tenant_a',identityRevision:1,routeRevision:1,releaseId:'r1',poolId:'blue',fence:1,state:'serving'}
  writeFileSync(join(root,'tenant_a.json'),JSON.stringify(old))
  let commits=0, entered, continueOld, childEntered, continueChild, finish
  const ready=new Promise(resolve=>{entered=resolve}), childReady=new Promise(resolve=>{childEntered=resolve})
  const paused=new Promise(resolve=>{continueOld=resolve}), childPaused=new Promise(resolve=>{continueChild=resolve})
  const done=new Promise(resolve=>{finish=resolve})
  let base, parentAdmission
  const odoo=http.createServer((req,res)=>{commits++;res.end('committed')})
  const odooUrl=await listen(odoo)
  const web=http.createServer(async(req,res)=>{
    try {
      parentAdmission=req.headers['x-liwan-release-admission'];entered();await paused
      const pin={poolId:'blue',routeRevision:1,fence:1}
      await withReleaseLease(root,tenant,pin,async()=>{
        const child=currentReleaseWrite();childEntered();await childPaused
        const result=await call(base,'/api/v1/write',{host:tenant.host,'x-liwan-proxy-token':token,'x-liwan-tenant-revision':'1','x-liwan-release-pool':'blue','x-liwan-release-revision':'1','x-liwan-release-fence':'1','x-liwan-release-admission':child.admissionId},'POST')
        assert.equal(result.status,200);assert.equal(result.body,'committed')
      },parentAdmission)
      res.end('finished');finish()
    }catch(error){finish(error);res.end('failed')}
  })
  const webUrl=await listen(web)
  const pools={blue:{poolId:'blue',releaseId:'r1',odooUrl,webUrl,wsUrl:odooUrl},green:{poolId:'green',releaseId:'r2',odooUrl,webUrl,wsUrl:odooUrl}}
  writeFileSync(join(root,'pools.json'),JSON.stringify({schemaVersion:1,pools}))
  const guard=createGuard({registryPath:join(root,'registry.json'),proxyToken:token,keys,activeKid:'first',odooUrl,webUrl,wsUrl:odooUrl,releaseRoutesDir:root})
  base=await listen(guard)
  t.after(()=>{for(const server of [guard,odoo,web]){server.closeAllConnections();server.close()}})
  const browser=http.get(new URL('/slow',base),{headers:{host:tenant.host}})
  browser.on('error',()=>{})
  await ready
  writeFileSync(join(root,'tenant_a.json'),JSON.stringify({...old,poolId:'green',releaseId:'r2',routeRevision:2,fence:2,draining:[{poolId:'blue',releaseId:'r1',routeRevision:1,fence:1}]}))
  writeFileSync(join(root,'tenant_a.blue.1.retired'),'{}')
  await assert.rejects(createReleaseLease(root,tenant,{poolId:'blue',routeRevision:1,fence:1}))
  continueOld();await childReady
  browser.destroy()
  const deadline=Date.now()+2000
  while(existsSync(join(root,'leases/tenant_a',`${parentAdmission}.json`))){
    assert.ok(Date.now()<deadline,'outer lease must close after disconnect')
    await new Promise(resolve=>setImmediate(resolve))
  }
  continueChild()
  const error=await done
  if(error)throw error
  assert.equal(commits,1)
})
test('an open socket holds its lease while its route generation serves and gives it back at cutover', async t => {
  const { existsSync, readdirSync } = await import('node:fs')
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-release-socket-')))
  const tenant = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1 }
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [tenant] }))
  const blue = http.createServer((req, res) => res.end('blue'))
  blue.on('upgrade', (_req, socket) => {
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
    socket.on('error', () => {})
  })
  const blueUrl = await listen(blue)
  const pools = { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl }, green: { poolId: 'green', releaseId: 'r2', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl } }
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools }))
  const initial = { schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify(initial))
  const recheck = 40
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl, releaseRoutesDir: root, socketRecheckMs: recheck })
  const base = await listen(guard)
  t.after(() => { for (const server of [guard, blue]) { server.closeAllConnections(); server.close() } })
  const cookie = `__Host-session_id=${sessionCodec(keys, 'first').seal('same_session', tenant)}`
  const socket = await new Promise((resolve, reject) => {
    const ws = http.request(new URL('/websocket', base), { headers: { host: tenant.host, cookie, origin: `https://${tenant.host}`, connection: 'Upgrade', upgrade: 'websocket' } })
    ws.on('upgrade', (_reply, upgraded) => resolve(upgraded)); ws.on('error', reject); ws.end()
  })
  socket.on('error', () => {})
  const closed = new Promise(resolve => socket.once('close', resolve))
  const leases = () => existsSync(join(root, 'leases/tenant_a')) ? readdirSync(join(root, 'leases/tenant_a')) : []
  await new Promise(resolve => setTimeout(resolve, recheck * 4))
  assert.equal(socket.destroyed, false)
  assert.equal(leases().length, 1)
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify({ ...initial, routeRevision: 2, releaseId: 'r2', poolId: 'green', fence: 2, draining: [{ releaseId: 'r1', poolId: 'blue', routeRevision: 1, fence: 1 }] }))
  await closed
  const deadline = Date.now() + 2000
  while (leases().length) {
    assert.ok(Date.now() < deadline, 'the socket lease must close with the socket')
    await new Promise(resolve => setImmediate(resolve))
  }
})

test('a finished response leaves no lease in the maintenance status, a running one does', async t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-release-status-')))
  const tenant = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1 }
  writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [tenant] }))
  let hold, admitted
  const reached = new Promise(resolve => { admitted = resolve })
  const blue = http.createServer((req, res) => { hold = res; admitted() })
  const blueUrl = await listen(blue)
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools: { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl } } }))
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify({ schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }))
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl: blueUrl, webUrl: blueUrl, wsUrl: blueUrl, releaseRoutesDir: root })
  const base = await listen(guard)
  t.after(() => { for (const server of [guard, blue]) { server.closeAllConnections(); server.close() } })
  // A caller can see a Content-Length response complete before the guard has released its lease and ended that
  // response, so a finished response is the guard's own end of it.
  let responseEnded = false
  guard.on('request', (req, res) => { if (req.url === '/api/v1/me') res.once('finish', () => { responseEnded = true }) })
  const cookie = `__Host-session_id=${sessionCodec(keys, 'first').seal('same_session', tenant)}`
  const status = async () => JSON.parse((await call(base, '/_liwan/release-status', { host: tenant.host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' })).body).leases
  const pending = call(base, '/api/v1/me', { host: tenant.host, cookie })
  await reached
  assert.deepEqual(await status(), [{ poolId: 'blue', operation: 'http' }])
  hold.end('done')
  assert.equal((await pending).body, 'done')
  const deadline = Date.now() + 2000
  while (!responseEnded) {
    assert.ok(Date.now() < deadline, 'the guard must end its response once it released the lease')
    await new Promise(resolve => setImmediate(resolve))
  }
  assert.deepEqual(await status(), [])
})

const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
async function eventually(check, message, timeout = 2000) {
  const deadline = Date.now() + timeout
  while (!check()) { assert.ok(Date.now() < deadline, message); await pause(5) }
}

// A real RFC6455 handshake and masked client text frame over loopback; no browser or live service.
async function streamFixture(t) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-web-only-socket-')))
  const tenant = { tenantId: 'tenant_a', host: 'a.example.test', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1 }
  const publish = (target = tenant) => writeFileSync(join(root, 'registry.json'), JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [target] }))
  publish()
  const sockets = new Set()
  const backend = http.createServer((_req, res) => res.end('backend'))
  backend.on('upgrade', (req, socket) => {
    sockets.add(socket); socket.on('error', () => {}); socket.on('close', () => sockets.delete(socket))
    const accept = createHash('sha1').update(req.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64')
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`)
    let buffered = Buffer.alloc(0)
    socket.on('data', data => {
      buffered = Buffer.concat([buffered, data])
      while (buffered.length >= 6 && buffered.length >= 6 + (buffered[1] & 127)) {
        const length = buffered[1] & 127
        assert.equal(buffered[0], 0x81); assert.equal(buffered[1] & 128, 128)
        const payload = Buffer.from(buffered.subarray(6, 6 + length))
        for (let n = 0; n < length; n++) payload[n] ^= buffered[2 + n % 4]
        socket.write(Buffer.concat([Buffer.from([0x81, length]), payload]))
        buffered = buffered.subarray(6 + length)
      }
    })
  })
  const backendUrl = await listen(backend)
  const web = http.createServer((_req, res) => res.end('new web')); const webUrl = await listen(web)
  const pools = { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: backendUrl, wsUrl: backendUrl, webUrl: backendUrl }, green: { poolId: 'green', releaseId: 'r2', odooUrl: backendUrl, wsUrl: backendUrl, webUrl } }
  const publishPools = () => writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools }))
  publishPools()
  const first = { schemaVersion: 1, tenantId: tenant.tenantId, identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }
  const forward = { ...first, poolId: 'green', releaseId: 'r2', routeRevision: 2, fence: 2, drainMode: 'web-only', draining: [{ poolId: 'blue', releaseId: 'r1', routeRevision: 1, fence: 1 }] }
  const reverse = { ...first, routeRevision: 3, fence: 3, drainMode: 'web-only', draining: [...forward.draining, { poolId: 'green', releaseId: 'r2', routeRevision: 2, fence: 2 }] }
  const route = value => writeFileSync(join(root, 'tenant_a.json'), JSON.stringify(value))
  route(first)
  const guard = createGuard({ registryPath: join(root, 'registry.json'), proxyToken: token, keys, activeKid: 'first', odooUrl: backendUrl, webUrl: backendUrl, wsUrl: backendUrl, releaseRoutesDir: root, socketRecheckMs: 20 })
  const base = await listen(guard)
  const cookie = `__Host-session_id=${sessionCodec(keys, 'first').seal('stream_session', tenant)}`
  const open = async (envelope = cookie) => {
    const socket = await new Promise((resolve, reject) => {
      const req = http.request(new URL('/websocket', base), { headers: { host: tenant.host, cookie: envelope, origin: `https://${tenant.host}`, connection: 'Upgrade', upgrade: 'websocket', 'sec-websocket-version': '13', 'sec-websocket-key': 'dGhlIHNhbXBsZSBub25jZQ==' } })
      req.setTimeout(2000, () => req.destroy(Error('handshake_timeout')))
      req.on('upgrade', (reply, socket) => { socket.setTimeout(0); assert.equal(reply.headers['sec-websocket-accept'], 's3pPLMBiTxaQ9kYGzzhZRbK+xOo='); resolve(socket) }); req.on('response', reply => { reply.resume(); reject(Error(`upgrade_refused_${reply.statusCode}`)) }); req.on('error', reject); req.end()
    })
    sockets.add(socket); socket.on('close', () => sockets.delete(socket)); socket.on('error', () => {})
    let received = Buffer.alloc(0); socket.on('data', data => { received = Buffer.concat([received, data]) }); socket.resume()
    const exchange = async text => {
      const payload = Buffer.from(text); const mask = Buffer.from([7, 11, 13, 17]); const encoded = Buffer.from(payload)
      for (let n = 0; n < encoded.length; n++) encoded[n] ^= mask[n % 4]
      received = Buffer.alloc(0); socket.write(Buffer.concat([Buffer.from([0x81, 128 | payload.length]), mask, encoded]))
      await eventually(() => received.length >= payload.length + 2 || socket.destroyed, 'the websocket echo must arrive')
      assert.equal(socket.destroyed, false, 'a compatible admitted websocket must remain open')
      assert.deepEqual(received, Buffer.concat([Buffer.from([0x81, payload.length]), payload]))
    }
    return { socket, exchange }
  }
  const leases = () => existsSync(join(root, 'leases/tenant_a')) ? readdirSync(join(root, 'leases/tenant_a')).filter(name => name.endsWith('.json')) : []
  t.after(() => { for (const socket of sockets) socket.destroy(); for (const server of [guard, backend, web]) { server.closeAllConnections(); server.close() }; rmSync(root, { recursive: true, force: true }) })
  return { root, tenant, first, forward, reverse, route, publish, pools, publishPools, open, leases, base, cookie }
}

test('verified web-only switch and reversal preserve websocket traffic and its retired-generation lease', { timeout: 8000 }, async t => {
  const f = await streamFixture(t); const old = await f.open(); await old.exchange('before')
  f.route(f.forward)
  writeFileSync(join(f.root, 'tenant_a.blue.1.retired'), '{}')
  await pause(90); await old.exchange('forward')
  assert.equal(f.leases().length, 1)
  const green = await f.open(); await green.exchange('new-green')
  f.route(f.reverse)
  writeFileSync(join(f.root, 'tenant_a.green.2.retired'), '{}')
  await pause(90); await old.exchange('reverse-old'); await green.exchange('reverse-green')
  assert.equal(f.leases().length, 2)
  const pinned = { host: f.tenant.host, cookie: f.cookie.replace('__Host-', ''), 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1', 'x-liwan-release-pool': 'blue', 'x-liwan-release-revision': '1', 'x-liwan-release-fence': '1' }
  assert.equal((await call(f.base, '/api/v1/me', pinned)).status, 403, 'a retire barrier still rejects new entries')
  old.socket.destroy(); green.socket.destroy(); await eventually(() => !f.leases().length, 'all completed websocket leases must disappear')
})

const streamRevocations = {
  'ordinary migration without marker': f => { const { drainMode, ...ordinary } = f.forward; f.route(ordinary) },
  'unknown marker': f => f.route({ ...f.forward, drainMode: 'anything' }),
  'removed pin': f => f.route({ ...f.forward, draining: [] }),
  'wrong fence': f => f.route({ ...f.forward, draining: [{ ...f.forward.draining[0], fence: 9 }] }),
  'wrong release': f => f.route({ ...f.forward, draining: [{ ...f.forward.draining[0], releaseId: 'other' }] }),
  'active Odoo endpoint change': f => { f.pools.green.odooUrl = 'http://127.0.0.1:1'; f.publishPools() },
  'active websocket endpoint change': f => { f.pools.green.wsUrl = 'http://127.0.0.1:1'; f.publishPools() },
  'old Odoo endpoint change': f => { f.pools.blue.odooUrl = 'http://127.0.0.1:1'; f.publishPools() },
  'shared AI endpoint change': f => { f.pools.green.aiUrl = 'http://127.0.0.1:1'; f.pools.green.aiStateVersion = '1'; f.publishPools() },
  'active pool release change': f => { f.pools.green.releaseId = 'other'; f.publishPools() },
  'old websocket endpoint change': f => { f.pools.blue.wsUrl = 'http://127.0.0.1:1'; f.publishPools() },
  'changed binding at same revision': f => f.publish({ ...f.tenant, database: 'db_other', filestore: 'db_other' }),
  'changed tenant identity': f => f.publish({ ...f.tenant, tenantId: 'tenant_other' }),
  'changed host': f => f.publish({ ...f.tenant, host: 'other.example.test' }),
  'revoked tenant': f => f.publish({ ...f.tenant, enabled: false }),
  'new registry revision': f => f.publish({ ...f.tenant, registryRevision: 2 }),
  'pending registry': f => writeFileSync(join(f.root, 'registry.json.pending'), '{}'),
  'maintenance': f => writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}'),
  'maintenance route': f => f.route({ ...f.forward, state: 'maintenance' }),
  'missing durable lease': f => rmSync(join(f.root, 'leases/tenant_a', f.leases()[0])),
  'wrong lease generation': f => { const path = join(f.root, 'leases/tenant_a', f.leases()[0]); writeFileSync(path, JSON.stringify({ ...JSON.parse(readFileSync(path)), fence: 9 })) },
  'wrong lease owner': f => { const path = join(f.root, 'leases/tenant_a', f.leases()[0]); writeFileSync(path, JSON.stringify({ ...JSON.parse(readFileSync(path)), tenantId: 'tenant_other' })) },
}
for (const [reason, revoke] of Object.entries(streamRevocations)) test(`verified web-only websocket closes on ${reason}`, { timeout: 5000 }, async t => {
  const f = await streamFixture(t); const { socket, exchange } = await f.open(); await exchange('admitted')
  f.route(f.forward); revoke(f)
  await eventually(() => socket.destroyed, `the websocket must close on ${reason}`)
  await eventually(() => !f.leases().length, 'revoked websocket must give back its lease')
})


test('verified web-only websocket still loses its expired session envelope', { timeout: 5000 }, async t => {
  const f = await streamFixture(t)
  const ageing = sessionCodec(keys, 'first', () => Math.floor(Date.now() / 1000) - 8 * 60 * 60 + 3).seal('stream_session', f.tenant)
  const { socket, exchange } = await f.open(`__Host-session_id=${ageing}`)
  await exchange('admitted'); f.route(f.forward)
  await eventually(() => socket.destroyed, 'an expired envelope must still close an admitted websocket', 4000)
  await eventually(() => !f.leases().length, 'the expired websocket must release its lease')
})
