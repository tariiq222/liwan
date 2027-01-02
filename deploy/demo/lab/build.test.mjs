import assert from 'node:assert/strict'
import { test } from 'node:test'
import { spawnSync } from 'node:child_process'
import { readFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import { builtinModules } from 'node:module'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../../', import.meta.url))
const run = (file, env = {}) => spawnSync(process.execPath, [file], { cwd: root, env, encoding: 'utf8', timeout: 15_000 })
test('bundles actual demo lifecycle with bundled pg, only builtin externals, and source provenance', async () => {
  const build = run('deploy/demo/lab/build.mjs', { PATH: process.env.PATH })
  assert.equal(build.status, 0, build.stderr)
  const bundle = await readFile(new URL('./dist/runtime.mjs', import.meta.url))
  const provenance = JSON.parse(await readFile(new URL('./dist/provenance.json', import.meta.url), 'utf8'))
  assert.equal(provenance.sha256, createHash('sha256').update(bundle).digest('hex'))
  for (const forbidden of ['function customerHttp(', 'function createPaymentAttempt(', 'function openEffectChannel(', 'function runDemoEffect(', 'function createCrmClient(', 'function loadConfig(']) assert.ok(!bundle.toString().includes(forbidden), forbidden)
  for (const name of ['http', 'scheduler', 'worker', 'intake', 'lead-delivery', 'service', 'registry', 'codes', 'crm-readiness']) assert.ok(provenance.sources.some(source => source.path === `apps/control-plane/src/demo/${name}.ts`))
  assert.ok(provenance.sources.some(source => source.path.startsWith('node_modules/pg/')))
  assert.ok(provenance.sources.every(source => !source.path.includes('__tests__') && !source.path.includes('pg-native') && !source.path.endsWith('/config.ts') && !source.path.includes('vendor-alerts')))
  const meta = JSON.parse(await readFile(new URL('./dist/bundle-inputs.json', import.meta.url), 'utf8'))
  const output = Object.values(meta.outputs)[0]
  const builtins = new Set(builtinModules.map(name => name.replace(/^node:/, '')))
  for (const imported of output.imports.filter(item => item.external)) {
    assert.ok(builtins.has(imported.path.replace(/^node:/, '')))
    assert.notEqual(imported.path.replace(/^node:/, ''), 'child_process')
  }
  for (const source of provenance.sources) assert.equal(source.sha256, createHash('sha256').update(await readFile(new URL(source.path, 'file://' + root))).digest('hex'))
})
test('compiled runtime refuses missing opt-in and alternate destinations before connecting', () => {
  const absent = run('deploy/demo/lab/dist/runtime.mjs')
  assert.notEqual(absent.status, 0)
  assert.match(absent.stderr, /lab_switch_required/)
  const wrong = run('deploy/demo/lab/dist/runtime.mjs', { LAB_DEMO_ENABLED: 'isolated-ovh-only', DATABASE_URL: `postgresql://trial_only:${'b'.repeat(48)}@127.0.0.1:5432/liwan_control_scratch_ovh_only` })
  assert.notEqual(wrong.status, 0)
  assert.match(wrong.stderr, /lab_database_refused/)
})
