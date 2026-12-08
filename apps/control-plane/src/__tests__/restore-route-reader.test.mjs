import { test, vi } from 'vitest'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chmodSync, existsSync, mkdtempSync, mkdirSync, readFileSync, realpathSync, statSync, unlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { readTenantRegistry } from '../../../../apps/web/server/utils/tenantRegistry.ts'
import { readRegistries, requestPlan, sessionCodec } from '../../../../deploy/shared/guard.mjs'
import { publishOdooRestore, realRestoreHost, reconcileRestorePublication } from '../shared/odoo-backup.ts'
import { dispatchRestorePublication } from '../shared/restore-publication.ts'
import { businessKey, payloadDigest } from '../shared/provisioning.ts'
import { vendorActorIssuer } from '../admin-auth/grants.ts'

const faults = vi.hoisted(() => ({ renameTarget: '', chmodTarget: '' }))
vi.mock('node:fs/promises', async original => {
  const fs = await original()
  return { ...fs,
    rename: async (source, target) => {
      if (target === faults.renameTarget) throw Object.assign(new Error('injected route rename failure'), { code: 'EIO' })
      return fs.rename(source, target)
    },
    // A directory the worker does not own, as on a host init-host.sh prepared.
    chmod: async (path, mode) => {
      if (String(path) === faults.chmodTarget) throw Object.assign(new Error('EPERM: operation not permitted'), { code: 'EPERM' })
      return fs.chmod(path, mode)
    } }
})

// The guard is the component that reads what the restore publication writes. These tests run the real writer, the
// real reader and the worker's repair against each other, with no Docker and no database.
const suffix = 'saas.accept.liwan.test'
const token = 'synthetic-proxy-marker-'.repeat(3)
const codec = sessionCodec({ test: 'synthetic-signing-marker-'.repeat(3) }, 'test')
const approval = '687674dc-5789-4a99-b151-12d69f010cc3'
const database = 'liwan_scratch_' + 'a'.repeat(32)
const internal = host => ({ headers: { host, 'x-liwan-proxy-token': token, 'x-liwan-tenant-revision': '1' }, url: '/api/v1/me' })

function stateDir() {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-restore-route-')))
  const registryPath = join(dir, 'registry.json')
  writeFileSync(registryPath, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1, targets: [{ host: 'alpha.saas.accept.liwan.test', tenantId: 'alpha', database: 'db_alpha', filestore: 'db_alpha', enabled: true, registryRevision: 1 }] }))
  return { dir, registryPath, restoreRegistryPath: join(dir, 'restore-registry', 'registry.json') }
}

test('a published restore host resolves, through the guard reader, to the published database', async () => {
  const paths = stateDir()
  const host = realRestoreHost(approval, suffix)
  await publication(paths).publish()
  assert.equal(readTenantRegistry(paths.restoreRegistryPath).targets[0].host, host)
  const { registry, restoreTenantIds } = readRegistries(paths, host)
  const plan = requestPlan(internal(host), registry, token, codec)
  assert.equal(plan.tenant.database, database)
  assert.equal(plan.tenant.tenantId, 'r' + approval.replaceAll('-', ''))
  assert.equal(plan.headers.host, database)
  assert.deepEqual([...restoreTenantIds], [plan.tenant.tenantId])
  // The tenant registry is untouched and still resolves its own host.
  assert.equal(requestPlan(internal('alpha.saas.accept.liwan.test'), readRegistries(paths, 'alpha.saas.accept.liwan.test').registry, token, codec).tenant.database, 'db_alpha')
})

test('republishing the same route is idempotent and a second approval adds its own host', async () => {
  const paths = stateDir()
  const secondDatabase = 'liwan_scratch_' + 'b'.repeat(32)
  const db = publication(paths)
  const second = db.restore(secondDatabase)
  await db.publish()
  await db.publish()
  await db.publish(second)
  assert.deepEqual(db.observed, [approval, approval, second])
  const registry = readTenantRegistry(paths.restoreRegistryPath)
  assert.equal(registry.targets.length, 2)
  assert.equal(registry.snapshotRevision, 2)
  for (const [id, expected] of [[approval, database], [second, secondDatabase]]) {
    const host = realRestoreHost(id, suffix)
    assert.equal(requestPlan(internal(host), readRegistries(paths, host).registry, token, codec).tenant.database, expected)
  }
})

