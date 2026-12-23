import { describe, expect, it } from 'vitest'
import { SubscriptionDeliveryStateSchema, SubscriptionStatusSchema } from '@liwan/contracts'
import { CHARGE_STANDING_TONE, SUBSCRIPTION_DELIVERY_TONE, SUBSCRIPTION_STATUS_TONE, chargeStanding } from '../subscriptionsStatus'

describe('subscription tones', () => {
  it('give every status and delivery state a tone', () => {
    expect(Object.keys(SUBSCRIPTION_STATUS_TONE).sort()).toEqual([...SubscriptionStatusSchema.options].sort())
    expect(Object.keys(SUBSCRIPTION_DELIVERY_TONE).sort()).toEqual([...SubscriptionDeliveryStateSchema.options].sort())
  })

  it('reads a suspended subscription as a warning and an ended one as final', () => {
    expect(SUBSCRIPTION_STATUS_TONE.suspended).toBe('warning')
    expect(SUBSCRIPTION_STATUS_TONE.ended).toBe('destructive')
  })
})

describe('chargeStanding', () => {
  it('reads a refund before a settlement, a settlement before an invoice, and an invoice before a plan', () => {
    expect(chargeStanding({ refunded_on: '2026-12-01', settlement: 'paid', invoice_id: 4 })).toBe('refunded')
    expect(chargeStanding({ refunded_on: null, settlement: 'manual', invoice_id: null })).toBe('manual')
    expect(chargeStanding({ refunded_on: null, settlement: 'paid', invoice_id: 4 })).toBe('paid')
    expect(chargeStanding({ refunded_on: null, settlement: 'free', invoice_id: null })).toBe('free')
    expect(chargeStanding({ refunded_on: null, settlement: null, invoice_id: 4 })).toBe('invoiced')
    expect(chargeStanding({ refunded_on: null, settlement: null, invoice_id: null })).toBe('planned')
  })

  it('gives every standing a tone', () => {
    expect(Object.keys(CHARGE_STANDING_TONE).sort()).toEqual(['free', 'invoiced', 'manual', 'paid', 'planned', 'refunded'])
  })
})
