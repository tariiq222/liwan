import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { createHash, randomUUID } from 'node:crypto'
import { Client, Pool } from 'pg'
import { migrate } from '../db.js'
import { runTestDataReport } from '../billing-archive/test-data-report.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
suite('billing archive test-data report', () => {
  const dbName = `liwan_control_scratch_tdreport${randomUUID().slice(0, 8).replace(/-/g, '')}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  const env = () => ({ BILLING_ARCHIVE_DATABASE_URL: withDb(dbName) })
  const SEEDED = ['customers', 'tenants', 'subscriptions', 'orders', 'invoices', 'invoice_lines', 'payment_attempts', 'payment_events', 'payment_methods', 'payment_receipts', 'bank_transfer_claims']
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE IF EXISTS ${dbName} WITH (FORCE)`) } finally { await admin.end() }
  })
  afterEach(async () => { await withReplica(c => c.query(`TRUNCATE ${SEEDED.join(', ')} CASCADE`)) })

  /** Foreign keys are not the point of this fixture: the report reads each table on its own, as the archive does. */
  async function withReplica(work: (c: Client) => Promise<unknown>) {
    const c = new Client({ connectionString: withDb(dbName) })
    await c.connect()
    try { await c.query('SET session_replication_role = replica'); await work(c) } finally { await c.end() }
  }

  const SECRET_NAME = 'Zed Demo Trading'   // looks like a fixture AND is a customer name that must never be printed
  const SECRET_REFERENCE = 'REF-SECRET-7731'
  const RECEIPT_DIGEST = createHash('sha256').update('same file').digest('hex')

  async function seedCommon(c: Client) {
    const customer = randomUUID(), subscription = randomUUID(), order = randomUUID(), invoice = randomUUID()
    await c.query('INSERT INTO customers(id, name) VALUES($1, $2)', [customer, SECRET_NAME])
    await c.query(`INSERT INTO orders(id, customer_id, subscription_id, kind, quote_id, target_revision_id, payment_state, fulfillment_state, idempotency_key, request_digest, due_now_minor, currency, exponent)
      VALUES($1, $2, $3, 'new', $4, $4, 'paid', 'applied', $5, $5, 100, 'SAR', 2)`, [order, customer, subscription, randomUUID(), randomUUID()])
    return { customer, subscription, order, invoice }
  }
  const invoice = (c: Client, ids: { customer: string; subscription: string; order: string; invoice: string }, total: number, tax: number, status = 'paid') => c.query(
    `INSERT INTO invoices(id, number, customer_id, subscription_id, order_id, kind, status, currency, exponent, subtotal_minor, tax_minor, total_minor, period_start, period_end, issued_at, created_at)
     VALUES($1, $2, $3, $4, $5, 'initial', $6, 'SAR', 2, $7, $8, $9, '2026-01-01', '2026-02-01', '2026-01-05T10:00:00Z', now())`,
    [ids.invoice, `NSQ-2026-${ids.invoice.slice(0, 6)}`, ids.customer, ids.subscription, ids.order, status, total - tax, tax, total])
  const attempt = async (c: Client, ids: { order: string; invoice: string }, provider: string, mode: string, status: string, extra: { kind?: string; review?: boolean } = {}) => {
    const kind = extra.kind ?? (provider === 'bank_transfer' ? 'bank_transfer' : 'hosted_invoice')
    const id = randomUUID()
    await c.query(
      `INSERT INTO payment_attempts(id, order_id, invoice_id, provider, mode, status, kind, amount_minor, currency, exponent, created_at, updated_at,
         receipt_id, recorded_by, review_state, reviewed_by, reviewed_at)
       VALUES($1, $2, $3, $4, $5, $6, $7, 100, 'SAR', 2, now(), now(), $8, $9, $10, $11, $12)`,
      [id, ids.order, ids.invoice, provider, mode, status, kind,
        extra.review ? randomUUID() : null, extra.review ? 'finance-a' : null, extra.review ? 'approved' : null, extra.review ? 'finance-b' : null, extra.review ? new Date() : null])
    return id
  }
  const method = (c: Client, customer: string, provider: string, mode: string) => c.query(
    `INSERT INTO payment_methods(id, customer_id, provider, mode, provider_token, brand, last_four, exp_month, exp_year, status, consent_at, consent_text_version, created_by, token_fingerprint)
     VALUES($1, $2, $3, $4, $5, 'visa', '4242', 12, 2030, 'active', now(), 'v1', 'customer', $6)`,
    [randomUUID(), customer, provider, mode, Buffer.alloc(40, 1), Buffer.alloc(32, 2)])
  const receipt = (c: Client, customer: string, invoiceId: string, sha: string) => c.query(
    `INSERT INTO payment_receipts(id, customer_id, invoice_id, content, media_type, size_bytes, sha256, uploaded_by)
     VALUES($1, $2, $3, $4, 'application/pdf', 4, $5, 'customer')`, [randomUUID(), customer, invoiceId, Buffer.from('%PDF'), sha])

  type Parsed = { strength: string; pointsTo: string; count: number; examples: string[] }
  async function run(args: string[] = [], environment: Record<string, string | undefined> = env()) {
    const out: string[] = [], err: string[] = []
    const stdout = vi.spyOn(process.stdout, 'write').mockImplementation(((s: string) => { out.push(String(s)); return true }) as never)
    const stderr = vi.spyOn(process.stderr, 'write').mockImplementation(((s: string) => { err.push(String(s)); return true }) as never)
    let code: number
    try { code = await runTestDataReport(args, environment) } finally { stdout.mockRestore(); stderr.mockRestore() }
    const text = out.join('')
    const signals = new Map<string, Parsed>()
    for (const line of text.split('\n')) {
      const m = /^\[(\w+)\] points_to=(\w+)\s+(\w+)\s+count=(\d+)(?:\s+examples=(\S+))?$/.exec(line)
      if (m) signals.set(m[3]!, { strength: m[1]!, pointsTo: m[2]!, count: Number(m[4]), examples: m[5] ? m[5].split(',') : [] })
    }
    return { code, text, stderr: err.join(''), signals }
  }
  const countOf = (r: Awaited<ReturnType<typeof run>>, name: string) => r.signals.get(name)?.count

  it('reports an empty database as zero rows and still exits 0', async () => {
    const r = await run()
    expect(r.code).toBe(0)
    expect(r.signals.size).toBeGreaterThan(10)
    for (const name of ['moyasar_live_succeeded_attempts', 'live_payment_methods', 'simulator_or_test_mode_attempts', 'bank_transfer_succeeded_attempts', 'issued_invoices_with_tax', 'receipts_sharing_a_digest'])
      expect(countOf(r, name), name).toBe(0)
    expect(r.text).toContain('rows invoices: 0')
    expect(r.text).toContain('issue dates of non-draft invoices (UTC): none')
  })

  it('shows test-only data as strong test signals and none that point to real money', async () => {
    await withReplica(async c => {
      const ids = await seedCommon(c)
      await invoice(c, ids, 100, 0)
      for (let i = 0; i < 7; i++) await attempt(c, ids, 'simulator', 'simulator', 'succeeded')
      await attempt(c, ids, 'moyasar', 'test', 'succeeded')
      await c.query(`INSERT INTO payment_events(id, provider, provider_event_id, attempt_id, status, amount_minor, currency, exponent, verified, confirmed, outcome)
        VALUES($1, 'simulator', $2, NULL, 'succeeded', 100, 'SAR', 2, true, true, 'accepted')`, [randomUUID(), SECRET_REFERENCE])
      await method(c, ids.customer, 'simulator', 'simulator')
      // (invoice_id, sha256) is unique, so the same file is uploaded against two invoices; replica mode lets the second one be a bare id.
      await receipt(c, ids.customer, ids.invoice, RECEIPT_DIGEST)
      await receipt(c, ids.customer, randomUUID(), RECEIPT_DIGEST)
    })
    const r = await run()
    expect(r.code).toBe(0)
    expect(countOf(r, 'simulator_or_test_mode_attempts')).toBe(8)
    expect(r.signals.get('simulator_or_test_mode_attempts')).toMatchObject({ strength: 'strong', pointsTo: 'test' })
    expect(r.signals.get('simulator_or_test_mode_attempts')!.examples).toHaveLength(5)
    expect(countOf(r, 'simulator_payment_events')).toBe(1)
    expect(countOf(r, 'simulator_or_test_mode_payment_methods')).toBe(1)
    expect(countOf(r, 'moyasar_live_succeeded_attempts')).toBe(0)
    expect(countOf(r, 'live_payment_methods')).toBe(0)
    expect(countOf(r, 'issued_invoices_of_one_currency_unit_or_less')).toBe(1)
    expect(countOf(r, 'issued_invoices_with_empty_seller')).toBe(1)
    expect(countOf(r, 'test_like_customer_names')).toBe(1)
    expect(countOf(r, 'receipts_sharing_a_digest')).toBe(2)
    expect(countOf(r, 'billing_settings_without_iban')).toBe(1)
    for (const s of r.signals.values()) expect(s.examples.length).toBeLessThanOrEqual(5)
  })

  it('shows a live Moyasar success as a strong real signal', async () => {
    await withReplica(async c => {
      const ids = await seedCommon(c)
      await invoice(c, ids, 115000, 15000)
      await attempt(c, ids, 'moyasar', 'live', 'succeeded')
      await method(c, ids.customer, 'moyasar', 'live')
    })
    const r = await run(['--go-live', '2026-06-01'])
    expect(r.code).toBe(0)
    expect(r.signals.get('moyasar_live_succeeded_attempts')).toMatchObject({ strength: 'strong', pointsTo: 'real', count: 1 })
    expect(r.signals.get('live_payment_methods')).toMatchObject({ strength: 'strong', pointsTo: 'real', count: 1 })
    expect(r.signals.get('issued_invoices_with_tax')).toMatchObject({ strength: 'weak', pointsTo: 'real', count: 1 })
    expect(countOf(r, 'simulator_or_test_mode_attempts')).toBe(0)
    expect(countOf(r, 'issued_invoices_before_go_live')).toBe(1)
    expect(r.text).toContain('go-live date given: 2026-06-01')
  })

  it('keeps a succeeded bank transfer as unknown, never as real or test', async () => {
    await withReplica(async c => {
      const ids = await seedCommon(c)
      await invoice(c, ids, 115000, 15000)
      await attempt(c, ids, 'bank_transfer', 'live', 'succeeded')
      await attempt(c, ids, 'bank_transfer', 'live', 'succeeded', { review: true })
    })
    const r = await run()
    expect(r.code).toBe(0)
    for (const name of ['bank_transfer_succeeded_attempts', 'bank_transfer_succeeded_with_review_state', 'bank_transfer_succeeded_with_receipt']) {
      expect(r.signals.get(name), name).toMatchObject({ strength: 'unknown', pointsTo: 'unclear' })
    }
    expect(countOf(r, 'bank_transfer_succeeded_attempts')).toBe(2)
    expect(countOf(r, 'bank_transfer_succeeded_with_review_state')).toBe(1)
    expect(countOf(r, 'bank_transfer_succeeded_with_receipt')).toBe(1)
    expect(countOf(r, 'moyasar_live_succeeded_attempts')).toBe(0)
    expect(countOf(r, 'simulator_or_test_mode_attempts')).toBe(0)
  })

  it('does not decide, and prints no customer name, reference or amount', async () => {
    await withReplica(async c => {
      const ids = await seedCommon(c)
      await invoice(c, ids, 123457, 0)
      await attempt(c, ids, 'moyasar', 'live', 'succeeded')
      await c.query(`INSERT INTO payment_events(id, provider, provider_event_id, status, amount_minor, currency, exponent, verified, confirmed, outcome)
        VALUES($1, 'moyasar', $2, 'succeeded', 123457, 'SAR', 2, true, true, 'accepted')`, [randomUUID(), SECRET_REFERENCE])
    })
    const r = await run()
    expect(r.code).toBe(0)
    expect(r.text).toContain('does not decide anything')
    expect(r.text).not.toMatch(/\b(safe|can drop|drop|ready|verdict|approved to)\b/i)
    expect(r.text).not.toContain('Zed')
    expect(r.text).not.toContain(SECRET_REFERENCE)
    expect(r.text).not.toContain('123457')
    expect(r.text).not.toContain('1234.57')
    expect(r.text).not.toContain(SECRET_NAME)
  })

  it('writes nothing to the database', async () => {
    const counts = async () => (await pool.query(`SELECT (SELECT count(*) FROM audit_events) AS a, (SELECT count(*) FROM billing_settings) AS b`)).rows[0]
    const before = await counts()
    expect((await run()).code).toBe(0)
    expect(await counts()).toEqual(before)
  })

  it('exits 2 on a usage error or a missing database setting, and says why', async () => {
    const noEnv = await run([], {})
    expect(noEnv.code).toBe(2)
    expect(noEnv.stderr).toContain('BILLING_ARCHIVE_DATABASE_URL')
    const badDate = await run(['--go-live', '01/06/2026'])
    expect(badDate.code).toBe(2)
    expect(badDate.stderr).toContain('YYYY-MM-DD')
    const unknown = await run(['--decide'])
    expect(unknown.code).toBe(2)
    const unreachable = await run([], { BILLING_ARCHIVE_DATABASE_URL: withDb('liwan_control_scratch_does_not_exist') })
    expect(unreachable.code).toBe(2)
  })
})