test('a route conflict is still refused and leaves the served route unchanged', async () => {
  const paths = stateDir()
  const host = realRestoreHost(approval, suffix)
  const db = publication(paths)
  await db.publish()
  // The same approval cannot be published against another database, and the refusal leaves no barrier behind.
  db.restore('liwan_scratch_' + 'c'.repeat(32), approval)
  await assert.rejects(db.publish(), /shared_restore_route_conflict/)
  assert.equal(existsSync(`${paths.restoreRegistryPath}.pending`), false)
  assert.equal(requestPlan(internal(host), readRegistries(paths, host).registry, token, codec).tenant.database, database)
})

test('the published route cannot be served as a tenant: the reader refuses it once it clashes with the tenant registry', async () => {
  const paths = stateDir()
  const host = realRestoreHost(approval, suffix)
  const db = controlPlane(paths)
  db.restore('db_alpha', approval)
  await db.publish(approval)
  assert.throws(() => readRegistries(paths, host), /restore_registry_unavailable/)
  assert.equal(readRegistries(paths, 'alpha.saas.accept.liwan.test').registry.targets.length, 1)
})

test('a missing restore directory is no route, not a failure of the tenant registry', () => {
  const paths = stateDir()
  mkdirSync(join(paths.dir, 'restore-registry'))
  const host = realRestoreHost(approval, suffix)
  assert.throws(() => requestPlan(internal(host), readRegistries(paths, host).registry, token, codec), /tenant_host_unavailable/)
})

