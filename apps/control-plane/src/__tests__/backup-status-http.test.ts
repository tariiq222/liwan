import { createHash } from 'node:crypto'
import { chmod, mkdtemp, mkdir, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, expect, it } from 'vitest'
import type { Pool } from 'pg'
import { createApp } from '../http.js'
import { mockSessionQuery, signMock } from './helpers/vendor-session.js'

const key = 'backup-status-test-key-'.repeat(2)
const path = '/v1/backup-status'
const tenant = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
const copy = 'ad03d956-efef-4f80-baf3-9c23ea46e946'
const database = 'private_database'
const binding = { tenantId: 'alpha', host: 'private.invalid', database, filestore: database, enabled: false, retired: false, registryRevision: 1 }
const digest = createHash('sha256').update(['alpha', database, database].join('\n')).digest('hex')
const root = await mkdtemp(join(tmpdir(), 'liwan-backup-status-'))
const reportDir = join(root, 'reports')
const registryPath = join(root, 'registry.json')
const config = { installationId: 'backup-status-test', key, inventoryPath: '/unused', stateDir: '/unused', repositoryRoot: '/unused', python: 'python3', tenantRegistryPath: registryPath, backupReportDir: reportDir }
let roles = ['support']
let reads = 0
let rows: Record<string, unknown>[]
const client = { release() {}, async query(sql: string, params: unknown[] = []) {
  const session = mockSessionQuery(sql, params)
  if (session) return session
  if (sql.startsWith('SELECT 1 FROM vendor_accounts WHERE id')) return { rows: [{}], rowCount: 1 }
  if (sql.startsWith('SELECT role FROM vendor_account_roles')) return { rows: roles.map(role => ({ role })), rowCount: roles.length }
  if (sql.startsWith('INSERT INTO service_nonces')) return { rows: [{ nonce: 'fresh' }], rowCount: 1 }
  if (['BEGIN', 'COMMIT', 'ROLLBACK'].includes(sql) || sql.startsWith('DELETE FROM service_nonces')) return { rows: [], rowCount: 0 }
  throw Error('unexpected SQL: ' + sql)
} }
const pool = {
  connect: async () => client,
  async query(sql: string, params: unknown[] = []) {
    if (sql.includes('service_heartbeats')) return { rows: [], rowCount: 0 }
    if (sql.includes('shared_registry_bindings')) {
      reads++
      expect(params).toEqual([0])
      return { rows, rowCount: rows.length }
    }
    throw Error('unexpected SQL: ' + sql)
  },
} as unknown as Pool

const server = createApp(pool, config)
let origin: string
const date = (minutes = 0) => new Date(Date.now() + minutes * 60_000).toISOString()
const report = (overrides: Record<string, unknown> = {}) => ({
  version: 1, source: 'alpha', reported_at: date(-5), captured_at: date(-30),
  outcome: 'captured', daily: 'ok', prune: 'ok', storage: 'offsite', rpo_breached: false,
  binding_sha256: digest, ...overrides,
})
const watch = (overrides: Record<string, unknown> = {}) => ({
  version: 1, source: 'alpha', binding_sha256: digest, checked_at: date(-2), status: 'fresh', ...overrides,
})
async function put(source: string, input: unknown) {
  await writeFile(join(reportDir, source + '.json'), JSON.stringify(input), { mode: 0o644 })
}
async function get(method = 'GET', uri = path, signed = true) {
  const headers = signed ? signMock({ method, path: uri, body: '', actor: 7, issuer: config.installationId, key }) : {}
  return fetch(origin + uri, { method, headers })
}

beforeAll(async () => {
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw Error('missing address')
  origin = `http://127.0.0.1:${address.port}`
})
afterAll(async () => {
  await new Promise<void>(resolve => server.close(() => resolve()))
  await rm(root, { recursive: true, force: true })
})
beforeEach(async () => {
  roles = ['support']
  reads = 0
  rows = [{
    tenant_id: tenant, tenant_name: 'Alpha Co', customer_id: null, total: 1,
    source: 'alpha', registry_revision: 1, snapshot_revision: 3, retired: false,
    host: binding.host, database, filestore: database, enabled: false,
    manual_backup_id: copy, manual_created_at: new Date(date(-1000)),
  }]
  await rm(reportDir, { recursive: true, force: true })
  await rm(registryPath + '.pending', { force: true })
  await mkdir(reportDir, { mode: 0o755 })
  await writeFile(registryPath, JSON.stringify({ schemaVersion: 1, snapshotRevision: 3, targets: [binding] }))
})

