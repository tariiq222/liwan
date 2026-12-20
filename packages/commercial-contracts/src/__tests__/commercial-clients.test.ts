import { describe, expect, it } from 'vitest'
import { clientFiguresSchema, clientListSchema, clientRowSchema, clientStateFilterSchema, clientTurnFilterSchema } from '../commercial/index.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const turn = { stage: 'awaiting_approval', turn: 'owner', next: 'approve', reason: 'below_floor', since: '2026-12-01T08:00:00.000Z', on: null, mine: true }
const row = { customer_id: id(1), tenant_id: id(2), name: 'شركة', subscription_state: 'active', renewal_at: '2026-12-01', setup_required: false, tenant_status: 'active', apps: ['crm'], users: 3, storage_mb: 10240, turn }
const money = { currency: 'SAR', exponent: 2, minor: 50000 }
const bare = { ...row, tenant_id: null, subscription_state: null, renewal_at: null, tenant_status: null, apps: [], users: null, storage_mb: null, turn: null }

describe('tenants board contract', () => {
  it('parses a customer with a workspace, a customer without one and a workspace without a customer', () => {
    expect(clientListSchema.parse({ items: [row, bare, { ...bare, customer_id: null, tenant_id: id(3) }], total: 3, active: 1, facets: { apps: ['crm'] } }).total).toBe(3)
  })
  it('rejects a row with neither a customer nor a workspace and unknown fields', () => {
    expect(clientRowSchema.safeParse({ ...row, customer_id: null, tenant_id: null }).success).toBe(false)
    expect(clientRowSchema.safeParse({ ...row, extra: 1 }).success).toBe(false)
    expect(clientRowSchema.safeParse({ ...row, turn: { ...turn, amount: money } }).success).toBe(false)
  })
  it('carries money, sellers and figures only when they are there, so a role that does not read them gets none', () => {
    const read = { ...row, agreed: { amount: money, cadence: { unit: 'month', count: 1 } }, due: money, seller: { id: 7, display_name: 'Huda' } }
    expect(clientRowSchema.parse(read)).toEqual(read)
    expect(clientRowSchema.parse(row)).not.toHaveProperty('agreed')
    expect(clientRowSchema.parse({ ...read, agreed: null, due: null, seller: null }).due).toBeNull()
    expect(clientFiguresSchema.safeParse({ waiting_for_me: 1, owing: { count: 1 }, trials_ending: 0, renewals: 2 }).success).toBe(true)
    expect(clientFiguresSchema.safeParse({ waiting_for_me: 1, owing: { count: 1, amounts: [money] }, trials_ending: 0, renewals: 2 }).success).toBe(true)
    expect(clientFiguresSchema.safeParse({ waiting_for_me: -1, owing: { count: 1 }, trials_ending: 0, renewals: 2 }).success).toBe(false)
  })
  it('accepts the customer states, the trial and late ones and the workspace ones, and the turns a reader can ask for', () => {
    for (const value of ['active', 'trial', 'past_due', 'setup_required', 'no_workspace', 'no_commercial']) expect(clientStateFilterSchema.safeParse(value).success).toBe(true)
    expect(clientStateFilterSchema.safeParse('all').success).toBe(false)
    for (const value of ['me', 'owner', 'seller', 'finance', 'customer', 'owing', 'system']) expect(clientTurnFilterSchema.safeParse(value).success).toBe(true)
    expect(clientTurnFilterSchema.safeParse('none').success).toBe(false)
  })
})
