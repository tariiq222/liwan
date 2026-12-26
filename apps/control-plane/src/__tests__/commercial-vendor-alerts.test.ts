import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { createHash, randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { setup, client, money, monthly, url } from './commercial-helpers.js'
import { migrate } from '../db.js'
import { acceptQuote } from '../commercial/orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { allAttentionItems } from '../commercial/attention.js'
import { beat, recordAvailability } from '../service-health.js'
import { backdateBeat } from './service-health-helpers.js'
import { ALERT_BURST_LIMIT, ALERT_MAX_ATTEMPTS, ALERT_REOPEN_HOURS, sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'

const suite = url ? describe : describe.skip
suite('live PostgreSQL owner alerts', () => {
  const pool = new Pool({ connectionString: url, max: 6 }), api = client(pool)
  const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] }
  const env = { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }
  const origin = 'https://admin.example.test'
  let plan: any

  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Alert acceptance' })
    const c = await api('POST', '/plans', { name: `Alert ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }], platform_limits: {},
      included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null,
      included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }],
      storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })
    const v = await api('POST', `/plans/${c.body.id}/validate`, { edit_revision: 1, reason: 'Alert acceptance' })
    const published = await api('POST', `/plans/${c.body.id}/publish`, { edit_revision: v.body.edit_revision, reason: 'Alert acceptance' }); plan = published.body
  })
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox'); await pool.query('TRUNCATE audit_events') })
  afterAll(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox'); await pool.end() })

  const channels = (opts: { mailFails?: boolean; telegramFails?: boolean } = {}) => {
    const mails: any[] = [], texts: string[] = []
    return { mails, texts,
      mail: { send: async (m: any) => { if (opts.mailFails) throw new Error('smtp down'); mails.push(m); return { accepted: true, provider_message_id: 'p' } } },
      telegram: { send: async (t: string) => { if (opts.telegramFails) throw Object.assign(new Error('x'), { code: 'telegram_http_502' }); texts.push(t) } } }
  }
  const run = (ch: ReturnType<typeof channels>, extra: Record<string, unknown> = {}) =>
    sendVendorAlerts(pool, { now: new Date(), env, mail: ch.mail, telegram: ch.telegram, consoleOrigin: origin, log: () => {}, ...extra } as never)
  const alerts = async (event?: string) => (await pool.query("SELECT * FROM commercial_outbox WHERE kind=$1 AND ($2::text IS NULL OR payload->>'event'=$2) ORDER BY created_at", [VENDOR_ALERT_KIND, event ?? null])).rows
  const sentOf = (ch: ReturnType<typeof channels>, needle: string) => ch.mails.filter(m => m.text.includes(needle))

  async function lite(name = 'Alert customer') {
    const customer = randomUUID(), subscription = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, name, 'Manager', `${customer}@example.test`])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'active')", [subscription, customer])
    return { customer, subscription }
  }
  async function unpaid() {
    const customer = randomUUID(), tenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Customer','saas','dedicated_managed',$2,true)", [tenant, `c-${tenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'Transfer customer', tenant, 'Manager', `${customer}@example.test`])
    const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0 } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
    const invoice = (await pool.query("SELECT * FROM invoices WHERE order_id=$1 AND status='issued'", [order.id])).rows[0]
    return { customer, order, invoice, subscription: order.subscription_id as string }
  }
  /** A payment-received alert fact (the collapsible kind) for a customer made by `lite`; `at` backdates the stored notice. */
  async function paid(name: string, at?: string) {
    const s = await lite(name)
    await notice(s.subscription, { type: 'payment_received', invoice_id: randomUUID(), amount: { minor: 11500, currency: 'SAR', exponent: 2 } }, `fact-${s.customer}`)
    if (at) await pool.query("UPDATE commercial_outbox SET created_at=$2 WHERE aggregate_id=$1 AND kind='billing.notice'", [s.subscription, at])
    return s
  }
  const notice = (subscription: string, payload: object, key: string) => pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'billing.notice',$2,$3,$4::jsonb,'done')", [randomUUID(), subscription, key, JSON.stringify({ subscription_id: subscription, ...payload })])

  it('announces every kind of fact once, in Arabic, with the customer, the amount and what to do', async () => {
    const b = await lite('Money Co')
    await notice(b.subscription, { type: 'payment_received', invoice_id: randomUUID(), amount: { minor: 11500, currency: 'SAR', exponent: 2 } }, 'p1')
    await notice(b.subscription, { type: 'overdue' }, 'o1')
    await notice(b.subscription, { type: 'suspended' }, 's1')
    for (const action of ['subscription.cancel_requested', 'subscription.cancel_withdrawn'])
      await pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'customer',$2,$3,'',$4::jsonb)", [randomUUID(), action, b.subscription, JSON.stringify({ effective_on: '2026-12-01' })])
    await pool.query("UPDATE subscriptions SET trial_outcome='free_base',trial_ended_at=now(),revision=revision+1 WHERE id=$1", [b.subscription])
    const late = await unpaid()
    await pool.query("UPDATE orders SET payment_state='not_required',created_at=now()-interval '1 hour' WHERE id=$1", [late.order.id])
    const t = await unpaid()
    await pool.query('INSERT INTO bank_transfer_claims(invoice_id,value_date,sender_reference) VALUES($1,$2,$3)', [t.invoice.id, '2026-11-12', 'REF-77'])
    await pool.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
      VALUES($1,$2,$3,'credit_note','Refund asked',5000,'SAR',2,'pending','vendor:7','vendor','vendor_refund')`, [randomUUID(), t.invoice.id, t.customer])
    const ch = channels()
    await run(ch)
    const events = (await alerts()).map(r => r.payload.event)
    for (const event of ['payment_received', 'payment_overdue', 'subscription_suspended', 'cancel_requested', 'cancel_withdrawn', 'trial_free_base', 'bank_transfer_claimed', 'refund_requested', 'workspace_late'])
      expect(events.filter(e => e === event), event).toHaveLength(1)
    const paid = ch.mails.find(m => m.text.includes('دفعة مستلمة'))!
    expect(paid.text).toContain('Money Co'); expect(paid.text).toContain('115.00 SAR'); expect(paid.text).toContain('لا إجراء مطلوب')
    expect(paid.to).toBe('owner@example.test'); expect(paid.text).toContain(`${origin}/customers/${b.customer}`)
    const transfer = ch.mails.find(m => m.subject.includes('تحويل بنكي'))!
    expect(transfer.subject).toContain('[يتطلب إجراء]'); expect(transfer.text).toContain('REF-77'); expect(transfer.text).toContain('أكّد التحويل')
    expect(ch.mails.find(m => m.text.includes('ينتهي الاشتراك'))!.text).toContain('2026-12-01')
    expect(ch.texts.length).toBe(ch.mails.length)
    const before = [ch.mails.length, (await alerts()).length]
    await run(ch); await run(ch)
    expect([ch.mails.length, (await alerts()).length]).toEqual(before)
  })

  it('alerts once about a signed Liwan event the receiver rejected, with its id, type and reason only, and again after a new rejection', async () => {
    await pool.query('TRUNCATE received_events')
    const rejected = randomUUID(), ignored = randomUUID(), handled = randomUUID()
    await pool.query(`INSERT INTO received_events(id,type,status,reason) VALUES($1,'subscription.updated','rejected','invalid_data'),
      ($2,'finance.invoice.paid','ignored',NULL),($3,'subscription.created','handled',NULL)`, [rejected, ignored, handled])
    const ch = channels()
    await run(ch)
    expect(await alerts('liwan_event_rejected')).toHaveLength(1)
    const mail = sentOf(ch, rejected)
    expect(mail).toHaveLength(1)
    expect(mail[0].subject).toContain('[يتطلب إجراء]')
    for (const text of ['حدث من ليوان رُفض ولم يُطبَّق', 'subscription.updated', 'invalid_data', 'إعادة إرساله']) expect(mail[0].text).toContain(text)
    // It is about no customer, so it opens the console's home list.
    expect(mail[0].text).toContain(`${origin}/customers`)
    expect(mail[0].text).not.toContain(`${origin}/overview`)
    expect(ch.mails.some(m => m.text.includes(ignored) || m.text.includes(handled))).toBe(false)
    await run(ch)
    expect(await alerts('liwan_event_rejected')).toHaveLength(1)
    // A redelivery that is refused again is a new fact.
    await pool.query("UPDATE received_events SET updated_at=now() + interval '1 second' WHERE id=$1", [rejected])
    await run(ch)
    expect(await alerts('liwan_event_rejected')).toHaveLength(2)
    await pool.query('TRUNCATE received_events')
  })

  it('alerts when a refund fails or stalls and when a new item enters the attention list, and only once', async () => {
    const t = await unpaid()
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'reconcile.refund',$2,'k1',$3::jsonb,'failed',now())", [randomUUID(), t.order.id, JSON.stringify({ error: 'provider said no' })])
    const lonely = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [lonely, 'No subscription Co', 'M', 'm@example.test']) // setup_required
    const ch = channels()
    await run(ch)
    expect(await alerts('refund_not_sent')).toHaveLength(1)
    expect(sentOf(ch, 'provider said no')[0].subject).toContain('[يتطلب إجراء]')
    const generic = await alerts('attention')
    expect(generic.length).toBeGreaterThanOrEqual(1)
    expect(generic.some(r => r.payload.lines.some((l: string) => l.includes('No subscription Co')) && r.payload.title.includes('الإعداد التجاري لم يكتمل'))).toBe(true)
    const count = (await alerts()).length
    await run(ch)
    expect((await alerts()).length).toBe(count)
  })

  it('sends no alert for a service that is down: the host timer is the one sender, and the attention item stays', async () => {
    await pool.query('DELETE FROM service_heartbeats')
    try {
      await beat(pool, 'shared_worker', { startedAt: new Date(Date.now() - 3_600_000) })
      await backdateBeat(pool, 'shared_worker', 10 * 60_000)
      await recordAvailability(pool, 'api_payment_adapter', { startedAt: new Date(Date.now() - 60_000), error: new Error('https://u:secret@pay.internal') })
      expect((await allAttentionItems(pool)).filter(i => i.kind === 'service_down').map(i => i.name).sort()).toEqual(['api_payment_adapter', 'shared_worker'])
      // Other suites may leave attention items in the shared database, so the alert job may send for those: only what concerns the down services is judged.
      const ch = channels(); await run(ch)
      const aboutDownService = (text: string) => ['service_down', 'shared_worker', 'api_payment_adapter', 'عامل المنصة المشتركة'].some(needle => text.includes(needle))
      expect((await alerts()).filter(r => aboutDownService(`${r.dedupe_key} ${JSON.stringify(r.payload)}`))).toEqual([])
      expect(ch.mails.filter(m => aboutDownService(`${m.subject} ${m.text}`))).toEqual([])
      expect(ch.texts.filter(aboutDownService)).toEqual([])
    } finally { await pool.query('DELETE FROM service_heartbeats') }
  })

  it('delivers an alert queued before the parts were stored, from its subject and text', async () => {
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,$2,'vendor','legacy-1',$3::jsonb)",
      [randomUUID(), VENDOR_ALERT_KIND, JSON.stringify({ event: 'payment_received', subject: '[للعلم] دفعة مستلمة', text: '[للعلم] دفعة مستلمة\nالعميل: Legacy Co\nلا إجراء مطلوب.' })])
    const ch = channels(); await run(ch)
    const legacy = sentOf(ch, 'Legacy Co')
    expect(legacy).toHaveLength(1)
    expect(legacy[0].subject).toBe('[للعلم] دفعة مستلمة')
    expect(ch.texts).toContain('[للعلم] دفعة مستلمة\nالعميل: Legacy Co\nلا إجراء مطلوب.')
    expect((await alerts()).find(r => r.dedupe_key === 'legacy-1').status).toBe('done')
  })

  it('treats customer text as data: no markup, no extra lines, capped length', async () => {
    const t = await unpaid()
    const name = `<b>Evil</b> [x](http://evil.test) *y*\r\nBcc: spy@example.test\n${'z'.repeat(500)}`
    await pool.query('UPDATE customers SET name=$2 WHERE id=$1', [t.customer, name.replace(/[\r\n]/g, ' ')])
    await pool.query('INSERT INTO bank_transfer_claims(invoice_id,value_date,sender_reference) VALUES($1,$2,$3)', [t.invoice.id, '2026-11-12', `A\u202eB\u0007\nSecond line ${'q'.repeat(150)}`])
    const ch = channels(); await run(ch)
    const mail = ch.mails.find(m => m.subject.includes('تحويل بنكي'))!
    const telegram = ch.texts.find(x => x.includes('Evil'))! // sent as given, plain; the sender adds no parse mode (adapter test)
    expect(telegram.length).toBeLessThanOrEqual(1200)
    for (const text of [telegram, mail.text, mail.html]) expect(text).not.toMatch(/[\u202e\u0007]/)
    for (const text of [telegram, mail.text]) expect(text).toContain('A B')
    expect(telegram).not.toContain('\nSecond line'); expect(mail.text).not.toContain('\nSecond line'); expect(mail.subject).not.toMatch(/[\r\n]/)
    expect(telegram.split('\n').every((l: string) => l.length <= 260)).toBe(true)
  })

  it('collapses a burst of paid notices into one summary and never announces a held one twice', async () => {
    for (let i = 0; i < ALERT_BURST_LIMIT + 3; i++) await paid(`Burst ${i}`)
    const ch = channels(); await run(ch)
    const rows = await alerts('payment_received')
    expect(rows.filter(r => r.payload.summary)).toHaveLength(1)
    expect(rows.filter(r => r.payload.summarized)).toHaveLength(ALERT_BURST_LIMIT + 3)
    expect(ch.mails.filter(m => m.subject.includes('دفعات مستلمة'))).toHaveLength(1)
    expect(ch.mails.filter(m => m.text.includes('Burst '))).toHaveLength(0)
    await paid('Late arrival')
    const before = ch.mails.length
    await run(ch); await run(ch)
    expect(sentOf(ch, 'Late arrival')).toHaveLength(0)
    expect((await alerts('payment_received')).filter(r => r.payload.held)).toHaveLength(1)
    expect(ch.mails.filter(m => m.subject.includes('دفعات مستلمة'))).toHaveLength(1)
    expect(ch.mails.length).toBeGreaterThanOrEqual(before)
  })

  it('keeps one channel working when the other fails and retries only the failed one', async () => {
    const s = await paid('Retry Co')
    const down = channels({ telegramFails: true }); await run(down)
    expect(sentOf(down, 'Retry Co')).toHaveLength(1)
    const row = (await alerts('payment_received'))[0]
    expect(row.status).toBe('pending'); expect(row.payload.sent_email).toBe(true); expect(row.payload.error).toContain('telegram: telegram_http_502'); expect(row.attempts).toBe(1)
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE id=$1", [row.id])
    const up = channels(); await run(up)
    expect(up.texts.filter(t => t.includes('Retry Co'))).toHaveLength(1)
    expect(sentOf(up, 'Retry Co')).toHaveLength(0)
    expect((await alerts('payment_received'))[0].status).toBe('done')
    const mailDown = channels({ mailFails: true }); const t = await paid('Mail down Co')
    await run(mailDown)
    expect(mailDown.texts.filter(x => x.includes('Mail down Co'))).toHaveLength(1)
  })

  it('completes the rows with a reason when no channel is configured, and honours the off switches', async () => {
    const s = await paid('Quiet Co')
    const logs: string[] = []
    const ch = channels()
    await sendVendorAlerts(pool, { now: new Date(), env: {}, log: (m: string) => logs.push(m) } as never)
    const rows = await alerts('payment_received')
    expect(rows).toHaveLength(1); expect(rows[0].status).toBe('done'); expect(rows[0].payload.skipped).toBe('no_channel_configured')
    expect(logs.some(l => l.includes('no alert channel'))).toBe(true)
    const t = await paid('Switch Co')
    await run(ch, { env: { ...env, LIWAN_VENDOR_ALERT_TELEGRAM: 'off' } })
    expect(sentOf(ch, 'Switch Co')).toHaveLength(1); expect(ch.texts).toHaveLength(0)
    const u = await paid('Switch Two')
    await run(ch, { env: { ...env, LIWAN_VENDOR_ALERT_EMAIL: 'off' } })
    expect(ch.texts.filter(x => x.includes('Switch Two'))).toHaveLength(1); expect(sentOf(ch, 'Switch Two')).toHaveLength(0)
  })

  it('reopens an alert that gave up once the reopen interval has passed, and sends only what was never delivered', async () => {
    const s = await paid('Given up Co')
    // The mail channel is down and telegram is not: the row spends its budget, then gives up.
    const down = channels({ mailFails: true }); await run(down)
    const row = (await alerts('payment_received'))[0]
    expect(row.status).toBe('pending'); expect(row.payload.sent_telegram).toBe(true); expect(row.attempts).toBe(1)
    await pool.query('UPDATE commercial_outbox SET attempts=$2,next_attempt_at=now() WHERE id=$1', [row.id, ALERT_MAX_ATTEMPTS - 1])
    await run(down)
    const givenUp = (await alerts('payment_received'))[0]
    expect(givenUp.status).toBe('failed'); expect(givenUp.payload.error).toContain('smtp down')
    expect(down.texts.filter(t => t.includes('Given up Co'))).toHaveLength(1)
    // Before the interval nothing is retried: the row stays failed.
    const up = channels(); await run(up)
    expect(sentOf(up, 'Given up Co')).toHaveLength(0); expect((await alerts('payment_received'))[0].status).toBe('failed')
    // A day after the give-up the row reopens with a fresh budget and sends only the mail that never went out.
    await pool.query('UPDATE commercial_outbox SET processed_at=now()-make_interval(hours=>$2) WHERE id=$1', [row.id, ALERT_REOPEN_HOURS])
    await run(up)
    expect(sentOf(up, 'Given up Co')).toHaveLength(1)
    expect(up.texts.filter(t => t.includes('Given up Co'))).toHaveLength(0)
    const done = (await alerts('payment_received'))[0]
    expect(done.status).toBe('done'); expect(done.attempts).toBe(0); expect(done.payload.error).toBeUndefined(); expect(done.payload.sent_telegram).toBe(true)
    await run(up); await run(up)
    expect(sentOf(up, 'Given up Co')).toHaveLength(1)
  })

  it('lists a given-up alert in the attention list with its kind and stored error, and never alerts about it', async () => {
    const s = await paid('Feed Co')
    const down = channels({ mailFails: true, telegramFails: true }); await run(down)
    const row = (await alerts('payment_received'))[0]
    await pool.query('UPDATE commercial_outbox SET attempts=$2,next_attempt_at=now() WHERE id=$1', [row.id, ALERT_MAX_ATTEMPTS - 1])
    await run(down)
    expect((await alerts('payment_received'))[0].status).toBe('failed')
    const items = (await allAttentionItems(pool)).filter(i => i.kind === 'alert_failed' && i.name === 'Feed Co')
    expect(items).toHaveLength(1)
    expect(items[0].customer_id).toBe(s.customer); expect(items[0].detail).toContain('payment_received'); expect(items[0].detail).toContain('telegram')
    // The alert job never announces its own failure, or a channel that is down would grow a new failed row every run. Other suites leave
    // attention items in the shared database, so only alerts about this fact are judged.
    const ch = channels(); await run(ch)
    const aboutGave = (await alerts()).filter(r => r.payload.event === 'attention' && `${r.dedupe_key} ${JSON.stringify(r.payload)}`.includes('Feed Co'))
    expect(aboutGave).toEqual([])
    expect(await alerts('payment_received')).toHaveLength(1)
    expect(sentOf(ch, 'Feed Co')).toHaveLength(0)
  })

  it('leaves out the link when the vendor console origin is unknown and ignores facts older than the lookback', async () => {
    await paid('Old Co', new Date(Date.now() - 10 * 86_400_000).toISOString())
    await paid('New Co')
    const ch = channels(); await run(ch, { consoleOrigin: undefined })
    expect(sentOf(ch, 'Old Co').filter(m => m.subject.includes('دفعة مستلمة'))).toHaveLength(0)
    const mail = ch.mails.find(m => m.subject.includes('دفعة مستلمة') && m.text.includes('New Co'))!
    expect(mail.text).not.toContain('الرابط')
  })
})

