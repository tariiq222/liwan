import { describe, expect, it } from 'vitest'
import type { Subscription } from '@liwan/contracts'
import { activeSubscription, endedSubscription, foundingSubscription, overdueSubscription, suspendedSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import { companyDay } from '../../../utils/companyDay'
import { SUBSCRIPTION_ACTIONS, subscriptionActions } from '../subscriptionsActions'

const everything = (_capability: string) => true
const holds = (...capabilities: string[]) => (capability: string) => capabilities.includes(capability)
const offered = (subscription: Subscription, can = everything, today = '2026-12-22') => SUBSCRIPTION_ACTIONS.filter(action => subscriptionActions(subscription, can, today)[action])

describe('subscriptionActions: the legal-actions table of the addon', () => {
  it('a founding subscription before its first billing day: dates, renewal, cycle and lines, no settling by hand', () => {
    expect(offered(foundingSubscription)).toEqual(['foundingEnd', 'stopRenewal', 'cycle', 'lines', 'end'])
  })

  it('a founding subscription on or after its first billing day may be activated by hand', () => {
    expect(offered(foundingSubscription, everything, '2027-01-14')).not.toContain('activate')
    expect(offered(foundingSubscription, everything, '2027-01-15')).toContain('activate')
    expect(offered({ ...foundingSubscription, founding_ends_on: null }, everything, '2027-01-15')).not.toContain('activate')
  })

  it('a founding subscription whose first charge exists keeps its dates and lines', () => {
    const invoiced = { ...foundingSubscription, charges: activeSubscription.charges }
    expect(offered(invoiced)).toEqual(['stopRenewal', 'end'])
  })

  it('a founding subscription whose invoice was voided can still be corrected', () => {
    const voided = { ...foundingSubscription, charges: [{ ...activeSubscription.charges[0]!, invoice_id: null, settlement: null, settled_on: null }] }
    expect(offered(voided)).toEqual(['foundingEnd', 'stopRenewal', 'cycle', 'lines', 'end'])
  })

  it('uses the server\'s own day when none is given', () => {
    const early = { ...foundingSubscription, founding_ends_on: '2026-12-23', today: '2026-12-23' }
    expect(subscriptionActions(early, everything).activate).toBe(true)
    expect(subscriptionActions({ ...early, today: '2026-12-22' }, everything).activate).toBe(false)
  })

  it('an active subscription: renewal, lines and end; covering by hand only while a payment is overdue', () => {
    expect(offered(activeSubscription)).toEqual(['stopRenewal', 'lines', 'end'])
    expect(offered(overdueSubscription)).toEqual(['lines', 'cover', 'end'])
  })

  it('a stopped renewal can only be resumed', () => {
    const stopped = { ...activeSubscription, renewal_stopped: true }
    expect(offered(stopped)).toEqual(['resumeRenewal', 'lines', 'end'])
  })

  it('a suspended subscription may be activated by hand or ended, nothing else', () => {
    expect(offered(suspendedSubscription)).toEqual(['activate', 'end'])
  })

  it('an ended subscription offers nothing', () => {
    expect(offered(endedSubscription)).toEqual([])
  })

  it('each move needs its own capability', () => {
    expect(offered(overdueSubscription, holds('subscriptions.read'))).toEqual([])
    expect(offered(overdueSubscription, holds('subscriptions.manage'))).toEqual(['lines'])
    expect(offered(overdueSubscription, holds('subscriptions.activate'))).toEqual(['cover'])
    expect(offered(overdueSubscription, holds('subscriptions.end'))).toEqual(['end'])
  })
})

describe('companyDay', () => {
  it('is the day in Riyadh, not the browser\'s', () => {
    expect(companyDay(new Date('2026-12-22T21:30:00Z'))).toBe('2026-12-23')
    expect(companyDay(new Date('2026-12-22T20:59:00Z'))).toBe('2026-12-22')
  })
})
