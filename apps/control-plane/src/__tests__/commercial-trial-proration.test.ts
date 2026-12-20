import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import type { Cadence } from '@liwan/commercial-contracts'
import { monthly, url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { extendTrial } from '../commercial/trial.js'

const yearly = { unit: 'year' as const, count: 1 }
const at = (iso: string) => new Date(`${iso}T09:00:00Z`)

const suite = url ? describe : describe.skip
// A 14-day trial started 2026-10-25 ends 2026-11-08. The cycle after it is 30 days monthly, 365 days yearly.
suite('trial purchases are pro-rated by cadence days (spec 0a: L6, L7)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const started = at('2026-10-25')
  let desk: DealDesk
  /** 300.00 a month for 3 users, or twelve times that a year; two more users add 200.00 a month. */
  const price = (cadence: Cadence, users = 3) => ({ cadence, users, recurring_minor: (30000 + (users - 3) * 10000) * (cadence.unit === 'year' ? 12 : 1) })

  beforeAll(async () => { desk = await dealDesk(pool) })
  afterAll(async () => { await pool.end() })

  /** A customer whose trial started on 2026-10-25 and whose workspace is active. */
  async function trialing(cadence: Cadence) {
    const { id } = await desk.customer()
    const { order } = await desk.sell(id, { ...price(cadence), trial_days: 14 }, { now: started })
    await desk.settle(order.id)
    return { id }
  }
  /** Two more users on the trial configuration: a 20000 monthly (240000 yearly) rise. The charge is the order's. */
  async function change(id: string, cadence: Cadence, now: Date) {
    const { order } = await desk.sell(id, price(cadence, 5), { now })
    return { order, charge: (await desk.row('SELECT c.payload FROM orders o JOIN charges c ON c.id=o.charge_id WHERE o.id=$1', order.id)).payload }
  }
  it.each(['2026-10-26', '2026-11-01', '2026-11-07'])('on %s of the trial more users owe nothing until it ends, at either cadence', async day => {
    for (const cadence of [monthly, yearly]) {
      const { order, charge } = await change((await trialing(cadence)).id, cadence, at(day))
      expect(order.due_now.minor).toBe(0)
      expect(charge.period.end).toBe('2026-11-08')
    }
  })

  it('a non-trial subscription is still pro-rated over its own period', async () => {
    const c = await trialing(monthly)
    await pool.query("UPDATE subscriptions SET state='active',trial_ends_at=NULL,revision=revision+1 WHERE customer_id=$1", [c.id])
    // The applied period is 2026-10-25 -> 2026-11-08 (14 days); 13 days remain on 2026-10-26.
    expect((await change(c.id, monthly, at('2026-10-26'))).order.due_now.minor).toBe(18571)
  })

  it('an extended trial can be changed after its original end date, free until the new end', async () => {
    const c = await trialing(monthly)
    await extendTrial(pool, { subscription_id: (await getSubscription(pool, c.id)).id, days: 7, reason: 'vendor grant', actor: 'vendor', now: at('2026-11-07') })
    const { order, charge } = await change(c.id, monthly, at('2026-11-10'))
    expect(order.due_now.minor).toBe(0)
    expect(charge.period.end).toBe('2026-11-15')
  })
  it('writes the derived period end into the accepted snapshot and leaves the applied revision unchanged', async () => {
    const c = await trialing(monthly)
    const sub = (await pool.query('SELECT id,applied_revision_id FROM subscriptions WHERE customer_id=$1', [c.id])).rows[0]
    const appliedBefore = (await pool.query('SELECT id,snapshot FROM subscription_revisions WHERE id=$1', [sub.applied_revision_id])).rows[0]
    expect(appliedBefore.snapshot.period_end).toBe('2026-11-08')
    await extendTrial(pool, { subscription_id: sub.id, days: 7, reason: 'vendor grant', actor: 'vendor', now: at('2026-11-07') })
    const { order } = await change(c.id, monthly, at('2026-11-10'))
    const target = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot
    expect(target.period_end).toBe('2026-11-15')
    expect(target.period_start).toBe('2026-10-25')
    const appliedAfter = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [sub.applied_revision_id])).rows[0]
    expect(appliedAfter.snapshot).toEqual(appliedBefore.snapshot)
  })
})
