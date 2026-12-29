import { describe, expect, it } from 'vitest'
import { chronologicalPage, readJourneyPages, type JourneyEvent } from '../app/components/platform-center/customers/customerTimeline'
import { elapsedDays, ownerAt, ownershipSegments } from '../app/components/platform-center/customers/customerJourneyModel'

const event = (id: string, at: string): JourneyEvent => ({ id, at, kind: 'payment', source: 'subscription', actor: null })
const owner = { id: 9, name: 'Sara' }
const transitions = [{ at: '2026-12-05T00:00:00Z', oldOwner: { id: 8, name: 'Ali' }, newOwner: owner }]

describe('journey chronology', () => {
  it('merges sources before paging and deduplicates shifted page rows', () => {
    const a = event('a', '2026-12-08T00:00:00Z')
    const result = chronologicalPage([{ events: [a, a, event('b', '2026-12-02T00:00:00Z')], complete: true }, { events: [event('c', '2026-12-06T00:00:00Z')], complete: true }], 1, 2)
    expect(result.items.map(row => row.id)).toEqual(['a', 'c'])
    expect(result.total).toBe(3)
  })
  it('does not place older rows above unseen rows from an unfinished source', () => {
    const result = chronologicalPage([{ events: [event('a', '2026-12-06T00:00:00Z')], complete: false }, { events: [event('b', '2026-12-08T00:00:00Z'), event('c', '2026-12-02T00:00:00Z')], complete: true }], 1, 20)
    expect(result.items.map(row => row.id)).toEqual(['b', 'a'])
    expect(result.complete).toBe(false)
    expect(chronologicalPage([{ events: [], complete: false }, { events: [event('x', '2026-12-01T00:00:00Z')], complete: true }], 1, 20).items).toEqual([])
  })
  it('reads real source pages until exhausted and detects a stalled page', async () => {
    const offsets: number[] = []
    const result = await readJourneyPages(async offset => { offsets.push(offset); return offset === 0 ? { items: [{ id: 1 }, { id: 2 }], total: 3 } : { items: [{ id: 3 }], total: 3 } })
    expect(offsets).toEqual([0, 2])
    expect(result.complete).toBe(true)
    expect(result.items.map(row => row.id)).toEqual([1, 2, 3])
    expect((await readJourneyPages(async () => ({ items: [], total: 2 }))).complete).toBe(false)
  })
  it('propagates authorization refusal instead of returning empty history', async () => {
    const error = Object.assign(new Error('forbidden'), { status: 403 })
    await expect(readJourneyPages(async () => { throw error })).rejects.toBe(error)
  })
})

describe('verified dates and responsible employees', () => {
  it('keeps missing, invalid and reversed dates unknown', () => {
    expect(elapsedDays(null, '2026-12-08T00:00:00Z')).toBeNull()
    expect(elapsedDays('bad', '2026-12-08T00:00:00Z')).toBeNull()
    expect(elapsedDays('2026-12-09T00:00:00Z', '2026-12-08T00:00:00Z')).toBeNull()
    expect(elapsedDays('2026-12-01T00:00:00Z', '2026-12-08T00:00:00Z')).toBe(7)
  })
  it('credits the employee holding the customer at a milestone, not its log actor', () => {
    expect(ownerAt('2026-12-04T00:00:00Z', owner, transitions, true)?.id).toBe(8)
    expect(ownerAt('2026-12-05T00:00:00Z', owner, transitions, true)?.id).toBe(9)
    expect(ownerAt('2026-12-04T00:00:00Z', owner, transitions, false)).toBeNull()
  })
  it('splits elapsed stage time at each verified owner transition', () => {
    expect(ownershipSegments('2026-12-01T00:00:00Z', '2026-12-08T00:00:00Z', owner, transitions, true).map(row => [row.owner?.id, row.days])).toEqual([[8, 4], [9, 3]])
  })
})

import { journeyContractSupport, journeySubscriptionIds } from '../app/components/platform-center/customers/journeyAccess'