// One fake control plane: what a COMMIT made durable is what every connection of its pool then sees, so an audit row
// exists exactly when that attempt's COMMIT landed, as in PostgreSQL. `hooks.commit` and `hooks.insert`, keyed by
// approval, replace the COMMIT and the audit INSERT of that restore's publication transaction; `apply` is the COMMIT
// itself, which a test may skip or follow with a lost acknowledgement.
function controlPlane(paths) {
  const binding = { tenantId: 'source', database: 'db_source', filestore: 'db_source', registryRevision: 1 }
  const audit = { readable: true, durable: new Set(), open: new Set() }
  const hooks = { commit: new Map(), insert: new Map() }
  const jobs = new Map(), publications = [], observed = [], pending = ['queued', 'needs_intervention']
  let clock = 0
  const one = value => ({ rowCount: 1, rows: [value] })
  const none = { rowCount: 0, rows: [] }
  const answer = async (sql, values = []) => {
    if (sql.startsWith('SELECT j.payload,j.receipt')) {
      const { job, receipt, database: target } = jobs.get(values[0])
      return one({ payload: job, receipt, payload_digest: receipt.payloadDigest, control_tenant_id: values[0], target_database: target })
    }
    if (sql.includes('FROM vendor_account_roles')) return one({ role: 'owner' })
    if (sql.includes('FROM shared_registry_bindings')) return one({ ...binding, host: 'source.saas.accept.liwan.test', enabled: true, retired: false })
    if (sql.includes('FROM shared_restore_approvals')) return one({ id: values[1] })
    if (sql.includes('FROM subscriptions')) return none
    if (sql.includes('SELECT 1 FROM audit_events')) {
      if (!audit.readable) throw new Error('fixture audit table unavailable')
      return audit.durable.has(values[0]) ? one({}) : none
    }
    if (sql.includes('pg_try_advisory_lock')) return one({ held: true })
    if (sql.startsWith('SELECT * FROM shared_restore_publications WHERE approval_id=$1')) {
      const row = publications.find(p => p.approval_id === values[0] && p.runtime_scope === values[1] && pending.includes(p.status))
      return row ? one({ ...row }) : none
    }
    if (sql.startsWith('SELECT * FROM shared_restore_publications')) {
      // The dispatcher's batch: the ten oldest queued rows, as `status='queued'`, the ordering and `LIMIT 10` give.
      const rows = publications.filter(p => p.runtime_scope === values[0] && p.status === 'queued').sort((a, b) => a.updated_at - b.updated_at || a.created_at - b.created_at).slice(0, 10)
      return { rowCount: rows.length, rows: rows.map(p => ({ ...p })) }
    }
    if (sql.startsWith('SELECT status FROM shared_restore_publications')) {
      const row = publications.find(p => p.approval_id === values[0] && pending.includes(p.status))
      return row ? one({ status: row.status }) : none
    }
    if (sql.startsWith('UPDATE shared_restore_publications')) {
      const row = publications.find(p => p.approval_id === values[0])
      if (!row) return none
      const status = /status='([a-z_]+)'/.exec(sql)?.[1], code = /code=('([a-z_]+)'|NULL)/.exec(sql)
      if (status) row.status = status
      if (code) row.code = code[1] === 'NULL' ? null : code[2]
      if (sql.includes('host=NULL')) row.host = null
      else if (/host=\$\d/.test(sql)) row.host = values.at(-1)
      row.updated_at = clock++
      return one({})
    }
    if (/^(BEGIN|COMMIT|ROLLBACK|SELECT|INSERT INTO audit_events)\b/.test(sql)) return one({})
    throw new Error(`unexpected fixture statement: ${sql}`)
  }
  const pool = { query: answer, async connect() {
    let publishing
    return { release() {}, async query(sql, values = []) {
      if (sql.startsWith('INSERT INTO audit_events') && values[2] === 'shared_odoo_restore.route_published') {
        if (hooks.insert.has(values[3])) await hooks.insert.get(values[3])()
        audit.open.add(values[0]); publishing = values[3]
      }
      if (sql === 'ROLLBACK') audit.open.clear()
      if (sql === 'COMMIT' && publishing !== undefined) await (hooks.commit.get(publishing) ?? (apply => apply()))(() => { for (const id of audit.open) audit.durable.add(id); audit.open.clear() })
      return answer(sql, values)
    } }
  } }
  const runtime = { projectName: 'fixture', domainSuffix: suffix, stateDir: paths.dir }
  const actor = { issuer: vendorActorIssuer('fixture'), actorUid: 7 }
  const observe = job => { observed.push(job.approvalId); return { ...jobs.get(job.approvalId).receipt, state: 'present', verified: true } }
  return {
    audit, hooks, pool, runtime, observed,
    publication: approvalId => publications.find(p => p.approval_id === approvalId),
    /** One verified restore of `database`, ready to be published under `approvalId`. */
    restore(database, approvalId = randomUUID()) {
      const job = { schemaVersion: 1, operation: 'restore', requestId: approvalId, approvalId, binding,
        backup: { schemaVersion: 1, backupId: approvalId, binding, databaseSha256: 'a'.repeat(64), filestoreSha256: 'b'.repeat(64), consistency: 'verified' } }
      const receipt = { schemaVersion: 1, operation: 'restore', binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job),
        attemptId: approvalId, sequence: 3, status: 'verified' }
      jobs.set(approvalId, { job, receipt, database })
      return approvalId
    },
    /** The row `requestRestorePublication` writes, in its turn of the dispatcher's queue. */
    queue(approvalId, status = 'queued', code = null) {
      publications.push({ approval_id: approvalId, control_tenant_id: approvalId, runtime_scope: runtime.projectName, issuer: actor.issuer, actor_uid: actor.actorUid,
        status, code, host: null, created_at: clock++, updated_at: clock++ })
    },
    publish: (approvalId = approval) => publishOdooRestore(pool, runtime, actor, approvalId, observe),
    reconcile: () => reconcileRestorePublication(pool, runtime),
    dispatch: () => dispatchRestorePublication(pool, runtime, { observe }),
  }
}
/** What the operator sees of one publication row. */
const publicationState = (plane, approvalId) => { const { status, code, host } = plane.publication(approvalId); return { status, code, host } }
/** The single approval `approval`, ready to publish, with optional faults at its audit INSERT and COMMIT. */
function publication(paths, hooks = {}) {
  const plane = controlPlane(paths)
  plane.restore(database, approval)
  if (hooks.insert) plane.hooks.insert.set(approval, hooks.insert)
  if (hooks.commit) plane.hooks.commit.set(approval, hooks.commit)
  return plane
}

