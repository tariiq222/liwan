import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { commands } from '../admin-cli/index.js'
import type { Config } from '../config.js'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { transaction } from '../db.js'
import { declareWriter } from '../entitlements/source.js'
import { setVendorSuspension } from '../entitlements/operator-status.js'
import { grantPermanentEntitlement } from '../entitlements/manual.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import { client, setup, url } from './commercial-helpers.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'

const command = 'entitlement-reconfigure-retry'
const action = 'entitlement.manual_reconfigure_retry_requested'
const suite = url ? describe : describe.skip
suite('host manual reconfigure retry (private scratch PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  let runtimeUrl: string
  beforeAll(async () => {
    const { version } = await setup(pool)
    expect((await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Manual retry tests' })).status).toBe(201)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE)
  })
  afterAll(() => pool.end())
  const row = async (id: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [id])).rows[0]
  const audit = async (id: string) => (await pool.query('SELECT actor,action,subject,reason,metadata FROM audit_events WHERE subject=$1 AND action=$2', [id, action])).rows
  const snapshot = async (tenant: string) => JSON.stringify((await pool.query(`SELECT
    (SELECT jsonb_agg(to_jsonb(j) ORDER BY id) FROM shared_jobs j WHERE control_tenant_id=$1) AS jobs,
    (SELECT jsonb_agg(to_jsonb(r) ORDER BY id) FROM entitlement_releases r WHERE control_tenant_id=$1) AS releases,
    (SELECT to_jsonb(s) FROM entitlement_state s WHERE control_tenant_id=$1) AS state,
    (SELECT jsonb_agg(to_jsonb(e) ORDER BY id) FROM shared_job_events e WHERE job_id IN (SELECT id FROM shared_jobs WHERE control_tenant_id=$1)) AS events,
    (SELECT jsonb_agg(to_jsonb(a) ORDER BY id) FROM audit_events a WHERE subject IN (SELECT id::text FROM shared_jobs WHERE control_tenant_id=$1)) AS audits`, [tenant])).rows)
  const confirmation = (r: any) => `${r.control_tenant_id}/${r.id}/${r.attempt_id}/${r.fence}/${r.payload_digest}`
  const args = (r: any) => [r.control_tenant_id, r.id, '--confirm', confirmation(r), '--operator', 'alice', '--reason', 'retry the same manual delivery']
  const retry = async (r: any, extra: string[] = [], handle = pool) => {
    const lines: string[] = []
    await commands[command]!({ pool: handle, config: {} as Config, out: line => lines.push(line) }, [...args(r), ...extra])
    return lines
  }
  const seed = async () => {
    const tenant = await seedTenant(pool, 'manual')
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [tenant])
    await grantPermanentEntitlement(pool, { tenantId: tenant, apps: ['crm'], replaces: undefined, actor: 'cli:alice', reason: 'retry fixture', dryRun: false })
    const r = (await pool.query('SELECT id FROM shared_jobs WHERE control_tenant_id=$1', [tenant])).rows[0]
    const attempt = randomUUID()
    await pool.query(`UPDATE shared_jobs SET state='needs_intervention',attempt_id=$2,fence=1,lease_until=NULL,
      journal=jsonb_build_object('stage','needs_intervention','operation_id',payload#>>'{authority,operation_id}','error_code','effect_timeout','may_have_written',true)
      WHERE id=$1`, [r.id, attempt])
    return row(r.id)
  }
  const rewrite = async (r: any, change: (payload: any) => void) => {
    const payload = structuredClone(r.payload); change(payload)
    // Corruption and legacy shapes cannot pass the identity trigger in a normal session.
    await pool.query('ALTER TABLE shared_jobs DISABLE TRIGGER shared_job_identity')
    try {
      const { sharedReconfigureJobSchema } = await import('@liwan/commercial-contracts/shared')
      const { createHash } = await import('node:crypto')
      const parsed = sharedReconfigureJobSchema.safeParse(payload)
      const digest = createHash('sha256').update(JSON.stringify(parsed.success ? parsed.data : payload)).digest('hex')
      await pool.query('UPDATE shared_jobs SET payload=$2,payload_digest=$3 WHERE id=$1', [r.id, payload, digest])
    } finally { await pool.query('ALTER TABLE shared_jobs ENABLE TRIGGER shared_job_identity') }
    return row(r.id)
  }

  it('registers a dedicated host command', () => { expect(commands[command]).toBeTypeOf('function') })

  it('queues the same row and audits the named operator, preserving immutable identity, uncertainty, attempt, fence, journal and receipt', async () => {
    const r = await seed()
    expect(await retry(r)).toEqual([`retry queued: manual entitlement job ${r.id} for tenant ${r.control_tenant_id}`])
    expect(await row(r.id)).toEqual({ ...r, state: 'queued' })
    expect(await audit(r.id)).toEqual([{ actor: 'cli:alice', action, subject: r.id, reason: 'retry the same manual delivery', metadata: {
      tenant_id: r.control_tenant_id, payload_digest: r.payload_digest, attempt_id: r.attempt_id, fence: 1, operation_id: r.payload.authority.operation_id,
    } }])
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1', [r.control_tenant_id])).rows[0].n).toBe(1)
    expect(await retry(r)).toEqual([`already queued: manual entitlement job ${r.id} for tenant ${r.control_tenant_id}`])
    expect(await audit(r.id)).toHaveLength(1)
  })

  it('makes concurrent identical requests one queue transition and one audit', async () => {
    const r = await seed()
    const results = await Promise.all([retry(r), retry(r)])
    expect(results.flat().filter(line => line.startsWith('retry queued:'))).toHaveLength(1)
    expect(await audit(r.id)).toHaveLength(1)
  })

  it('dry-runs the same authority checks without touching any row or audit', async () => {
    const r = await seed(), before = await snapshot(r.control_tenant_id)
    expect(await retry(r, ['--dry-run'])).toEqual([`dry run: would retry manual entitlement job ${r.id} for tenant ${r.control_tenant_id}`])
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('requires named operator, reason and an exact tenant/job/attempt/fence/digest confirmation before connecting', async () => {
    const r = await seed()
    for (const bad of [args(r).filter((_, i) => i !== 4 && i !== 5), args(r).filter((_, i) => i !== 6 && i !== 7),
      [r.control_tenant_id, r.id, '--operator', 'alice', '--reason', 'requested'],
      args(r).map(v => v === confirmation(r) ? confirmation(r).replace(r.control_tenant_id, randomUUID()) : v)]) {
      await expect(commands[command]!({ pool: {} as Pool, config: {} as Config, out() {} }, bad)).rejects.toThrow()
    }
    expect(await audit(r.id)).toHaveLength(0)
  })

  it('rejects stale confirmation after the worker quarantines a later attempt, and changes nothing', async () => {
    const r = await seed()
    await pool.query('UPDATE shared_jobs SET attempt_id=$2,fence=fence+1 WHERE id=$1', [r.id, randomUUID()])
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r)).rejects.toThrow('manual_reconfigure_confirmation_stale')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('keeps tenants separate and rejects unknown or cross-tenant jobs', async () => {
    const r = await seed(), other = await seed()
    const before = await snapshot(other.control_tenant_id)
    await retry(r)
    expect(await snapshot(other.control_tenant_id)).toBe(before)
    const foreign = { ...other, control_tenant_id: r.control_tenant_id }
    await expect(retry(foreign)).rejects.toThrow('manual_reconfigure_job_not_found')
    await expect(retry({ ...r, id: randomUUID() })).rejects.toThrow('manual_reconfigure_job_not_found')
  })

  it.each(['running', 'verified', 'failed', 'queued'])('refuses %s jobs without a matching retry audit', async state => {
    const r = await seed()
    await pool.query('UPDATE shared_jobs SET state=$2 WHERE id=$1', [r.id, state])
    try {
      const before = await snapshot(r.control_tenant_id)
      await expect(retry(r)).rejects.toThrow('manual_reconfigure_not_quarantined')
      expect(await snapshot(r.control_tenant_id)).toBe(before)
    } finally {
      // This case only simulates a running worker; restore its original quarantine after the no-write assertion.
      if (state === 'running') await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE id=$1 AND state='running'", [r.id])
    }
  })

  it.each(['operations', 'status', 'hosting', 'binding', 'retired', 'maintenance', 'deletion'])('refuses an unavailable tenant (%s), even on a dry run', async change => {
    const r = await seed()
    if (change === 'operations') await pool.query('UPDATE tenants SET operations_enabled=false WHERE id=$1', [r.control_tenant_id])
    if (change === 'status') await pool.query("UPDATE tenants SET status='deleted' WHERE id=$1", [r.control_tenant_id])
    if (change === 'hosting') await pool.query("UPDATE tenants SET hosting_model='dedicated_managed' WHERE id=$1", [r.control_tenant_id])
    if (change === 'binding') await pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [r.control_tenant_id])
    if (change === 'retired') await pool.query('UPDATE shared_registry_bindings SET enabled=false,retired=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [r.control_tenant_id])
    if (change === 'maintenance') await pool.query("INSERT INTO workspace_maintenance(id,control_tenant_id,operator,reason) VALUES($1,$2,'cli:bob','maintenance fixture')", [randomUUID(), r.control_tenant_id])
    if (change === 'deletion') {
      const customer = randomUUID()
      await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Deleting retry fixture',$2)", [customer, r.control_tenant_id])
      await pool.query("INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by) VALUES($1,$2,'requested',now(),'t')", [randomUUID(), customer])
    }
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r, ['--dry-run'])).rejects.toThrow()
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('refuses revoked authority and a changed binding', async () => {
    for (const change of ['revoked', 'binding']) {
      const r = await seed()
      if (change === 'revoked') await pool.query('UPDATE entitlement_releases SET authorized=false WHERE id=$1', [r.payload.authority.order_id])
      else await pool.query('UPDATE shared_registry_bindings SET registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [r.control_tenant_id])
      const before = await snapshot(r.control_tenant_id)
      await expect(retry(r)).rejects.toThrow(change === 'revoked' ? 'order_not_released' : 'tenant_binding_mismatch')
      expect(await snapshot(r.control_tenant_id)).toBe(before)
    }
  })

  it.each(['restore', 'ai_push', 'trial_end', 'predecessors', 'branches', 'operation_id', 'origin'])('refuses a non-ordinary manual job (%s)', async kind => {
    let r = await seed()
    r = await rewrite(r, p => {
      if (kind === 'restore') { p.restore = true; p.restoreId = randomUUID() }
      if (kind === 'ai_push') p.authority.ai_push = true
      if (kind === 'trial_end') { p.authority.trial_ends_at = '2025-01-01T00:00:00Z'; p.authority.post_trial_digest = 'b'.repeat(64) }
      if (kind === 'predecessors') p.authority.recoverable_predecessors = []
      if (kind === 'branches') p.authority.branches.archive = [randomUUID()]
      if (kind === 'operation_id') p.authority.operation_id = randomUUID()
      if (kind === 'origin') p.origin = 'trial-end'
    })
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r)).rejects.toThrow('manual_reconfigure_unsupported_job')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('refuses a job whose journal does not prove its immutable receipt operation', async () => {
    const r = await seed()
    await pool.query("UPDATE shared_jobs SET journal=jsonb_set(journal,'{operation_id}',to_jsonb($2::text)) WHERE id=$1", [r.id, randomUUID()])
    await expect(retry(r)).rejects.toThrow('manual_reconfigure_receipt_unsafe')
    expect((await row(r.id)).state).toBe('needs_intervention')
  })

  it.each(['billing', 'billing_source'])('refuses a release from %s without changing the job', async source => {
    const r = await seed()
    // Release source and tenant source are immutable in normal sessions; an unexpected stored source fails closed.
    await pool.query('ALTER TABLE entitlement_releases DISABLE TRIGGER USER')
    try { await pool.query('UPDATE entitlement_releases SET source=$2 WHERE id=$1', [r.payload.authority.order_id, source]) }
    finally { await pool.query('ALTER TABLE entitlement_releases ENABLE TRIGGER USER') }
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r)).rejects.toThrow('manual_reconfigure_source_not_manual')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('refuses a payload digest that does not authenticate its stored job', async () => {
    const r = await seed()
    await pool.query('ALTER TABLE shared_jobs DISABLE TRIGGER shared_job_identity')
    try { await pool.query("UPDATE shared_jobs SET payload_digest=repeat('b',64) WHERE id=$1", [r.id]) }
    finally { await pool.query('ALTER TABLE shared_jobs ENABLE TRIGGER shared_job_identity') }
    const corrupt = await row(r.id), before = await snapshot(r.control_tenant_id)
    await expect(retry(corrupt)).rejects.toThrow('shared_job_identity_corrupt')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('refuses a stored payload whose tenant differs from its immutable row', async () => {
    let r = await seed()
    r = await rewrite(r, p => { p.controlTenantId = randomUUID() })
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r)).rejects.toThrow('shared_job_identity_corrupt')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('refuses a superseded target, stale coverage or another delivery waiting for the same tenant', async () => {
    for (const change of ['superseded', 'coverage', 'job']) {
      const r = await seed()
      if (change === 'superseded') await pool.query(`INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized)
        SELECT $2,control_tenant_id,source,$3,entitlement,true FROM entitlement_releases WHERE id=$1`, [r.payload.authority.order_id, randomUUID(), randomUUID()])
      if (change === 'coverage') {
        await transaction(pool, async c => { await declareWriter(c, 'manual'); await c.query('UPDATE entitlement_state SET coverage_revision=coverage_revision+1 WHERE control_tenant_id=$1', [r.control_tenant_id]) })
      }
      if (change === 'job') await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason)
        VALUES($1,$2,$3,'{}',repeat('a',64),'fixture',1,'other delivery')`, [randomUUID(), r.control_tenant_id, randomUUID()])
      const before = await snapshot(r.control_tenant_id)
      await expect(retry(r)).rejects.toThrow(change === 'job' ? 'shared_reconciliation_required' : 'stale_target')
      expect(await snapshot(r.control_tenant_id)).toBe(before)
    }
  })

  it('refuses missing, leased or conflicting receipt evidence without dropping uncertainty', async () => {
    for (const change of ['missing', 'lease', 'receipt', 'journal_conflict']) {
      const r = await seed()
      if (change === 'missing') await pool.query('UPDATE shared_jobs SET journal=NULL WHERE id=$1', [r.id])
      if (change === 'lease') await pool.query("UPDATE shared_jobs SET lease_until=now()+interval '1 hour' WHERE id=$1", [r.id])
      if (change === 'receipt') await pool.query("UPDATE shared_jobs SET receipt='{}' WHERE id=$1", [r.id])
      if (change === 'journal_conflict') await pool.query(`UPDATE shared_jobs SET journal=jsonb_set(journal,'{error_code}','"journal_conflict"') WHERE id=$1`, [r.id])
      const before = await snapshot(r.control_tenant_id)
      await expect(retry(r)).rejects.toThrow('manual_reconfigure_receipt_unsafe')
      expect(await snapshot(r.control_tenant_id)).toBe(before)
    }
  })

  it('refuses a vendor-suspended manual grant without implicitly resuming it', async () => {
    const r = await seed()
    await transaction(pool, async c => { await declareWriter(c, 'operator'); await setVendorSuspension(c, r.control_tenant_id, true) })
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r)).rejects.toThrow('tenant_not_active')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('refuses an absent applied predecessor when the immutable job expected one', async () => {
    let r = await seed()
    r = await rewrite(r, p => { p.authority.previous_revision_id = randomUUID() })
    const before = await snapshot(r.control_tenant_id)
    await expect(retry(r)).rejects.toThrow('stale_target')
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('does not steal a job held by another writer', async () => {
    const r = await seed(), held = await pool.connect()
    await held.query('BEGIN')
    await held.query('SELECT 1 FROM shared_jobs WHERE id=$1 FOR UPDATE', [r.id])
    const before = await snapshot(r.control_tenant_id)
    try { await expect(retry(r)).rejects.toThrow('tenant_busy') }
    finally { await held.query('ROLLBACK'); held.release() }
    expect(await snapshot(r.control_tenant_id)).toBe(before)
  })

  it('the ordinary worker verifies the requeued job using its original immutable receipt identity', async () => {
    let r = await seed()
    await retry(r)
    await expect(runSubscriptionReconfigure(pool, r.id, async () => { throw Error('effect_timeout') })).rejects.toThrow('effect_timeout')
    r = await row(r.id)
    expect(r).toMatchObject({ state: 'needs_intervention', journal: { may_have_written: true } })
    await retry(r)
    const seen: string[] = []
    await runSubscriptionReconfigure(pool, r.id, async ({ job, assertOwned }) => {
      await assertOwned(); seen.push(job.authority.operation_id)
      return { order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database,
        target_revision_id: job.authority.target_revision_id, observed_entitlement_digest: job.authority.entitlement.digest,
        observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 }
    })
    const done = await row(r.id)
    expect(seen).toEqual([r.payload.authority.operation_id])
    expect(done).toMatchObject({ state: 'verified', payload: r.payload, payload_digest: r.payload_digest, fence: '3' })
    expect(done.attempt_id).not.toBe(r.attempt_id)
    expect(done.receipt.order_id).toBe(r.payload.authority.order_id)
    await expect(retry(r)).rejects.toThrow('manual_reconfigure_confirmation_stale')
  })

  it('runs from the real host CLI with the runtime database role and cannot be requested through operation-retry', async () => {
    const r = await seed()
    const rejected = await runAdminCli(['operation-retry', r.id, '--operator', 'alice', '--reason', 'same manual job'], { databaseUrl: runtimeUrl, installationId: 'retry-test' })
    expect(rejected.code).toBe(1)
    const result = await runAdminCli([command, ...args(r)], { databaseUrl: runtimeUrl, installationId: 'retry-test' })
    expect(result.stderr).toBe(''); expect(result.code).toBe(0)
    expect(await audit(r.id)).toHaveLength(1)
    const help = await runAdminCli(['unknown-command'], { databaseUrl: runtimeUrl, installationId: 'retry-test' })
    expect(help.code).toBe(1); expect(help.stderr).toContain(command)
  }, 30_000)
})
