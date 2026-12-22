import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import type { Config } from '../config.js'
import { claimNext, executeClaimed, type OperatorInvocation } from '../worker.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { processJobAbandonments } from '../shared/job-abandon.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { sharedTenantWithBinding, stuckBackupJob } from './helpers/stuck-shared-job.js'
import { vendorAccount } from './helpers/vendor-session.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const reason = 'Operator checked the failure on the host'

const suite = url ? describe : describe.skip
suite('admin CLI operation-retry and operation-cancel (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const vendorOperator = { issuer: vendorActorIssuer('cli-operations-test'), actorUid: 7 }
  let runtimeUrl = ''
  let inventoryPath = ''
  let classificationPath = ''
  let workDir = ''
  const targets: Record<string, unknown> = {}
  const runCli = (args: string[]) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'cli-operations-test', env: { LIWAN_CLI_INVENTORY: inventoryPath } })
  const retry = (id: string, ...rest: string[]) => runCli(['operation-retry', id, '--reason', reason, '--operator', 'alice', ...rest])
  const cancel = (id: string, ...rest: string[]) => runCli(['operation-cancel', id, '--confirm', id, '--reason', reason, '--operator', 'alice', ...rest])

  beforeAll(async () => {
    await migrate(pool)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
    const dir = workDir = await mkdtemp(join(tmpdir(), 'liwan-cli-operations-'))
    classificationPath = join(dir, 'classification.json')
    await writeFile(classificationPath, JSON.stringify({ schema_version: 1, database: 'scratch_cli_operations', commercial_mode: 'saas', entitlement_source: 'control_plane', expected_valid_until: null, valid_until_action: 'preserve' }))
    inventoryPath = join(dir, 'inventory.json')
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
  })
  afterAll(async () => { await pool.end() })

  /** An active dedicated tenant, on a scratch target of its own (a target belongs to one tenant), with one operation of the given type and status. */
  async function legacyOperation(type: string, status: string) {
    const tenantId = randomUUID(), id = randomUUID(), target = `scratch-${tenantId.slice(0, 8)}`
    targets[target] = { database: 'scratch_cli_operations', kind: 'scratch', classification_file: classificationPath }
    await writeFile(inventoryPath, JSON.stringify({ version: 2, targets }))
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,status,operations_enabled) VALUES($1,'Cli operations','saas','dedicated_managed',$2,'active',true)", [tenantId, target])
    await pool.query("INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,status,request_id,reason,payload,payload_digest) VALUES($1,$2,7,'cli-operations-test',$3,$4,$5,'Failed fixture','{}','fixture')", [id, tenantId, type, status, randomUUID()])
    return { tenantId, id }
  }
  /** The control worker's loop with a fake adapter: claims and executes every queued dedicated operation until none is left. */
  async function runWorkerPass() {
    const invokeAdapter = async (invocation: OperatorInvocation) => {
      const target = invocation.args[invocation.args.indexOf('--target') + 1]
      const operation = invocation.args[0] === 'health' ? 'health' : 'tenant.inspect'
      return { code: 0, receipt: { schema_version: 1, status: 'ok', target, operation, profile: { commercial_mode: 'saas', entitlement_source: 'control_plane', policy_revision: 1, features: { 'users.limit': 5, 'storage.limit_mb': 100 } } } }
    }
    const config = { installationId: 'cli-operations-test', key: 'k'.repeat(32), inventoryPath, stateDir: workDir, repositoryRoot: workDir, python: 'python3', invokeAdapter } as Config
    for (let claimed = await claimNext(pool); claimed; claimed = await claimNext(pool)) await executeClaimed(pool, claimed, config)
  }
  const operationRow = async (id: string) => (await pool.query('SELECT status,stage,issuer,actor_uid::int AS uid FROM operations WHERE id=$1', [id])).rows[0]
  const operationsOf = async (tenantId: string) => (await pool.query('SELECT id,type,status FROM operations WHERE tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows
  const audits = async (subject: string, action: string) => (await pool.query('SELECT actor,reason FROM audit_events WHERE subject=$1 AND action=$2', [subject, action])).rows
  /** The rows these commands write for a subject (the operation's tenant for a legacy retry, the job for a shared one); the fixtures write none. */
  const countAudits = async (subject: string) => (await pool.query("SELECT count(*)::int AS count FROM audit_events WHERE subject=$1 AND (action LIKE 'operation.%' OR action IN ('shared_job.recovery_requested','shared_job.abandon_requested'))", [subject])).rows[0].count as number
  const sharedJob = async () => {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'cliops')
    return { tenant, id: await stuckBackupJob(pool, tenant, vendorOperator) }
  }

  it('retries a failed inspect operation once: one new queued operation, one audit row under the CLI actor, a repeat is a no-op', async () => {
    const { tenantId, id } = await legacyOperation('tenant.inspect', 'failed')
    const first = await retry(id)
    expect(first.stderr).toBe(''); expect(first.code).toBe(0); expect(first.stdout).toMatch(/^retry queued: operation [0-9a-f-]{36} retries /)
    const after = await operationsOf(tenantId)
    expect(after).toHaveLength(2)
    const queued = after.find(row => row.id !== id)!
    expect(queued).toMatchObject({ type: 'tenant.inspect', status: 'queued' })
    expect(await operationRow(queued.id)).toMatchObject({ issuer: 'operator', uid: 0 })
    expect(await audits(tenantId, 'operation.tenant.inspect.queued')).toEqual([{ actor: 'cli:alice', reason }])
    expect(await countAudits(tenantId)).toBe(1)
    const again = await retry(id)
    expect(again.code).toBe(0); expect(again.stdout).toBe(`already requested: retry of operation ${id}\n`)
    expect(await operationsOf(tenantId)).toHaveLength(2)
    expect(await countAudits(tenantId)).toBe(1)
  }, 60_000)
  it('asking again with another reason is the same request: already requested, no second operation, no audit row', async () => {
    const { tenantId, id } = await legacyOperation('tenant.inspect', 'failed')
    expect((await retry(id)).code).toBe(0)
    const other = await runCli(['operation-retry', id, '--reason', 'A different reason, same operation', '--operator', 'alice'])
    expect(other.stderr).toBe(''); expect(other.code).toBe(0); expect(other.stdout).toBe(`already requested: retry of operation ${id}\n`)
    const dry = await runCli(['operation-retry', id, '--reason', 'A different reason, same operation', '--operator', 'alice', '--dry-run'])
    expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: retry of operation ${id} is already requested\n`)
    expect(await operationsOf(tenantId)).toHaveLength(2)
    expect(await countAudits(tenantId)).toBe(1)
  }, 60_000)
  it('the worker executes the retry the CLI queued: succeeded, not failed with grant_revoked, audited under the host operator', async () => {
    const { tenantId, id } = await legacyOperation('tenant.inspect', 'failed')
    expect((await retry(id)).code).toBe(0)
    const queued = (await operationsOf(tenantId)).find(row => row.id !== id)!
    await runWorkerPass()
    expect(await operationRow(queued.id)).toMatchObject({ status: 'succeeded', issuer: 'operator', uid: 0 })
    expect((await pool.query("SELECT action,actor FROM audit_events WHERE subject=$1 AND action LIKE 'operation.%' ORDER BY created_at", [tenantId])).rows)
      .toEqual([{ action: 'operation.tenant.inspect.queued', actor: 'cli:alice' }, { action: 'operation.tenant.inspect.succeeded', actor: 'operator:0' }])
  }, 90_000)
  it('the worker still refuses an operation whose actor only looks like the host operator', async () => {
    for (const [issuer, uid] of [[vendorActorIssuer('cli-operations-test'), 0], ['operator', 1]] as const) {
      const { id } = await legacyOperation('tenant.inspect', 'queued')
      await pool.query('UPDATE operations SET issuer=$2,actor_uid=$3 WHERE id=$1', [id, issuer, uid])
      await runWorkerPass()
      expect(await operationRow(id)).toMatchObject({ status: 'failed', stage: 'grant_revoked' })
    }
  }, 90_000)
  it('retries a failed health operation', async () => {
    const { tenantId, id } = await legacyOperation('health', 'failed')
    expect((await retry(id)).code).toBe(0)
    expect((await operationsOf(tenantId)).filter(row => row.type === 'health')).toHaveLength(2)
  })
  it('writes nothing on a dry run, which reports what it would do', async () => {
    const { tenantId, id } = await legacyOperation('tenant.inspect', 'failed')
    const result = await retry(id, '--dry-run')
    expect(result.code).toBe(0); expect(result.stdout).toBe(`dry run: would queue a tenant.inspect retry of operation ${id}\n`)
    expect(await operationsOf(tenantId)).toHaveLength(1)
    expect(await countAudits(tenantId)).toBe(0)
  })
  it('refuses a succeeded operation and a failed one of another type, writing nothing', async () => {
    for (const [type, status] of [['tenant.inspect', 'succeeded'], ['backup', 'failed']]) {
      const { tenantId, id } = await legacyOperation(type!, status!)
      const result = await retry(id)
      expect(result.code).toBe(1); expect(result.stdout).toBe(''); expect(result.stderr).toMatch(/only a failed read operation can be retried/)
      expect(await operationsOf(tenantId)).toHaveLength(1)
      expect(await countAudits(tenantId)).toBe(0)
    }
  })
  it('fails on an unknown or malformed id, a missing reason and a reserved operator before any write', async () => {
    const before = (await pool.query('SELECT (SELECT count(*) FROM operations) AS operations,(SELECT count(*) FROM audit_events) AS audits')).rows[0]
    const unknown = await retry(randomUUID())
    expect(unknown.code).toBe(1); expect(unknown.stderr).toMatch(/operation not found/)
    expect((await retry('not-a-uuid')).stderr).toMatch(/UUID required/)
    const { id } = await legacyOperation('tenant.inspect', 'failed')
    expect((await runCli(['operation-retry', id, '--operator', 'alice'])).stderr).toMatch(/reason of 3-1000 characters required/)
    expect((await runCli(['operation-retry', id, '--reason', reason, '--operator', 'operator'])).stderr).toMatch(/reserved/)
    expect((await pool.query('SELECT (SELECT count(*) FROM operations) AS operations,(SELECT count(*) FROM audit_events) AS audits')).rows[0]).toEqual({ operations: String(Number(before.operations) + 1), audits: before.audits })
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
  it('refuses a cancel whose --confirm does not repeat the id, before any lookup or write', async () => {
    const { id } = await sharedJob()
    const result = await runCli(['operation-cancel', id, '--confirm', randomUUID(), '--reason', reason, '--operator', 'alice'])
    expect(result.code).toBe(1); expect(result.stderr).toMatch(/--confirm must repeat the operation id/)
    expect((await runCli(['operation-cancel', id, '--reason', reason, '--operator', 'alice'])).code).toBe(1)
    expect((await pool.query('SELECT 1 FROM shared_job_abandonments WHERE job_id=$1', [id])).rowCount).toBe(0)
    expect(await countAudits(id)).toBe(0)
  })
  it('refuses to cancel a legacy operation and an unknown id', async () => {
    const { tenantId, id } = await legacyOperation('tenant.inspect', 'failed')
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
