import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { Pool } from 'pg'
import { loadMigrations, migrate } from '../db.js'
import { sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'
import { claimOutbox, completeOutbox } from '../commercial/outbox.js'
import { onSubscriptionActivated, sendInvitationOutbox } from '../commercial/invitations.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { resumeSubscription } from '../commercial/suspension.js'
import { url } from './commercial-helpers.js'
import { DETACH_RESERVED_ONBOARDING } from './helpers/onboarding-detach.js'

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

  /** The database as schema 95 left it: everything migrated, then the sign-up tables, the claim column and the handoff state put back, so 096 runs on that shape. */
  async function stateBefore096() {
    await migrate(pool)
    await pool.query('DELETE FROM schema_migrations WHERE version=96')
    await pool.query(`CREATE TABLE public_signups(id uuid PRIMARY KEY, email text NOT NULL, setup_draft jsonb);
      CREATE TABLE public_signup_trials(customer_id uuid PRIMARY KEY REFERENCES customers(id) DEFERRABLE INITIALLY DEFERRED, email text NOT NULL UNIQUE, mobile text NOT NULL UNIQUE,
        company_domain text UNIQUE, terms_version text, terms_accepted_at timestamptz, terms_accepted_ip inet,
        requires_first_login boolean NOT NULL DEFAULT false, first_admin_user_id integer CHECK(first_admin_user_id > 1));
      ALTER TABLE shared_onboardings ADD COLUMN admin_mobile text CHECK(admin_mobile ~ '^\\+[1-9][0-9]{7,14}$');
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

  it('drops the sign-up challenge, delivery and trial-claim tables, turns accepted handoff links into sent ones and releases held workspace slugs', async () => {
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

    expect((await pool.query('SELECT max(version)::int AS version FROM schema_migrations')).rows[0].version).toBe(await newestVersion())
    expect(await tableExists('public_signups')).toBe(false)
    expect(await tableExists('public_signup_deliveries')).toBe(false)
    expect(await tableExists('public_signup_trials')).toBe(false)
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
    expect(await tableExists('public_signup_trials')).toBe(false)
  })

  /** A sign-up customer whose trial still waits for the administrator's first sign-in (no end date), delivered or not, on a plan of `trialDays`. */
  async function waiting(o: { delivered: boolean; trialDays?: number; claim?: boolean; trialEndsAt?: string | null; state?: string; suspendedFrom?: string }) {
    const tenant = randomUUID(), customer = randomUUID(), subscription = randomUUID(), plan = randomUUID(), planRevision = randomUUID(), revision = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,'T','saas','dedicated_managed',$2,true,true,true)", [tenant, `t-${tenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Co', tenant, 'a@acme.test'])
    if (o.claim ?? true) await pool.query('INSERT INTO public_signup_trials(customer_id,email,mobile,requires_first_login) VALUES($1,$2,$3,true)', [customer, `${customer}@acme.test`, `+9665${customer.replace(/\D/g, '').padEnd(8, '0').slice(0, 8)}`])
    await pool.query('INSERT INTO commercial_plans(id) VALUES($1)', [plan])
    await pool.query(`INSERT INTO plan_revisions(id,plan_id,version,name,audience,term_months,currency,prices,platform_limits,included_bundle_revision_ids,optional_bundle_revision_ids,included_extra_branches,extra_branch_prices,policy_revision_id,trial_days,grace_days,auto_suspend,auto_renew_allowed,content_digest)
      VALUES($1,$2,1,'Plan','{}',12,'SAR','[]','{}','[]','[]',0,'[]','6f1c3d8e-0000-4000-8000-000000000002',$3,7,true,true,'digest')`, [planRevision, plan, o.trialDays ?? 14])
    const c = await pool.connect()
    try {
      await c.query('BEGIN')
      await c.query('INSERT INTO subscriptions(id,customer_id,tenant_id,applied_revision_id,target_revision_id,state,trial_ends_at,suspended_from,manual_suspension) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)',
        [subscription, customer, tenant, o.delivered ? revision : null, o.delivered ? null : revision, o.suspendedFrom ? 'suspended' : o.state ?? 'trialing', o.trialEndsAt ?? null, o.suspendedFrom ?? null, Boolean(o.suspendedFrom)])
      await c.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [revision, subscription, JSON.stringify({ plan_revision_id: planRevision }), randomUUID()])
      await c.query('COMMIT')
    } catch (e) { await c.query('ROLLBACK'); throw e } finally { c.release() }
    return { tenant, customer, subscription }
  }
  const trialOf = async (subscription: string) => (await pool.query('SELECT state,trial_ends_at,revision::int AS revision FROM subscriptions WHERE id=$1', [subscription])).rows[0]
  const secondsFromNow = (at: Date) => (at.getTime() - Date.now()) / 1000

  it('ends the first-sign-in wait of a delivered workspace now, so the normal expiry job lapses it to the free base', async () => {
    await stateBefore096()
    const f = await waiting({ delivered: true })
    const before = (await trialOf(f.subscription)).revision

    await migrate(pool)

    const after = await trialOf(f.subscription)
    expect(after.state).toBe('trialing'); expect(after.revision).toBe(before + 1)
    expect(Math.abs(secondsFromNow(after.trial_ends_at))).toBeLessThan(60)
    expect(await expireTrials(pool, { now: new Date(Date.now() + 1000) })).toMatchObject({ lapsed: [f.subscription], deferred: [] })
    expect(await trialOf(f.subscription)).toMatchObject({ state: 'active', trial_ends_at: null })
    expect((await pool.query('SELECT state,cause FROM free_base_locks WHERE subscription_id=$1', [f.subscription])).rows).toEqual([{ state: 'pending', cause: 'trial_end' }])
  })

  it('gives an undelivered workspace its plan trial days from now, the end date a vendor-started trial holds', async () => {
    await stateBefore096()
    const week = await waiting({ delivered: false, trialDays: 7 }), month = await waiting({ delivered: false, trialDays: 30 })

    await migrate(pool)

    const days = async (f: { subscription: string }) => secondsFromNow((await trialOf(f.subscription)).trial_ends_at) / 86_400
    expect(await days(week)).toBeGreaterThan(6.99); expect(await days(week)).toBeLessThan(7.01)
    expect(await days(month)).toBeGreaterThan(29.99); expect(await days(month)).toBeLessThan(30.01)
    expect((await trialOf(week.subscription)).state).toBe('trialing')
    // It is not due, so the expiry job leaves it for delivery, which restarts the clock if provisioning is late.
    expect(await expireTrials(pool, { now: new Date(Date.now() + 1000) })).toEqual({ lapsed: [], deferred: [] })
  })

  it('gives a waiting trial the vendor suspended its end date too, so the resume leaves it a trial the expiry job can lapse', async () => {
    await stateBefore096()
    const delivered = await waiting({ delivered: true, suspendedFrom: 'trialing' }), undelivered = await waiting({ delivered: false, trialDays: 7, suspendedFrom: 'trialing' })

    await migrate(pool)

    expect(await trialOf(delivered.subscription)).toMatchObject({ state: 'suspended', revision: 1 })
    expect(Math.abs(secondsFromNow((await trialOf(delivered.subscription)).trial_ends_at))).toBeLessThan(60)
    const days = secondsFromNow((await trialOf(undelivered.subscription)).trial_ends_at) / 86_400
    expect(days).toBeGreaterThan(6.99); expect(days).toBeLessThan(7.01)
    // A suspension is the vendor's decision: the expiry job leaves both alone until the real resume.
    expect(await expireTrials(pool, { now: new Date(Date.now() + 1000) })).toEqual({ lapsed: [], deferred: [] })
    for (const f of [delivered, undelivered]) await resumeSubscription(pool, { subscription_id: f.subscription, reason: 'fixture', actor: 'vendor:test' })
    expect(await trialOf(delivered.subscription)).toMatchObject({ state: 'trialing' })
    expect(await trialOf(undelivered.subscription)).toMatchObject({ state: 'trialing' })
    expect(await expireTrials(pool, { now: new Date(Date.now() + 1000) })).toMatchObject({ lapsed: [delivered.subscription], deferred: [] })
    // The undelivered one is not due after the resume: it is still a trial with days left.
    expect(await trialOf(undelivered.subscription)).toMatchObject({ state: 'trialing' })
    expect(secondsFromNow((await trialOf(undelivered.subscription)).trial_ends_at) / 86_400).toBeGreaterThan(6.9)
    expect(await trialOf(delivered.subscription)).toMatchObject({ state: 'active', trial_ends_at: null })
  })

  it('touches no vendor trial, no activated sign-up trial and no subscription that is not trialing', async () => {
    await stateBefore096()
    const end = '2027-01-15T10:00:00.000Z'
    const vendorTrial = await waiting({ delivered: true, claim: false, trialEndsAt: end })
    const activated = await waiting({ delivered: true, trialEndsAt: end })
    const notTrialing = await waiting({ delivered: true, state: 'active' })
    const noEndNoClaim = await waiting({ delivered: false, claim: false })

    await migrate(pool)

    for (const f of [vendorTrial, activated]) expect(await trialOf(f.subscription)).toMatchObject({ state: 'trialing', revision: 0 })
    expect((await trialOf(vendorTrial.subscription)).trial_ends_at.toISOString()).toBe(end)
    expect((await trialOf(activated.subscription)).trial_ends_at.toISOString()).toBe(end)
    expect(await trialOf(notTrialing.subscription)).toMatchObject({ state: 'active', trial_ends_at: null, revision: 0 })
    expect(await trialOf(noEndNoClaim.subscription)).toMatchObject({ state: 'trialing', trial_ends_at: null, revision: 0 })
  })

  /** An onboarding row of a customer's workspace, with the administrator mobile only sign-up filled; `job` gives it the provision job a finished onboarding holds. */
  async function onboarding(f: { tenant: string; customer: string }, o: { mobile: string | null; job: boolean }) {
    const request = randomUUID(), slug = `s${request.replaceAll('-', '').slice(0, 12)}`
    await pool.query('UPDATE customers SET enrollment_request_id=$2 WHERE id=$1', [f.customer, request])
    await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,admin_mobile,host,tenant_slug,database_name)
      VALUES($1,$2,'i',1,$3,'A','a@acme.test',$4,$5,$6,$7)`, [request, f.tenant, 'd'.repeat(64), o.mobile, `${slug}.test`, slug, `db_${slug}`])
    if (o.job) await finish(f, request)
    return request
  }
  /** What the real flow does when an onboarding completes: the workspace's route and provision job exist and the onboarding points at the job. */
  async function finish(f: { tenant: string }, request: string) {
    const job = randomUUID()
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision,retired) VALUES($1,$2,$3,$4,$4,false,1,true)', [f.tenant, `r${f.tenant.slice(0, 8)}`, `r${f.tenant.slice(0, 8)}.test`, `liwan_scratch_${f.tenant.slice(0, 8)}`])
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state) VALUES($1,$2,$3,'{}'::jsonb,$4,'i',1,'fixture','verified')`, [job, f.tenant, `key-${job}`, 'd'.repeat(64)])
    await pool.query('UPDATE shared_onboardings SET job_id=$2 WHERE request_id=$1', [request, job])
  }
  /** The customer's first order, the one enrollNewOrder replays from, targeting the subscription's pending revision. */
  async function firstOrder(f: { subscription: string; customer: string }, o: { kind?: string; payment?: string; cancelled?: boolean; fulfillment?: string } = {}) {
    const target = (await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [f.subscription])).rows[0].target_revision_id
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,cancelled,idempotency_key,request_digest,due_now_minor,currency,exponent)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$1::uuid::text,'fixture',0,'SAR',2)`, [randomUUID(), f.customer, f.subscription, o.kind ?? 'new', randomUUID(), target, o.payment ?? 'not_required', o.fulfillment ?? 'queued', o.cancelled ?? false])
  }
  const columnExists = async () => (await pool.query("SELECT 1 FROM information_schema.columns WHERE table_name='shared_onboardings' AND column_name='admin_mobile'")).rowCount === 1
  const newestVersion = async () => Math.max(...(await loadMigrations()).keys())
  /** Whether schema 96 is recorded: a refused migration rolls back whole, so 96 stays unrecorded even when a newer version is. */
  const recorded96 = async () => (await pool.query('SELECT 1 FROM schema_migrations WHERE version=96')).rowCount === 1
  const migratedVersion = async () => (await pool.query('SELECT max(version)::int AS version FROM schema_migrations')).rows[0].version as number

  it('drops the administrator mobile column and keeps the rest of a finished onboarding (job set and subscription linked, as the real flow leaves it)', async () => {
    await stateBefore096()
    const finished = await waiting({ delivered: false }), plain = await waiting({ delivered: false })
    const withMobile = await onboarding(finished, { mobile: '+966555000111', job: true }), without = await onboarding(plain, { mobile: null, job: false })

    await migrate(pool)

    expect(await columnExists()).toBe(false)
    expect((await pool.query('SELECT request_id,admin_name,admin_login,request_digest FROM shared_onboardings ORDER BY request_id')).rows)
      .toEqual([withMobile, without].sort().map(request_id => ({ request_id, admin_name: 'A', admin_login: 'a@acme.test', request_digest: 'd'.repeat(64) })))
  })

  /** Unlinks the customer from its workspace, as an onboarding that was reserved but never finished leaves it. */
  const unlink = async (f: { subscription: string; customer: string }) => {
    await pool.query('UPDATE subscriptions SET tenant_id=NULL,revision=revision+1 WHERE id=$1', [f.subscription])
    await pool.query('UPDATE customers SET tenant_id=NULL WHERE id=$1', [f.customer])
  }

  it('refuses to migrate while a customer-owned onboarding with a mobile has no job, whatever its orders look like', async () => {
    await stateBefore096()
    const orders: { cancelled?: boolean; payment?: string; fulfillment?: string; kind?: string }[] = [
      { cancelled: true }, { payment: 'refunded' }, { fulfillment: 'failed' }, { fulfillment: 'needs_intervention' }, { payment: 'awaiting_payment' }, { kind: 'renewal' }, {}]
    const requests: string[] = []
    for (const [index, variant] of orders.entries()) {
      const f = await waiting({ delivered: false })
      if (index < orders.length - 1) await firstOrder(f, variant)
      requests.push(await onboarding(f, { mobile: `+96655500${String(1000 + index)}`, job: false }))
    }

    await expect(migrate(pool)).rejects.toThrow(new RegExp(`shared_onboarding_unfinished_with_mobile${requests.map(request => `(?=.*${request})`).join('')}`))

    expect(await recorded96()).toBe(false)
    expect(await columnExists()).toBe(true)
    expect(await tableExists('public_signup_trials')).toBe(true)
  })

  it('refuses to migrate while the onboarding has a job but the customer subscription is not linked to the workspace, and migrates once the real flow links it', async () => {
    await stateBefore096()
    const f = await waiting({ delivered: false })
    await firstOrder(f, { payment: 'paid' })
    const request = await onboarding(f, { mobile: '+966555000222', job: true })
    await unlink(f)

    await expect(migrate(pool)).rejects.toThrow(new RegExp(`shared_onboarding_unfinished_with_mobile.*${request}`))
    expect(await recorded96()).toBe(false)

    await pool.query('UPDATE subscriptions SET tenant_id=$2,revision=revision+1 WHERE id=$1', [f.subscription, f.tenant])
    await migrate(pool)
    expect(await migratedVersion()).toBe(await newestVersion())
    expect(await columnExists()).toBe(false)
  })

  it('does not stop an onboarding no customer owns: only the commercial enrollment writes a mobile and it sets the owner first', async () => {
    await stateBefore096()
    const f = await waiting({ delivered: false })
    await onboarding(f, { mobile: '+966555000111', job: false })
    await pool.query('UPDATE customers SET enrollment_request_id=NULL WHERE id=$1', [f.customer])

    await migrate(pool)

    expect(await columnExists()).toBe(false)
  })

  const onboardingRow = async (request: string) =>
    (await pool.query('SELECT request_id,job_id,admin_name,admin_login FROM shared_onboardings WHERE request_id=$1', [request])).rows

  it('runbook 4.1.5 carries the remedy B statement the tests run, with the request id in place of the parameter', async () => {
    const runbook = await readFile(fileURLToPath(new URL('../../../../docs/operations/saas-commercial-runbook.md', import.meta.url)), 'utf8')
    expect(runbook).toContain(DETACH_RESERVED_ONBOARDING.replaceAll('$1', "'<request_id>'"))
  })

  it('lets the migration run after the runbook detach of a reserved onboarding that will never be delivered, and anonymises only its administrator', async () => {
    await stateBefore096()
    const f = await waiting({ delivered: false })
    await firstOrder(f, { payment: 'paid' })
    const request = await onboarding(f, { mobile: '+966555000111', job: false })
    await unlink(f)
    await expect(migrate(pool)).rejects.toThrow(/shared_onboarding_unfinished_with_mobile/)

    const detached = await pool.query(DETACH_RESERVED_ONBOARDING, [request])
    expect(detached.rows).toEqual([{ request_id: request }])
    await migrate(pool)

    expect(await migratedVersion()).toBe(await newestVersion())
    expect(await columnExists()).toBe(false)
    expect((await pool.query('SELECT enrollment_request_id FROM customers WHERE id=$1', [f.customer])).rows).toEqual([{ enrollment_request_id: null }])
    expect(await onboardingRow(request)).toEqual([{ request_id: request, job_id: null, admin_name: null, admin_login: null }])
    expect((await pool.query('SELECT 1 FROM tenants WHERE id=$1', [f.tenant])).rowCount).toBe(1)
  })

  it('refuses the runbook detach in every state where it would orphan something, and changes nothing: a job exists, the customer or subscription is linked, or a job names the request', async () => {
    await stateBefore096()
    const withJob = await waiting({ delivered: false }), linked = await waiting({ delivered: false }), subscriptionLinked = await waiting({ delivered: false }), jobForRequest = await waiting({ delivered: false })
    const jobRequest = await onboarding(withJob, { mobile: '+966555000111', job: true })
    await unlink(withJob)
    const linkedRequest = await onboarding(linked, { mobile: '+966555000222', job: false })
    const halfRequest = await onboarding(subscriptionLinked, { mobile: '+966555000333', job: false })
    await pool.query('UPDATE customers SET tenant_id=NULL WHERE id=$1', [subscriptionLinked.customer])
    // Only the shared_jobs clause decides here: no job on the onboarding and nothing linked, but a job already names the request as its tenant.
    const namedRequest = await onboarding(jobForRequest, { mobile: '+966555000444', job: false })
    await unlink(jobForRequest)
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Reserved','saas','shared_managed',$2,true)", [namedRequest, `shared-${namedRequest}`])
    const tag = namedRequest.slice(0, 8)
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision,retired) VALUES($1,$2,$3,$4,$4,false,1,false)', [namedRequest, `n${tag}`, `n${tag}.test`, `liwan_scratch_n${tag}`])
    const job = randomUUID()
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state) VALUES($1,$2,$3,'{}'::jsonb,$4,'i',1,'fixture','verified')`, [job, namedRequest, `key-${job}`, 'd'.repeat(64)])

    const requests = [jobRequest, linkedRequest, halfRequest, namedRequest]
    const state = async () => ({
      customers: (await pool.query('SELECT id,enrollment_request_id,tenant_id FROM customers WHERE enrollment_request_id=ANY($1::uuid[]) ORDER BY id', [requests])).rows,
      onboardings: (await pool.query('SELECT request_id,job_id,admin_name,admin_login FROM shared_onboardings WHERE request_id=ANY($1::uuid[]) ORDER BY request_id', [requests])).rows,
    })
    const before = await state()
    expect(before.customers).toHaveLength(4)
    expect(before.onboardings.map(o => [o.admin_name, o.admin_login])).toEqual(requests.map(() => ['A', 'a@acme.test']))

    for (const request of requests) expect((await pool.query(DETACH_RESERVED_ONBOARDING, [request])).rowCount, request).toBe(0)

    expect(await state()).toEqual(before)
  })
})
