import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { AI_UNITS_MAX } from '@liwan/commercial-contracts'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import type { Config } from '../../config.js'
import { transaction } from '../../db.js'
import { switchSource } from '../../entitlements/source.js'
import { insertRelease, markApplied } from '../../entitlements/store.js'
import type { InvoicePaid } from '../../events/catalogue.js'
import { FIXTURE_SECRET, signatureHeader } from '../../events/__tests__/fixtures.js'
import { createEventReceiver } from '../../events/receiver.js'
import { SourceError } from '../client.js'
import { syncDelayedIssues } from '../delayed-issues.js'
import { evaluateSubscription } from '../evaluate.js'
import { runEvaluatePass } from '../evaluate-pass.js'
import { billingSourceHandlers } from '../handlers.js'
import type { BillingSourceMapping } from '../mapping.js'
import { runInvoicesPullPass } from '../paid-invoices.js'
import { lastPullSuccessStartedAt, PULL_PAGE_SIZE, runPullPass } from '../pull.js'
import { applySnapshot } from '../snapshot-store.js'
import { seedSubscription, stubClient } from './source-support.js'
import { MAPPING, NO_PRODUCTS, PULL_INTERVAL_MS, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const CUTOFF = '2026-12-20T00:00:00Z'
const DAY = 86_400_000
/** An instant as the instance writes it: whole seconds. */
const after = (seconds: number) => new Date(Date.parse(CUTOFF) + seconds * 1000).toISOString().replace('.000Z', 'Z')
type Announcement = { announced_at: string; data: InvoicePaid }

suite('billing source: paid invoices by event and by pull', () => {
  const pool = new Pool({ connectionString: url })
  const ctx = { mapping: MAPPING, now: () => new Date(), invoicesFrom: new Date(CUTOFF) }
  const configWith = (mapping: BillingSourceMapping) => ({ billingSource: { sourceUrl: 'https://liwan.example.com', mapping, pullIntervalMs: PULL_INTERVAL_MS, alertAfterMs: 1_800_000, invoicesFrom: ctx.invoicesFrom } }) as Config
  let counter = 0
  const nextId = () => Date.now() * 10 + ++counter

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'billing source paid invoices tests' }, NO_PRODUCTS)
  })
  beforeEach(async () => {
    await pool.query('TRUNCATE received_events, billing_source_issues, billing_source_pack_credits, billing_source_subscriptions CASCADE')
    await pool.query('UPDATE billing_source_pull_state SET cursor_at=NULL, last_success_started_at=NULL, last_success_at=NULL, last_attempt_at=NULL, consecutive_failures=0, last_error=NULL')
  })
  afterAll(async () => { await pool.end() })

  /** A workspace billing handed over, bound to a Liwan subscription of a customer of its own, with its first release authored. */
  async function creditable() {
    const tenant = await seedTenant(pool, 'billing'), customer = randomUUID(), ref = `CUST-${randomUUID()}`, id = nextId()
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Paid invoices customer',$2)", [customer, tenant])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [randomUUID(), customer, tenant])
    const release = { id: randomUUID(), tenantId: tenant, source: 'billing' as const, revisionId: randomUUID(), entitlement: { modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: '1'.repeat(64), compiler_version: 1 } }
    await insertRelease(pool, release)
    await markApplied(pool, release.id)
    await transaction(pool, async client => {
      await switchSource(client, { tenantId: tenant, to: 'billing_source', actor: 'tester', reason: 'paid invoices test' })
      await applySnapshot(client, snapshotOf({ id, status: 'active', customer: { id, external_ref: ref } }), 'event', ctx)
      await client.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenant])
      await evaluateSubscription(client, String(id), ctx)
    })
    return { tenant, ref }
  }
  const paidBy = (ref: string | null, lines: InvoicePaid['lines'] = [{ product_code: 'AI-CREDIT-100', quantity: 2 }], invoiceId = nextId()): InvoicePaid => ({ invoice_id: invoiceId, customer_external_ref: ref, lines })
  /** The instance: serves the announcements after the requested keyset position, in keyset order, one page at a time. */
  function instance(items: Announcement[]) {
    const client = stubClient()
    client.pullPaidInvoices.mockImplementation(async ({ updatedSince, afterId, limit }) => {
      const order = (a: [number, number], b: [number, number]) => a[0] - b[0] || a[1] - b[1]
      const place = (item: Announcement): [number, number] => [Date.parse(item.announced_at), item.data.invoice_id]
      const matches = items.filter(item => order(place(item), [Date.parse(updatedSince), afterId]) > 0).sort((a, b) => order(place(a), place(b)))
      return { items: matches.slice(0, limit), total: matches.length }
    })
    return client
  }
  const pullInvoices = (items: Announcement[], log = vi.fn(), mapping = MAPPING) => runInvoicesPullPass(pool, { client: instance(items), ctx: { ...ctx, mapping }, log })
  /** The signed event `finance.invoice.paid`, through the receiver. */
  async function deliver(invoicePaid: InvoicePaid, occurredAt: string, mapping = MAPPING) {
    const receive = createEventReceiver({ pool, secret: FIXTURE_SECRET, handlers: billingSourceHandlers({ pool, config: configWith(mapping) }), now: () => 1_800_000_000 })
    const body = Buffer.from(JSON.stringify({ id: randomUUID(), type: 'finance.invoice.paid', version: 1, sequence: ++counter, occurred_at: occurredAt, data: invoicePaid }))
    expect(await receive(body, { 'liwan-signature': signatureHeader(FIXTURE_SECRET, 1_800_000_000, body) })).toEqual({ status: 200, data: { received: true } })
  }
  const eventStatuses = async () => (await pool.query('SELECT status FROM received_events')).rows.map(row => row.status)
  const ledger = async (invoiceId?: number) => (await pool.query(`SELECT line_no,product_code,quantity::float8 AS quantity,state,amount::int AS amount FROM billing_source_pack_credits
    WHERE $1::bigint IS NULL OR invoice_id=$1 ORDER BY invoice_id,line_no`, [invoiceId ?? null])).rows
  const aiPushes = async (tenant: string) => (await pool.query("SELECT 1 FROM shared_jobs WHERE control_tenant_id=$1 AND payload#>>'{authority,ai_push}'='true'", [tenant])).rowCount
  const releases = async (tenant: string) => (await pool.query("SELECT 1 FROM entitlement_releases WHERE control_tenant_id=$1 AND source='billing_source'", [tenant])).rowCount
  const feedState = async (feed = 'invoices') => (await pool.query('SELECT cursor_at,consecutive_failures,last_error FROM billing_source_pull_state WHERE feed=$1', [feed])).rows[0]
  const issues = async () => (await pool.query('SELECT kind,subject,detail FROM billing_source_issues WHERE resolved_at IS NULL ORDER BY kind,subject')).rows

  /** Runs `work` while another transaction holds the customer's subscription rows: a path that locks them fails the test here, and the rollback frees it. */
  async function whileSubscriptionsAreLocked(ref: string, work: () => Promise<void>) {
    const holder = await pool.connect()
    try {
      await holder.query('BEGIN')
      await holder.query('SELECT 1 FROM billing_source_subscriptions WHERE customer_ref=$1 FOR UPDATE', [ref])
      const waited = new Promise<never>((_, reject) => { setTimeout(() => reject(new Error('waited for the subscription rows')), 4_000).unref() })
      await Promise.race([work(), waited])
    } finally { await holder.query('ROLLBACK'); holder.release() }
  }
  const ordinary = (ref: string) => paidBy(ref, [{ product_code: 'APP-CRM', quantity: 5 }, { product_code: null, quantity: 1.5 }])

  it('credits a paid pack whose event was never delivered, once, and records no event', async () => {
    const { tenant, ref } = await creditable()
    const paid = paidBy(ref), items = [{ announced_at: after(60), data: paid }]
    expect(await pullInvoices(items)).toEqual({ state: 'ok', items: 1, stored: 1 })
    expect(await pullInvoices(items)).toMatchObject({ state: 'ok' })
    expect(await ledger()).toEqual([{ line_no: 0, product_code: 'AI-CREDIT-100', quantity: 2, state: 'credited', amount: 200000 }])
    expect(await aiPushes(tenant)).toBe(1)
    expect(await eventStatuses()).toEqual([])
    expect(await feedState()).toEqual({ cursor_at: after(60), consecutive_failures: 0, last_error: null })
    expect(await issues()).toEqual([])
  })

  it.each(['the event first', 'the pull first', 'both at the same moment'])('credits once when both arrive: %s', async order => {
    const { tenant, ref } = await creditable()
    const paid = paidBy(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1 }, { product_code: 'STORAGE-PACK-10GB', quantity: 1 }, { product_code: null, quantity: 1.5 }])
    const authored = (await releases(tenant))!
    const byEvent = () => deliver(paid, after(61))
    const byPull = async () => { expect(await pullInvoices([{ announced_at: after(60), data: paid }])).toMatchObject({ state: 'ok', items: 1 }) }
    if (order === 'the event first') { await byEvent(); await byPull() }
    else if (order === 'the pull first') { await byPull(); await byEvent() }
    else {
      // Both are made to wait for the invoice's own lock, then let go together.
      const holder = await pool.connect()
      try {
        await holder.query("SELECT pg_advisory_lock(hashtextextended('billing-source-invoice:' || $1::text, 0))", [paid.invoice_id])
        const both = Promise.all([byEvent(), byPull()])
        await vi.waitFor(async () => {
          const waiting = await holder.query("SELECT 1 FROM pg_locks w JOIN pg_locks h USING (locktype,database,classid,objid,objsubid) WHERE w.locktype='advisory' AND NOT w.granted AND h.granted AND h.pid=pg_backend_pid()")
          expect(waiting.rowCount).toBe(2)
        }, { timeout: 10_000 })
        await holder.query("SELECT pg_advisory_unlock(hashtextextended('billing-source-invoice:' || $1::text, 0))", [paid.invoice_id])
        await both
      } finally { holder.release(true) }
    }
    expect(await ledger()).toMatchObject([{ line_no: 0, state: 'credited', amount: 100000 }, { line_no: 1, state: 'credited', amount: 10240 }])
    expect(await aiPushes(tenant)).toBe(1)
    expect(await releases(tenant)).toBe(authored + 1)
    expect(await eventStatuses()).toEqual(['handled'])
    expect(await issues()).toEqual([])
  })

  describe('an invoice that differs from the ledger', () => {
    const line = { product_code: 'AI-CREDIT-100', quantity: 2 }
    const cases: [string, (held: InvoicePaid) => Partial<InvoicePaid>][] = [
      ['customer_ref', () => ({ customer_external_ref: 'CUST-OTHER' })],
      ['product_code', () => ({ lines: [{ ...line, product_code: 'STORAGE-PACK-10GB' }, line] })],
      ['quantity', () => ({ lines: [{ ...line, quantity: 3 }, line] })],
      ['line_missing', () => ({ lines: [] })],
    ]
    it.each(cases)('by %s writes nothing for the whole invoice, opens invoice_conflict and lets the cursor move', async (cause, changed) => {
      const { tenant, ref } = await creditable()
      const paid = paidBy(ref, [line])
      await deliver(paid, after(60))
      const held = await ledger()
      expect(await pullInvoices([{ announced_at: after(60), data: { ...paid, ...changed(paid) } }])).toEqual({ state: 'ok', items: 1, stored: 0 })
      expect(await ledger()).toEqual(held)
      expect(await aiPushes(tenant)).toBe(1)
      expect(await issues()).toEqual([{ kind: 'invoice_conflict', subject: `invoice:${paid.invoice_id}`, detail: { cause, count: 1 } }])
      expect((await feedState()).cursor_at).toBe(after(60))
    })

    it('is handled the same when the event is the later one', async () => {
      const { ref } = await creditable()
      const paid = paidBy(ref, [line])
      await pullInvoices([{ announced_at: after(60), data: paid }])
      await deliver({ ...paid, lines: [{ ...line, quantity: 9 }, line] }, after(60))
      expect(await ledger()).toMatchObject([{ line_no: 0, quantity: 2, amount: 200000 }])
      expect(await eventStatuses()).toEqual(['handled'])
      expect(await issues()).toMatchObject([{ kind: 'invoice_conflict', detail: { cause: 'quantity', count: 1 } }])
    })
  })

  describe('a repeated delivery', () => {
    const withProducts = (products: BillingSourceMapping['products']): BillingSourceMapping => ({ ...MAPPING, products })

    it('opens no unmapped_code issue for a credited row whose code has left the mapping, by event or by pull', async () => {
      const { tenant, ref } = await creditable()
      const { 'AI-CREDIT-100': _removed, ...others } = MAPPING.products
      const paid = paidBy(ref), items = [{ announced_at: after(60), data: paid }]
      await pullInvoices(items)
      const credited = await ledger()
      await deliver(paid, after(61), withProducts(others))
      expect(await pullInvoices(items, vi.fn(), withProducts(others))).toEqual({ state: 'ok', items: 1, stored: 0 })
      expect(credited).toMatchObject([{ state: 'credited' }])
      expect(await ledger()).toEqual(credited)
      expect(await aiPushes(tenant)).toBe(1)
      expect(await eventStatuses()).toEqual(['handled'])
      expect(await issues()).toEqual([])
    })

    it('leaves a held row to the evaluate pass, which credits it once its subscription is bound', async () => {
      const { tenant, ref } = await creditable()
      await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=NULL,bound_at=NULL WHERE customer_ref=$1', [ref])
      const items = [{ announced_at: after(60), data: paidBy(ref) }]
      await pullInvoices(items)
      expect(await ledger()).toMatchObject([{ state: 'held' }])
      await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE customer_ref=$1', [ref, tenant])
      expect(await pullInvoices(items)).toEqual({ state: 'ok', items: 1, stored: 0 })
      expect(await ledger()).toMatchObject([{ state: 'held' }])
      await runEvaluatePass(pool, { ctx, log: vi.fn() })
      expect(await ledger()).toMatchObject([{ state: 'credited', amount: 200000 }])
      expect(await aiPushes(tenant)).toBe(1)
    })

    it('still records a line that the mapping has made a pack since the first delivery', async () => {
      const { ref } = await creditable()
      const items = [{ announced_at: after(60), data: paidBy(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1 }, { product_code: 'SETUP-FEE', quantity: 3 }]) }]
      await pullInvoices(items)
      expect(await ledger()).toHaveLength(1)
      const mapping = withProducts({ ...MAPPING.products, 'SETUP-FEE': { kind: 'ai_pack', units_per_unit: 1000 } })
      expect(await pullInvoices(items, vi.fn(), mapping)).toEqual({ state: 'ok', items: 1, stored: 1 })
      expect(await ledger()).toMatchObject([{ line_no: 0, state: 'credited', amount: 100000 }, { line_no: 1, state: 'credited', amount: 3000 }])
    })

    it('records such a line without reporting the credited one beside it whose code has left the mapping', async () => {
      const { ref } = await creditable()
      const items = [{ announced_at: after(60), data: paidBy(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1 }, { product_code: 'SETUP-FEE', quantity: 3 }]) }]
      await pullInvoices(items)
      const { 'AI-CREDIT-100': _removed, ...others } = MAPPING.products
      const mapping = withProducts({ ...others, 'SETUP-FEE': { kind: 'ai_pack', units_per_unit: 1000 } })
      expect(await pullInvoices(items, vi.fn(), mapping)).toEqual({ state: 'ok', items: 1, stored: 1 })
      expect(await ledger()).toMatchObject([{ line_no: 0, state: 'credited', amount: 100000 }, { line_no: 1, state: 'credited', amount: 3000 }])
      expect(await issues()).toEqual([])
    })
  })

  it('records nothing and waits for no subscription when an invoice has no pack line, by pull or by event', async () => {
    const { ref } = await creditable()
    await whileSubscriptionsAreLocked(ref, async () => {
      expect(await pullInvoices([{ announced_at: after(60), data: ordinary(ref) }])).toEqual({ state: 'ok', items: 1, stored: 0 })
      await deliver(ordinary(ref), after(61))
    })
    expect(await ledger()).toEqual([])
    expect(await eventStatuses()).toEqual(['handled'])
    expect((await feedState()).cursor_at).toBe(after(60))
  })

  describe('a pack refused over the cap', () => {
    /** The refusal, and then room again: a credit that fills the cap is there when the pack is paid and gone afterwards. */
    async function refusedWithRoomAgain() {
      const { tenant, ref } = await creditable()
      const filler = nextId(), refused = paidBy(ref)
      await pool.query(`INSERT INTO billing_source_pack_credits(invoice_id,line_no,product_code,quantity,state,kind,amount,control_tenant_id,credited_at)
        VALUES($1,0,'AI-CREDIT-100',1,'credited','ai',$2,$3,now())`, [filler, AI_UNITS_MAX, tenant])
      await deliver(refused, after(60))
      expect(await ledger(refused.invoice_id)).toMatchObject([{ state: 'refused' }])
      expect(await issues()).toMatchObject([{ kind: 'credit_refused', detail: { cause: 'over_cap' } }])
      await pool.query('DELETE FROM billing_source_pack_credits WHERE invoice_id=$1', [filler])
      return { tenant, ref, refused }
    }

    it("is credited once by the customer's next paid event, and a second event and a pull change nothing", async () => {
      const { tenant, ref, refused } = await refusedWithRoomAgain()
      expect(await aiPushes(tenant)).toBe(0)
      const next = ordinary(ref)
      await deliver(next, after(120))
      const credited = [{ line_no: 0, product_code: 'AI-CREDIT-100', quantity: 2, state: 'credited', amount: 200000 }]
      expect(await ledger()).toEqual(credited)
      expect(await aiPushes(tenant)).toBe(1)
      expect(await issues()).toEqual([])
      await deliver(ordinary(ref), after(180))
      await pullInvoices([{ announced_at: after(60), data: refused }, { announced_at: after(120), data: next }])
      expect(await ledger()).toEqual(credited)
      expect(await aiPushes(tenant)).toBe(1)
    })

    it('is not tried again by the pull of an ordinary invoice, which locks no subscription', async () => {
      const { tenant, ref, refused } = await refusedWithRoomAgain()
      await whileSubscriptionsAreLocked(ref, async () => {
        expect(await pullInvoices([{ announced_at: after(60), data: refused }, { announced_at: after(120), data: ordinary(ref) }])).toEqual({ state: 'ok', items: 2, stored: 0 })
      })
      expect(await ledger()).toMatchObject([{ state: 'refused' }])
      expect(await aiPushes(tenant)).toBe(0)
    })

    it('is not tried again by an event that conflicts with the ledger or occurred before the cutoff', async () => {
      const { tenant, ref, refused } = await refusedWithRoomAgain()
      await deliver({ ...refused, lines: [{ product_code: 'AI-CREDIT-100', quantity: 3 }] }, after(120))
      await deliver(ordinary(ref), after(-1))
      expect(await ledger()).toMatchObject([{ quantity: 2, state: 'refused' }])
      expect(await aiPushes(tenant)).toBe(0)
      expect(await issues()).toMatchObject([{ kind: 'credit_refused' }, { kind: 'invoice_conflict' }])
    })
  })

  describe('the cutoff', () => {
    it('credits nothing that occurred or was announced before it, and marks the event handled', async () => {
      const { tenant, ref } = await creditable()
      await deliver(paidBy(ref), after(-1))
      // The instance is not asked for older rows; one it returned anyway is not credited either.
      const client = stubClient()
      client.pullPaidInvoices.mockResolvedValue({ items: [{ announced_at: after(-1), data: paidBy(ref) }], total: 1 })
      expect(await runInvoicesPullPass(pool, { client, ctx })).toEqual({ state: 'ok', items: 1, stored: 0 })
      expect(await ledger()).toEqual([])
      expect(await aiPushes(tenant)).toBe(0)
      expect(await eventStatuses()).toEqual(['handled'])
    })

    it('credits an event and an announcement at the very instant', async () => {
      const { ref } = await creditable()
      await deliver(paidBy(ref), CUTOFF)
      await pullInvoices([{ announced_at: CUTOFF, data: paidBy(ref) }])
      expect(await ledger()).toMatchObject([{ state: 'credited' }, { state: 'credited' }])
    })

    it('credits through the path whose own instant is not before it', async () => {
      const { ref } = await creditable()
      const paid = paidBy(ref)
      await deliver(paid, after(-1))
      await pullInvoices([{ announced_at: CUTOFF, data: paid }])
      expect(await ledger(paid.invoice_id)).toMatchObject([{ state: 'credited' }])
    })

    it('is where the first pass starts; a later one starts 24 hours before the cursor and never before the cutoff', async () => {
      const starts = async (items: Announcement[]) => {
        const client = instance(items)
        await runInvoicesPullPass(pool, { client, ctx })
        return client.pullPaidInvoices.mock.calls[0]![0]
      }
      const first = { announced_at: after(3600), data: paidBy(null) }, later = { announced_at: after(3 * DAY / 1000), data: paidBy(null) }
      const start = (seconds: number) => ({ updatedSince: new Date(Date.parse(CUTOFF) + seconds * 1000).toISOString(), afterId: 0, limit: PULL_PAGE_SIZE })
      expect(await starts([first])).toEqual(start(0))
      expect(await starts([first, later])).toEqual(start(0))
      expect(await starts([])).toEqual(start(2 * DAY / 1000))
      expect((await feedState()).cursor_at).toBe(later.announced_at)
    })
  })

  it('skips no invoice when more than a page share one announced_at, nor one that appears at that instant after the pass', async () => {
    const at = after(120), base = nextId() * 10
    const shared = Array.from({ length: PULL_PAGE_SIZE + 50 }, (_, index) => ({ announced_at: at, data: paidBy(null, undefined, base + index + 1) }))
    const recorded = async () => (await pool.query('SELECT count(*)::int AS n FROM billing_source_pack_credits')).rows[0].n
    const client = instance(shared)
    expect(await runInvoicesPullPass(pool, { client, ctx })).toMatchObject({ state: 'ok', items: shared.length })
    expect(client.pullPaidInvoices.mock.calls[1]![0]).toEqual({ updatedSince: at, afterId: base + PULL_PAGE_SIZE, limit: PULL_PAGE_SIZE })
    expect(await recorded()).toBe(shared.length)
    // Its transaction committed late: the same instant, and an id below the last one the pass saw.
    const late = { announced_at: at, data: paidBy(null, undefined, base) }
    await pullInvoices([late, ...shared])
    expect(await ledger(base)).toHaveLength(1)
    expect(await recorded()).toBe(shared.length + 1)
  }, 60_000)

  it('never moves the cursor back', async () => {
    await pullInvoices([{ announced_at: after(7200), data: paidBy(null) }])
    await pullInvoices([{ announced_at: after(60), data: paidBy(null) }])
    expect((await feedState()).cursor_at).toBe(after(7200))
  })

  describe('a failed item', () => {
    /** PostgreSQL refuses a NUL in text, so this item parses and its apply throws. */
    const broken = (paid: InvoicePaid): InvoicePaid => ({ ...paid, lines: [{ product_code: 'AI-CREDIT-100\u0000', quantity: 2 }] })
    it.each([
      ['cannot be read', 'item_invalid', (paid: InvoicePaid) => ({ ...paid, unknown_key: true }), [{ kind: 'pull_item_invalid', subject: 'pull:invoices', detail: { count: 1 } }]],
      ['fails to apply', 'apply_failed', broken, []],
    ])('that %s leaves the cursor while the others apply, and the next pass repairs it', async (_label, errorClass, spoil, opened) => {
      const { ref } = await creditable()
      const [one, two, three] = [1, 2, 3].map(minute => ({ announced_at: after(minute * 60), data: paidBy(ref) })) as [Announcement, Announcement, Announcement]
      const log = vi.fn()
      expect(await pullInvoices([one, { ...two, data: spoil(two.data) }, three], log)).toEqual({ state: 'failed', errorClass, consecutiveFailures: 1 })
      expect(await feedState()).toEqual({ cursor_at: null, consecutive_failures: 1, last_error: errorClass })
      expect(await ledger(one.data.invoice_id)).toMatchObject([{ state: 'credited' }])
      expect(await ledger(two.data.invoice_id)).toEqual([])
      expect(await ledger(three.data.invoice_id)).toMatchObject([{ state: 'credited' }])
      expect(await issues()).toEqual(opened)
      expect(JSON.stringify(log.mock.calls)).not.toContain('AI-CREDIT')
      expect(await pullInvoices([one, two, three])).toMatchObject({ state: 'ok', items: 3 })
      expect(await ledger()).toHaveLength(3)
      expect(await feedState()).toEqual({ cursor_at: after(180), consecutive_failures: 0, last_error: null })
      expect(await issues()).toEqual([])
    })

    it.each([
      ['has no position', { data: { invoice_id: 5 } }],
      ['has an announced_at that is no timestamp', { announced_at: 'soon', data: { invoice_id: 5 } }],
    ])('aborts the pass when it is the last of its page and %s', async (_label, last) => {
      const client = stubClient()
      client.pullPaidInvoices.mockResolvedValue({ items: [last], total: 1 })
      expect(await runInvoicesPullPass(pool, { client, ctx })).toMatchObject({ state: 'failed', errorClass: 'invalid_body' })
      expect((await feedState()).cursor_at).toBeNull()
    })
  })

  describe('beside the subscriptions feed', () => {
    const refused = () => {
      const client = stubClient()
      client.pullPaidInvoices.mockRejectedValue(new SourceError('http_404'))
      return client
    }
    const sync = () => syncDelayedIssues(pool, { alertAfterMs: 5 * 60_000, now: new Date() })
    const pullSubscriptions = (client = stubClient()) => runPullPass(pool, { client, ctx, pullIntervalMs: PULL_INTERVAL_MS })

    it('a key without the scope fails the invoices feed alone: its own pull_failing, no coverage issue, and the watermark advances', async () => {
      const tenantId = await seedTenant(pool)
      await seedSubscription(pool, { id: 41, tenantId })
      await pool.query(`UPDATE billing_source_subscriptions SET snapshot=jsonb_set(snapshot,'{covered_until}','"2026-01-01"') WHERE subscription_id=41`)
      const client = refused()
      expect(await pullSubscriptions(client)).toMatchObject({ state: 'ok' })
      const first = await lastPullSuccessStartedAt(pool)
      expect(await runInvoicesPullPass(pool, { client, ctx })).toEqual({ state: 'failed', errorClass: 'http_404', consecutiveFailures: 1 })
      await sync()
      expect(await issues()).toEqual([{ kind: 'pull_failing', subject: 'pull:invoices', detail: { error: 'http_404', failures: 1, since: 'never' } }])
      expect(await pullSubscriptions(client)).toMatchObject({ state: 'ok' })
      expect((await lastPullSuccessStartedAt(pool))!.getTime()).toBeGreaterThan(first!.getTime())
      // The other feed's success does not close it; its own does.
      await sync()
      expect(await issues()).toHaveLength(1)
      await pullInvoices([])
      await sync()
      expect(await issues()).toEqual([])
    })

    it('a success of the invoices feed neither closes the issue of the subscriptions feed nor counts as its watermark', async () => {
      const client = stubClient()
      client.pullPage.mockRejectedValue(new SourceError('http_500'))
      expect(await pullSubscriptions(client)).toMatchObject({ state: 'failed' })
      expect(await runInvoicesPullPass(pool, { client, ctx })).toMatchObject({ state: 'ok' })
      await sync()
      expect(await issues()).toMatchObject([{ kind: 'pull_failing', subject: 'pull' }])
      expect(await lastPullSuccessStartedAt(pool)).toBeNull()
      expect(await feedState('subscriptions')).toMatchObject({ consecutive_failures: 1, last_error: 'http_500' })
    })

    it('holds a lock of its own: a subscriptions pass elsewhere does not stop it, an invoices pass does', async () => {
      const holder = await pool.connect()
      try {
        await holder.query('SELECT pg_advisory_lock(1397969237, 1)')
        expect(await pullSubscriptions()).toEqual({ state: 'locked' })
        expect(await pullInvoices([])).toMatchObject({ state: 'ok' })
        await holder.query('SELECT pg_advisory_lock(1397969237, 2)')
        expect(await pullInvoices([])).toEqual({ state: 'locked' })
      } finally { holder.release(true) }
    })
  })
})
