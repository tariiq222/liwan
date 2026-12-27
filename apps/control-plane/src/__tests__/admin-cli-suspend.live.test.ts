import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate, transaction } from '../db.js'
import { declareWriter, type TenantSource } from '../entitlements/source.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { runAdminCli } from './helpers/admin-cli.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
let runtimeUrl = ''
const runCli = (args: string[]) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'cli-suspend-test' })

const suite = url ? describe : describe.skip
suite('admin CLI suspend and resume (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool); runtimeUrl = await roleUrl(url!, RUNTIME_ROLE) })
  beforeEach(async () => { await pool.query('TRUNCATE customers, entitlement_state CASCADE') })
  afterAll(async () => { await pool.end() })

  async function tenantWith(state: string | null, hosting = 'shared_managed') {
    const tenantId = randomUUID(), customer = randomUUID(), id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Cli suspend','saas',$3,$2,true)", [tenantId, `cli-suspend-${tenantId}`, hosting])
    await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [customer, 'Cli suspend customer', tenantId])
    if (state) await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,$4)', [id, customer, tenantId, state])
    return { tenantId, customer, id }
  }
  const row = async (id: string) => (await pool.query('SELECT state,manual_suspension,revision FROM subscriptions WHERE id=$1', [id])).rows[0]
  const audits = async (subscription: string, action: string) => (await pool.query('SELECT actor,reason,metadata FROM audit_events WHERE subject=$1 AND action=$2', [subscription, action])).rows
  const totalAudits = async () => (await pool.query('SELECT count(*)::int AS count FROM audit_events')).rows[0].count as number

  it('suspends an active subscription, audits it once as the named operator, and is a no-op the second time', async () => {
    const t = await tenantWith('active')
    const first = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
    expect(first.stderr).toBe(''); expect(first.code).toBe(0)
    expect(first.stdout).toBe(`suspended tenant ${t.tenantId} subscription ${t.id}\n`)
    expect(await row(t.id)).toMatchObject({ state: 'suspended', manual_suspension: true })
    const written = await audits(t.id, 'subscription.suspended')
    expect(written).toHaveLength(1)
    expect(written[0]).toMatchObject({ actor: 'cli:alice', reason: 'vendor_decision', metadata: { operator_reason: 'abuse report' } })

    const revision = (await row(t.id)).revision
    const again = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
    expect(again.code).toBe(0); expect(again.stdout).toBe(`already suspended: tenant ${t.tenantId} subscription ${t.id}\n`)
    expect((await row(t.id)).revision).toBe(revision)
    expect(await audits(t.id, 'subscription.suspended')).toHaveLength(1)
  }, 60_000)

  it('refuses a command with no --operator, with no host-user default, and writes nothing', async () => {
    const t = await tenantWith('active')
    const before = await totalAudits()
    for (const command of ['suspend', 'resume']) {
      const result = await runCli([command, t.tenantId, '--reason', 'abuse report'])
      expect(result.code).toBe(1); expect(result.stderr).toBe('--operator <name> required\n'); expect(result.stdout).toBe('')
    }
    expect(await row(t.id)).toMatchObject({ state: 'active', manual_suspension: false })
    expect(await totalAudits()).toBe(before)
  }, 60_000)

  it('resumes a suspended subscription and a second resume is a no-op', async () => {
    const t = await tenantWith('active')
    await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
    const resumed = await runCli(['resume', t.tenantId, '--reason', 'cleared', '--operator', 'bob'])
    expect(resumed.stderr).toBe(''); expect(resumed.code).toBe(0)
    expect(resumed.stdout).toBe(`resumed tenant ${t.tenantId} subscription ${t.id}\n`)
    expect(await row(t.id)).toMatchObject({ state: 'active', manual_suspension: false })
    const written = await audits(t.id, 'subscription.resumed')
    expect(written).toHaveLength(1)
    expect(written[0]).toMatchObject({ actor: 'cli:bob', metadata: { operator_reason: 'cleared' } })

    const again = await runCli(['resume', t.tenantId, '--reason', 'cleared', '--operator', 'bob'])
    expect(again.code).toBe(0); expect(again.stdout).toBe(`not suspended: tenant ${t.tenantId} subscription ${t.id} (now active)\n`)
    expect(await audits(t.id, 'subscription.resumed')).toHaveLength(1)
  }, 60_000)

  it('fails on an unknown tenant and writes nothing', async () => {
    const t = await tenantWith('active')
    const before = await totalAudits()
    for (const command of ['suspend', 'resume']) {
      const result = await runCli([command, randomUUID(), '--reason', 'abuse report', '--operator', 'alice'])
      expect(result.code).toBe(1); expect(result.stderr).toBe('tenant not found\n'); expect(result.stdout).toBe('')
    }
    expect((await runCli(['suspend', 'not-a-uuid', '--reason', 'abuse report', '--operator', 'alice'])).stderr).toBe('UUID required\n')
    expect(await row(t.id)).toMatchObject({ state: 'active', manual_suspension: false })
    expect(await totalAudits()).toBe(before)
  }, 60_000)

  it('fails for a tenant without a subscription', async () => {
    const t = await tenantWith(null)
    const before = await totalAudits()
    for (const command of ['suspend', 'resume']) {
      const result = await runCli([command, t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      expect(result.code).toBe(1); expect(result.stderr).toBe('tenant has no subscription; suspension is not available for it\n')
    }
    expect(await totalAudits()).toBe(before)
  }, 60_000)

  it('refuses a subscription that cannot be suspended', async () => {
    const t = await tenantWith('cancelled')
    const result = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
    expect(result.code).toBe(1); expect(result.stderr).toBe('subscription is cancelled; it cannot be suspended\n')
    expect(await row(t.id)).toMatchObject({ state: 'cancelled' })
  }, 60_000)

  it('refuses a tenant whose workspace is being deleted', async () => {
    const t = await tenantWith('active')
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
      VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), t.customer, 'a'.repeat(64)])
    const result = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
    expect(result.code).toBe(1); expect(result.stderr).toBe('tenant_retiring\n')
    expect(await row(t.id)).toMatchObject({ state: 'active' })
  }, 60_000)

  it.each(['dedicated_managed', 'customer_hosted'])('refuses a %s tenant, whatever its state, on a real run and a dry run, and writes nothing', async hosting => {
    const running = await tenantWith('active', hosting), stopped = await tenantWith('suspended', hosting)
    const before = await totalAudits()
    for (const [command, t] of [['suspend', running], ['resume', stopped], ['suspend', stopped], ['resume', running]] as const) {
      for (const rest of [[], ['--dry-run']]) {
        const result = await runCli([command, t.tenantId, '--reason', 'abuse report', '--operator', 'alice', ...rest])
        expect(result.code).toBe(1); expect(result.stderr).toBe('tenant_hosted_elsewhere\n'); expect(result.stdout).toBe('')
      }
    }
    expect(await row(running.id)).toMatchObject({ state: 'active', manual_suspension: false, revision: 0 })
    expect(await row(stopped.id)).toMatchObject({ state: 'suspended', revision: 0 })
    expect(await totalAudits()).toBe(before)
  }, 120_000)

  it('--dry-run reads and validates but writes nothing', async () => {
    const t = await tenantWith('active')
    const before = await totalAudits()
    const dry = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice', '--dry-run'])
    expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: would suspend tenant ${t.tenantId} subscription ${t.id} (now active)\n`)
    expect(await row(t.id)).toMatchObject({ state: 'active', manual_suspension: false, revision: 0 })
    await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
    const afterSuspend = await totalAudits()
    const dryResume = await runCli(['resume', t.tenantId, '--reason', 'cleared', '--operator', 'alice', '--dry-run'])
    expect(dryResume.code).toBe(0); expect(dryResume.stdout).toBe(`dry run: would resume tenant ${t.tenantId} subscription ${t.id}\n`)
    expect(await row(t.id)).toMatchObject({ state: 'suspended', manual_suspension: true })
    expect(afterSuspend).toBe(before + 1)
    expect(await totalAudits()).toBe(afterSuspend)
    const badDry = await runCli(['suspend', randomUUID(), '--reason', 'abuse report', '--operator', 'alice', '--dry-run'])
    expect(badDry.code).toBe(1); expect(badDry.stderr).toBe('tenant not found\n')
  }, 120_000)

  it('requires a trimmed reason of 3-1000 characters and refuses a reserved operator', async () => {
    const t = await tenantWith('active')
    const before = await totalAudits()
    for (const args of [[], ['--reason', 'no'], ['--reason', '   ab   '], ['--reason', 'x'.repeat(1001)]]) {
      const result = await runCli(['suspend', t.tenantId, ...args])
      expect(result.code).toBe(1); expect(result.stderr).toBe('reason of 3-1000 characters required\n')
    }
    const reserved = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'operator'])
    expect(reserved.code).toBe(1); expect(reserved.stderr).toMatch(/reserved/)
    expect(await row(t.id)).toMatchObject({ state: 'active' })
    expect(await totalAudits()).toBe(before)
  }, 120_000)

  describe.each(['billing_source', 'manual'] as const)('a tenant fed by %s, which has no subscription to suspend', source => {
    /** A tenant whose source wrote its state row; the customer row makes a deletion request possible. */
    async function sourceTenant(feeder: TenantSource, state: { status: 'active' | 'suspended' | 'ended'; reason?: 'non_payment' | 'vendor' } = { status: 'active' }) {
      const t = await tenantWith(null)
      await transaction(pool, async client => {
        await declareWriter(client, feeder)
        await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [t.tenantId, feeder])
        if (state.status !== 'active') await client.query("UPDATE entitlement_state SET status=$2,suspension_reason=$3,ended_at=CASE WHEN $2='ended' THEN now() END WHERE control_tenant_id=$1", [t.tenantId, state.status, state.reason ?? null])
      })
      return t
    }
    const status = async (tenant: string) => (await pool.query('SELECT status,suspension_reason,status_pending_since FROM entitlement_state WHERE control_tenant_id=$1', [tenant])).rows[0]
    const tenantAudits = async (tenant: string) => (await pool.query('SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1 ORDER BY created_at', [tenant])).rows

    it('suspends in the entitlement status, audits once as the operator, and is a no-op the second time', async () => {
      const t = await sourceTenant(source)
      const first = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      expect(first.stderr).toBe(''); expect(first.code).toBe(0)
      expect(first.stdout).toBe(`suspended tenant ${t.tenantId}\n`)
      expect(await status(t.tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'vendor' })
      expect((await status(t.tenantId)).status_pending_since).not.toBeNull()
      expect(await tenantAudits(t.tenantId)).toEqual([{ actor: 'cli:alice', action: 'tenant.vendor_suspended', reason: 'abuse report', metadata: { source } }])
      const again = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      expect(again.code).toBe(0); expect(again.stdout).toBe(`already suspended: tenant ${t.tenantId}\n`)
      expect(await tenantAudits(t.tenantId)).toHaveLength(1)
    }, 60_000)

    it('resumes the vendor suspension, audits once, and a second resume is a no-op', async () => {
      const t = await sourceTenant(source, { status: 'suspended', reason: 'vendor' })
      const resumed = await runCli(['resume', t.tenantId, '--reason', 'cleared', '--operator', 'bob'])
      expect(resumed.stderr).toBe(''); expect(resumed.code).toBe(0)
      expect(resumed.stdout).toBe(`resumed tenant ${t.tenantId}\n`)
      expect(await status(t.tenantId)).toMatchObject({ status: 'active', suspension_reason: null })
      expect(await tenantAudits(t.tenantId)).toEqual([{ actor: 'cli:bob', action: 'tenant.vendor_resumed', reason: 'cleared', metadata: { source } }])
      const again = await runCli(['resume', t.tenantId, '--reason', 'cleared', '--operator', 'bob'])
      expect(again.code).toBe(0); expect(again.stdout).toBe(`not suspended: tenant ${t.tenantId} (now active)\n`)
      expect(await tenantAudits(t.tenantId)).toHaveLength(1)
    }, 60_000)

    it('refuses an ended tenant and leaves a non-payment suspension to its source', async () => {
      const ended = await sourceTenant(source, { status: 'ended' })
      const paying = await sourceTenant(source, { status: 'suspended', reason: 'non_payment' })
      const before = await totalAudits()
      for (const [command, message] of [['suspend', 'cannot be suspended'], ['resume', 'cannot be resumed']]) {
        const result = await runCli([command!, ended.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
        expect(result.code).toBe(1); expect(result.stderr).toBe(`tenant is ended; it ${message}\n`)
      }
      const suspend = await runCli(['suspend', paying.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      expect(suspend.code).toBe(1); expect(suspend.stderr).toBe('tenant is suspended for non_payment; a vendor suspension applies to an active tenant\n')
      const resume = await runCli(['resume', paying.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      expect(resume.code).toBe(0); expect(resume.stdout).toBe(`not suspended by the vendor: tenant ${paying.tenantId} (now suspended for non_payment)\n`)
      expect(await status(ended.tenantId)).toMatchObject({ status: 'ended' })
      expect(await status(paying.tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
      expect(await totalAudits()).toBe(before)
    }, 120_000)

    it('--dry-run reads and validates but writes nothing', async () => {
      const t = await sourceTenant(source)
      const before = await totalAudits()
      const dry = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice', '--dry-run'])
      expect(dry.code).toBe(0); expect(dry.stdout).toBe(`dry run: would suspend tenant ${t.tenantId} (source ${source}, now active)\n`)
      expect(await status(t.tenantId)).toMatchObject({ status: 'active' })
      await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      const dryResume = await runCli(['resume', t.tenantId, '--reason', 'cleared', '--operator', 'alice', '--dry-run'])
      expect(dryResume.code).toBe(0); expect(dryResume.stdout).toBe(`dry run: would resume tenant ${t.tenantId} (source ${source})\n`)
      expect(await status(t.tenantId)).toMatchObject({ status: 'suspended', suspension_reason: 'vendor' })
      expect(await totalAudits()).toBe(before + 1)
    }, 120_000)

    it('refuses a tenant whose workspace is being deleted', async () => {
      const t = await sourceTenant(source)
      await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
        VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), t.customer, 'a'.repeat(64)])
      const result = await runCli(['suspend', t.tenantId, '--reason', 'abuse report', '--operator', 'alice'])
      expect(result.code).toBe(1); expect(result.stderr).toBe('tenant_retiring\n')
      expect(await status(t.tenantId)).toMatchObject({ status: 'active' })
    }, 60_000)
  })
})