const prior = '0c0efe37-72e6-4c50-9e47-30649729347d'
const priorHost = realRestoreHost(prior, suffix)
const barrierOf = paths => `${paths.restoreRegistryPath}.pending`
/** A route published before the tests, as an earlier publication left it. */
async function seedPreviousRoute(paths) {
  mkdirSync(join(paths.dir, 'restore-registry'), { recursive: true })
  writeFileSync(paths.restoreRegistryPath, JSON.stringify({ schemaVersion: 1, snapshotRevision: 1,
    targets: [{ host: priorHost, tenantId: 'r' + prior.replaceAll('-', ''), database: 'db_previous', filestore: 'db_previous', enabled: true, registryRevision: 1 }] }))
  return readFileSync(paths.restoreRegistryPath, 'utf8')
}
/** While the barrier exists no restore host is served, published or being published; the tenant registry is not affected. */
function assertReadersClosed(paths, ...hosts) {
  assert.throws(() => readTenantRegistry(paths.restoreRegistryPath), /tenant_registry_unavailable/)
  for (const host of hosts) assert.throws(() => readRegistries(paths, host), /restore_registry_unavailable/)
  assert.equal(readRegistries(paths, 'alpha.saas.accept.liwan.test').registry.targets.length, 1)
}
const served = (paths, host) => requestPlan(internal(host), readRegistries(paths, host).registry, token, codec).tenant.database

for (const outcome of [{ title: 'an acknowledged COMMIT', lost: false }, { title: 'a COMMIT verified after a lost acknowledgement', lost: true }]) {
  test(`a restore route is not served until ${outcome.title}`, async () => {
    const paths = stateDir(), host = realRestoreHost(approval, suffix)
    await seedPreviousRoute(paths)
    const db = publication(paths, { commit: async apply => {
      // The route is already in the file, and the barrier still closes every restore host.
      assert.deepEqual(JSON.parse(readFileSync(paths.restoreRegistryPath, 'utf8')).targets.map(t => t.host), [priorHost, host])
      assert.ok(existsSync(barrierOf(paths)))
      assertReadersClosed(paths, priorHost, host)
      apply()
      if (outcome.lost) throw Object.assign(new Error('fixture disconnect'), { code: 'ECONNRESET' })
    } })
    await db.publish()
    assert.equal(existsSync(barrierOf(paths)), false)
    assert.equal(served(paths, priorHost), 'db_previous')
    assert.equal(served(paths, host), database)
  })
}

