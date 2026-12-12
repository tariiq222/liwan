import { describe, expect, it, beforeAll, beforeEach, afterEach, afterAll } from 'vitest'
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { access, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { recoverRegistry } from '../shared/registry-store.js'
import { removeAuditEvents } from './helpers/audit-events.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const root = fileURLToPath(new URL('../..', import.meta.url))
const DATABASE_REVISION = 3
const denyAll = JSON.stringify({ schemaVersion: 1, snapshotRevision: 0, targets: [] })
const current = JSON.stringify({ schemaVersion: 1, snapshotRevision: DATABASE_REVISION, targets: [] })
let runtimeUrl = ''

function runCli(args: string[], env: Record<string, string | undefined> = {}): Promise<{ code: number | null; stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    const child = spawn('npx', ['tsx', 'src/admin.ts', ...args], {
      cwd: root,
      env: {
        PATH: process.env.PATH,
        HOME: process.env.HOME,
        USER: process.env.USER,
        CONTROL_DATABASE_URL: runtimeUrl,
        CONTROL_INSTALLATION_ID: 'cli-test-installation',
        CONTROL_SERVICE_KEY: 'k'.repeat(40),
        PAYMENT_TOKEN_KEYS: process.env.PAYMENT_TOKEN_KEYS,
        PAYMENT_TOKEN_KEY_ID: process.env.PAYMENT_TOKEN_KEY_ID,
        LIWAN_CLI_INVENTORY: '/tmp/liwan-cli-test/inventory.json',
        LIWAN_CLI_STATE_DIR: '/tmp/liwan-cli-test/state',
        LIWAN_REPOSITORY_ROOT: '/tmp/liwan-cli-test/repo',
        ...env,
      } as NodeJS.ProcessEnv,
    })
    let stdout = ''; let stderr = ''
    child.stdout.on('data', (d) => { stdout += d }); child.stderr.on('data', (d) => { stderr += d })
    child.on('error', reject)
    child.on('close', (code) => resolve({ code, stdout, stderr }))
  })
}

// A plain object that spells the operator issuer is no host operator: the capability is object identity, never the issuer text.
it('refuses an actor that only spells the operator issuer before it touches the database', async () => {
  const queries: string[] = []
  const pool = { connect: async () => ({ release() {}, async query(sql: string) { queries.push(sql); return { rowCount: 0, rows: [] } } }) }
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-registry-recover-forged-')), 'registry.json')
  await expect(recoverRegistry(pool as never, path, { issuer: 'operator', actorUid: 0 }, 'Forged operator')).rejects.toMatchObject({ code: 'registry_forbidden' })
  expect(queries).not.toContain('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES(gen_random_uuid(),$1,$2,$3,$4,$5)')
})

if (!url) describe.skip('registry-recover CLI (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('registry-recover CLI', () => {
  const pool = new Pool({ connectionString: url })
  let registryPath = ''
  const why = () => `host recovery ${registryPath}`
  const recoveryRows = () => pool.query("SELECT actor,reason,metadata FROM audit_events WHERE action='registry.recovery_requested' AND reason=$1", [why()])
  const leftovers = async () => (await Promise.all(['.pending', '.publisher-lock'].map((suffix) => access(registryPath + suffix).then(() => suffix, () => null)))).filter(Boolean)

  beforeAll(async () => { await migrate(pool); runtimeUrl = await roleUrl(url, RUNTIME_ROLE) })
  beforeEach(async () => {
    registryPath = join(await mkdtemp(join(tmpdir(), 'liwan-registry-recover-cli-')), 'registry.json')
    await writeFile(registryPath, denyAll)
    await pool.query('UPDATE shared_registry_state SET revision=$1 WHERE singleton=true', [DATABASE_REVISION])
  })
  afterEach(async () => {
    await pool.query('UPDATE shared_registry_state SET revision=0 WHERE singleton=true')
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
    const result = await run(['registry-recover', ...args])
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(/reason/)
    expect(await readFile(registryPath, 'utf8')).toBe(denyAll)
    expect(await leftovers()).toEqual([])
    expect((await pool.query("SELECT 1 FROM audit_events WHERE action='registry.recovery_requested' AND created_at > now() - interval '1 minute' AND actor='operator'")).rowCount).toBe(0)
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
    // Like the HTTP route, a refused attempt leaves the request row and no row that claims the registry was republished.
    expect((await recoveryRows()).rows.map((row) => row.actor)).toEqual(['operator'])
    expect((await pool.query("SELECT 1 FROM audit_events WHERE action='registry.recovered' AND created_at > now() - interval '1 minute'")).rowCount).toBe(0)
  })

  it('refuses when the registry path is not configured', async () => {
    const result = await run(['registry-recover', why()], { LIWAN_TENANT_REGISTRY_PATH: undefined })
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(/registry_unavailable/)
    expect((await recoveryRows()).rowCount).toBe(0)
  })
})
