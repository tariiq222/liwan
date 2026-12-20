import { describe, expect, it } from 'vitest'
import { chargeSchema, type Charge } from '../commercial/charges.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const line = (key: string, kind: 'base' | 'tax', amount_minor: number) => ({ key, kind, description: key, quantity: 1, amount_minor, period_start: '2031-01-01', period_end: '2031-02-01', source_id: id(9) })
const charge: Charge = { id: id(1), customer_id: id(2), subscription_id: null, expected_subscription_revision: 0, currency: 'SAR', exponent: 2,
  lines: [line('base', 'base', 10000), line('tax', 'tax', 1500)], subtotal_minor: 10000, tax_minor: 1500, total_minor: 11500,
  effective_date: '2031-01-01', period: { start: '2031-01-01', end: '2031-02-01' }, recurring_total_minor: 11500, expires_at: '2031-01-08T00:00:00.000Z', digest: 'a'.repeat(64) }

describe('chargeSchema', () => {
  it('accepts a charge whose lines, subtotal and tax add up', () => { expect(chargeSchema.parse(charge)).toEqual(charge) })
  it('accepts a charge of nothing without lines', () => {
    expect(chargeSchema.safeParse({ ...charge, lines: [], subtotal_minor: 0, tax_minor: 0, total_minor: 0 }).success).toBe(true)
  })
  it.each([{ total_minor: 11499 }, { tax_minor: 0 }, { lines: [line('base', 'base', 10000)] }])('refuses totals that do not add up: %j', change => {
    expect(chargeSchema.safeParse({ ...charge, ...change }).error?.issues[0]?.message).toBe('charge_total_mismatch')
  })
  it('refuses a negative amount, a fraction and an unknown field', () => {
    for (const change of [{ recurring_total_minor: -1 }, { recurring_total_minor: 0.5 }, { plan_revision_id: id(3) }]) expect(chargeSchema.safeParse({ ...charge, ...change }).success).toBe(false)
  })
})
