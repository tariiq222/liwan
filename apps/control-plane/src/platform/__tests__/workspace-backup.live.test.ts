import { actorLabelFor, identityOf, authorityFor, freshUser } from './helpers.js'
// Real PostgreSQL and a fake gate behind a real unix socket: a Liwan user asks for a workspace's backup on the platform API, the shared
// dispatcher picks the job and the worker runs it over the backup socket. Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { mkdtempSync, realpathSync, rmSync, unlinkSync, writeFileSync } from 'node:fs'
import { createServer, type Server, type Socket } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool, type PoolClient } from 'pg'
import { PLATFORM_CAPABILITIES } from '@liwan/commercial-contracts/platform'
import { vendorActorIssuer } from '../../admin-auth/grants.js'
import { deletionPrechecks } from '../../commercial/tenant-deletion-plan.js'
import type { Config } from '../../config.js'
import { migrate, transaction } from '../../db.js'
import { sharedOperationDetail } from '../../operation-feed.js'
import { requestSharedJobAbandon } from '../../shared/job-abandon.js'
import { dispatchSharedOnce } from '../../shared/job-dispatcher.js'
import { requestSharedJobRecovery } from '../../shared/job-recovery.js'
import { runSharedWorker } from '../../shared/job-runner.js'
import { enqueueSharedJob, requireCaptureGrant, requireJobAuthority, requireJobRequestAuthority } from '../../shared/job-store.js'
import { createCaptureSlot, expireSharedLeases, runSharedJob, type SharedFencedAdapter } from '../../shared/job-worker.js'
import { createOdooAdapter } from '../../shared/odoo-adapter.js'
import { approveOdooRestore } from '../../shared/odoo-backup.js'
import { requireOnboardingAuthority } from '../../shared/onboarding.js'
import { businessKey, payloadDigest } from '../../shared/provisioning.js'
import { hostOperatorActor } from '../../shared/registry-store.js'
import { createReleaseAdmission } from '../../shared/release-admission.js'
import type { SharedRuntimeConfig } from '../../shared/runtime-config.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { insertRestoreApproval } from '../../__tests__/helpers/restore-approval.js'
import { sharedTenantWithBinding, stuckBackupJob } from '../../__tests__/helpers/stuck-shared-job.js'
import { vendorAccount } from '../../__tests__/helpers/vendor-session.js'
import { grantPlatformActor, platformJobActor, revokePlatformActor } from '../actors.js'
import { WORKSPACE_BACKUP_ROUTES } from '../workspace-backup.js'
import { probeReadOnly } from '../read/__tests__/read-only-pool.js'
import { askAs, auditRows, expectNoMarker, grantedActor } from '../read/__tests__/workspace-fixtures.js'

const reason = 'Before the customer imports its files'
const CAPTURED_AT = '2026-12-23T09:30:00.000Z'
const GATE_CODES = [
  'workspace_held', 'backup_in_progress', 'workspace_not_bound', 'workspace_retired', 'storage_insufficient', 'artifact_stalled', 'stage_ceiling', 'artifact_limit',
  'object_storage_unsupported', 'provider_unavailable', 'backup_failed',
]
/** What a dispatch answers once it has started a backup; its end is on the job. */
const STARTED = { state: 'contended', reason: 'capture_started' }
const CAPTURED = [{ progress: true }, { result: { state: 'captured', capturedAt: '2026-12-23T09:30:00+00:00' } }, { exit: 0 }]

