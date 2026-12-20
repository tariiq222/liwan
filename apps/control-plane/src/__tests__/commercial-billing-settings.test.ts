import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { routesB } from '../commercial/routes-b.js'
import { setBillingRules, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
suite('the billing settings decide how an unpaid account is treated', () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await setBillingRules(pool) })
  afterAll(async () => { await setBillingRules(pool); await pool.end() })

  const call = (method: string, body?: unknown, capabilities: any[] = ['vendor.read', 'vendor.billing.manage'], stepUpFresh = true) => routesB(pool, { method, pathname: '/v1/commercial/billing-settings',
    raw: body === undefined ? '' : JSON.stringify(body), issuer: 't', actor: 7, capabilities, stepUpFresh }, new URL('http://localhost/v1/commercial/billing-settings'))
  const stored = async () => (await pool.query('SELECT grace_days,auto_suspend,auto_renew_allowed FROM billing_settings')).rows[0]
  const initial = { grace_days: 7, auto_suspend: true, auto_renew_allowed: true }

  it('reads them, saves them with an audit row, and keeps what the request leaves out', async () => {
    expect((await call('GET'))!.data).toMatchObject(initial)
    const reason = `Grace review ${randomUUID()}`
    expect((await call('PATCH', { grace_days: 0, auto_suspend: false, reason }))!.data).toMatchObject({ grace_days: 0, auto_suspend: false, auto_renew_allowed: true })
    expect((await call('GET'))!.data).toMatchObject({ grace_days: 0, auto_suspend: false, auto_renew_allowed: true })
    const audit = (await pool.query("SELECT metadata FROM audit_events WHERE action='billing.settings_updated' AND reason=$1", [reason])).rows
    expect(audit).toEqual([{ metadata: { before: expect.objectContaining(initial), after: expect.objectContaining({ grace_days: 0, auto_suspend: false, auto_renew_allowed: true }) } }])
  })

  it.each([{ grace_days: -1 }, { grace_days: 3651 }, { grace_days: 1.5 }, { grace_days: '7' }, { grace_days: null }, { auto_suspend: 'true' }, { auto_renew_allowed: 1 }])('refuses %j', async change => {
    await expect(call('PATCH', { ...change, reason: 'Invalid value' })).rejects.toMatchObject({ code: 'invalid', status: 422 })
    expect(await stored()).toEqual(initial)
  })

  it('needs the billing capability and a fresh step-up to save', async () => {
    const change = { grace_days: 3, reason: 'Not allowed' }
    await expect(call('PATCH', change, ['vendor.read', 'vendor.catalog.manage', 'vendor.pricing.manage'])).rejects.toMatchObject({ code: 'forbidden', status: 403 })
    await expect(call('PATCH', change, undefined, false)).rejects.toMatchObject({ code: 'step_up_required', status: 403 })
    expect(await stored()).toEqual(initial)
  })
})
