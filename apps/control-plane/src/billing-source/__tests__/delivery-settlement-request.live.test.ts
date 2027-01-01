import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { runAdminCli } from '../../__tests__/helpers/admin-cli.js'
import { RUNTIME_ROLE, roleUrl } from '../../__tests__/helpers/control-roles.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { createRelease } from '../../commercial/catalog-releases.js'
import { transaction } from '../../db.js'
import { switchSource } from '../../entitlements/source.js'
import { revokePlatformActor } from '../../platform/actors.js'
import { identityOf } from '../../platform/__tests__/helpers.js'
import { askAs, grantedActor } from '../../platform/read/__tests__/workspace-fixtures.js'
import { processJobRecoveries } from '../../shared/job-recovery.js'
import type { SharedFencedAdapter } from '../../shared/job-worker.js'
import type { ObserveRunner } from '../../shared/subscription-reconcile.js'
import { deliveryWorkspaces, inbox, type Workspace } from './delivery-workspace.js'
import { endAttemptsEarlier, observationOf } from './settlement-support.js'
import { NO_PRODUCTS } from './support.js'

const reason = 'Read the stopped delivery on the host'

describe.skipIf(!url)('the recovery request for a stopped delivery (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url })
  const { workspace, close } = deliveryWorkspaces(pool)
  /** The CLI and the worker run as the service's own role. */
  let runtimeUrl = '', runtime: Pool
  beforeAll(async () => {
    const { version } = await setup(pool)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
    runtime = new Pool({ connectionString: runtimeUrl })
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'settlement request tests' }, NO_PRODUCTS)
  })
  beforeEach(async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    // The worker takes the oldest requests first: one that another test left pending would be served instead.
    await pool.query("UPDATE shared_job_recoveries SET state='failed',error='left by another test',completed_at=now() WHERE state='pending'")
  })
  afterEach(() => { vi.unstubAllEnvs() })
  afterAll(async () => { await runtime?.end(); await close() })

  async function stopped({ landed = true, settled = true } = {}) {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    await expect(w.run(async () => { throw new Error('effect_timeout') })).rejects.toThrow('effect_timeout')
    if (!landed) Object.assign(w.odoo, w.before)
    const job = (await w.jobs()).at(-1)!.id
    if (settled) await endAttemptsEarlier(pool, job)
    return { ...w, job }
  }
  const retry = (id: string, ...rest: string[]) => runAdminCli(['operation-retry', id, '--reason', reason, '--operator', 'alice', ...rest], { databaseUrl: runtimeUrl, installationId: 'settlement-test' })
  const request = async (job: string) => (await pool.query('SELECT issuer,actor_uid::int AS uid,state,error FROM shared_job_recoveries WHERE job_id=$1', [job])).rows[0]
  const audits = async (job: string) => (await pool.query("SELECT action,actor,reason FROM audit_events WHERE subject=$1 AND action LIKE 'shared_job.recovery_%' ORDER BY created_at,action", [job])).rows
  const jobRow = async (job: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [job])).rows[0]
  const never = async () => { throw new Error('a settlement never runs an effect') }
  /** The worker's pass, whose only use of the host is the observation. */
  const work = (observeSubscription?: ObserveRunner) => {
    const subscriptionRunner = vi.fn(never)
    const adapter: SharedFencedAdapter = { observe: never, applyFenced: never, subscriptionRunner, observeSubscription }
    return processJobRecoveries(runtime, adapter).finally(() => { expect(subscriptionRunner).not.toHaveBeenCalled() })
  }
  const working = (w: Workspace) => work(async () => observationOf(w))

  it('is asked for from the host once: a dry run stores nothing and a repeat adds nothing', async () => {
    const { job } = await stopped()
    expect(await retry(job, '--dry-run')).toMatchObject({ code: 0, stdout: `dry run: would request recovery of shared job ${job}\n` })
    expect(await request(job)).toBeUndefined()
    expect(await audits(job)).toEqual([])
    expect(await retry(job)).toMatchObject({ code: 0, stderr: '', stdout: `retry queued: recovery of shared job ${job} requested\n` })
    expect(await retry(job)).toMatchObject({ code: 0, stdout: `already requested: recovery of shared job ${job}\n` })
    expect(await request(job)).toEqual({ issuer: 'operator', uid: 0, state: 'pending', error: null })
    expect(await audits(job)).toEqual([{ action: 'shared_job.recovery_requested', actor: 'cli:alice', reason }])
    expect((await jobRow(job)).state).toBe('needs_intervention')
  }, 60_000)

  it('names the reason on the host when the delivery cannot be settled now, with nothing stored', async () => {
    const { job } = await stopped({ settled: false })
    const result = await retry(job)
    expect(result.code).toBe(1)
    expect(result.stderr).toContain('shared_effect_may_still_run')
    expect(await request(job)).toBeUndefined()
    expect(await audits(job)).toEqual([])
  }, 30_000)

  it('is refused for a delivery of another source, an AI push and a clean-up, with nothing stored', async () => {
    const manual = await stopped(), pushed = await stopped(), cleaned = await stopped()
    await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1", [manual.job])
    await transaction(pool, client => switchSource(client, { tenantId: manual.tenantId, to: 'manual', actor: 'tester', reason: 'settlement request test' }))
    await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE id=$1", [manual.job])
    const push = (await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,journal)
      SELECT gen_random_uuid(),control_tenant_id,gen_random_uuid()::text,jsonb_set(payload,'{authority,ai_push}','true'),payload_digest,issuer,actor_uid,reason,state,journal FROM shared_jobs WHERE id=$1 RETURNING id`, [pushed.job])).rows[0].id as string
    await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1", [pushed.job])
    for (const job of [manual.job, push]) {
      const result = await retry(job)
      expect(result.code).toBe(1)
      expect(result.stderr).toContain('shared_job_not_recoverable')
      expect(await request(job)).toBeUndefined()
    }
    const cleanUp = await retry(cleaned.job, '--clean-up', '--confirm', cleaned.job)
    expect(cleanUp.code).toBe(1)
    expect(cleanUp.stderr).toContain("Recovery does not support the 'reconfigure' operation")
    expect(await request(cleaned.job)).toBeUndefined()
  }, 60_000)

  const recover = (actor: number, job: string) => askAs(pool, actor, `/v1/platform/operations/${job}/recover`, { reason })

  it('is asked for by a Liwan user with operations.manage only, and a refusal keeps the one code of the route', async () => {
    const { job } = await stopped(), early = await stopped({ settled: false })
    expect(await recover(await grantedActor(pool, 'workspaces.suspend'), job)).toMatchObject({ status: 403 })
    expect(await request(job)).toBeUndefined()
    const actor = await grantedActor(pool, 'operations.manage')
    expect(await recover(actor, early.job)).toEqual({ status: 409, data: { code: 'shared_job_not_recoverable', message: 'shared_job_not_recoverable' } })
    expect(await recover(actor, job)).toEqual({ status: 202, data: { operation_id: job, state: 'pending', replay: false } })
  })

  it('ends as failed with the job untouched when the grant was revoked before the worker ran it', async () => {
    const w = await stopped(), actor = await grantedActor(pool, 'operations.manage')
    expect(await recover(actor, w.job)).toMatchObject({ status: 202 })
    await revokePlatformActor(pool, { ...identityOf(actor), capability: 'operations.manage', by: 'test:operator', reason: 'Settlement request test' })
    const before = await jobRow(w.job), observe = vi.fn(async () => observationOf(w))
    await work(observe)
    expect(observe).not.toHaveBeenCalled()
    expect(await request(w.job)).toMatchObject({ state: 'failed', error: 'shared_job_forbidden' })
    expect(await jobRow(w.job)).toEqual(before)
  })

  it.each([[true, 'verified', 'verified'], [false, 'not_applied', 'failed']] as const)('is carried out by the worker with one outcome, landed=%s', async (landed, outcome, state) => {
    const w = await stopped({ landed }), actor = await grantedActor(pool, 'operations.manage')
    await recover(actor, w.job)
    expect(await working(w)).toBe(1)
    expect(await request(w.job)).toMatchObject({ state: outcome, error: null })
    expect((await jobRow(w.job)).state).toBe(state)
    expect((await audits(w.job)).map(({ action, reason: why }) => [action, why])).toEqual([
      ['shared_job.recovery_requested', reason], ['shared_job.recovery_completed', outcome], ['shared_job.recovery_observed', reason]])
    expect(await working(w)).toBe(0)
  })

  it('stores what settled nothing, and can be asked for again', async () => {
    const w = await stopped(), actor = await grantedActor(pool, 'operations.manage')
    await recover(actor, w.job)
    await work(async () => ({ ...observationOf(w), commercial_digest: 'f'.repeat(64) }))
    expect(await request(w.job)).toMatchObject({ state: 'still_needs_intervention', error: null })
    expect(await recover(actor, w.job)).toMatchObject({ status: 202, data: { replay: false } })
    await work(async () => { throw new Error('runtime_writer_present') })
    expect(await request(w.job)).toMatchObject({ state: 'failed', error: 'runtime_writer_present' })
    expect((await jobRow(w.job)).state).toBe('needs_intervention')
  })

  it.each([['08006', 'a lost connection'], ['40P01', 'a deadlock'], ['40001', 'a serialization failure']])('stays pending with nothing written after %s (%s), and the next pass settles it', async code => {
    const w = await stopped(), actor = await grantedActor(pool, 'operations.manage')
    await recover(actor, w.job)
    const before = await jobRow(w.job)
    await pool.query(`CREATE FUNCTION settlement_test_fault() RETURNS trigger AS $$ BEGIN
      IF NEW.action='shared_job.recovery_observed' THEN RAISE EXCEPTION 'simulated conflict' USING ERRCODE='${code}'; END IF; RETURN NEW; END $$ LANGUAGE plpgsql`)
    await pool.query('CREATE TRIGGER settlement_test_fault BEFORE INSERT ON audit_events FOR EACH ROW EXECUTE FUNCTION settlement_test_fault()')
    try { await expect(working(w)).rejects.toThrow('simulated conflict') } finally { await pool.query('DROP TRIGGER settlement_test_fault ON audit_events; DROP FUNCTION settlement_test_fault()') }
    expect(await request(w.job)).toMatchObject({ state: 'pending' })
    expect(await jobRow(w.job)).toEqual(before)
    await working(w)
    expect(await request(w.job)).toMatchObject({ state: 'verified' })
  })
})
