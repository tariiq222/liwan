import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync, mkdirSync, existsSync, readdirSync, realpathSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { readReleaseRoute, selectReleaseRoute, withReleaseLease, createReleaseLease, currentReleaseWrite } from '../../apps/web/server/utils/releaseRouting.ts'

function fixture() {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-release-')))
  const tenant = { tenantId: 'tenant_a', registryRevision: 1 }
  const route = { schemaVersion: 1, tenantId: 'tenant_a', identityRevision: 1, routeRevision: 1, releaseId: 'r1', poolId: 'blue', fence: 1, state: 'serving' }
  const pools = { blue: { poolId: 'blue', releaseId: 'r1', odooUrl: 'http://odoo-blue:8069', webUrl: 'http://web-blue:3000', wsUrl: 'http://odoo-blue:8072', aiUrl: 'http://ai-blue:8600', aiStateVersion: '1' }, green: { poolId: 'green', releaseId: 'r2', odooUrl: 'http://odoo-green:8069', webUrl: 'http://web-green:3000', wsUrl: 'http://odoo-green:8072' } }
  writeFileSync(join(root, 'tenant_a.json'), JSON.stringify(route))
  writeFileSync(join(root, 'pools.json'), JSON.stringify({ schemaVersion: 1, pools }))
  return { root, tenant, route, pools }
}
test('release cutover preserves identity and allows admitted prior request until drained', () => {
  const f = fixture()
  const next = { ...f.route, routeRevision: 2, releaseId: 'r2', poolId: 'green', fence: 2, draining: [{ releaseId: 'r1', poolId: 'blue', routeRevision: 1, fence: 1 }] }
  writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify(next))
  assert.equal(selectReleaseRoute(f.tenant, readReleaseRoute(f.root, 'tenant_a'), f.pools).poolId, 'green')
  assert.equal(selectReleaseRoute(f.tenant, next, f.pools, { poolId: 'blue', routeRevision: 1, fence: 1 }).poolId, 'blue')
  assert.equal(next.identityRevision, 1)
  assert.throws(() => selectReleaseRoute(f.tenant, { ...next, draining: [] }, f.pools, { poolId: 'blue', routeRevision: 1, fence: 1 }))
  assert.throws(() => selectReleaseRoute(f.tenant, next, f.pools, { poolId: 'outside', routeRevision: 1, fence: 1 }))
})
test('maintenance and malformed target deny that tenant without global publication barrier', () => {
  const f = fixture()
  writeFileSync(join(f.root, 'tenant_b.json'), JSON.stringify({ ...f.route, tenantId: 'tenant_b' }))
  writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}')
  assert.throws(() => readReleaseRoute(f.root, 'tenant_a'), e => e.statusCode === 503)
  assert.equal(readReleaseRoute(f.root, 'tenant_b').poolId, 'blue')
  assert.equal(existsSync(join(f.root, '.pending')), false)
  assert.throws(() => readReleaseRoute(f.root, '../tenant_b'))
})
test('durable write lease blocks maintenance race and is released after action settles', async () => {
  const f = fixture()
  let done, entered
  const admitted = new Promise(resolve => { entered = resolve })
  const pending = withReleaseLease(f.root, f.tenant, { poolId: 'blue', routeRevision: 1, fence: 1 }, async () => {
    assert.equal(readdirSync(join(f.root, 'leases/tenant_a')).length, 1)
    entered()
    await new Promise(resolve => { done = resolve })
    return 'committed'
  })
  await admitted
  assert.equal(readdirSync(join(f.root, 'leases/tenant_a')).length, 1)
  done()
  assert.equal(await pending, 'committed')
  assert.equal(readdirSync(join(f.root, 'leases/tenant_a')).length, 0)
  writeFileSync(join(f.root, 'tenant_a.maintenance'), '{}')
  let executed = false
  await assert.rejects(withReleaseLease(f.root, f.tenant, { poolId: 'blue', routeRevision: 1, fence: 1 }, async () => { executed = true }))
  assert.equal(executed, false)
})

