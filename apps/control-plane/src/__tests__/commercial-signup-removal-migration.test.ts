import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema 095: public sign-up removal', () => {
  const dbName = `liwan_control_scratch_signupgone${randomUUID().replace(/-/g, '').slice(0, 8)}`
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

  /** The database as release 94 left it: everything migrated, then the two sign-up tables and the handoff state put back, so 095 runs on that shape. */
  async function stateBefore095() {
    await migrate(pool)
    await pool.query('DELETE FROM schema_migrations WHERE version=95')
    await pool.query(`CREATE TABLE public_signups(id uuid PRIMARY KEY, email text NOT NULL, setup_draft jsonb);
      CREATE TABLE public_signup_deliveries(channel text NOT NULL, destination_key text NOT NULL, source_key text NOT NULL, issued_at timestamptz NOT NULL);
      ALTER TABLE admin_invitations DROP CONSTRAINT admin_invitations_delivery_status_check;
      ALTER TABLE admin_invitations ADD CONSTRAINT admin_invitations_delivery_status_check CHECK(delivery_status IN ('queued','sent','failed','local_capture','handoff'))`)
  }
  const tableExists = async (name: string) => (await pool.query('SELECT to_regclass($1) IS NOT NULL AS present', [name])).rows[0].present as boolean

  it('drops the sign-up challenge and delivery tables, keeps the trial claim, and turns handoff links into sent ones', async () => {
    await stateBefore095()
    const tenant = randomUUID(), customer = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','dedicated_managed',$2,true)", [tenant, `t-${tenant}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,'Co',$2,'a@acme.test')", [customer, tenant])
    await pool.query(`INSERT INTO public_signups(id,email,setup_draft) VALUES($1,'a@acme.test','{"city":"Riyadh"}')`, [randomUUID()])
    await pool.query("INSERT INTO public_signup_deliveries(channel,destination_key,source_key,issued_at) VALUES('sms','d','s',now())")
    await pool.query('INSERT INTO public_signup_trials(customer_id,email,mobile,requires_first_login) VALUES($1,$2,$3,true)', [customer, 'a@acme.test', '+966555000111'])
    await pool.query("INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,consumed_at,delivery_status) VALUES($1,$2,$3,'a@acme.test','h1',now() + interval '1 hour',now(),'handoff')", [randomUUID(), customer, tenant])
    await pool.query("INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,delivery_status) VALUES($1,$2,$3,'b@acme.test','h2',now() + interval '1 hour','queued')", [randomUUID(), customer, tenant])

    await migrate(pool)

    // 095 ran again on top of the later migrations; none of them is this test's business.
    expect((await pool.query('SELECT 1 FROM schema_migrations WHERE version=95')).rowCount).toBe(1)
    expect(await tableExists('public_signups')).toBe(false)
    expect(await tableExists('public_signup_deliveries')).toBe(false)
    expect((await pool.query('SELECT customer_id,email,mobile,requires_first_login FROM public_signup_trials')).rows).toEqual([
      { customer_id: customer, email: 'a@acme.test', mobile: '+966555000111', requires_first_login: true }])
    expect((await pool.query('SELECT token_hash,delivery_status,consumed_at IS NOT NULL AS consumed FROM admin_invitations ORDER BY token_hash')).rows).toEqual([
      { token_hash: 'h1', delivery_status: 'sent', consumed: true }, { token_hash: 'h2', delivery_status: 'queued', consumed: false }])
    await expect(pool.query("UPDATE admin_invitations SET delivery_status='handoff'")).rejects.toMatchObject({ code: '23514' })
    for (const status of ['queued', 'sent', 'failed', 'local_capture']) await pool.query('UPDATE admin_invitations SET delivery_status=$1 WHERE token_hash=$2', [status, 'h2'])
  })

  it('applies on a database that never held a sign-up row', async () => {
    await stateBefore095()
    await migrate(pool)
    expect(await tableExists('public_signups')).toBe(false)
    expect(await tableExists('public_signup_trials')).toBe(true)
  })
})