for (const outcome of [
  { name: 'the server rejects the COMMIT', code: '23514' },
  { name: 'the connection drops and no COMMIT landed', code: 'ECONNRESET' },
  { name: 'the connection drops and compensation fails', code: 'ECONNRESET', compensationFails: true },
  { name: 'the connection drops and the audit row cannot be read', code: 'ECONNRESET', auditOffline: true },
  { name: 'the COMMIT lands but its acknowledgement and its verification are lost', code: 'ECONNRESET', lands: true, auditOffline: true },
  { name: 'the audit row cannot be written', insertFails: true },
  { name: 'the route file cannot be replaced', renameFails: true },
]) {
  test(`the barrier outlives a publication where ${outcome.name}, and reconciliation repairs it`, async () => {
    const paths = stateDir(), host = realRestoreHost(approval, suffix), barrier = barrierOf(paths)
    const previous = await seedPreviousRoute(paths)
    const file = () => readFileSync(paths.restoreRegistryPath, 'utf8')
    const db = publication(paths, {
      insert: outcome.insertFails ? async () => { throw Object.assign(new Error('fixture insert failed'), { code: 'ECONNRESET' }) } : undefined,
      commit: async apply => {
        assertReadersClosed(paths, priorHost, host)
        if (outcome.lands) apply()
        if (outcome.compensationFails) faults.renameTarget = paths.restoreRegistryPath
        if (outcome.auditOffline) db.audit.readable = false
        throw Object.assign(new Error('fixture commit failed'), { code: outcome.code })
      },
    })
    if (outcome.renameFails) faults.renameTarget = paths.restoreRegistryPath
    try {
      await assert.rejects(db.publish(), error => error.code === 'restore_publication_unverified')
    } finally { faults.renameTarget = '' }
    const marker = JSON.parse(readFileSync(barrier, 'utf8'))
    assert.equal(marker.approvalId, approval)
    assert.equal(marker.previous, previous)
    assert.match(marker.auditId, /^[a-f0-9-]{36}$/)
    // Only a failure known not to have committed lets the worker put the previous snapshot back; otherwise the
    // uncommitted route stays in the file, and the barrier keeps it from being served either way. A failure before
    // the COMMIT, when no audit row exists yet, keeps the barrier just the same.
    const reverted = !outcome.lands && !outcome.compensationFails && !outcome.auditOffline
    assert.deepEqual(JSON.parse(file()).targets.map(t => t.host), reverted ? [priorHost] : [priorHost, host])
    assertReadersClosed(paths, priorHost, host)
    // A pending publication is never superseded.
    await assert.rejects(publication(paths).publish(), error => error.code === 'restore_publication_unverified')
    assert.deepEqual(JSON.parse(readFileSync(barrier, 'utf8')), marker)
    if (outcome.auditOffline) {
      // Without the audit row the repair cannot tell a committed route from an uncommitted one, so it changes nothing.
      await assert.rejects(db.reconcile(), /fixture audit table unavailable/)
      assert.ok(existsSync(barrier))
      db.audit.readable = true
    }
    const unrepaired = file()
    const repaired = await db.reconcile()
    assert.equal(repaired.approvalId, approval)
    assert.equal(repaired.auditId, marker.auditId)
    assert.equal(repaired.committed, outcome.lands === true)
    assert.equal(existsSync(barrier), false)
    assert.equal(file(), outcome.lands ? unrepaired : previous)
    assert.equal(served(paths, priorHost), 'db_previous')
    // Publication resumes only behind a repaired registry, and ends with a barrier-free COMMIT.
    await publication(paths).publish()
    assert.equal(served(paths, host), database)
    assert.equal(existsSync(barrier), false)
  })
}

test('reconciliation removes the registry file a failed first publication created', async () => {
  const paths = stateDir(), host = realRestoreHost(approval, suffix)
  const db = publication(paths, { commit: async () => { throw Object.assign(new Error('fixture commit failed'), { code: '23514' }) } })
  await assert.rejects(db.publish(), error => error.code === 'restore_publication_unverified')
  assert.equal(JSON.parse(readFileSync(barrierOf(paths), 'utf8')).previous, null)
  assertReadersClosed(paths, host)
  assert.equal((await db.reconcile()).committed, false)
  assert.equal(existsSync(paths.restoreRegistryPath), false)
  assert.equal(existsSync(barrierOf(paths)), false)
  assert.throws(() => readTenantRegistry(paths.restoreRegistryPath), error => error.code === 'ENOENT')
  assert.throws(() => served(paths, host), /tenant_host_unavailable/)
})

test('reconciliation changes nothing without a barrier, behind a barrier it cannot read, or while a publisher holds the lock', async () => {
  const paths = stateDir()
  const previous = await seedPreviousRoute(paths)
  const db = publication(paths), barrier = barrierOf(paths), lock = `${paths.restoreRegistryPath}.publisher-lock`
  await assert.rejects(db.reconcile(), error => error.code === 'restore_barrier_absent')
  writeFileSync(barrier, '')
  await assert.rejects(db.reconcile(), error => error.code === 'restore_barrier_invalid')
  writeFileSync(lock, '{}')
  await assert.rejects(db.reconcile(), error => error.message === 'registry_lock_unavailable')
  unlinkSync(lock)
  assert.equal(readFileSync(barrier, 'utf8'), '')
  assert.equal(readFileSync(paths.restoreRegistryPath, 'utf8'), previous)
  assertReadersClosed(paths, priorHost)
})

const rejectedCommit = async () => { throw Object.assign(new Error('fixture commit failed'), { code: '23514' }) }

