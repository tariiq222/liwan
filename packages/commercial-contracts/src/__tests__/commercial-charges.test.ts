import { describe, expect, it } from 'vitest'
import { appliedConfigurationSchema, chargeSchema, type AppliedConfiguration, type Charge } from '../commercial/charges.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const line = (key: string, kind: 'base' | 'tax', amount_minor: number) => ({ key, kind, description: key, quantity: 1, amount_minor, period_start: '2031-01-01', period_end: '2031-02-01', source_id: id(9) })
const charge: Charge = { id: id(1), customer_id: id(2), subscription_id: null, expected_subscription_revision: 0, currency: 'SAR', exponent: 2,
  lines: [line('base', 'base', 10000), line('tax', 'tax', 1500)], subtotal_minor: 10000, tax_minor: 1500, total_minor: 11500,
  effective_date: '2031-01-01', period: { start: '2031-01-01', end: '2031-02-01' }, recurring_total_minor: 11500, digest: 'a'.repeat(64) }

describe('chargeSchema', () => {
  it('accepts a charge whose lines, subtotal and tax add up', () => { expect(chargeSchema.parse(charge)).toEqual(charge) })
  it('refuses a period that ends before it starts, of the charge or of a line', () => {
    const { start, end } = charge.period
    for (const change of [{ period: { start: end, end: start } }, { lines: charge.lines.map(line => ({ ...line, period_start: end, period_end: start })) }])
      expect(chargeSchema.safeParse({ ...charge, ...change }).error?.issues[0]?.message).toBe('charge_period_reversed')
    expect(chargeSchema.safeParse({ ...charge, period: { start: end, end } }).success).toBe(true)
  })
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

describe('appliedConfigurationSchema', () => {
  const applied: AppliedConfiguration = { entitlement: { catalog_release_id: id(4), modules: [], features: {}, compiler_version: 'x', digest: 'a'.repeat(64) },
    apps: ['projects'], users: 5, storage_mb: 10240, limits: { 'projects.max_projects': 40, 'ai.assist.monthly': null }, extra_branch_count: 3, included_extra_branches: 1,
    currency: 'SAR', exponent: 2, recurring_minor: 56800, extra_branches_minor: 10000, trial_days: 0, cadence: { unit: 'month', count: 1 },
    period_start: '2031-01-01', period_end: '2031-02-01', term_start: '2031-01-01', term_end: '2032-01-01', sold_as: { id: id(5), name: 'Company' } }
  it('accepts what a subscription runs', () => { expect(appliedConfigurationSchema.parse(applied)).toEqual(applied) })
  it('refuses a negative amount, a missing fact and a name of what produced it', () => {
    const { recurring_minor: _, ...unpriced } = applied
    for (const value of [{ ...applied, recurring_minor: -1 }, unpriced, { ...applied, plan_revision_id: id(3) }]) expect(appliedConfigurationSchema.safeParse(value).success).toBe(false)
  })
})
