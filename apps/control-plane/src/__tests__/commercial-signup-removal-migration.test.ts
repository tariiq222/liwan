import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'
import { claimOutbox, completeOutbox } from '../commercial/outbox.js'
import { onSubscriptionActivated, sendInvitationOutbox } from '../commercial/invitations.js'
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

  /** An earlier sign-up customer (or a vendor-created one) with a workspace, its administrator and a subscription; `activated` gives the subscription an applied revision. */
  async function founder(o: { signup?: boolean; activated?: boolean; adminLogin?: string | null; tenantStatus?: string; retiredBinding?: boolean; subscriptionState?: string } = {}) {
    const tenant = randomUUID(), customer = randomUUID(), subscription = randomUUID(), adminLogin = o.adminLogin === undefined ? 'a@acme.test' : o.adminLogin
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','dedicated_managed',$2,true)", [tenant, `t-${tenant}`])
    if (o.tenantStatus) await pool.query('UPDATE tenants SET status=$2 WHERE id=$1', [tenant, o.tenantStatus])
    if (o.retiredBinding) await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision,retired) VALUES($1,$2,$3,$4,$4,false,1,true)', [tenant, `r${tenant.slice(0, 8)}`, `r${tenant.slice(0, 8)}.test`, `liwan_scratch_${tenant.slice(0, 8)}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Co', tenant, adminLogin])
    if (o.signup ?? true) await pool.query('INSERT INTO public_signup_trials(customer_id,email,mobile,requires_first_login) VALUES($1,$2,$3,true)', [customer, `${customer}@acme.test`, `+9665${customer.replace(/\D/g, '').padEnd(8, '0').slice(0, 8)}`])
    const revision = randomUUID(), c = await pool.connect()
    try {
      await c.query('BEGIN')
      await c.query('INSERT INTO subscriptions(id,customer_id,tenant_id,applied_revision_id,state) VALUES($1,$2,$3,$4,$5)', [subscription, customer, tenant, o.activated === false ? null : revision, o.subscriptionState ?? 'pending'])
      await c.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [revision, subscription, '{}', randomUUID()])
      await c.query('COMMIT')
    } catch (e) { await c.query('ROLLBACK'); throw e } finally { c.release() }
    return { tenant, customer, subscription, adminLogin }
  }
  const handoff = (f: { tenant: string; customer: string; adminLogin: string | null }, hash: string, consumed: boolean, revoked = false) =>
    pool.query(`INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,consumed_at,revoked_at,delivery_status)
      VALUES($1,$2,$3,$4,$5,now() + interval '1 hour',CASE WHEN $6 THEN now() END,CASE WHEN $7 THEN now() END,'handoff')`, [randomUUID(), f.customer, f.tenant, f.adminLogin, hash, consumed, revoked])
  /** An emailed (non-handoff) invitation row of the founder's workspace. */
  const emailed = (f: { tenant: string; customer: string; adminLogin: string | null }, hash: string, o: { revoked?: boolean; expired?: boolean; consumed?: boolean } = {}) =>
    pool.query(`INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,revoked_at,consumed_at,delivery_status)
      VALUES($1,$2,$3,$4,$5,now() + CASE WHEN $6 THEN interval '-1 hour' ELSE interval '1 hour' END,CASE WHEN $7 THEN now() END,CASE WHEN $8 THEN now() END,'sent')`, [randomUUID(), f.customer, f.tenant, f.adminLogin, hash, o.expired ?? false, o.revoked ?? false, o.consumed ?? false])
  const invitations = async () => (await pool.query('SELECT token_hash,delivery_status FROM admin_invitations ORDER BY token_hash')).rows
  const issueRows = async () => (await pool.query("SELECT aggregate_id,dedupe_key,payload,status,attempts FROM commercial_outbox WHERE kind='invitation.issue' ORDER BY aggregate_id")).rows

  it('drops the sign-up challenge and delivery tables, keeps the trial claim, turns accepted handoff links into sent ones and releases held workspace slugs', async () => {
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

    expect((await pool.query('SELECT max(version)::int AS version FROM schema_migrations')).rows[0].version).toBe(96)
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

  it('deletes an unaccepted handoff link of an activated sign-up customer and queues its first-activation invitation email', async () => {
    await stateBefore096()
    const f = await founder()
    await handoff(f, 'open', false)

    await migrate(pool)

    expect(await invitations()).toEqual([])
    expect(await issueRows()).toEqual([{ aggregate_id: f.subscription, dedupe_key: 'first-activation', payload: { subscription_id: f.subscription }, status: 'pending', attempts: 0 }])
  })

  it('keeps an accepted handoff link as sent and queues no invitation for its customer', async () => {
    await stateBefore096()
    const f = await founder()
    await handoff(f, 'used', true)

    await migrate(pool)

    expect(await invitations()).toEqual([{ token_hash: 'used', delivery_status: 'sent' }])
    expect(await issueRows()).toEqual([])
  })

  it('queues one invitation for an activated sign-up customer without any invitation and none for a customer without an administrator login', async () => {
    await stateBefore096()
    const bare = await founder(), noLogin = await founder({ adminLogin: null })

    await migrate(pool)

    expect((await issueRows()).map(r => r.aggregate_id)).toEqual([bare.subscription])
    expect(noLogin.subscription).not.toBe(bare.subscription)
  })

  it('re-arms a finished first-activation row as one pending row and leaves a pending one as it is', async () => {
    await stateBefore096()
    const done = await founder(), failed = await founder(), pending = await founder()
    for (const [f, status] of [[done, 'done'], [failed, 'failed'], [pending, 'pending']] as const)
      await pool.query(`INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,attempts,processed_at,next_attempt_at)
        VALUES($1,'invitation.issue',$2,'first-activation',$3::jsonb,$4,3,CASE WHEN $4<>'pending' THEN now() END,now() + interval '1 day')`,
        [randomUUID(), f.subscription, JSON.stringify({ subscription_id: f.subscription, ...(status === 'failed' ? { error: 'not_ready' } : {}) }), status])

    await migrate(pool)

    const rows = await pool.query(`SELECT aggregate_id,status,attempts,payload,processed_at IS NULL AS open,next_attempt_at <= now() AS due FROM commercial_outbox WHERE kind='invitation.issue'`)
    const row = (f: { subscription: string }) => rows.rows.filter(r => r.aggregate_id === f.subscription)
    expect(rows.rowCount).toBe(3)
    for (const f of [done, failed]) expect(row(f)).toEqual([{ aggregate_id: f.subscription, status: 'pending', attempts: 0, payload: { subscription_id: f.subscription }, open: true, due: true }])
    expect(row(pending)).toEqual([{ aggregate_id: pending.subscription, status: 'pending', attempts: 3, payload: { subscription_id: pending.subscription }, open: true, due: false }])
  })

  it('deletes an unaccepted handoff link of a subscription that is not activated yet and queues nothing', async () => {
    await stateBefore096()
    const f = await founder({ activated: false })
    await handoff(f, 'open', false)

    await migrate(pool)

    expect(await invitations()).toEqual([])
    expect(await issueRows()).toEqual([])
  })

  it('leaves a customer that did not sign up untouched and queues nothing for an activated one that already has an invitation', async () => {
    await stateBefore096()
    const team = await founder({ signup: false }), invited = await founder()
    await pool.query("INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,delivery_status) VALUES($1,$2,$3,$4,'mailed',now() + interval '1 hour','sent')", [randomUUID(), invited.customer, invited.tenant, invited.adminLogin])

    await migrate(pool)

    expect(await invitations()).toEqual([{ token_hash: 'mailed', delivery_status: 'sent' }])
    expect(await issueRows()).toEqual([])
    expect(team.subscription).not.toBe(invited.subscription)
  })

  it('queues no invitation for a deleting, a deleted or a retired workspace but does for a suspended one', async () => {
    await stateBefore096()
    const deleting = await founder({ tenantStatus: 'deleting' }), deleted = await founder({ tenantStatus: 'deleted' }), retired = await founder({ retiredBinding: true }), live = await founder({ subscriptionState: 'suspended' })

    await migrate(pool)

    expect((await issueRows()).map(r => r.aggregate_id)).toEqual([live.subscription])
    expect([deleting, deleted, retired]).toHaveLength(3)
  })

  it('deletes the dead emailed rows next to an unaccepted handoff link so the new invitation is not blocked', async () => {
    await stateBefore096()
    const f = await founder()
    await emailed(f, 'revoked', { revoked: true }); await emailed(f, 'expired', { expired: true, revoked: true }); await handoff(f, 'open', false)

    await migrate(pool)

    expect(await invitations()).toEqual([])
    expect((await issueRows()).map(r => r.aggregate_id)).toEqual([f.subscription])
  })

  it('keeps a live emailed invitation, drops the handoff link next to it and queues nothing', async () => {
    await stateBefore096()
    const f = await founder()
    await emailed(f, 'live'); await emailed(f, 'revoked', { revoked: true }); await handoff(f, 'open', false, true)

    await migrate(pool)

    expect(await invitations()).toEqual([{ token_hash: 'live', delivery_status: 'sent' }, { token_hash: 'revoked', delivery_status: 'sent' }])
    expect(await issueRows()).toEqual([])
  })

  it('does not touch the expired emailed row of a workspace that never held a handoff link', async () => {
    await stateBefore096()
    const f = await founder()
    await emailed(f, 'expired', { expired: true })

    await migrate(pool)

    expect(await invitations()).toEqual([{ token_hash: 'expired', delivery_status: 'sent' }])
    expect(await issueRows()).toEqual([])
  })

  it('lets the worker path issue and queue the email for a back-filled customer', async () => {
    await stateBefore096()
    const f = await founder()
    await emailed(f, 'revoked', { revoked: true }); await handoff(f, 'open', false)

    await migrate(pool)

    const rows = await claimOutbox(pool, ['invitation.issue'], 20)
    expect(rows).toHaveLength(1)
    const id = await onSubscriptionActivated(pool, (rows[0].payload as { subscription_id: string }).subscription_id)
    const invitation = (await pool.query('SELECT id,delivery_status,consumed_at,revoked_at,expires_at > now() AS live FROM admin_invitations WHERE tenant_id=$1', [f.tenant])).rows
    expect(invitation).toEqual([{ id, delivery_status: 'queued', consumed_at: null, revoked_at: null, live: true }])
    await completeOutbox(pool, rows[0].id)
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE kind='invitation.issue'")).rows).toEqual([{ status: 'done' }])
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE kind='invitation.send' AND aggregate_id=$1", [id])).rows).toEqual([{ status: 'pending' }])
  })

  it('queues nothing for a workspace whose manager accepted an invitation before the login was changed', async () => {
    await stateBefore096()
    const f = await founder()
    await emailed(f, 'old-accepted', { consumed: true })
    await pool.query("UPDATE customers SET admin_login='new@acme.test' WHERE id=$1", [f.customer])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'invitation.issue',$2,'first-activation',$3::jsonb,'done')",
      [randomUUID(), f.subscription, JSON.stringify({ subscription_id: f.subscription })])

    await migrate(pool)

    expect(await issueRows()).toEqual([{ aggregate_id: f.subscription, dedupe_key: 'first-activation', payload: { subscription_id: f.subscription }, status: 'done', attempts: 0 }])
  })

  it('keeps the dead rows of a workspace with an accepted invitation and drops only its unaccepted handoff link', async () => {
    await stateBefore096()
    const f = await founder()
    await emailed(f, 'accepted', { consumed: true }); await emailed(f, 'revoked', { revoked: true }); await handoff(f, 'open', false)

    await migrate(pool)

    expect(await invitations()).toEqual([{ token_hash: 'accepted', delivery_status: 'sent' }, { token_hash: 'revoked', delivery_status: 'sent' }])
    expect(await issueRows()).toEqual([])
  })

  it('closes a pending send of a deleted invitation as done without mailing anything', async () => {
    await stateBefore096()
    const f = await founder(), dead = randomUUID()
    await pool.query("INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,revoked_at,delivery_status) VALUES($1,$2,$3,$4,'dead',now() + interval '1 hour',now(),'queued')", [dead, f.customer, f.tenant, f.adminLogin])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,'invitation.send',$2,$2,$3::jsonb)", [randomUUID(), dead, JSON.stringify({ invitation_id: dead, token: 'secret-token-secret-token' })])
    await handoff(f, 'open', false)

    await migrate(pool)

    expect(await invitations()).toEqual([])
    const calls: unknown[] = []
    const mail = { async send(m: unknown) { calls.push(m); return { accepted: true, provider_message_id: 'p' } } }
    expect(await sendInvitationOutbox(pool, { mail: mail as never, returnOrigin: async () => 'https://app.liwan.test' })).toEqual({ sent: 0, failed: 0 })
    expect(calls).toEqual([])
    expect((await pool.query("SELECT status,payload ? 'token' AS has_token FROM commercial_outbox WHERE kind='invitation.send'")).rows).toEqual([{ status: 'done', has_token: false }])
  })

  it('really inserts the retired binding the deletion test relies on', async () => {
    await stateBefore096()
    const f = await founder({ retiredBinding: true })
    expect((await pool.query('SELECT retired,enabled FROM shared_registry_bindings WHERE control_tenant_id=$1', [f.tenant])).rows).toEqual([{ retired: true, enabled: false }])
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