test('the worker repairs a publication that failed behind its own barrier and publishes it again in the same pass', async () => {
  const paths = stateDir(), host = realRestoreHost(approval, suffix)
  await seedPreviousRoute(paths)
  const db = controlPlane(paths)
  db.restore(database, approval); db.queue(approval)
  let failures = 1
  db.hooks.commit.set(approval, async apply => { if (failures-- > 0) throw Object.assign(new Error('fixture commit failed'), { code: '23514' }); apply() })
  assert.deepEqual(await db.dispatch(), { state: 'needs_intervention', approvalId: approval })
  assert.deepEqual(publicationState(db, approval), { status: 'needs_intervention', code: 'restore_publication_unverified', host: null })
  assertReadersClosed(paths, host)
  assert.deepEqual(await db.dispatch(), { state: 'published', approvalId: approval })
  assert.deepEqual(publicationState(db, approval), { status: 'published', code: null, host })
  assert.equal(existsSync(barrierOf(paths)), false)
  assert.equal(served(paths, host), database)
  assert.equal(served(paths, priorHost), 'db_previous')
  // Only the second attempt committed its audit row.
  assert.equal(db.audit.durable.size, 1)
  assert.deepEqual(await db.dispatch(), { state: 'idle' })
})

test('a COMMIT whose acknowledgement and verification were lost is marked published by the repair, without running the restore again', async () => {
  const paths = stateDir()
  const db = controlPlane(paths)
  db.restore(database, approval); db.queue(approval)
  db.hooks.commit.set(approval, async apply => { apply(); db.audit.readable = false; throw Object.assign(new Error('fixture disconnect'), { code: 'ECONNRESET' }) })
  assert.deepEqual(await db.dispatch(), { state: 'needs_intervention', approvalId: approval })
  db.audit.readable = true
  assert.deepEqual(await db.dispatch(), { state: 'published', approvalId: approval })
  assert.deepEqual(publicationState(db, approval), { status: 'published', code: null, host: realRestoreHost(approval, suffix) })
  assert.deepEqual(db.observed, [approval])
  assert.equal(existsSync(barrierOf(paths)), false)
  assert.equal(served(paths, realRestoreHost(approval, suffix)), database)
})

test('a publication that fails again behind its own barrier is left for the operator, whose repair lets the worker publish it', async () => {
  const paths = stateDir(), host = realRestoreHost(approval, suffix)
  const db = controlPlane(paths)
  db.restore(database, approval); db.queue(approval)
  db.hooks.commit.set(approval, rejectedCommit)
  // One automatic repair per publication: the pass after the second failure does not run the restore again.
  assert.deepEqual(await db.dispatch(), { state: 'needs_intervention', approvalId: approval })
  assert.deepEqual(await db.dispatch(), { state: 'needs_intervention', approvalId: approval })
  assert.deepEqual(await db.dispatch(), { state: 'idle' })
  assert.deepEqual(db.observed, [approval, approval])
  assert.ok(existsSync(barrierOf(paths)))
  assertReadersClosed(paths, host)
  db.hooks.commit.set(approval, async apply => apply())
  assert.equal((await db.reconcile()).committed, false)
  assert.deepEqual(await db.dispatch(), { state: 'published', approvalId: approval })
})

test("another approval's barrier leaves a queued publication waiting until that barrier is repaired", async () => {
  const paths = stateDir()
  const db = controlPlane(paths)
  const other = db.restore('liwan_scratch_' + 'c'.repeat(32))
  db.restore(database, approval)
  // A publication with no row of its own fails and leaves its barrier.
  db.hooks.commit.set(approval, rejectedCommit)
  await assert.rejects(db.publish(approval), error => error.code === 'restore_publication_unverified')
  const observedBefore = db.observed.length
  db.queue(other)
  assert.deepEqual(await db.dispatch(), { state: 'queued', approvalId: other })
  assert.deepEqual(publicationState(db, other), { status: 'queued', code: null, host: null })
  assert.equal(db.observed.length, observedBefore)
  assert.equal((await db.reconcile()).committed, false)
  assert.deepEqual(await db.dispatch(), { state: 'published', approvalId: other })
  assert.equal(served(paths, realRestoreHost(other, suffix)), 'liwan_scratch_' + 'c'.repeat(32))
})

