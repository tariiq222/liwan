import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { migrateThrough, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
type Rules = { grace_days: number; auto_suspend: boolean; auto_renew_allowed: boolean }
const SEED: Rules = { grace_days: 7, auto_suspend: true, auto_renew_allowed: true }

suite('schema 099: one setting for unpaid accounts', () => {
  const dbName = `liwan_control_scratch_unpaid${randomUUID().replace(/-/g, '').slice(0, 8)}`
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

  /** A database that really stopped at 098, without the plans the earlier files seed: each case states its own. */
  async function stateAt098() {
    await migrateThrough(pool, 98)
    await pool.query('TRUNCATE plan_revisions CASCADE')
  }
  /** And no further: the subscriptions below hold only the plan they run. */
  const migrateTo099 = () => migrateThrough(pool, 99)
  async function customer() {
    const id = randomUUID(), tenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','dedicated_managed',$2,true)", [tenant, `t-${tenant}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Co',$2)", [id, tenant])
    return { id, tenant }
  }
  async function revision(rules: Partial<Rules> = {}, at: { published?: string; available?: boolean; only?: string } = {}) {
    const id = randomUUID(), plan = randomUUID(), r = { ...SEED, ...rules }
    await pool.query("INSERT INTO commercial_plans(id) VALUES($1)", [plan])
    await pool.query(`INSERT INTO plan_revisions(id,plan_id,version,name,audience,audience_customer_id,status,available,term_months,currency,prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,
        included_extra_branches,extra_branch_prices,policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,content_digest,validated_digest,published_at)
      VALUES($1,$2,1,'P','{}',$3,$4,$5,12,'SAR','[]','{}','[]','[]',0,'[]','6f1c3d8e-0000-4000-8000-000000000002',0,$6,$7,$8,'digest','digest',$9)`,
    [id, plan, at.only ?? null, at.published ? 'published' : 'draft', at.available ?? false, r.grace_days, r.auto_suspend, r.auto_renew_allowed, at.published ?? null])
    return id
  }
  async function subscriptionOn(plan: string, state = 'active') {
    const { id: owner, tenant } = await customer(), id = randomUUID(), applied = randomUUID()
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [id, owner, tenant])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [applied, id, JSON.stringify({ plan_revision_id: plan }), randomUUID()])
    await pool.query('UPDATE subscriptions SET state=$3,applied_revision_id=$2,revision=revision+1 WHERE id=$1', [id, applied, state])
  }
  const settings = async () => (await pool.query('SELECT grace_days,auto_suspend,auto_renew_allowed FROM billing_settings')).rows
  const columns = async (table: string) => (await pool.query("SELECT column_name FROM information_schema.columns WHERE table_name=$1 AND column_name IN ('grace_days','auto_suspend','auto_renew_allowed')", [table])).rowCount

  it('migrates an empty database to the values the plans were seeded with, and leaves them in one place', async () => {
    await migrate(pool, { allowEmptyDatabase: true })
    expect(await settings()).toEqual([SEED])
    expect([await columns('plan_revisions'), await columns('billing_settings')]).toEqual([0, 3])
  })

  it('takes the values of the newest published public plan, never a draft, an older one or one customer’s own', async () => {
    await stateAt098()
    const newest = { grace_days: 12, auto_suspend: false, auto_renew_allowed: false }
    await revision({ grace_days: 3 }, { published: '2026-10-01' })
    await subscriptionOn(await revision(newest, { published: '2026-11-01', available: true }))
    await revision({ grace_days: 30 }, { published: '2026-12-01', only: (await customer()).id })
    await revision({ grace_days: 40 })
    await migrateTo099()
    expect(await settings()).toEqual([newest])
    expect(await columns('plan_revisions')).toBe(0)
  })

  it('keeps the seeded values when no public plan was ever published', async () => {
    await stateAt098()
    await revision({ grace_days: 40 })
    await migrateTo099()
    expect(await settings()).toEqual([SEED])
  })

  it.each([
    ['a customer runs', async () => subscriptionOn(await revision({ auto_suspend: false }, { published: '2026-10-01' }))],
    ['is still on sale', async () => { await revision({ auto_renew_allowed: false }, { published: '2026-10-01', available: true }) }],
  ])('stops and changes nothing when a plan %s treats an unpaid account differently', async (_case, differing) => {
    await stateAt098()
    await revision({}, { published: '2026-11-01', available: true })
    await differing()
    await expect(migrateTo099()).rejects.toThrow('schema_099 stopped')
    expect([await columns('plan_revisions'), await columns('billing_settings')]).toEqual([3, 0])
  })

  it('follows the plan on sale, not a newer one already withdrawn', async () => {
    await stateAt098()
    await subscriptionOn(await revision({ grace_days: 12 }, { published: '2026-10-01', available: true }))
    await revision({ grace_days: 3 }, { published: '2026-11-01' })
    await migrateTo099()
    expect(await settings()).toEqual([{ ...SEED, grace_days: 12 }])
  })

  it('names the revision the values came from and the one that differs, not the other way round', async () => {
    await stateAt098()
    const followed = await revision({ grace_days: 12 }, { published: '2026-11-01', available: true })
    const differing = await revision({ grace_days: 3 }, { published: '2026-10-01', available: true })
    const refusal = await migrateTo099().then(() => '', (error: Error) => error.message)
    expect(refusal).toContain(`follow plan revision ${followed} (grace_days 12, auto_suspend t, auto_renew_allowed t)`)
    expect(refusal).toContain('section 4.5 of docs/operations/saas-commercial-runbook.md')
    expect(refusal).toContain(`differ: ${differing} (grace_days 3, auto_suspend t, auto_renew_allowed t)`)
    // Doing what it says lets the migration through.
    await pool.query('UPDATE plan_revisions SET available=false,edit_revision=edit_revision+1 WHERE id=$1', [differing])
    await migrateTo099()
    expect(await settings()).toEqual([{ ...SEED, grace_days: 12 }])
  })

  it('is not held by a plan that only a cancelled subscription ran', async () => {
    await stateAt098()
    await revision({}, { published: '2026-11-01', available: true })
    await subscriptionOn(await revision({ grace_days: 0 }, { published: '2026-10-01' }), 'cancelled')
    await migrateTo099()
    expect(await settings()).toEqual([SEED])
  })
})
