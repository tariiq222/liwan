import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const RESOLVER = fileURLToPath(new URL('./backup-binding.mjs', import.meta.url))
const base = { schemaVersion: 1, registryRevision: 1 }
const targets = [
  { host: 'live.example.test', tenantId: 'live', database: 'liwan_live', filestore: 'liwan_live', enabled: true, registryRevision: 1 },
  { host: 'paused.example.test', tenantId: 'paused', database: 'liwan_paused', filestore: 'liwan_paused', enabled: false, registryRevision: 1 },
  { host: 'gone.example.test', tenantId: 'gone', database: 'liwan_gone', filestore: 'liwan_gone', enabled: false, retired: true, registryRevision: 2 },
]

/** Runs the resolver with the arguments `argsOf` gives for the path of a registry; a null registry is a missing file. */
function spawnResolver(argsOf, registry, { pending = false } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'backup-binding-'))
  try {
    const path = join(dir, 'registry.json')
    if (registry !== null) writeFileSync(path, typeof registry === 'string' ? registry : JSON.stringify(registry))
    if (pending) writeFileSync(`${path}.pending`, '')
    const result = spawnSync('node', [RESOLVER, ...argsOf(path)], { encoding: 'utf8' })
    return { status: result.status, stdout: result.stdout }
  } finally { rmSync(dir, { recursive: true, force: true }) }
}

function resolve(tenantId, registry = { ...base, snapshotRevision: 1, targets }, options) {
  const { status, stdout } = spawnResolver(path => [path, tenantId], registry, options)
  return { status, out: stdout ? JSON.parse(stdout) : null }
}

test('an enabled tenant resolves as not retired, and a target without the field behaves the same', () => {
  assert.deepEqual(resolve('live'), { status: 0, out: { database: 'liwan_live', filestore: 'liwan_live', retired: false } })
})

test('a suspended tenant still resolves, so it keeps being backed up', () => {
  assert.deepEqual(resolve('paused'), { status: 0, out: { database: 'liwan_paused', filestore: 'liwan_paused', retired: false } })
})

test('a retired tenant resolves and is marked retired for the pipeline to refuse', () => {
  assert.deepEqual(resolve('gone'), { status: 0, out: { database: 'liwan_gone', filestore: 'liwan_gone', retired: true } })
})

test('a tenant that a readable registry does not bind exits 40 with no output', () => {
  assert.deepEqual(resolve('nobody'), { status: 40, out: null })
  assert.deepEqual(resolve('nobody', { ...base, snapshotRevision: 0, targets: [] }), { status: 40, out: null })
})

test('a registry that cannot be read exits 2 with no output, whether or not it would bind the tenant', () => {
  for (const tenantId of ['gone', 'nobody']) {
    assert.deepEqual(resolve(tenantId, null), { status: 2, out: null })
    assert.deepEqual(resolve(tenantId, 'not json'), { status: 2, out: null })
    assert.deepEqual(resolve(tenantId, '{"schemaVersion":2}'), { status: 2, out: null })
    assert.deepEqual(resolve(tenantId, undefined, { pending: true }), { status: 2, out: null })
  }
})

const run = (flag, registry, options) => spawnResolver(path => [flag, path], registry, options)

function list(registry, options) {
  const { status, stdout } = run('--list', registry, options)
  return { status, out: stdout ? JSON.parse(stdout) : null }
}

test('--list prints every non-retired tenant once, suspended ones included', () => {
  assert.deepEqual(list({ ...base, snapshotRevision: 1, targets }), {
    status: 0,
    out: [
      { tenantId: 'live', database: 'liwan_live', filestore: 'liwan_live', enabled: true },
      { tenantId: 'paused', database: 'liwan_paused', filestore: 'liwan_paused', enabled: false },
    ],
  })
})

test('--list of the deny-all bootstrap registry is an empty array', () => {
  assert.deepEqual(list({ ...base, snapshotRevision: 0, targets: [] }), { status: 0, out: [] })
})

test('--list exits 2 with no output while a publication is pending', () => {
  assert.deepEqual(list({ ...base, snapshotRevision: 1, targets }, { pending: true }), { status: 2, out: null })
})

test('--list exits 2 with no output for an invalid registry', () => {
  assert.deepEqual(list('{"schemaVersion":2}'), { status: 2, out: null })
  assert.deepEqual(list('not json'), { status: 2, out: null })
})

const databases = (registry, options) => run('--databases', registry, options)

test('--databases prints every bound database, retired and suspended tenants included, sorted', () => {
  assert.deepEqual(databases({ ...base, snapshotRevision: 1, targets }), { status: 0, stdout: 'liwan_gone\nliwan_live\nliwan_paused\n' })
})

test('--databases of the deny-all bootstrap registry prints nothing', () => {
  assert.deepEqual(databases({ ...base, snapshotRevision: 0, targets: [] }), { status: 0, stdout: '' })
})

test('--databases exits 2 with no output while a publication is pending or for an invalid registry', () => {
  assert.deepEqual(databases({ ...base, snapshotRevision: 1, targets }, { pending: true }), { status: 2, stdout: '' })
  assert.deepEqual(databases('{"schemaVersion":2}'), { status: 2, stdout: '' })
})