test('the barrier owner is repaired in the same pass behind more than ten older publications', async () => {
  const paths = stateDir()
  const db = controlPlane(paths)
  db.restore(database, approval); db.queue(approval)
  let failures = 1
  db.hooks.commit.set(approval, async apply => { if (failures-- > 0) throw Object.assign(new Error('fixture commit failed'), { code: '23514' }); apply() })
  // Twelve publications queued after it: its failure moves it behind them and outside the batch of ten.
  const backlog = Array.from({ length: 12 }, (_, index) => { const id = db.restore('liwan_scratch_' + index.toString(16).padStart(32, '0')); db.queue(id); return id })
  assert.deepEqual(await db.dispatch(), { state: 'needs_intervention', approvalId: approval })
  assert.ok(existsSync(barrierOf(paths)))
  assert.deepEqual(await db.dispatch(), { state: 'published', approvalId: approval })
  assert.equal(existsSync(barrierOf(paths)), false)
  // The backlog only waited: each of its rows is still queued, and is then published in its turn.
  for (const id of backlog) assert.deepEqual(publicationState(db, id), { status: 'queued', code: null, host: null })
  for (let left = backlog.length; left > 0; left--) assert.equal((await db.dispatch()).state, 'published')
  assert.deepEqual(await db.dispatch(), { state: 'idle' })
  assert.ok(backlog.every(id => publicationState(db, id).status === 'published'))
})

test('ten final publications left behind do not keep a queued one from publishing', async () => {
  const paths = stateDir()
  const db = controlPlane(paths)
  // Final rows: failed without a barrier, so nothing repairs them and the worker does not retry them.
  const final = Array.from({ length: 10 }, () => { const id = db.restore(database); db.queue(id, 'needs_intervention', 'restore_publication_unverified'); return id })
  const queued = db.restore(database)
  db.queue(queued)
  assert.deepEqual(await db.dispatch(), { state: 'published', approvalId: queued })
  assert.deepEqual(db.observed, [queued])
  for (const id of final) assert.deepEqual(publicationState(db, id), { status: 'needs_intervention', code: 'restore_publication_unverified', host: null })
  assert.deepEqual(await db.dispatch(), { state: 'idle' })
})

test('a failed publication without a barrier is final, and a barrier the worker cannot read changes no row', async () => {
  const paths = stateDir()
  const db = controlPlane(paths)
  db.restore(database, approval); db.queue(approval, 'needs_intervention', 'restore_publication_unverified')
  assert.deepEqual(await db.dispatch(), { state: 'idle' })
  assert.deepEqual(db.observed, [])
  writeFileSync(barrierOf(paths), '')
  await assert.rejects(db.dispatch(), error => error.code === 'restore_barrier_invalid')
  assert.deepEqual(publicationState(db, approval), { status: 'needs_intervention', code: 'restore_publication_unverified', host: null })
  assert.equal(readFileSync(barrierOf(paths), 'utf8'), '')
})

test('under a restrictive umask the restore registry directory stays traversable and the file readable', async () => {
  const paths = stateDir()
  const previous = process.umask(0o077)
  try {
    await publication(paths).publish()
  } finally {
    process.umask(previous)
  }
  assert.equal(statSync(join(paths.dir, 'restore-registry')).mode & 0o777, 0o755)
  assert.equal(statSync(paths.restoreRegistryPath).mode & 0o777, 0o644)
})

test('a route is published into an existing restore directory the worker cannot chmod, and the file keeps its explicit mode', async () => {
  // On a prepared host init-host.sh made the directory and it belongs to the effect account: the worker never chmods it.
  const paths = stateDir()
  const restoreDir = join(paths.dir, 'restore-registry')
  mkdirSync(restoreDir)
  chmodSync(restoreDir, 0o775) // Prepared hosts set this even under a restrictive umask.
  faults.chmodTarget = restoreDir
  const previous = process.umask(0o077)
  try {
    await publication(paths).publish()
  } finally {
    process.umask(previous)
    faults.chmodTarget = ''
  }
  assert.equal(statSync(restoreDir).mode & 0o777, 0o775)
  assert.equal(statSync(paths.restoreRegistryPath).mode & 0o777, 0o644)
  assert.equal(served(paths, realRestoreHost(approval, suffix)), database)
})