/**
 * The release's own snapshot and rollback of the control database: deploy/release/databases.py owns that procedure
 * (`snapshot_name`, `snapshot_sql`, `swap_sql`), and these helpers repeat its statements so this suite restores the way
 * the release does. Each statement goes on its own, the way psql sends the release's text: PostgreSQL runs a
 * multi-statement batch as one transaction, and CREATE DATABASE is refused there.
 */
const quoted = (name: string) => `"${name.replace(/"/g, '""')}"`
const sqlText = (value: string) => `'${value.replace(/'/g, "''")}'`
const snapshotName = (database: string) => `liwan_pre_${createHash('sha256').update(database).digest('hex').slice(0, 16)}`
const terminate = (database: string) => `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=${sqlText(database)} AND pid <> pg_backend_pid()`
/** Closed to new connections first, so no client can reconnect between the terminate and the copy. */
const snapshotStatements = (database: string) => [
  `ALTER DATABASE ${quoted(database)} ALLOW_CONNECTIONS false`,
  terminate(database),
  `DROP DATABASE IF EXISTS ${quoted(snapshotName(database))} WITH (FORCE)`,
  `CREATE DATABASE ${quoted(snapshotName(database))} TEMPLATE ${quoted(database)} STRATEGY FILE_COPY`,
  `ALTER DATABASE ${quoted(database)} ALLOW_CONNECTIONS true`,
]
/** The rollback: the live database goes and the snapshot takes its name back. */
const restoreStatements = (database: string) => [
  `ALTER DATABASE ${quoted(database)} ALLOW_CONNECTIONS false`,
  terminate(database),
  `DROP DATABASE ${quoted(database)} WITH (FORCE)`,
  `ALTER DATABASE ${quoted(snapshotName(database))} RENAME TO ${quoted(database)}`,
]