describe('history admission', () => {
  it('does not call pending routes on a build without the new contracts', () => {
    expect(journeyContractSupport({})).toEqual({ customer: false, crm: false })
    expect(journeyContractSupport({ TrackingHistoryPageSchema: {}, CustomerSchema: { shape: { owner: {}, created_at: {} } } })).toEqual({ customer: false, crm: false })
  })
  it('requires the real customer filter and history contract before enabling CRM', () => {
    const schema = { parse: (value: unknown) => value }
    const contracts = { TrackingHistoryPageSchema: schema, CustomerSchema: { shape: { owner: {}, created_at: {} } }, CrmOpportunityHistorySchema: schema, CrmOpportunitySchema: { shape: { won_at: {} } }, CrmOpportunityFiltersSchema: { shape: {} } }
    expect(journeyContractSupport(contracts)).toEqual({ customer: true, crm: false })
    expect(journeyContractSupport({ ...contracts, CrmOpportunityFiltersSchema: { shape: { customer_id: {} } } })).toEqual({ customer: true, crm: true })
  })
  it('never reads a subscription of another customer', () => {
    expect(journeySubscriptionIds(4, [{ id: 1, customer: { id: 4 } }, { id: 2, customer: { id: 5 } }])).toEqual([1])
  })
})

import { journeyMilestones } from '../app/components/platform-center/customers/customerJourneyModel'

describe('milestone evidence', () => {
  it('never uses a last demo report as a demo start or a manual cover as payment', () => {
    const rows = journeyMilestones({ crm: ['2026-12-01T00:00:00Z'], crmComplete: true, deliveries: [null], payments: [], subscriptionsComplete: true })
    expect(rows.map(row => [row.kind, row.at])).toEqual([['crm_entry', '2026-12-01T00:00:00Z'], ['demo', null], ['first_delivery', null], ['payment', null]])
  })
  it('keeps earliest milestones unknown when their source is incomplete', () => {
    const rows = journeyMilestones({ crm: ['2026-12-01T00:00:00Z'], crmComplete: false, deliveries: ['2026-12-02T00:00:00Z'], payments: ['2026-12-03'], subscriptionsComplete: false })
    expect(rows.every(row => row.at === null)).toBe(true)
  })
})

import { journeyPresentation } from '../app/components/platform-center/customers/customerJourneyModel'
import type { Customer, Subscription } from '@liwan/contracts'
import type { PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'

// These are view inputs, projected to only the fields used here; no API response is mocked or parsed.
const customerView = { id: 4 } as Customer
const subscriptionView = (id: number, customerId: number) => ({ id, customer: { id: customerId }, reference: `S${id}`, created_at: null, charges: [{ id, settlement: 'paid', settled_on: '2026-12-04' }] }) as Subscription
const stateView = (id: number, at: string) => ({ subscription_id: id, first_applied_at: at }) as PlatformSubscriptionState

describe('scoped journey projection', () => {
  it('excludes foreign subscription payments and workspace states', () => {
    const result = journeyPresentation(customerView, [subscriptionView(1, 4), subscriptionView(2, 5)], [stateView(2, '2026-12-01T00:00:00Z'), stateView(1, '2026-12-05T00:00:00Z')], undefined, false, true, true)
    expect(result.milestones.find(row => row.kind === 'first_delivery')?.at).toBe('2026-12-05T00:00:00Z')
    expect(result.sources.flatMap(source => source.events).map(row => row.id)).toEqual(['subscription:1:charge:1', 'workspace:1:first_delivery'])
  })
  it('hides subscription and payment evidence immediately when permission is absent', () => {
    const result = journeyPresentation(customerView, [subscriptionView(1, 4)], [stateView(1, '2026-12-05T00:00:00Z')], undefined, false, true, false)
    expect(result.sources.flatMap(source => source.events)).toEqual([])
    expect(result.milestones.every(row => row.at === null)).toBe(true)
  })
})

it('does not repeat a paid charge already represented by the subscription log', () => {
  const result = journeyPresentation(customerView, [subscriptionView(1, 4)], [], { customerId: 4, accessKey: '', unavailable: [], failures: [], ownershipComplete: false, crmComplete: false, sources: [{ complete: true, events: [{ ...event('log', '2026-12-04T09:00:00Z'), subscriptionId: 1, chargeId: 1 }] }] }, false, false, true)
  expect(result.sources.flatMap(source => source.events).map(row => row.id)).toEqual(['log'])
})

it('keeps day-only payment durations at calendar-day precision', () => {
  expect(elapsedDays('2026-12-01T23:00:00Z', '2026-12-03')).toBe(2)
  expect(ownershipSegments('2026-12-01T23:00:00Z', '2026-12-08', owner, transitions, true)).toEqual([])
  expect(ownerAt('2026-12-05', owner, transitions, true)).toBeNull()
})
