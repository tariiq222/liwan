import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { loadMigrations, migrate } from '../db.js'
import { syncTenantStatus } from '../commercial/suspension.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema 098: one way to stop an account', () => {
  const dbName = `liwan_control_scratch_endings${randomUUID().replace(/-/g, '').slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })
  beforeEach(async () => { await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public') })

  /** A database that really stopped at 097: every earlier file applied as it is, nothing put back by hand. */
  async function stateAt097() {
    await pool.query('CREATE TABLE schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
    const client = await pool.connect()
    try {
      for (const [version, body] of await loadMigrations()) {
        if (version > 97) continue
        await client.query('BEGIN')
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
        await client.query(body)
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
        await client.query('COMMIT')
      }
    } finally { client.release() }
  }
  async function seed(set: string, pushed: { status: string; reason: string | null }) {
    const tenant = randomUUID(), customer = randomUUID(), id = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.end.test`, `liwan_scratch_${slug.slice(1)}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Co',$2)", [customer, tenant])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [id, customer, tenant])
    await pool.query(`UPDATE subscriptions SET ${set},revision=revision+1 WHERE id=$1`, [id])
    await pool.query('UPDATE subscriptions SET tenant_status_pushed=$2,tenant_suspension_reason_pushed=$3 WHERE id=$1', [id, pushed.status, pushed.reason])
    return { id, customer, tenant }
  }
  const row = async (id: string) => (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [id])).rows[0]
  const active = { status: 'active', reason: null }

  it('migrates an empty database', async () => {
    await migrate(pool, { allowEmptyDatabase: true })
    expect((await pool.query("SELECT 1 FROM information_schema.columns WHERE table_name='subscriptions' AND column_name='suspended_from'")).rowCount).toBe(0)
    expect((await pool.query("SELECT 1 FROM pg_indexes WHERE indexname='subscriptions_tenant_status_pending' AND indexdef LIKE '%cancelled%'")).rowCount).toBe(1)
  })

  it('gives a vendor-suspended account its own state back, keeps it stopped, and leaves every other account as it was', async () => {
    await stateAt097()
    const vendor = { status: 'suspended', reason: 'vendor' }
    const plain = await seed("grace_ends_at=now()", active)
    const trial = await seed("state='trialing',trial_ends_at=now() + interval '5 days'", active)
    const unpaid = await seed("state='suspended'", { status: 'suspended', reason: 'non_payment' })
    const heldTrial = await seed("state='suspended',manual_suspension=true,suspended_from='trialing',trial_ends_at=now() + interval '5 days'", vendor)
    const heldLate = await seed("state='suspended',manual_suspension=true,suspended_from='past_due'", vendor)
    const before = new Map(await Promise.all([plain, trial, unpaid, heldTrial, heldLate].map(async s => [s.id, await row(s.id)] as const)))

    await migrate(pool)

    for (const [s, state] of [[heldTrial, 'trialing'], [heldLate, 'past_due']] as const) {
      const was = before.get(s.id)
      expect(await row(s.id)).toMatchObject({ state, manual_suspension: true, revision: was.revision + 1, left_service_at: was.left_service_at, tenant_status_pending_since: null })
    }
    for (const s of [plain, trial, unpaid]) {
      const { suspended_from: _gone, ...was } = before.get(s.id)
      expect(await row(s.id)).toEqual(was)
    }
    expect(await syncTenantStatus(pool, { runner: async () => ({}) })).toEqual({ pushed: [], failed: [] })
  })

  it('stops an account that was already cancelled, and one the refund or the cancellation was still dropping to the free base', async () => {
    await stateAt097()
    const cancelled = await seed("state='cancelled'", active)
    const dropping = await seed("cancel_requested_at=now(),cancel_requested_by='customer'", active)
    const trialEnd = await seed('grace_ends_at=NULL,trial_ended_at=now()', active)
    const settled = await seed('grace_ends_at=now()', active)
    const lock = async (s: { id: string }, cause: string, state: string) => {
      const revision = randomUUID()
      await pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,'{}',$3)", [revision, s.id, randomUUID()])
      await pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,armed_at,trial_ended_at,cause,state) VALUES($1,$2,'2026-10-01',now(),now(),$3,$4)`, [s.id, revision, cause, state])
    }
    await lock(dropping, 'cancelled', 'pending'); await lock(trialEnd, 'trial_end', 'pending'); await lock(settled, 'refund', 'done')

    await migrate(pool)

    expect((await row(cancelled.id)).tenant_status_pending_since).toBeInstanceOf(Date)
    expect(await row(dropping.id)).toMatchObject({ state: 'cancelled', cancel_requested_at: null, cancel_requested_by: null, auto_renew_enabled: false })
    expect((await row(dropping.id)).left_service_at).toBeInstanceOf(Date)
    expect((await row(trialEnd.id)).state).toBe('active')
    expect((await row(settled.id)).state).toBe('active')
    expect((await pool.query('SELECT cause,state FROM free_base_locks ORDER BY cause')).rows).toEqual([
      { cause: 'cancelled', state: 'superseded' }, { cause: 'refund', state: 'done' }, { cause: 'trial_end', state: 'pending' }])
    const pushes: unknown[] = []
    await syncTenantStatus(pool, { runner: async input => { pushes.push(input) } })
    expect(pushes).toHaveLength(2)
    for (const s of [cancelled, dropping]) expect(pushes).toContainEqual({ tenant_id: s.tenant, status: 'suspended', suspension_reason: 'non_payment' })
  })
})
