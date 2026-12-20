import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema 096: public sign-up removal', () => {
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

  /** The database as schema 95 left it: everything migrated, then the two sign-up tables and the handoff state put back, so 096 runs on that shape. */
  async function stateBefore096() {
    await migrate(pool)
    await pool.query('DELETE FROM schema_migrations WHERE version=96')
    await pool.query(`CREATE TABLE public_signups(id uuid PRIMARY KEY, email text NOT NULL, setup_draft jsonb);
      CREATE TABLE public_signup_deliveries(channel text NOT NULL, destination_key text NOT NULL, source_key text NOT NULL, issued_at timestamptz NOT NULL);
      ALTER TABLE admin_invitations DROP CONSTRAINT admin_invitations_delivery_status_check;
      ALTER TABLE admin_invitations ADD CONSTRAINT admin_invitations_delivery_status_check CHECK(delivery_status IN ('queued','sent','failed','local_capture','handoff'));
      ALTER TABLE workspace_slugs DROP CONSTRAINT workspace_slugs_state_check;
      ALTER TABLE workspace_slugs ADD CONSTRAINT workspace_slugs_state_check CHECK(state IN ('held','active','retired'))`)
  }
  /** One stored owner alert of the removed `signup` event, in the given outbox state. */
  const signupAlert = (key: string, status: 'pending' | 'done' | 'failed', payload: Record<string, unknown> = {}) =>
    pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,$2,'vendor',$3,$4::jsonb,$5)",
      [randomUUID(), VENDOR_ALERT_KIND, key, JSON.stringify({ event: 'signup', title: 'عميل جديد أكمل التسجيل', lines: ['العميل: Co'], todo: 'لا إجراء مطلوب.', link: null, ...payload }), status])
  const alertKeys = async () => (await pool.query("SELECT dedupe_key FROM commercial_outbox WHERE kind=$1 ORDER BY dedupe_key", [VENDOR_ALERT_KIND])).rows.map(r => r.dedupe_key as string)
  const tableExists = async (name: string) => (await pool.query('SELECT to_regclass($1) IS NOT NULL AS present', [name])).rows[0].present as boolean

  it('drops the sign-up challenge and delivery tables, keeps the trial claim, turns handoff links into sent ones and releases held workspace slugs', async () => {
    await stateBefore096()
    const tenant = randomUUID(), customer = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','dedicated_managed',$2,true)", [tenant, `t-${tenant}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,'Co',$2,'a@acme.test')", [customer, tenant])
    await pool.query(`INSERT INTO public_signups(id,email,setup_draft) VALUES($1,'a@acme.test','{"city":"Riyadh"}')`, [randomUUID()])
    await pool.query("INSERT INTO public_signup_deliveries(channel,destination_key,source_key,issued_at) VALUES('sms','d','s',now())")
    await pool.query('INSERT INTO public_signup_trials(customer_id,email,mobile,requires_first_login) VALUES($1,$2,$3,true)', [customer, 'a@acme.test', '+966555000111'])
    await pool.query("INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,consumed_at,delivery_status) VALUES($1,$2,$3,'a@acme.test','h1',now() + interval '1 hour',now(),'handoff')", [randomUUID(), customer, tenant])
    await pool.query("INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,delivery_status) VALUES($1,$2,$3,'b@acme.test','h2',now() + interval '1 hour','queued')", [randomUUID(), customer, tenant])
    await pool.query("INSERT INTO workspace_slugs(slug,customer_id,state) VALUES('held-co',$1,'held'),('live-co',$1,'active'),('gone-co',NULL,'retired')", [customer])

    await migrate(pool)

    // 096 ran again on top of the later migrations; none of them is this test's business.
    expect((await pool.query('SELECT 1 FROM schema_migrations WHERE version=96')).rowCount).toBe(1)
    expect(await tableExists('public_signups')).toBe(false)
    expect(await tableExists('public_signup_deliveries')).toBe(false)
    expect((await pool.query('SELECT customer_id,email,mobile,requires_first_login FROM public_signup_trials')).rows).toEqual([
      { customer_id: customer, email: 'a@acme.test', mobile: '+966555000111', requires_first_login: true }])
    expect((await pool.query('SELECT token_hash,delivery_status,consumed_at IS NOT NULL AS consumed FROM admin_invitations ORDER BY token_hash')).rows).toEqual([
      { token_hash: 'h1', delivery_status: 'sent', consumed: true }, { token_hash: 'h2', delivery_status: 'queued', consumed: false }])
    expect((await pool.query('SELECT slug,state FROM workspace_slugs ORDER BY slug')).rows).toEqual([
      { slug: 'gone-co', state: 'retired' }, { slug: 'live-co', state: 'active' }])
    await expect(pool.query("INSERT INTO workspace_slugs(slug,state) VALUES('again-co','held')")).rejects.toMatchObject({ code: '23514' })
    await expect(pool.query("UPDATE admin_invitations SET delivery_status='handoff'")).rejects.toMatchObject({ code: '23514' })
    for (const status of ['queued', 'sent', 'failed', 'local_capture']) await pool.query('UPDATE admin_invitations SET delivery_status=$1 WHERE token_hash=$2', [status, 'h2'])
  })

  it('deletes the stored owner alerts of the sign-up event in every state and leaves the other alerts', async () => {
    await stateBefore096()
    await signupAlert('signup:held', 'done', { held: true })
    await signupAlert('signup:pending', 'pending')
    await signupAlert('signup:failed', 'failed', { error: 'smtp down' })
    await signupAlert('signup:sent', 'done', { sent_email: true })
    await signupAlert('summary:signup:abc', 'pending', { summary: true, count: 7 })
    await signupAlert('payment:kept', 'pending', { event: 'payment_received', title: 'دفعة مستلمة' })
    expect(await alertKeys()).toHaveLength(6)

    await migrate(pool)

    expect(await alertKeys()).toEqual(['payment:kept'])
  })

  it('queues the bank-transfer alert and renders no empty message after the migration over sign-up alerts', async () => {
    await stateBefore096()
    await signupAlert('signup:held', 'done', { held: true })
    await signupAlert('signup:pending', 'pending')
    await signupAlert('signup:failed', 'failed', { error: 'smtp down' })
    await signupAlert('signup:nothing', 'pending', { title: undefined, lines: undefined, todo: undefined, subject: undefined })
    const customer = randomUUID(), subscription = randomUUID(), invoice = randomUUID()
    await pool.query("INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,'Transfer Co','Manager','a@acme.test')", [customer])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'active')", [subscription, customer])
    await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at)
      VALUES($1,$2,$3,'initial','issued','SAR',2,10000,1500,11500,'2026-12-01','2026-12-31',now(),now() + interval '7 days')`, [invoice, customer, subscription])
    await pool.query("INSERT INTO bank_transfer_claims(invoice_id,value_date,sender_reference) VALUES($1,'2026-12-18','REF-95')", [invoice])

    await migrate(pool)

    const mails: { subject: string; text: string }[] = [], texts: string[] = []
    await sendVendorAlerts(pool, { now: new Date(), env: { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }, consoleOrigin: 'https://admin.example.test', log: () => {},
      mail: { send: async (m: any) => { mails.push(m); return { accepted: true, provider_message_id: 'p' } } },
      telegram: { send: async (t: string) => { texts.push(t) } } } as never)
    const events = (await pool.query("SELECT payload->>'event' AS event FROM commercial_outbox WHERE kind=$1", [VENDOR_ALERT_KIND])).rows.map(r => r.event)
    expect(events).toEqual(['bank_transfer_claimed'])
    expect(mails).toHaveLength(1)
    expect(mails[0].text).toContain('Transfer Co'); expect(mails[0].text).toContain('REF-95')
    expect(texts).toHaveLength(1)
    for (const message of [...mails.map(m => m.subject), ...mails.map(m => m.text), ...texts]) expect(message.trim().length).toBeGreaterThan(10)
  })

  it('applies on a database that never held a sign-up row', async () => {
    await stateBefore096()
    await migrate(pool)
    expect(await tableExists('public_signups')).toBe(false)
    expect(await tableExists('public_signup_trials')).toBe(true)
  })
})