describe.skipIf(!url)('platform workspace backup (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  const vendorOperator = { issuer: vendorActorIssuer('platform-backup-test'), actorUid: 7 }
  let root: string, permit: string, server: Server
  /** What the gate does with one connection; null holds it open without an answer. */
  let answer: unknown[] | null = CAPTURED
  let connections: { lines: unknown[]; closed: Promise<void>; reply: (lines: unknown[]) => void }[] = []
  let connected: (() => void) | undefined

  function serve(socket: Socket) {
    const lines: unknown[] = []
    let buffer = ''
    const reply = (answers: unknown[]) => { socket.end(answers.map(line => `${JSON.stringify(line)}\n`).join('')) }
    connections.push({ lines, reply, closed: new Promise(resolve => socket.on('close', () => resolve())) })
    socket.on('error', () => {})
    socket.on('data', chunk => {
      buffer += String(chunk)
      for (let end = buffer.indexOf('\n'); end >= 0; end = buffer.indexOf('\n')) { lines.push(JSON.parse(buffer.slice(0, end))); buffer = buffer.slice(end + 1) }
      if (lines.length < 2) return
      if (answer) reply(answer)
      connected?.()
    })
  }

  beforeAll(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
    root = realpathSync(mkdtempSync(join(tmpdir(), 'lwb-')))
    permit = join(root, 'permit')
    for (const name of ['compose.yml', 'runtime.env']) writeFileSync(join(root, name), '')
    writeFileSync(join(root, 'config.json'), JSON.stringify({ schemaVersion: 1, projectName: 'liwan-saas-backup', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'local.test' }))
    server = createServer(serve)
    await new Promise<void>(resolve => server.listen(join(root, 'gate.sock'), resolve))
  })
  beforeEach(async () => {
    await pool.query('TRUNCATE shared_job_events, shared_jobs CASCADE')
    answer = CAPTURED; connections = []; connected = undefined
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared'); vi.stubEnv('LIWAN_BACKUP_SOCKET', join(root, 'gate.sock'))
    vi.spyOn(console, 'error').mockImplementation(() => {}); vi.spyOn(console, 'info').mockImplementation(() => {})
  })
  afterEach(() => { vi.unstubAllEnvs(); vi.restoreAllMocks() })
  afterAll(async () => {
    await pool.end()
    await new Promise(resolve => server.close(resolve))
    rmSync(root, { recursive: true, force: true })
  })

  const never = async () => { throw new Error('a backup is never observed or applied') }
  /** The worker's adapter: the real capture over the gate's socket, and nothing else of Odoo. */
  function worker(signal = new AbortController().signal): SharedFencedAdapter {
    const config = { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json'), backupSocket: join(root, 'gate.sock') } as Config
    return { observe: never, applyFenced: never, capture: createOdooAdapter(pool, config, signal).capture }
  }
  const captureBy = (capture: SharedFencedAdapter['capture']): SharedFencedAdapter => ({ observe: never, applyFenced: never, capture })
  /** One pick of the dispatcher; a backup it started has ended when this answers. */
  async function tick(adapter = worker()) {
    const captures = createCaptureSlot()
    const result = await dispatchSharedOnce(pool, adapter, captures)
    await captures.settled()
    return result
  }
  /** The database as the worker sees it while `away()` is true: every new connection is refused as a lost one is. */
  const flaky = (away: () => boolean) => new Proxy(pool, { get(target, property) {
    if (property === 'connect') return async () => { if (away()) throw Object.assign(new Error('synthetic disconnect'), { code: '57P01' }); return target.connect() }
    const value = Reflect.get(target, property)
    return typeof value === 'function' ? value.bind(target) : value
  } })
  const workspace = () => sharedTenantWithBinding(pool, vendorOperator, 'platbackup')
  async function insertCustomer(tenant: string) {
    const customer = randomUUID()
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Backup customer',$2)", [customer, tenant])
    return customer
  }
  /** The customer's deletion, past its hold: access to the workspace is being stopped. */
  const insertDeletion = (customer: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
    VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), customer, 'a'.repeat(64)])
  const starter = () => grantedActor(pool, 'backups.start')
  const path = (id: string, tail: 'start' | 'state') => `/v1/platform/workspaces/${id}/backup/${tail}`
  const start = (actor: number, id: string, request_id: string = randomUUID()) => askAs(pool, actor, path(id, 'start'), { request_id, reason })
  const state = async (id: string) => askAs(pool, await grantedActor(pool, 'backups.read'), path(id, 'state'))
  const operationOf = (response: { data: unknown }) => (response.data as { operation_id: string }).operation_id
  async function queued(id?: string) {
    const tenant = id ?? await workspace(), actor = await starter()
    const response = await start(actor, tenant)
    expect(response).toEqual({ status: 202, data: { operation_id: expect.any(String), state: 'queued', replay: false } })
    return { tenant, actor, job: operationOf(response) }
  }
  const row = async (id: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [id])).rows[0]
  const jobs = async () => (await pool.query('SELECT count(*)::int AS n FROM shared_jobs')).rows[0].n
  const audited = async (id: string) => (await pool.query('SELECT actor,action,reason FROM audit_events WHERE subject=$1 ORDER BY created_at', [id])).rows
  const failedWith = async (id: string, code: string) => {
    expect(await row(id)).toMatchObject({ state: 'failed', lease_until: null, journal: { stage: 'failed', error_code: code } })
    expect((await audited(id)).filter(event => event.action === 'workspace_backup.failed')).toEqual([{ actor: 'shared-worker', action: 'workspace_backup.failed', reason: code }])
  }
  const refusal = (status: number, code: string) => ({ status, data: { code, message: code } })
  /** A backup asked for `hoursAgo`, as the queue keeps it. */
  const asked = (tenant: string, ended: 'failed' | 'verified', hoursAgo: number) => {
    const id = randomUUID()
    return pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,created_at)
      VALUES($1,$2,$3,$4,$5,'platform',9,'Asked before',$6,clock_timestamp()-$7::float8*interval '1 hour')`, [id, tenant, `asked-${id}`, { operation: 'capture', requestId: id }, 'c'.repeat(64), ended, hoursAgo])
  }

  describe('the request', () => {
    it('is refused to a person who holds every other capability: 403, an audit row and no job', async () => {
      const tenant = await workspace(), actor = freshUser()
      for (const capability of PLATFORM_CAPABILITIES) if (capability !== 'backups.start') await grantPlatformActor(pool, { ...identityOf(actor), capability, by: 'test:operator', reason: 'All but one' })
      expect(await start(actor, tenant)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
      expect(await auditRows(pool, actor)).toEqual([{ capability: 'backups.start', method: 'POST', route: 'workspaces.backup.start', target: tenant, result: 'refused', status: 403, code: 'forbidden' }])
      expect(await jobs()).toBe(0)
    })

    it('queues one job as the Liwan user, and the same request is answered with it again, in either letter case', async () => {
      const tenant = await workspace(), actor = await starter(), request = randomUUID()
      const first = await start(actor, tenant, request.toUpperCase())
      const job = operationOf(first)
      expect(first).toEqual({ status: 202, data: { operation_id: job, state: 'queued', replay: false } })
      expect(await start(actor, tenant, request)).toEqual({ status: 200, data: { operation_id: job, state: 'queued', replay: true } })
      expect(await jobs()).toBe(1)
      expect(await row(job)).toMatchObject({ issuer: (await actorLabelFor(pool, actor, 'backups.start')), actor_uid: String(actor), reason, payload: { operation: 'capture', requestId: request } })
      expect(await audited(job)).toEqual([{ actor: (await actorLabelFor(pool, actor, 'backups.start', true)), action: 'workspace_backup.requested', reason: 'requested' }])
    })

    it('makes one job of two calls made at once', async () => {
      const tenant = await workspace(), actor = await starter(), request = randomUUID()
      const answers = await Promise.all([start(actor, tenant, request), start(actor, tenant, request)])
      expect(answers.map(response => response.status).sort()).toEqual([200, 202])
      expect(new Set(answers.map(operationOf)).size).toBe(1)
      expect(await jobs()).toBe(1)
    })

    it('lets one of two different requests made at once in', async () => {
      const tenant = await workspace(), actor = await starter()
      const answers = await Promise.all([start(actor, tenant), start(actor, tenant)])
      expect(answers.map(response => response.status).sort()).toEqual([202, 409])
      expect(answers.find(response => response.status === 409)).toEqual(refusal(409, 'shared_backup_in_progress'))
      expect(await jobs()).toBe(1)
    })

    it('refuses a request id another workspace or another person used', async () => {
      const { tenant, actor, job } = await queued()
      const request = (await row(job)).payload.requestId
      expect(await start(actor, await workspace(), request)).toEqual(refusal(409, 'idempotency_conflict'))
      expect(await start(await starter(), tenant, request)).toEqual(refusal(409, 'idempotency_conflict'))
      expect(await jobs()).toBe(1)
    })

    it('lets one of two workspaces in when both use one request id at once: the second waits for the first and is refused', async () => {
      const actor = await starter(), request = randomUUID(), tenants = [await workspace(), await workspace()]
      // The lock of the request id is held here first, so both calls are inside before either may look the id up.
      const holder = await pool.connect()
      let answers: Awaited<ReturnType<typeof start>>[]
      try {
        await holder.query('BEGIN')
        await holder.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))', [`workspace-backup:${request}`])
        const calls = Promise.all(tenants.map(tenant => start(actor, tenant, request)))
        await vi.waitFor(async () => {
          const waiting = await pool.query("SELECT count(*)::int AS n FROM pg_locks l JOIN pg_database d ON d.oid=l.database WHERE d.datname=current_database() AND l.locktype='advisory' AND NOT l.granted")
          expect(waiting.rows[0].n).toBe(2)
        })
        expect(await jobs()).toBe(0)
        await holder.query('COMMIT')
        answers = await calls
      } finally { await holder.query('ROLLBACK'); holder.release() }
      expect(answers.map(response => response.status).sort()).toEqual([202, 409])
      expect(answers.find(response => response.status === 409)).toEqual(refusal(409, 'idempotency_conflict'))
      expect(await jobs()).toBe(1)
    })

    it('answers 403 when the grant is revoked after the gate let the call in', async () => {
      const tenant = await workspace(), actor = await starter()
      const late = new Proxy(pool, { get(target, property) {
        if (property === 'query') return async (text: string, values?: unknown[]) => {
          const result = await target.query(text, values)
          if (text.includes('INSERT INTO platform_audit_events')) await target.query("UPDATE platform_actors SET revoked_at=now(),revoked_by='test',revoke_reason='Revoked in flight' WHERE user_id=$1 AND revoked_at IS NULL", [actor])
          return result
        }
        const value = Reflect.get(target, property)
        return typeof value === 'function' ? value.bind(target) : value
      } })
      expect(await askAs(late, actor, path(tenant, 'start'), { request_id: randomUUID(), reason })).toEqual(refusal(403, 'shared_job_forbidden'))
      expect(await jobs()).toBe(0)
    })
  })

  describe('refusals leave the queue unchanged, and the state names the same code', () => {
    const retire = async (tenant: string) => insertDeletion(await insertCustomer(tenant))
    const set = (sql: string) => async (tenant: string) => { await pool.query(sql, [tenant]) }
    it.each<[string, (tenant: string) => unknown]>([
      ['shared_execution_unavailable', () => vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')],
      ['backup_unavailable', () => vi.stubEnv('LIWAN_BACKUP_SOCKET', '')],
      ['tenant_hosted_elsewhere', set("UPDATE tenants SET hosting_model='dedicated_managed' WHERE id=$1")],
      ['tenant_retiring', retire],
      ['tenant_retiring', set("UPDATE tenants SET status='deleting' WHERE id=$1")],
      ['tenant_operations_unavailable', set('UPDATE tenants SET operations_enabled=false WHERE id=$1')],
      ['workspace_not_ready', set('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1')],
    ])('409 %s', async (code, arrange) => {
      const tenant = await workspace()
      await arrange(tenant)
      expect(await start(await starter(), tenant)).toEqual(refusal(409, code))
      expect(await jobs()).toBe(0)
      expect(await state(tenant)).toEqual({ status: 200, data: { start: { allowed: false, reason: code, operation_id: null }, latest: null } })
    })

    it('409 workspace_not_ready for a workspace that was never provisioned, and 404 for an unknown one', async () => {
      const bare = randomUUID()
      await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Bare','saas','shared_managed',$2,true)", [bare, `t${bare.replaceAll('-', '')}`])
      expect(await start(await starter(), bare)).toEqual(refusal(409, 'workspace_not_ready'))
      expect(await start(await starter(), randomUUID())).toEqual(refusal(404, 'not_found'))
      expect(await state(randomUUID())).toEqual(refusal(404, 'not_found'))
      expect(await jobs()).toBe(0)
    })

    it('409 for another job of the workspace that waits for an operator, and for a backup in progress, naming each', async () => {
      const blocked = await workspace()
      const stuck = await stuckBackupJob(pool, blocked, vendorOperator)
      expect(await start(await starter(), blocked)).toEqual(refusal(409, 'shared_reconciliation_required'))
      expect((await state(blocked)).data).toMatchObject({ start: { allowed: false, reason: 'shared_reconciliation_required', operation_id: stuck }, latest: null })
      const { tenant, job } = await queued()
      expect(await start(await starter(), tenant)).toEqual(refusal(409, 'shared_backup_in_progress'))
      expect((await state(tenant)).data).toMatchObject({ start: { allowed: false, reason: 'shared_backup_in_progress', operation_id: job }, latest: { operation_id: job, state: 'queued' } })
      expect(await jobs()).toBe(2)
    })

    it.each<[string, ('failed' | 'verified')[], number[], number]>([
      ['three in the last hour, failed ones included', ['failed', 'verified', 'failed'], [0.1, 0.5, 0.9], 429],
      ['six in the last day, failed ones included', ['failed', 'failed', 'failed', 'verified', 'failed', 'failed'], [0.5, 2, 3, 10, 20, 23.5], 429],
      ['two in the last hour and five in the last day', ['failed', 'verified', 'failed', 'verified', 'failed'], [0.1, 0.5, 2, 3, 4], 202],
      ['six, one of them older than a day', ['failed', 'failed', 'failed', 'failed', 'failed', 'failed'], [2, 3, 4, 5, 6, 24.5], 202],
    ])('after %s', async (_name, states, hours, status) => {
      const tenant = await workspace()
      for (const [index, ended] of states.entries()) await asked(tenant, ended, hours[index]!)
      const before = await jobs()
      if (status === 429) expect((await state(tenant)).data).toMatchObject({ start: { allowed: false, reason: 'backup_rate_limited', operation_id: null } })
      const response = await start(await starter(), tenant)
      if (status === 429) expect(response).toEqual(refusal(429, 'backup_rate_limited'))
      else expect(response.status).toBe(202)
      expect(await jobs()).toBe(before + (status === 202 ? 1 : 0))
      // The bound is the workspace's own.
      expect((await start(await starter(), await workspace())).status).toBe(202)
    })

    it('answers a repeated request after the workspace reached its bound, without counting it', async () => {
      const { tenant, actor, job } = await queued()
      const request = (await row(job)).payload.requestId
      await tick()
      for (const hours of [0.1, 0.2]) await asked(tenant, 'failed', hours)
      expect(await start(actor, tenant)).toEqual(refusal(429, 'backup_rate_limited'))
      expect(await start(actor, tenant, request)).toEqual({ status: 200, data: { operation_id: job, state: 'verified', replay: true } })
      expect(await jobs()).toBe(3)
    })

    it('lets a suspended workspace be backed up', async () => {
      const tenant = await workspace(), customer = await insertCustomer(tenant)
      await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state,manual_suspension) VALUES($1,$2,$3,'suspended',true)", [randomUUID(), customer, tenant])
      const { job } = await queued(tenant)
      await tick()
      expect((await row(job)).state).toBe('verified')
    })
  })

  describe('the worker', () => {
    it('runs the queued backup over the backup socket and closes it as verified', async () => {
      const { tenant, actor, job } = await queued()
      const slug = (await pool.query('SELECT tenant_id FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenant])).rows[0].tenant_id
      expect(await tick()).toEqual(STARTED)
      const done = await row(job)
      expect(connections.map(connection => connection.lines)).toEqual([[{ effect: 'tenant_backup_effect' }, { schemaVersion: 1, tenantId: slug, requestId: done.payload.requestId }]])
      expect(done).toMatchObject({ state: 'verified', issuer: (await actorLabelFor(pool, actor, 'backups.start')), actor_uid: String(actor), lease_until: null, receipt: { operation: 'capture', status: 'verified', payloadDigest: done.payload_digest } })
      expect(await audited(job)).toEqual([
        { actor: (await actorLabelFor(pool, actor, 'backups.start', true)), action: 'workspace_backup.requested', reason: 'requested' }, { actor: 'shared-worker', action: 'workspace_backup.started', reason: 'started' },
        { actor: 'shared-worker', action: 'workspace_backup.finished', reason: 'captured' },
      ])
      expect((await sharedOperationDetail(pool, job))!.events.map((event: { stage: string }) => event.stage)).toEqual(['started', 'verified'])
      expect((await pool.query('SELECT 1 FROM shared_backups WHERE control_tenant_id=$1', [tenant])).rowCount).toBe(0)
      expect((await state(tenant)).data).toEqual({ start: { allowed: true, reason: null, operation_id: null },
        latest: { operation_id: job, state: 'verified', requested_at: done.created_at.toISOString(), captured_at: CAPTURED_AT, error_code: null, requested_by_user_id: actor } })
      expect(await tick()).toEqual({ state: 'idle' })
    })

    it('closes a backup whose grant was revoked in the queue, and the other workspaces go on', async () => {
      const refused = await queued(), kept = await queued()
      await revokePlatformActor(pool, { ...identityOf(refused.actor), capability: 'backups.start', by: 'test:operator', reason: 'Left the team' })
      expect(await tick()).toEqual({ state: 'contended', reason: 'shared_job_forbidden' })
      await failedWith(refused.job, 'shared_job_forbidden')
      expect(connections).toEqual([])
      expect(await tick()).toEqual(STARTED)
      expect((await row(kept.job)).state).toBe('verified')
      expect((await state(refused.tenant)).data).toMatchObject({ start: { allowed: true }, latest: { state: 'failed', error_code: 'shared_job_forbidden', captured_at: null } })
    })

    it.each([
      ['the binding changed', 'UPDATE shared_registry_bindings SET registry_revision=registry_revision+1 WHERE control_tenant_id=$1', 'tenant_binding_mismatch'],
      ['the binding was disabled', 'UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', 'tenant_unavailable'],
      ['the operations were switched off', 'UPDATE tenants SET operations_enabled=false WHERE id=$1', 'tenant_operations_unavailable'],
    ])('closes a queued backup when %s', async (_name, sql, code) => {
      const { tenant, job } = await queued()
      await pool.query(sql, [tenant])
      expect(await tick()).toEqual({ state: 'contended', reason: code })
      await failedWith(job, code)
      expect(connections).toEqual([])
      expect(await tick()).toEqual({ state: 'idle' })
    })

    it.each([
      ['with its grant', false, 'shared_reconciliation_required'], ['with its grant revoked', true, 'shared_job_forbidden'],
    ])('closes a queued backup %s behind a job of its workspace that needs an operator', async (_name, revoked, code) => {
      const { tenant, actor, job } = await queued()
      const stuck = await stuckBackupJob(pool, tenant, vendorOperator)
      if (revoked) await revokePlatformActor(pool, { ...identityOf(actor), capability: 'backups.start', by: 'test:operator', reason: 'Left the team' })
      expect(await tick()).toEqual({ state: 'contended', reason: code })
      await failedWith(job, code)
      expect((await row(stuck)).state).toBe('needs_intervention')
      expect(connections).toEqual([])
      expect((await state(tenant)).data).toMatchObject({ start: { allowed: false, reason: 'shared_reconciliation_required', operation_id: stuck }, latest: { state: 'failed', error_code: code } })
    })

    it('leaves a queued backup waiting behind a running job of its workspace, and runs it after', async () => {
      const { tenant, job } = await queued()
      const { id } = await enqueueSharedJob(pool, tenant, vendorOperator, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Running backup')
      await pool.query("UPDATE shared_jobs SET state='running',attempt_id=$2,fence=1,lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1", [id, randomUUID()])
      expect(await tick()).toEqual({ state: 'idle' })
      expect(await runSharedJob(pool, job, worker(), createCaptureSlot())).toEqual({ state: 'contended', reason: 'shared_job_running' })
      expect((await row(job)).state).toBe('queued')
      await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE id=$1", [id])
      expect(await tick()).toEqual(STARTED)
    })

    it.each(GATE_CODES)('ends as failed on the answer %s, which blocks no other job of the workspace', async code => {
      answer = [{ progress: true }, { error_code: code }, { exit: 1 }]
      const { tenant, job } = await queued()
      expect(await tick()).toEqual(STARTED)
      await failedWith(job, code)
      expect((await enqueueSharedJob(pool, tenant, vendorOperator, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'After a failed backup')).state).toBe('queued')
    })

    it.each<[string, unknown[], string]>([
      ['a code the control plane does not know', [{ error_code: 'could not reach /srv/liwan/db' }, { exit: 1 }], 'unrecognized_error'],
      ['no answer before the exit', [{ exit: 0 }], 'shared_effect_unverified'],
      ['a stream that ends without an exit', [{ result: { state: 'captured', capturedAt: CAPTURED_AT } }], 'shared_effect_unverified'],
      ['a result with more than it may say', [{ result: { state: 'captured', capturedAt: CAPTURED_AT, bucket: 'b' } }, { exit: 0 }], 'shared_protocol_invalid'],
      ['a permit nobody gives', [{ permit: 'capture' }, { exit: 0 }], 'shared_protocol_invalid'],
    ])('ends as failed on %s', async (_name, lines, code) => {
      answer = lines
      const { job } = await queued()
      await tick()
      await failedWith(job, code)
    })

    it('ends as failed when the worker has no backup socket or no such effect', async () => {
      const { job } = await queued()
      await tick(captureBy(undefined))
      await failedWith(job, 'backup_unavailable')
    })

    it('renews the lease to 120 seconds from now with every proof', async () => {
      const { job } = await queued()
      const left = async () => Number((await pool.query('SELECT extract(epoch FROM lease_until-clock_timestamp()) AS seconds FROM shared_jobs WHERE id=$1', [job])).rows[0].seconds)
      await tick(captureBy(async ({ assertOwned }) => {
        for (const remaining of [5, 40]) {
          await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()+$2::int*interval '1 second' WHERE id=$1", [job, remaining])
          expect(await left()).toBeLessThanOrEqual(remaining)
          await assertOwned()
          const renewed = await left()
          expect(renewed).toBeGreaterThan(110)
          expect(renewed).toBeLessThanOrEqual(120)
        }
        return { capturedAt: CAPTURED_AT }
      }))
      // A failed expectation above would have ended the backup as failed.
      expect((await row(job)).state).toBe('verified')
    })

    it('ends as failed when the lease is lost while it runs', async () => {
      const { job } = await queued()
      await tick(captureBy(async ({ assertOwned }) => {
        await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [job])
        await assertOwned()
        return { capturedAt: CAPTURED_AT }
      }))
      await failedWith(job, 'shared_lease_lost')
    })

    it('ends as failed when the grant is revoked while it runs, even with the copy already taken', async () => {
      const { actor, job } = await queued()
      await tick(captureBy(async () => {
        await revokePlatformActor(pool, { ...identityOf(actor), capability: 'backups.start', by: 'test:operator', reason: 'Left the team' })
        return { capturedAt: CAPTURED_AT }
      }))
      await failedWith(job, 'shared_job_forbidden')
    })

    it('is closed as failed by the lease sweep when its worker died, and never waits for an operator', async () => {
      const { tenant, actor, job } = await queued()
      await pool.query("UPDATE shared_jobs SET state='running',attempt_id=$2,fence=1,lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [job, randomUUID()])
      expect(await expireSharedLeases(pool)).toBe(1)
      await failedWith(job, 'lease_expired')
      expect((await audited(job)).map(event => event.action)).toContain('shared_job.lease_expired')
      await grantPlatformActor(pool, { ...identityOf(actor), capability: 'operations.manage', by: 'test:operator', reason: 'Recovery check' })
      await expect(requestSharedJobRecovery(pool, tenant, job, platformJobActor(await authorityFor(pool, actor, 'operations.manage')), reason)).rejects.toThrow('shared_job_not_recoverable')
      await expect(requestSharedJobAbandon(pool, tenant, job, platformJobActor(await authorityFor(pool, actor, 'operations.manage')), reason)).rejects.toThrow('shared_job_not_abandonable')
      expect((await start(actor, tenant)).status).toBe(202)
    })

    it.each<[string, (controller: AbortController) => void, string]>([
      ['a release takes the worker permit away', () => unlinkSync(permit), 'release_in_progress'],
      ['the worker stops', controller => controller.abort(), 'shared_worker_stopping'],
    ])('closes the stream and ends as failed when %s', async (_name, stop, code) => {
      answer = null
      const { job } = await queued()
      writeFileSync(permit, JSON.stringify({ commit: 'a'.repeat(40), state: 'committed', at: '2026-12-23T09:00:00Z' }))
      const controller = new AbortController()
      const admission = createReleaseAdmission({ LIWAN_LOCAL_WORKER_PERMIT: permit })
      admission.watch(controller.signal)
      const opened = new Promise<void>(resolve => { connected = resolve })
      try {
        const run = runSharedWorker({ pool, adapter: worker(controller.signal), signal: controller.signal, admission })
        await opened
        expect((await row(job)).state).toBe('running')
        stop(controller)
        await run
        await connections[0]!.closed
        await failedWith(job, code)
      } finally { controller.abort() }
    })
  })

  describe('beside the other jobs', () => {
    /** An adapter that also carries out a vendor's `backup` job, one after another. */
    function serial(): SharedFencedAdapter {
      const done = new Set<string>()
      let running = 0
      return { ...worker(),
        observe: async job => done.has(job.requestId) ? { state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true } : { state: 'absent' },
        applyFenced: async ({ job }) => { expect(++running).toBe(1); await new Promise(resolve => setTimeout(resolve, 5)); running--; done.add(job.requestId) },
      }
    }
    const vendorBackup = (tenant: string) => enqueueSharedJob(pool, tenant, vendorOperator, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Vendor backup')

    it('lets the worker go on with other workspaces and its maintenance, and holds no transaction or lock meanwhile', async () => {
      answer = null
      const { job } = await queued()
      const controller = new AbortController(), opened = new Promise<void>(resolve => { connected = resolve })
      const maintenance = vi.fn(async () => {})
      const run = runSharedWorker({ pool, adapter: serial(), signal: controller.signal, afterDispatch: maintenance, wait: () => new Promise(resolve => setTimeout(resolve, 10)) })
      try {
        await opened
        const others = [await vendorBackup(await workspace()), await vendorBackup(await workspace())]
        for (const { id } of others) await vi.waitFor(async () => expect((await row(id)).state).toBe('verified'))
        const passes = maintenance.mock.calls.length
        await vi.waitFor(() => expect(maintenance.mock.calls.length).toBeGreaterThan(passes + 3))
        expect((await row(job)).state).toBe('running')
        await vi.waitFor(async () => {
          const held = await pool.query(`SELECT (SELECT count(*)::int FROM pg_stat_activity WHERE datname=current_database() AND state LIKE 'idle in transaction%') AS transactions,
            (SELECT count(*)::int FROM pg_locks l JOIN pg_database d ON d.oid=l.database WHERE d.datname=current_database() AND l.locktype='advisory') AS locks`)
          expect(held.rows[0]).toEqual({ transactions: 0, locks: 0 })
        })
        connections[0]!.reply(CAPTURED)
        await vi.waitFor(async () => expect((await row(job)).state).toBe('verified'))
      } finally { controller.abort(); await run }
    })

    it('runs a backup and a restore of its own workspace beside it, as beside the scheduled capture', async () => {
      answer = null
      const { tenant, job } = await queued()
      const captures = createCaptureSlot(), opened = new Promise<void>(resolve => { connected = resolve })
      const adapter = serial()
      expect(await dispatchSharedOnce(pool, adapter, captures)).toEqual(STARTED)
      await opened
      const backup = await vendorBackup(tenant)
      expect(await dispatchSharedOnce(pool, adapter, captures)).toMatchObject({ state: 'verified' })
      // The restore reads a finished artifact into a new database: neither side touches what the other uses.
      const { tenant_id, database_name } = (await pool.query('SELECT tenant_id,database_name FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenant])).rows[0]
      const backupId = randomUUID()
      await pool.query(`INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by)
        VALUES($1,$2,$3,$4,$4,'{}',$5,$6,'/fixture','verified','fixture')`, [backupId, tenant, tenant_id, database_name, 'a'.repeat(64), 'b'.repeat(64)])
      const approvalId = await insertRestoreApproval(pool, { backupId, controlTenantId: tenant, targetDatabase: `liwan_scratch_${randomUUID().replaceAll('-', '')}`, actor: vendorOperator })
      const restore = await enqueueSharedJob(pool, tenant, vendorOperator, { schemaVersion: 1, operation: 'restore', requestId: randomUUID(), approvalId }, 'Restore beside a backup')
      expect(await dispatchSharedOnce(pool, adapter, captures)).toMatchObject({ state: 'verified' })
      expect([(await row(backup.id)).state, (await row(restore.id)).state, (await row(job)).state]).toEqual(['verified', 'verified', 'running'])
      connections[0]!.reply(CAPTURED)
      await captures.settled()
      expect((await row(job)).state).toBe('verified')
    })

    it('still allows one running job of any other kind for a workspace, beside its backup', async () => {
      const { tenant, job } = await queued()
      const running = (id: string) => pool.query("UPDATE shared_jobs SET state='running',attempt_id=$2,fence=1,lease_until=clock_timestamp()+interval '60 seconds' WHERE id=$1", [id, randomUUID()])
      const first = await vendorBackup(tenant), second = await vendorBackup(tenant)
      await running(job)
      await running(first.id)
      await expect(running(second.id)).rejects.toMatchObject({ code: '23505', constraint: 'shared_jobs_one_running' })
    })

    it('makes a deletion of its workspace wait for it, and one that began anyway stops it', async () => {
      const { tenant, job } = await queued()
      const customer = await insertCustomer(tenant)
      const waits = async () => {
        const { checks } = await transaction(pool, client => deletionPrechecks(client, { id: randomUUID(), customer_id: customer, due_marked_at: new Date() }, tenant))
        return checks.find(check => check.code === 'no_shared_job')!.ok === false
      }
      expect(await waits()).toBe(true)
      await tick(captureBy(async ({ assertOwned }) => {
        expect(await waits()).toBe(true)
        await insertDeletion(customer)
        await assertOwned()
        return { capturedAt: CAPTURED_AT }
      }))
      await failedWith(job, 'tenant_retiring')
      expect(await waits()).toBe(false)
    })

    it('has the stream of the gate closed by the next proof, within 15 seconds, when the deletion of its workspace begins', async () => {
      answer = null
      const { tenant, job } = await queued()
      const customer = await insertCustomer(tenant)
      const captures = createCaptureSlot(), opened = new Promise<void>(resolve => { connected = resolve })
      expect(await dispatchSharedOnce(pool, worker(), captures)).toEqual(STARTED)
      await opened
      await insertDeletion(customer)
      const began = Date.now()
      await connections[0]!.closed
      expect(Date.now() - began).toBeLessThan(17_000)
      await captures.settled()
      await failedWith(job, 'tenant_retiring')
    }, 30_000)

    it('runs one backup at a time over all workspaces and workers; the next one waits and does not hold up the queue', async () => {
      answer = null
      const first = await queued(), second = await queued()
      const captures = createCaptureSlot(), opened = new Promise<void>(resolve => { connected = resolve })
      expect(await dispatchSharedOnce(pool, serial(), captures)).toEqual(STARTED)
      await opened
      const later = await vendorBackup(await workspace())
      expect(await dispatchSharedOnce(pool, serial(), captures)).toMatchObject({ state: 'verified' })
      expect((await row(later.id)).state).toBe('verified')
      expect(await dispatchSharedOnce(pool, serial(), captures)).toEqual({ state: 'idle' })
      // Another worker has a place of its own; the running job is what refuses it.
      expect(await dispatchSharedOnce(pool, serial(), createCaptureSlot())).toEqual({ state: 'idle' })
      expect(await runSharedJob(pool, second.job, worker(), createCaptureSlot())).toEqual({ state: 'contended', reason: 'shared_job_running' })
      expect(await runSharedJob(pool, second.job, worker(), captures)).toEqual({ state: 'contended', reason: 'capture_running' })
      expect((await row(second.job)).state).toBe('queued')
      expect(connections).toHaveLength(1)
      connections[0]!.reply(CAPTURED)
      await captures.settled()
      answer = CAPTURED
      expect(await tick()).toEqual(STARTED)
      expect([(await row(first.job)).state, (await row(second.job)).state]).toEqual(['verified', 'verified'])
    })

    it('starts one of two backups two workers claim at once', async () => {
      const first = await queued(), second = await queued()
      const slots = [createCaptureSlot(), createCaptureSlot()]
      answer = null
      const results = await Promise.all([runSharedJob(pool, first.job, worker(), slots[0]), runSharedJob(pool, second.job, worker(), slots[1])])
      expect(results.map(result => (result as { reason?: string }).reason).sort()).toEqual(['capture_started', 'shared_job_running'])
      for (const slot of slots) slot.stop('shared_worker_stopping')
      await Promise.all(slots.map(slot => slot.settled()))
    })

    it('does not start a second backup after its worker died: the lease holds it first, then the refusal of the host', async () => {
      const { tenant, job } = await queued(), other = await queued()
      await pool.query("UPDATE shared_jobs SET state='running',attempt_id=$2,fence=1,lease_until=clock_timestamp()+interval '60 seconds' WHERE id=$1", [job, randomUUID()])
      expect(await tick()).toEqual({ state: 'idle' })
      expect(await start(await starter(), tenant)).toEqual(refusal(409, 'shared_backup_in_progress'))
      expect((await row(other.job)).state).toBe('queued')
      await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [job])
      expect(await tick()).toEqual(STARTED)
      await failedWith(job, 'lease_expired')
      expect((await row(other.job)).state).toBe('verified')
      // The dead worker's unit still runs on the host: the new request reaches the gate, which refuses it.
      answer = [{ error_code: 'backup_in_progress' }, { exit: 1 }]
      const again = await queued(tenant)
      expect(await tick()).toEqual(STARTED)
      await failedWith(again.job, 'backup_in_progress')
    })

    it('records a copy that was made once the database is back, instead of failing it', async () => {
      const { job } = await queued()
      let refused = 0, captured = false
      const captures = createCaptureSlot()
      const db = flaky(() => captured && ++refused <= 2)
      expect(await dispatchSharedOnce(db, captureBy(async ({ assertOwned }) => { await assertOwned(); captured = true; return { capturedAt: CAPTURED_AT } }), captures)).toEqual(STARTED)
      await captures.settled()
      expect(refused).toBe(3)
      expect(await row(job)).toMatchObject({ state: 'verified', journal: { captured_at: CAPTURED_AT } })
      expect((await audited(job)).map(event => event.action)).toEqual(['workspace_backup.requested', 'workspace_backup.started', 'workspace_backup.finished'])
    })

    it('survives a database that is away when a backup ends: nothing is thrown, and the lease sweep closes the job', async () => {
      const { job } = await queued(), next = await queued()
      let away = false
      const captures = createCaptureSlot()
      await dispatchSharedOnce(flaky(() => away), captureBy(async () => { away = true; throw new Error('workspace_held') }), captures)
      await expect(captures.settled()).resolves.toBeUndefined()
      expect((await row(job)).state).toBe('running')
      expect(captures.free()).toBe(true)
      await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [job])
      expect(await tick()).toEqual(STARTED)
      await failedWith(job, 'lease_expired')
      expect((await row(next.job)).state).toBe('verified')
    })
  })

  describe('authority', () => {
    it('refuses the platform actor every other operation, though it holds backups.start', async () => {
      const tenant = await workspace()
      const actor = platformJobActor(await authorityFor(pool, await starter(), 'backups.start'))
      const inside = (run: (client: PoolClient) => Promise<unknown>) => transaction(pool, run)
      const ask = (job: Record<string, unknown>) => enqueueSharedJob(pool, tenant, actor, { schemaVersion: 1, requestId: randomUUID(), ...job }, reason)
      for (const operation of ['provision', 'backup', 'capture']) await expect(ask({ operation }), operation).rejects.toThrow('shared_job_forbidden')
      await expect(ask({ operation: 'restore', approvalId: randomUUID() })).rejects.toThrow('shared_job_forbidden')
      await expect(inside(client => requireJobAuthority(client, tenant, actor))).rejects.toThrow('shared_job_forbidden')
      await expect(inside(client => requireJobRequestAuthority(client, tenant, actor))).rejects.toThrow('shared_job_forbidden')
      await expect(inside(client => requireOnboardingAuthority(client, actor))).rejects.toThrow('shared_onboarding_forbidden')
      await expect(approveOdooRestore(pool, {} as SharedRuntimeConfig, actor, tenant, { backup_id: randomUUID(), reason })).rejects.toThrow('shared_job_forbidden')
      expect(await jobs()).toBe(0)
    })

    it('never dispatches another operation that carries the platform actor', async () => {
      const { job } = await queued()
      const capture = await row(job)
      await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1", [job])
      const forged = { ...capture.payload, operation: 'backup' }
      await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason) VALUES($1,$2,$3,$4,$5,$6,$7,'Forged')",
        [randomUUID(), capture.control_tenant_id, businessKey(forged), forged, payloadDigest(forged), capture.issuer, capture.actor_uid])
      expect(await tick()).toEqual({ state: 'idle' })
    })

    it('refuses an on-demand backup to a vendor account and to the host operator', async () => {
      const tenant = await workspace()
      await expect(enqueueSharedJob(pool, tenant, vendorOperator, { schemaVersion: 1, operation: 'capture', requestId: randomUUID() }, reason)).rejects.toThrow('shared_job_forbidden')
      for (const actor of [vendorOperator, hostOperatorActor()]) await expect(transaction(pool, client => requireCaptureGrant(client, actor))).rejects.toThrow('shared_job_forbidden')
      expect(await jobs()).toBe(0)
    })

    it('leaves a backup a vendor account asked for as it was: observed, applied and verified', async () => {
      const tenant = await workspace()
      const { id } = await enqueueSharedJob(pool, tenant, vendorOperator, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Vendor backup')
      let applied = false
      const adapter: SharedFencedAdapter = {
        observe: async job => applied ? { state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true } : { state: 'absent' },
        applyFenced: async () => { applied = true },
      }
      expect(await dispatchSharedOnce(pool, adapter)).toMatchObject({ state: 'verified' })
      expect(await row(id)).toMatchObject({ state: 'verified', issuer: vendorOperator.issuer, receipt: { operation: 'backup' } })
      expect(connections).toEqual([])
    })
  })

  it('puts no host, database, tenant slug, socket or typed reason in an answer or an audit row', async () => {
    const { tenant, actor, job } = await queued()
    const { tenant_id, host, database_name } = (await pool.query('SELECT tenant_id,host,database_name FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenant])).rows[0]
    const request = (await row(job)).payload.requestId
    const answers = [await state(tenant), await start(actor, tenant)]
    answer = [{ error_code: `lost ${database_name} at ${host}` }, { exit: 1 }]
    await tick()
    answers.push(await state(tenant), await start(actor, tenant, request))
    expectNoMarker({ answers, audit: await audited(job), calls: await auditRows(pool, actor) }, [tenant_id, host, database_name, root, reason])
  })

  it('the state runs no statement that is not a plain read', async () => {
    const { tenant } = await queued()
    const probe = await probeReadOnly(WORKSPACE_BACKUP_ROUTES.find(route => route.name === 'workspaces.backup.state')!, pool, path(tenant, 'state'), {})
    expect(probe).toMatchObject({ violations: [], answer: { status: 200 } })
  })
})