it('requires a signed vendor reader and accepts GET only', async () => {
  expect((await get('GET', path, false)).status).toBe(401)
  expect((await get('POST')).status).toBe(404)
  roles = []
  expect((await get()).status).toBe(403)
  expect(reads).toBe(0)
})

it('projects only safe evidence and only exposes the control database to operations staff', async () => {
  const summary = report()
  const drill = { version: 1, source: 'alpha', binding_sha256: digest, finished_at: date(-120), captured_at: date(-150), verified: false, elapsed_seconds: 73 }
  const check = watch()
  await put('alpha.watch', check)
  await put('control-plane.watch', watch({ source: 'control-plane', binding_sha256: null, status: 'uncovered' }))
  await put('alpha', summary)
  await put('alpha.drill', drill)
  await put('control-plane', report({ source: 'control-plane', binding_sha256: null, storage: 'local' }))
  const response = await get()
  expect(response.status).toBe(200)
  const payload = await response.json()
  expect(payload).toEqual({
    control: null, checked_at: expect.any(String), total: 1, items: [{
      tenant_id: tenant, tenant_name: 'Alpha Co', customer_id: null,
      scheduled: { state: 'reported', reported_at: summary.reported_at, captured_at: summary.captured_at, outcome: 'captured', daily: 'ok', prune: 'ok', storage: 'offsite', rpo_breached: false },
      watch: { checked_at: check.checked_at, status: 'fresh' },
      drill: { finished_at: drill.finished_at, captured_at: drill.captured_at, verified: false, elapsed_seconds: 73 },
      manual: { backup_id: copy, created_at: (rows[0]!.manual_created_at as Date).toISOString() },
    }],
  })
  roles = ['operations']
  const control = (await (await get()).json()).control
  expect(control.scheduled).toMatchObject({ state: 'reported', storage: 'local' })
  expect(control.watch).toEqual({ checked_at: expect.any(String), status: 'uncovered' })
  for (const value of [database, binding.host, digest, reportDir]) expect(JSON.stringify(payload)).not.toContain(value)
})

it.each([
  ['stale', () => report({ reported_at: date(-91), captured_at: date(-93) })],
  ['future', () => report({ reported_at: date(5) })],
  ['foreign source', () => report({ source: 'other' })],
  ['foreign binding', () => report({ binding_sha256: 'b'.repeat(64) })],
  ['extra keys', () => report({ artifact_path: '/private/path' })],
  ['bad type', () => report({ rpo_breached: 'false' })],
  ['captured after report', () => report({ captured_at: date(-3) })],
])('cannot imply a recent backup from %s evidence', async (_case, input) => {
  await put('alpha', input())
  const response = await get()
  expect(response.status).toBe(200)
  expect((await response.json()).items[0].scheduled).toMatchObject({ state: 'unknown', captured_at: null, outcome: 'unknown', daily: 'unknown', rpo_breached: null })
})

it('keeps a missing report uncovered and does not read arbitrary or unpublished source ids', async () => {
  await put('foreign', report({ source: 'foreign' }))
  const response = await get('GET', path + '?source=foreign')
  expect(response.status).toBe(200)
  expect((await response.json()).items[0].scheduled).toMatchObject({ state: 'uncovered', reported_at: null })
})

it.each(['published mismatch', 'pending', 'retired', 'spoofed reserved name'])('refuses evidence when the current registry binding is %s', async (state) => {
  await put('alpha', report())
  await put('alpha.watch', watch())
  if (state === 'published mismatch') rows[0]!.database = 'other_database'
  if (state === 'pending') await writeFile(registryPath + '.pending', '{}')
  if (state === 'retired') rows[0]!.retired = true
  if (state === 'spoofed reserved name') rows[0]!.source = 'control-plane'
  const response = await get()
  expect(response.status).toBe(200)
  expect((await response.json()).items[0]).toMatchObject({ scheduled: { outcome: 'unknown', reported_at: null }, watch: null })
})

