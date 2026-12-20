import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { recordUsage } from '../commercial/usage.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'

const START = new Date('2026-10-01T09:00:00.000Z')
const EFFECTIVE = new Date('2026-10-17T09:00:00.000Z')
// What is agreed with one application, and with another one added to it.
const small = { recurring_minor: 10000 }, large = { recurring_minor: 40000, apps: ['crm', 'projects'] }
describe.skipIf(!url)('a change in the middle of a paid month', () => {
  const pool = new Pool({ connectionString: url, max: 5 })
  let desk: DealDesk
  beforeAll(async () => { desk = await dealDesk(pool) })
  afterAll(() => pool.end())

  /** A customer that paid October and runs `from`, then is sold `to` on the 17th. */
  async function change(from: typeof small | typeof large, to: typeof small | typeof large, starts: 'now' | 'renewal') {
    const c = await desk.customer()
    await desk.settle((await desk.sell(c.id, from, { now: START })).order.id)
    // A fresh observation with the limit gates Odoo reports: removing an application is judged from these.
    const limits = desk.solution.tiers.flatMap(t => t.features.filter(f => f.startsWith('limit:')).map(f => [f.split(':')[1]!, t.id === 'core' ? [] : t.features.filter(g => g.startsWith('boolean:')).map(g => g.split(':')[1]!)] as const))
    await recordUsage(pool, { tenant_id: c.tenant, observed_at: EFFECTIVE, metrics: Object.fromEntries(limits.map(([k]) => [k, 0])), limit_gates: Object.fromEntries(limits), source: 'proration' })
    const before = await desk.subscription(c.id)
    const sold = await desk.sell(c.id, { ...to, starts }, { now: EFFECTIVE })
    expect((await desk.subscription(c.id)).applied_revision_id).toBe(before.applied_revision_id)
    return { ...c, ...sold, subscription: before.id as string }
  }
  const chargeOf = async (order: { id: string }) => (await desk.row('SELECT c.payload FROM orders o JOIN charges c ON c.id=o.charge_id WHERE o.id=$1', order.id)).payload
  const renew = (c: { subscription: string }) => generateRenewals(pool, { now: new Date('2026-11-01T09:00:00.000Z'), returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: c.subscription })
  async function renewal(c: { id: string; subscription: string }) {
    await renew(c)
    const order = await desk.row("SELECT o.id FROM orders o JOIN renewals r ON r.order_id=o.id WHERE o.customer_id=$1 AND o.kind='renewal'", c.id)
    return chargeOf(order)
  }

  it('charges the rise for 15/31 days, rounded half-up, with no tax line', async () => {
    const { order, agreement } = await change(small, large, 'now')
    // 30000 * 15 / 31 = 14516.129... -> 14516 halalas
    expect(await chargeOf(order)).toMatchObject({ effective_date: '2026-10-17', tax_minor: 0, total_minor: 14516,
      lines: [{ key: 'base', quantity: 1, amount_minor: 14516, period_start: '2026-10-17', period_end: '2026-11-01', source_id: agreement.id }] })
    expect(order.due_now.minor).toBe(14516)
  })

  it('lowers the amount only at renewal, with nothing due now and no credit', async () => {
    const c = await change(large, small, 'renewal')
    expect(c.order).toBeNull()
    expect((await pool.query('SELECT 1 FROM invoices WHERE customer_id=$1', [c.id])).rowCount).toBe(1)
    // The smaller configuration is delivered first, on the renewal day and for nothing; its period follows.
    await renew(c)
    const started = await desk.row("SELECT * FROM orders WHERE customer_id=$1 AND kind='change'", c.id)
    expect(started).toMatchObject({ payment_state: 'not_required', due_now_minor: '0' })
    await desk.settle(started.id)
    expect(await renewal(c)).toMatchObject({ total_minor: 10000, lines: [{ key: 'base', amount_minor: 10000, period_start: '2026-11-01', period_end: '2026-12-01' }] })
  })

  it('renews at the full new amount rather than another proration', async () => {
    const c = await change(small, large, 'now')
    await desk.settle(c.order.id)
    expect(await renewal(c)).toMatchObject({ total_minor: 40000, tax_minor: 0, lines: [{ key: 'base', amount_minor: 40000, period_start: '2026-11-01', period_end: '2026-12-01' }] })
  })
})
