import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Pool } from 'pg'
import { assertLabDatabase, LAB_DATABASE, LAB_ROLE, LAB_TABLES, labConnection, trialInput } from './guards.js'
import { createDemoEffects } from './restricted-adapters.js'
import { simulatedEffects } from './simulated-effects.js'
import { mkdtemp, mkdir, rm, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'

const allowed = { LAB_DEMO_ENABLED: 'isolated-ovh-only', DATABASE_URL: `postgresql://trial_only:${'a'.repeat(48)}@db:5432/${LAB_DATABASE}` }
test('requires explicit lab opt-in and a single fixed database destination', () => {
  assert.equal(labConnection(allowed), allowed.DATABASE_URL)
  for (const DATABASE_URL of [
    allowed.DATABASE_URL.replace('@db:', '@127.0.0.1:'), allowed.DATABASE_URL.replace('trial_only:', 'postgres:'),
    allowed.DATABASE_URL.replace(LAB_DATABASE, 'liwan_control'), allowed.DATABASE_URL + '?sslmode=disable',
    allowed.DATABASE_URL + '#lab', allowed.DATABASE_URL.replace('a'.repeat(48), 'weak'),
    allowed.DATABASE_URL.replace(':5432', ':5433'), allowed.DATABASE_URL.replace('postgresql:', 'postgres:'),
  ]) assert.throws(() => labConnection({ ...allowed, DATABASE_URL }), /lab_database_refused/)
  assert.throws(() => labConnection({ ...allowed, LAB_DEMO_ENABLED: undefined }), /lab_switch_required/)
  for (const key of ['CONTROL_DATABASE_URL', 'LIWAN_DEMO_SECRET', 'PGHOST', 'SMTP_PASSWORD', 'TWILIO_AUTH_TOKEN']) {
    assert.throws(() => labConnection({ ...allowed, [key]: 'forbidden' }), /non_lab_configuration_refused/)
  }
})
test('accepts only an optional hold flag; no visitor input, identifiers, codes or destinations', () => {
  assert.deepEqual(trialInput({}), { hold: false })
  assert.deepEqual(trialInput({ hold: true }), { hold: true })
  for (const input of [null, [], 'x', { hold: 'true' }, { email: 'real@company.com' }, { session: 'id' }, { code: '123456' }, { count: 2 }]) assert.throws(() => trialInput(input))
})
const mockPool = (identity: object, tables: object[] = LAB_TABLES.map(tablename => ({ schemaname: 'public', tablename }))) => ({
  query: async (sql: string) => ({ rows: sql.includes('FROM pg_roles') ? [identity] : tables }),
}) as unknown as Pool
const identity = { db: LAB_DATABASE, role: LAB_ROLE, session_role: LAB_ROLE, elevated: false }
test('checks actual identity, restricted role, and every application table before serving', async () => {
  assert.deepEqual([...LAB_TABLES].sort(), [...LAB_TABLES])
  assert.ok(LAB_TABLES.includes('demo_crm_readiness'))
  await assertLabDatabase(mockPool(identity))
  await assert.rejects(assertLabDatabase(mockPool(identity, LAB_TABLES.filter(table => table !== 'demo_crm_readiness').map(tablename => ({ schemaname: 'public', tablename })))), /lab_schema_refused/)
  for (const bad of [{ ...identity, db: 'liwan_control' }, { ...identity, role: 'postgres' }, { ...identity, session_role: 'postgres' }, { ...identity, elevated: true }]) await assert.rejects(assertLabDatabase(mockPool(bad)), /lab_identity_refused/)
  await assert.rejects(assertLabDatabase(mockPool(identity, [{ schemaname: 'public', tablename: 'customers' }])), /lab_schema_refused/)
  await assert.rejects(assertLabDatabase(mockPool(identity, LAB_TABLES.map(tablename => ({ schemaname: 'foreign', tablename })))), /lab_schema_refused/)
})
test('default real host effects are unavailable', () => {
  assert.throws(() => createDemoEffects(), /lab_remote_effects_refused/)
})
test('simulation only creates and removes classified synthetic files', async () => {
  const root = await mkdtemp(join(tmpdir(), 'liwan-lab-unit-'))
  await mkdir(join(root, 'classifications'))
  try {
    const { effects, counts } = simulatedEffects(root)
    const database = 'liwan_demo_012345abcdef'
    const args = { database, host: 'demo-012345abcdef.demo.example.test', expiresAt: new Date(Date.now() + 86_400_000).toISOString(), login: 'unit@company.example.test', adminName: 'Synthetic', companyName: 'Synthetic' }
    const credentials = await effects.clone(args)
    assert.equal(credentials.login, args.login)
    assert.ok(credentials.password.length >= 32)
    assert.ok((await readFile(join(root, 'classifications', database + '.json'), 'utf8')).includes(args.login))
    await effects.rotate(database)
    await effects.extend(database, args.expiresAt)
    await effects.drop(database)
    assert.deepEqual(counts, { clone: 1, rotate: 1, extend: 1, drop: 1 })
    await assert.rejects(effects.clone({ ...args, database: '../../real' }), /lab_effect_database_refused/)
    await assert.rejects(effects.clone({ ...args, host: 'real.company.com' }), /lab_effect_identity_refused/)
    await assert.rejects(effects.clone({ ...args, login: 'visitor@company.com' }), /lab_effect_identity_refused/)
  } finally { await rm(root, { recursive: true, force: true }) }
})
