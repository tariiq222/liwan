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
import { randomUUID } from 'node:crypto'
import { bindJob, businessKey, payloadDigest } from '../shared/provisioning.js'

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

  async function interruptedCommercialActivation(payment = 'paid') {
    const tenant = randomUUID(), customer = randomUUID(), subscription = randomUUID(), revision = randomUUID(), order = randomUUID(), jobId = randomUUID(), attemptId = randomUUID()
    const suffix = tenant.replaceAll('-', '')
    const payload = bindJob({ schemaVersion: 1, operation: 'provision', requestId: tenant,
      binding: { tenantId: `t${suffix}`, database: `liwan_scratch_${suffix}`, filestore: `liwan_scratch_${suffix}`, registryRevision: 1 },
      catalog: { version: 'recovery-test', tier: 'core', sourceSha256: 'a'.repeat(64) },
      policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': null, 'storage.limit_mb': null } } })
    const digest = payloadDigest(payload), key = businessKey(payload), host = `w${suffix}.recovery.test`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Recovery fixture','saas','shared_managed',$2,true,'provisioning')", [tenant, `shared-${suffix}`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,false,1)', [tenant, payload.binding.tenantId, host, payload.binding.database])
    const receipt = { schemaVersion: 1, operation: 'provision', binding: payload.binding, businessKey: key, payloadDigest: digest, attemptId, sequence: 3, status: 'verified' }
    const journal = { schemaVersion: 1, job: payload, attemptId, sequence: 3, stage: 'verified' }
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,fence,journal,receipt) VALUES($1,$2,$3,$4,$5,'cli-test-installation:commercial-fulfillment',1,'Recovery fixture','verified',$6,1,$7,$8)", [jobId, tenant, key, payload, digest, attemptId, journal, receipt])
    await pool.query("INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,job_id,job_digest,stage) VALUES($1,$1,'cli-test-installation:commercial-fulfillment',1,$2,'Recovery admin','recovery@example.test',$3,$4,$5,$6,$7,'activating')", [tenant, 'b'.repeat(64), host, payload.binding.tenantId, payload.binding.database, jobId, digest])
    // The real activation trigger accepts only the verified job, exact binding and next route revision.
    await pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=2 WHERE control_tenant_id=$1', [tenant])
    await pool.query('INSERT INTO shared_registry_hosts(host,control_tenant_id) VALUES($1,$2)', [host, tenant])
    await pool.query("INSERT INTO customers(id,name,tenant_id,enrollment_request_id,admin_login) VALUES($1,'Recovery buyer',$2,$2,'recovery@example.test')", [customer, tenant])
    await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id) VALUES($1,$2,$3)', [subscription, customer, tenant])
    await pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,'{}',$3)", [revision, subscription, randomUUID()])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, revision])
    await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,$6,'queued',$7,'recovery-fixture',100,'SAR',2)", [order, customer, subscription, randomUUID(), revision, payment, randomUUID()])
    return { tenant, order, target: { ...payload.binding, host, enabled: true, retired: false, registryRevision: 2 } }
  }

  it.each(['paid', 'not_required'])('recovers a verified interrupted %s commercial activation through the normal host command', async payment => {
    const f = await interruptedCommercialActivation(payment)
    const result = await run(['registry-recover', why()])
    expect(result).toEqual({ code: 0, stderr: '', stdout: `registry_recovered snapshotRevision=${DATABASE_REVISION}\n` })
    expect(JSON.parse(await readFile(registryPath, 'utf8'))).toEqual({ schemaVersion: 1, snapshotRevision: DATABASE_REVISION, targets: [f.target] })
    expect((await pool.query('SELECT stage FROM shared_onboardings WHERE control_tenant_id=$1', [f.tenant])).rows[0].stage).toBe('activating')
    expect((await recoveryRows()).rows.map(row => row.actor)).toEqual(['operator'])
    expect(await leftovers()).toEqual([])
  })

  it.each(['cancelled', 'unpaid', 'wrong-installation'])('keeps rebuilt routing closed for a %s commercial activation', async changed => {
    const f = await interruptedCommercialActivation(changed === 'unpaid' ? 'awaiting_payment' : 'paid')
    if (changed === 'cancelled') await pool.query('UPDATE orders SET cancelled=true WHERE id=$1', [f.order])
    const result = await run(['registry-recover', why()], changed === 'wrong-installation' ? { CONTROL_INSTALLATION_ID: 'other-installation' } : {})
    expect(result.code).toBe(1)
    expect(result.stderr).toBe('shared_onboarding_forbidden\n')
    expect(await readFile(registryPath, 'utf8')).toBe(denyAll)
    expect((await recoveryRows()).rowCount).toBe(0)
    expect(await leftovers()).toEqual([])
  })

  it('reads a concurrently revoked order after taking the commercial authority locks', async () => {
    const f = await interruptedCommercialActivation(), locker = await pool.connect()
    let recovery: ReturnType<typeof run> | undefined
    try {
      await locker.query('BEGIN')
      await locker.query('UPDATE orders SET cancelled=true WHERE id=$1', [f.order])
      const lockerPid = Number((await locker.query('SELECT pg_backend_pid() AS pid')).rows[0].pid)
      recovery = run(['registry-recover', why()])
      let blocked = false
      for (let tries = 0; tries < 200 && !blocked; tries++) {
        blocked = Boolean((await pool.query('SELECT 1 FROM pg_stat_activity WHERE $1=ANY(pg_blocking_pids(pid))', [lockerPid])).rowCount)
        if (!blocked) await new Promise(resolve => setTimeout(resolve, 10))
      }
      expect(blocked).toBe(true)
      await locker.query('COMMIT')
      const result = await recovery
      expect(result.code).toBe(1)
      expect(result.stderr).toBe('shared_onboarding_forbidden\n')
      expect(await readFile(registryPath, 'utf8')).toBe(denyAll)
      expect(await leftovers()).toEqual([])
    } finally {
      await locker.query('ROLLBACK')
      locker.release()
      if (recovery) await recovery
    }
  })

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
