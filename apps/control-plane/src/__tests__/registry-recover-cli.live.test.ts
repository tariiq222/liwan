import { describe, expect, it, beforeAll, beforeEach, afterEach, afterAll } from 'vitest'
import { access, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { recoverRegistry } from '../shared/registry-store.js'
import { removeAuditEvents } from './helpers/audit-events.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const DATABASE_REVISION = 3
const denyAll = JSON.stringify({ schemaVersion: 1, snapshotRevision: 0, targets: [] })
const current = JSON.stringify({ schemaVersion: 1, snapshotRevision: DATABASE_REVISION, targets: [] })
let runtimeUrl = ''

const runCli = (args: string[], env: Record<string, string | undefined> = {}) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'cli-test-installation', env })

// A plain object that spells the operator issuer is no host operator: the capability is object identity, never the issuer text.
it('refuses an actor that only spells the operator issuer before it touches the database', async () => {
  const queries: string[] = []
  const pool = { connect: async () => ({ release() {}, async query(sql: string) { queries.push(sql); return { rowCount: 0, rows: [] } } }) }
  const dir = await mkdtemp(join(tmpdir(), 'liwan-registry-recover-forged-'))
  try {
    await expect(recoverRegistry(pool as never, join(dir, 'registry.json'), { issuer: 'operator', actorUid: 0 }, 'Forged operator')).rejects.toMatchObject({ code: 'registry_forbidden' })
    expect(queries.some((sql) => sql.startsWith('INSERT INTO audit_events'))).toBe(false)
  } finally { await rm(dir, { recursive: true, force: true }) }
})

if (!url) describe.skip('registry-recover CLI (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('registry-recover CLI', () => {
  const pool = new Pool({ connectionString: url })
  let registryPath = ''
  const why = () => `host recovery ${registryPath}`
  const recoveryRows = () => pool.query("SELECT actor,reason,metadata FROM audit_events WHERE action='registry.recovery_requested' AND reason=$1", [why()])
  const operatorRecoveryCount = async () => (await pool.query("SELECT count(*)::int AS count FROM audit_events WHERE action='registry.recovery_requested' AND actor='operator'")).rows[0].count as number
  const leftovers = async () => (await Promise.all(['.pending', '.publisher-lock'].map((suffix) => access(registryPath + suffix).then(() => suffix, () => null)))).filter(Boolean)

  beforeAll(async () => { await migrate(pool); runtimeUrl = await roleUrl(url, RUNTIME_ROLE) })
  // The registry tables are shared with the other live suites of the group, so each test owns them: no binding or onboarding
  // of another suite may change the snapshot or turn the call into shared_onboarding_forbidden. Same reset as shared-live-pg.test.ts.
  const resetRegistry = async (revision: number) => {
    await pool.query('TRUNCATE shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,$1)', [revision])
  }
  beforeEach(async () => {
    registryPath = join(await mkdtemp(join(tmpdir(), 'liwan-registry-recover-cli-')), 'registry.json')
    await writeFile(registryPath, denyAll)
    await resetRegistry(DATABASE_REVISION)
  })
  afterEach(async () => {
    await resetRegistry(0)
    await removeAuditEvents(pool, "action='registry.recovery_requested' AND reason=$1", [why()])
    await rm(join(registryPath, '..'), { recursive: true, force: true })
  })
  afterAll(async () => { await pool.end() })
  const run = (args: string[], env: Record<string, string | undefined> = {}) => runCli(args, { LIWAN_TENANT_REGISTRY_PATH: registryPath, ...env })

  it.each([
    ['no reason', []],
    ['an empty reason', ['']],
    ['a whitespace reason', ['   ']],
    ['a reason under three characters', ['ab']],
    ['a reason over 1000 characters', ['x'.repeat(1001)]],
    ['two arguments', ['first reason', 'second reason']],
  ])('refuses %s and touches nothing', async (_name, args) => {
    const before = await operatorRecoveryCount()
    const result = await run(['registry-recover', ...args])
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(/reason/)
    expect(await readFile(registryPath, 'utf8')).toBe(denyAll)
    expect(await leftovers()).toEqual([])
    expect(await operatorRecoveryCount()).toBe(before)
  })

  it('republishes the database registry over the deny-all file and audits the operator with the trimmed reason', async () => {
    const result = await run(['registry-recover', `  ${why()}  `])
    expect(result.stderr).toBe(''); expect(result.code).toBe(0)
    expect(result.stdout).toBe(`registry_recovered snapshotRevision=${DATABASE_REVISION}\n`)
    expect(JSON.parse(await readFile(registryPath, 'utf8'))).toEqual({ schemaVersion: 1, snapshotRevision: DATABASE_REVISION, targets: [] })
    expect(await leftovers()).toEqual([])
    const rows = (await recoveryRows()).rows
    expect(rows).toHaveLength(1)
    expect(rows[0].actor).toBe('operator'); expect(rows[0].metadata).toEqual({ snapshotRevision: DATABASE_REVISION })
  })

  it.each([
    ['registry_recovery_not_needed', current],
    ['registry_ahead_of_database', JSON.stringify({ schemaVersion: 1, snapshotRevision: DATABASE_REVISION + 2, targets: [] })],
    ['registry_file_unreadable', '{not json'],
  ])('refuses with %s, leaves the file untouched and prints the code', async (code, bytes) => {
    await writeFile(registryPath, bytes)
    const result = await run(['registry-recover', why()])
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toBe(`${code}\n`)
    expect(await readFile(registryPath, 'utf8')).toBe(bytes)
    expect(await leftovers()).toEqual([])
    // The request is audited before the refusal, as for the HTTP route: exactly one row, written by the operator.
    expect((await recoveryRows()).rows.map((row) => row.actor)).toEqual(['operator'])
  })

  it('refuses when the registry path is not configured', async () => {
    const result = await run(['registry-recover', why()], { LIWAN_TENANT_REGISTRY_PATH: undefined })
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(/registry_unavailable/)
    expect((await recoveryRows()).rowCount).toBe(0)
  })
})
