import { describe, expect, it } from 'vitest'
import { chargeSchema } from '@liwan/commercial-contracts'
import { chargeOfQuote } from '../commercial/stored-charge.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const line = (kind: string, minor: number, over: object = {}) => ({ key: kind, kind, timing: 'now', description: kind, quantity: 1, amount: money(minor),
  period_start: '2031-01-01', period_end: '2031-02-01', source_revision_id: id(9), ...over })
const quote = (lines: object[], due: number): any => ({ id: id(1), customer_id: id(2), subscription_id: null, expected_subscription_revision: 0, effective_date: '2031-01-01', next_renewal_at: '2031-02-01',
  expires_at: '2031-01-08T00:00:00.000Z', digest: 'a'.repeat(64), due_now: money(due), next_renewal: money(11500), lines })

describe('the charge of a quote', () => {
  it('carries what is due now, its tax apart, and leaves the next cycle to its total', () => {
    const charge = chargeSchema.parse(chargeOfQuote(quote([line('base', 10000), line('tax', 1500), line('base', 10000, { key: 'next', timing: 'renewal' })], 11500)))
    expect(charge).toMatchObject({ subtotal_minor: 10000, tax_minor: 1500, total_minor: 11500, recurring_total_minor: 11500,
      period: { start: '2031-01-01', end: '2031-02-01' } })
    expect(charge.lines.map(l => [l.key, l.amount_minor, l.source_id])).toEqual([['base', 10000, id(9)], ['tax', 1500, id(9)]])
  })
  it('has no tax when the quote had none', () => {
    expect(chargeSchema.parse(chargeOfQuote(quote([line('base', 10000)], 10000)))).toMatchObject({ tax_minor: 0, total_minor: 10000 })
  })
  it('has no lines when nothing is due, even where the quote shows a price', () => {
    expect(chargeSchema.parse(chargeOfQuote(quote([line('base', 10000)], 0)))).toMatchObject({ lines: [], subtotal_minor: 0, total_minor: 0, recurring_total_minor: 11500 })
  })
  it('refuses lines that do not add up to the amount due', () => {
    expect(chargeSchema.safeParse(chargeOfQuote(quote([line('base', 10000)], 9999))).error?.issues[0]?.message).toBe('charge_total_mismatch')
  })
})