test('admitted continuation survives retirement and shielded dispatch uses its own child lease', async () => {
  const f=fixture()
  const pin={poolId:'blue',routeRevision:1,fence:1}
  const outer=await createReleaseLease(f.root,f.tenant,pin)
  writeFileSync(join(f.root,'tenant_a.json'),JSON.stringify({...f.route,routeRevision:2,fence:2,poolId:'green',releaseId:'r2',draining:[{...pin,releaseId:'r1'}]}))
  writeFileSync(join(f.root,'tenant_a.blue.1.retired'),'{}')
  await assert.rejects(createReleaseLease(f.root,f.tenant,pin))
  await withReleaseLease(f.root,f.tenant,pin,async()=>{
    const writing=currentReleaseWrite()
    assert.ok(writing.admissionId && writing.admissionId!==outer.context.admissionId)
    await outer.release() // browser disconnect; the claimed write still owns its child lease.
    const dispatched=await createReleaseLease(f.root,f.tenant,pin,'http',writing.admissionId)
    await dispatched.release()
  },outer.context.admissionId)
  assert.equal(currentReleaseWrite(),undefined)
  assert.equal(readdirSync(join(f.root,'leases/tenant_a')).length,0)
  await assert.rejects(createReleaseLease(f.root,f.tenant,pin,'http',outer.context.admissionId))
  // A refused admission leaves no lease behind.
  assert.equal(readdirSync(join(f.root,'leases/tenant_a')).length,0)
})

test('ordered leases admit in arrival order, report a refusal to its own caller only, and tolerate a lease that is already gone', async () => {
  const { orderedReleaseLeases } = await import('../../apps/web/server/utils/releaseRouting.ts')
  const f = fixture()
  const pin = { poolId: 'blue', routeRevision: 1, fence: 1 }
  const lease = orderedReleaseLeases()
  const order = []
  const admitted = Array.from({ length: 12 }, (_, index) => lease(f.root, f.tenant, pin).then(held => { order.push(index); return held }))
  const refused = lease(f.root, { ...f.tenant, registryRevision: 9 }, pin)
  const after = lease(f.root, f.tenant, pin).then(held => { order.push(12); return held })
  await assert.rejects(refused)
  const held = [...await Promise.all(admitted), await after]
  assert.deepEqual(order, Array.from({ length: 13 }, (_, index) => index))
  assert.equal(readdirSync(join(f.root, 'leases/tenant_a')).length, 13)
  // Two closes of one lease share one removal.
  await Promise.all([held[0].release(), held[0].release()])
  assert.equal(readdirSync(join(f.root, 'leases/tenant_a')).length, 12)
  rmSync(join(f.root, 'leases'), { recursive: true })
  await Promise.all(held.map(item => item.release()))
})

test('only a known explicit web-only drain marker with a prior generation can be admitted', async t => {
  const f = fixture()
  t.after(() => rmSync(f.root, { recursive: true, force: true }))
  const draining = [{ poolId: 'blue', releaseId: 'r1', routeRevision: 1, fence: 1 }]
  const next = { ...f.route, poolId: 'green', releaseId: 'r2', routeRevision: 2, fence: 2, draining }
  for (const marker of ['unknown', '', true, null]) {
    writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify({ ...next, drainMode: marker }))
    await assert.rejects(createReleaseLease(f.root, f.tenant), undefined, `invalid drain marker ${marker} must deny admission`)
  }
  for (const route of [{ ...f.route, drainMode: 'web-only' }, { ...next, drainMode: 'web-only', draining: [] }]) {
    writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify(route))
    await assert.rejects(createReleaseLease(f.root, f.tenant), undefined, 'a marker without draining generations must deny admission')
  }
  writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify({ ...next, drainMode: 'web-only' }))
  const valid = await createReleaseLease(f.root, f.tenant)
  assert.equal(valid.context.poolId, 'green'); await valid.release()
  writeFileSync(join(f.root, 'tenant_a.json'), JSON.stringify(next))
  const ordinary = await createReleaseLease(f.root, f.tenant)
  assert.equal(ordinary.context.poolId, 'green'); await ordinary.release()
})
