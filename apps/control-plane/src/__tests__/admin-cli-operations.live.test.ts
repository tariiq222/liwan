import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { processJobAbandonments } from '../shared/job-abandon.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { sharedTenantWithBinding, stuckBackupJob, stuckProvisionJob } from './helpers/stuck-shared-job.js'
import { vendorAccount } from './helpers/vendor-session.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const reason = 'Operator checked the failure on the host'

const suite = url ? describe : describe.skip
suite('admin CLI operation-retry and operation-cancel (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const vendorOperator = { issuer: vendorActorIssuer('cli-operations-test'), actorUid: 7 }
  let runtimeUrl = ''
  const runCli = (args: string[]) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'cli-operations-test' })
  const retry = (id: string, ...rest: string[]) => runCli(['operation-retry', id, '--reason', reason, '--operator', 'alice', ...rest])
  const cancel = (id: string, ...rest: string[]) => runCli(['operation-cancel', id, '--confirm', id, '--reason', reason, '--operator', 'alice', ...rest])

  beforeAll(async () => {
    await migrate(pool)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
  })
  afterAll(async () => { await pool.end() })

  /** An active dedicated tenant with one failed legacy operation: the only kind the host commands refuse. */
  async function legacyOperation() {
    const tenantId = randomUUID(), id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,status,operations_enabled) VALUES($1,'Cli operations','saas','dedicated_managed',$2,'active',true)", [tenantId, `scratch-${tenantId.slice(0, 8)}`])
    await pool.query("INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,status,request_id,reason,payload,payload_digest) VALUES($1,$2,7,'cli-operations-test','tenant.inspect','failed',$3,'Failed fixture','{}','fixture')", [id, tenantId, randomUUID()])
    return { tenantId, id }
  }
  const operationsOf = async (tenantId: string) => (await pool.query('SELECT id,type,status FROM operations WHERE tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows
  const audits = async (subject: string, action: string) => (await pool.query('SELECT actor,reason FROM audit_events WHERE subject=$1 AND action=$2', [subject, action])).rows
  /** The rows these commands write for a subject (the shared job, or a legacy operation's tenant, which they must leave untouched); the fixtures write none. */
  const countAudits = async (subject: string) => (await pool.query("SELECT count(*)::int AS count FROM audit_events WHERE subject=$1 AND (action LIKE 'operation.%' OR action IN ('shared_job.recovery_requested','shared_job.abandon_requested'))", [subject])).rows[0].count as number
  const sharedJob = async () => {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'cliops')
    return { tenant, id: await stuckBackupJob(pool, tenant, vendorOperator) }
  }

  it.each([
    { run: 'a real run', rest: [] },
    { run: 'a dry run', rest: ['--dry-run'] },
  ])('refuses to retry a legacy operation, writing nothing, on $run', async ({ rest }) => {
    const { tenantId, id } = await legacyOperation()
    const result = await retry(id, ...rest)
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(/legacy operations cannot be retried from the host; retry shared jobs only/)
    expect(await operationsOf(tenantId)).toHaveLength(1)
    expect(await countAudits(tenantId)).toBe(0)
  })
  // One case per CLI start: each start takes about a second, so each needs its own timeout budget.
  it.each([
    { title: 'an unknown id', args: () => ['operation-retry', randomUUID(), '--reason', reason, '--operator', 'alice'], error: /operation not found/ },
    { title: 'a malformed id', args: () => ['operation-retry', 'not-a-uuid', '--reason', reason, '--operator', 'alice'], error: /UUID required/ },
    { title: 'a missing reason', args: (id: string) => ['operation-retry', id, '--operator', 'alice'], error: /reason of 3-1000 characters required/ },
    { title: 'a reserved operator', args: (id: string) => ['operation-retry', id, '--reason', reason, '--operator', 'operator'], error: /reserved/ },
    { title: 'a retry without an operator', args: (id: string) => ['operation-retry', id, '--reason', reason], error: /--operator <name> required/ },
    { title: 'a cancel without an operator', args: (id: string) => ['operation-cancel', id, '--confirm', id, '--reason', reason], error: /--operator <name> required/ },
  ])('fails on $title before any write', async ({ args, error }) => {
    const { id } = await legacyOperation()
    const counts = async () => (await pool.query('SELECT (SELECT count(*) FROM operations) AS operations,(SELECT count(*) FROM audit_events) AS audits')).rows[0]
    const before = await counts()
    const result = await runCli(args(id))
    expect(result.code).toBe(1); expect(result.stderr).toMatch(error)
    expect(await counts()).toEqual(before)
  })
  it('requests recovery of a stuck shared job once as the named operator, and a repeat adds nothing', async () => {
    const { id } = await sharedJob()
    const dry = await retry(id, '--dry-run')
    expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: would request recovery of shared job ${id}\n`)
    expect(await countAudits(id)).toBe(0)
    const first = await retry(id)
    expect(first.stderr).toBe(''); expect(first.code).toBe(0); expect(first.stdout).toBe(`retry queued: recovery of shared job ${id} requested\n`)
    expect((await pool.query("SELECT issuer,actor_uid::int AS uid,state FROM shared_job_recoveries WHERE job_id=$1", [id])).rows).toEqual([{ issuer: 'operator', uid: 0, state: 'pending' }])
    expect(await audits(id, 'shared_job.recovery_requested')).toEqual([{ actor: 'cli:alice', reason }])
    expect(await countAudits(id)).toBe(1)
    const again = await retry(id)
    expect(again.code).toBe(0); expect(again.stdout).toBe(`already requested: recovery of shared job ${id}\n`)
    expect(await countAudits(id)).toBe(1)
  }, 60_000)
  it('refuses to retry a shared job that is not stuck', async () => {
    const { id } = await sharedJob()
    await pool.query("UPDATE shared_jobs SET state='verified',receipt='{\"schemaVersion\":1,\"status\":\"verified\"}'::jsonb WHERE id=$1", [id])
    const result = await retry(id)
    expect(result.code).toBe(1); expect(result.stderr).toMatch(/only a job in needs_intervention can be retried/)
    expect(await countAudits(id)).toBe(0)
  })
  it.each([
    { title: 'without --confirm', rest: ['--clean-up'], error: /--confirm must repeat the operation id/ },
    { title: 'whose --confirm names another id', rest: ['--clean-up', '--confirm', randomUUID()], error: /--confirm must repeat the operation id/ },
    { title: 'of a job that is no provision', rest: ['--clean-up', '--confirm', 'same'], error: /cleanup_operation_unsupported/ },
    { title: 'of a job that is no provision, on a dry run', rest: ['--clean-up', '--confirm', 'same', '--dry-run'], error: /cleanup_operation_unsupported/ },
  ])('refuses a clean-up $title, before any write', async ({ rest, error }) => {
    const { id } = await sharedJob()
    const result = await retry(id, ...rest.map(word => word === 'same' ? id : word))
    expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(error)
    expect((await pool.query('SELECT 1 FROM shared_job_recoveries WHERE job_id=$1', [id])).rowCount).toBe(0)
    expect(await countAudits(id)).toBe(0)
  })
  it.each([
    { title: 'a vendor account asked for', owner: () => vendorOperator, then: 'queued again' },
    // No order stands behind this commercial job, as after a cancellation.
    { title: 'a cancelled order asked for', owner: () => ({ issuer: 'cli-operations-test:commercial-fulfillment', actorUid: 1 }), then: 'not queued again, because its order no longer allows it' },
  ])('asks for the clean-up of a provision that $title, and says what follows', async ({ owner, then }) => {
    const { id, attempt } = await stuckProvisionJob(pool, vendorOperator, owner())
    const dry = await retry(id, '--clean-up', '--confirm', id, '--dry-run')
    expect(dry.stderr).toBe(''); expect(dry.stdout).toBe(`dry run: would request the clean-up: shared job ${id} will be cleaned and ${then}\n`)
    expect(await countAudits(id)).toBe(0)
    const first = await retry(id, '--clean-up', '--confirm', id)
    expect(first.stderr).toBe(''); expect(first.stdout).toBe(`clean-up requested: shared job ${id} will be cleaned and ${then}\n`)
    expect(await countAudits(id)).toBe(1)
    await pool.query("UPDATE shared_job_recoveries SET state='cleaned',completed_at=now() WHERE job_id=$1 AND clean_up_attempt_id=$2", [id, attempt])
    for (const rest of [[], ['--dry-run']]) expect((await retry(id, ...rest)).stderr).toMatch(/shared_job_cleaned/)
    expect(await countAudits(id)).toBe(1)
  }, 60_000)
  it('refuses --confirm without --clean-up', async () => {
    const { id } = await sharedJob()
    const result = await retry(id, '--confirm', id)
    expect(result.code).toBe(1); expect(result.stderr).toMatch(/--confirm is for --clean-up only/)
  })
  it('refuses a cancel whose --confirm does not repeat the id, before any lookup or write', async () => {
    const { id } = await sharedJob()
    const result = await runCli(['operation-cancel', id, '--confirm', randomUUID(), '--reason', reason, '--operator', 'alice'])
    expect(result.code).toBe(1); expect(result.stderr).toMatch(/--confirm must repeat the operation id/)
    expect((await runCli(['operation-cancel', id, '--reason', reason, '--operator', 'alice'])).code).toBe(1)
    expect((await pool.query('SELECT 1 FROM shared_job_abandonments WHERE job_id=$1', [id])).rowCount).toBe(0)
    expect(await countAudits(id)).toBe(0)
  })
  it('refuses to cancel a legacy operation and an unknown id', async () => {
    const { tenantId, id } = await legacyOperation()
    const legacy = await cancel(id)
    expect(legacy.code).toBe(1); expect(legacy.stderr).toMatch(/legacy operations cannot be cancelled/)
    expect(await operationsOf(tenantId)).toHaveLength(1)
    expect(await countAudits(tenantId)).toBe(0)
    const unknown = await cancel(randomUUID())
    expect(unknown.code).toBe(1); expect(unknown.stderr).toMatch(/operation not found/)
  })
  it('abandons a stuck shared job: dry run writes nothing, one request and one audit row under the CLI actor, a repeat is safe, and the worker closes it', async () => {
    const { id } = await sharedJob()
    const dry = await cancel(id, '--dry-run')
    expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: would request abandon of shared job ${id}\n`)
    expect((await pool.query('SELECT 1 FROM shared_job_abandonments WHERE job_id=$1', [id])).rowCount).toBe(0)
    expect(await countAudits(id)).toBe(0)
    const first = await cancel(id)
    expect(first.stderr).toBe(''); expect(first.code).toBe(0)
    expect((await pool.query('SELECT issuer,actor_uid::int AS uid,state FROM shared_job_abandonments WHERE job_id=$1', [id])).rows).toEqual([{ issuer: 'operator', uid: 0, state: 'pending' }])
    expect(await audits(id, 'shared_job.abandon_requested')).toEqual([{ actor: 'cli:alice', reason }])
    expect(await countAudits(id)).toBe(1)
    const again = await cancel(id)
    expect(again.code).toBe(0); expect(again.stdout).toBe(`already abandoned: request for shared job ${id} is pending\n`)
    expect(await countAudits(id)).toBe(1)
    // The worker accepts the host operator it reads back from the request and closes the job.
    expect(await processJobAbandonments(pool, { observe: async () => ({ state: 'absent' }), applyFenced: async () => { throw new Error('never executes') } })).toBeGreaterThanOrEqual(1)
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [id])).rows[0].state).toBe('failed')
    const closed = await cancel(id)
    expect(closed.code).toBe(0); expect(closed.stdout).toBe(`already abandoned: shared job ${id}\n`)
    expect(await countAudits(id)).toBe(1)
  }, 90_000)
})