it('refuses linked, invalid UTF-8, oversized and publicly writable reports', async () => {
  const file = join(reportDir, 'alpha.json')
  const other = join(root, 'other.json')
  await writeFile(other, JSON.stringify(report()))
  const assertUnknown = async () => expect((await (await get()).json()).items[0].scheduled.state).toBe('unknown')
  await symlink(other, file)
  await assertUnknown()
  await rm(file)
  await writeFile(file, Buffer.from([0xff]))
  await assertUnknown()
  await rm(file)
  await writeFile(file, JSON.stringify(report()).padEnd(8193))
  await assertUnknown()
  await rm(file)
  await writeFile(file, JSON.stringify(report()), { mode: 0o666 })
  await chmod(file, 0o666)
  await assertUnknown()
})

it('reports a breached current off-site age even if the last measured gap was healthy', async () => {
  await put('alpha', report({ captured_at: date(-65) }))
  const response = await get()
  expect((await response.json()).items[0].scheduled).toMatchObject({ outcome: 'captured', rpo_breached: true })
})

it('holds an apparently healthy RPO when the capture timestamp could not be measured', async () => {
  await put('alpha', report({ captured_at: null }))
  const response = await get()
  expect((await response.json()).items[0].scheduled).toMatchObject({ outcome: 'captured', captured_at: null, rpo_breached: null })
})

it('refuses reports in a publicly writable directory', async () => {
  await put('alpha', report())
  await chmod(reportDir, 0o777)
  const response = await get()
  expect((await response.json()).items[0].scheduled).toMatchObject({ state: 'unknown', captured_at: null, rpo_breached: null })
})

it.each([
  ['foreign source', { source: 'foreign' }],
  ['foreign binding', { binding_sha256: 'b'.repeat(64) }],
  ['future result', { finished_at: new Date(Date.now() + 60000).toISOString() }],
  ['unverified timing', { elapsed_seconds: -1 }],
  ['unexpected key', { artifact_path: '/private/path' }],
])('refuses a drill report with %s independently of the valid capture', async (_case, over) => {
  await put('alpha', report())
  await put('alpha.drill', { version: 1, source: 'alpha', binding_sha256: digest, finished_at: date(-10), captured_at: date(-20), verified: true, elapsed_seconds: 1, ...over })
  const response = await get()
  expect((await response.json()).items[0]).toMatchObject({ scheduled: { outcome: 'captured' }, drill: null })
})

it('preserves the check time but returns unknown once independent watch evidence is older than 15 minutes', async () => {
  const checked_at = date(-16)
  await put('alpha.watch', watch({ checked_at }))
  const response = await get()
  expect(response.status).toBe(200)
  expect((await response.json()).items[0]).toMatchObject({
    scheduled: { state: 'uncovered' }, watch: { checked_at, status: 'unknown' },
  })
})

it('preserves a timely stale verdict from independent evidence', async () => {
  const checked_at = date(-14)
  await put('alpha.watch', watch({ checked_at, status: 'stale' }))
  const response = await get()
  expect((await response.json()).items[0].watch).toEqual({ checked_at, status: 'stale' })
})

it.each([
  ['foreign source', { source: 'foreign' }],
  ['foreign binding', { binding_sha256: null }],
  ['future time', { checked_at: new Date(Date.now() + 60_000).toISOString() }],
  ['invalid timestamp', { checked_at: 'yesterday' }],
  ['unsupported status', { status: 'success' }],
  ['unexpected key', { artifact_path: '/private/file' }],
])('rejects independent watch evidence with %s', async (_case, override) => {
  await put('alpha.watch', watch(override))
  const response = await get()
  expect((await response.json()).items[0].watch).toBeNull()
})

it('treats absent and linked independent reports as unavailable', async () => {
  expect((await (await get()).json()).items[0].watch).toBeNull()
  const path = join(root, 'valid-watch.json')
  await writeFile(path, JSON.stringify(watch()))
  await symlink(path, join(reportDir, 'alpha.watch.json'))
  expect((await (await get()).json()).items[0].watch).toBeNull()
})