const durable = url ? describe : describe.skip
durable('a pending owner alert across a control-database snapshot and restore', () => {
  const database = `liwan_control_scratch_alertdurability${randomUUID().replace(/-/g, '').slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  const onAdmin = async (statements: string[]) => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { for (const statement of statements) await admin.query(statement) } finally { await admin.end() }
  }
  const env = { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }
  const origin = 'https://admin.example.test'
  let pool: Pool
  let created = false

  beforeAll(async () => {
    await onAdmin([`CREATE DATABASE ${database}`]); created = true
    pool = new Pool({ connectionString: withDb(database) })
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (created) await onAdmin([`DROP DATABASE IF EXISTS ${database} WITH (FORCE)`, `DROP DATABASE IF EXISTS ${snapshotName(database)} WITH (FORCE)`])
  })

  const channels = () => {
    const mails: any[] = [], texts: string[] = []
    return { mails, texts,
      mail: { send: async (m: any) => { mails.push(m); return { accepted: true, provider_message_id: 'p' } } },
      telegram: { send: async (t: string) => { texts.push(t) } } }
  }
  const run = (ch: ReturnType<typeof channels>) =>
    sendVendorAlerts(pool, { now: new Date(), env, mail: ch.mail, telegram: ch.telegram, consoleOrigin: origin, log: () => {} } as never)
  const rows = async () => (await pool.query(`SELECT id,status,attempts,payload FROM commercial_outbox WHERE kind=$1 ORDER BY created_at`, [VENDOR_ALERT_KIND])).rows
  const PAID_SUBJECT = '[للعلم] دفعة مستلمة'
  const isPaidMail = (mail: any) => mail.subject === PAID_SUBJECT
  const isPaidText = (text: string) => text.startsWith(PAID_SUBJECT)

  it('holds the queued row and delivers it once after the snapshot takes the live database\'s place', async () => {
    // The fact, and a mail adapter that is down: the scan queues the alert and the row stays pending, which is the state
    // the owner's alert is in when the release fences the worker, snapshots the database and rolls the image back.
    const customer = randomUUID(), subscription = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Durability Co', 'Manager', `${customer}@example.test`])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'active')", [subscription, customer])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status) VALUES($1,'billing.notice',$2,'durability',$3::jsonb,'done')",
      [randomUUID(), subscription, JSON.stringify({ subscription_id: subscription, type: 'payment_received', invoice_id: randomUUID(), amount: { minor: 11500, currency: 'SAR', exponent: 2 } })])
    await sendVendorAlerts(pool, { now: new Date(), env, mail: { send: async () => { throw new Error('smtp down') } }, consoleOrigin: origin, log: () => {} } as never)
    const before = await rows()
    const queued = before.filter(r => r.payload.event === 'payment_received')
    expect(queued).toHaveLength(1)
    expect([queued[0].status, queued[0].attempts, queued[0].payload.event]).toEqual(['pending', 1, 'payment_received'])
    expect(before.every(r => r.status === 'pending')).toBe(true)

    // The release stops the services, copies the database to the snapshot, then the rollback drops the live copy and
    // renames the snapshot to its name; the suite must not hold a connection to either while that runs.
    await pool.end()
    await onAdmin(snapshotStatements(database))
    await onAdmin(restoreStatements(database))
    pool = new Pool({ connectionString: withDb(database) })

    const restored = await rows()
    expect(restored.map(r => r.id).sort()).toEqual(before.map(r => r.id).sort())
    const survived = restored.filter(r => r.id === queued[0].id)[0]
    expect(survived.status).toBe('pending')
    expect(survived.payload).toEqual(queued[0].payload)
    expect(survived.payload.title).toBe('دفعة مستلمة')

    // The retries are due, and delivery reads each subject, lines and todo from the row it found after the restore.
    await pool.query('UPDATE commercial_outbox SET next_attempt_at=now() WHERE kind=$1', [VENDOR_ALERT_KIND])
    const ch = channels()
    expect(await run(ch)).toBe(before.length)
    const mails = ch.mails.filter(isPaidMail), texts = ch.texts.filter(isPaidText)
    expect(mails).toHaveLength(1)
    expect(mails[0].to).toBe('owner@example.test')
    expect(mails[0].subject).toBe(PAID_SUBJECT)
    expect(mails[0].text).toContain('لا إجراء مطلوب.')
    expect(texts).toHaveLength(1)
    const done = (await rows()).filter(r => r.id === queued[0].id)[0]
    expect([done.status, done.attempts, done.payload.sent_email, done.payload.sent_telegram]).toEqual(['done', 1, true, true])

    // A later pass over the same restored rows sends nothing again.
    expect(await run(ch)).toBe(0)
    expect(ch.mails.filter(isPaidMail)).toHaveLength(1)
    expect(ch.texts.filter(isPaidText)).toHaveLength(1)
    expect((await rows()).map(r => r.id).sort()).toEqual(before.map(r => r.id).sort())
  })
})
