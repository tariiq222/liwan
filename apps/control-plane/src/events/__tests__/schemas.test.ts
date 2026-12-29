import { describe, expect, it } from 'vitest'
import { z } from 'zod'
import { invoicePaidSchema, subscriptionSnapshotSchema } from '../catalogue.js'
import { envelopeSchema } from '../envelope.js'
import { EventRejected, handlerRegistry, type EventHandler, type EventHandlerContext } from '../handler.js'
import { eventHandlers } from '../handlers.js'
import { fixture, FIXTURES } from './fixtures.js'

const SUBSCRIPTION_TYPES = ['subscription.created', 'subscription.updated', 'subscription.ended']

describe('envelope', () => {
  it.each(FIXTURES.map(item => [item.name, item] as const))('accepts the %s event and its raw body', (_name, item) => {
    expect(envelopeSchema.parse(item.event)).toEqual(item.event)
    expect(envelopeSchema.parse(JSON.parse(item.signed.body))).toEqual(item.event)
  })
  const event = fixture('subscription.created').event
  it.each([
    ['an extra key', { ...event, extra: 1 }],
    ['a missing key', Object.fromEntries(Object.entries(event).filter(([key]) => key !== 'sequence'))],
    ['an uppercase id', { ...event, id: event.id.toUpperCase() }],
    ['a non-v4 id', { ...event, id: '6f1c2d3e-4a5b-1c6d-8e7f-0a1b2c3d4e5f' }],
    ['a malformed type', { ...event, type: 'Subscription.created' }],
    ['a one-part type', { ...event, type: 'subscription' }],
    ['version 2', { ...event, version: 2 }],
    ['sequence 0', { ...event, sequence: 0 }],
    ['a fractional sequence', { ...event, sequence: 1.5 }],
    ['a local occurred_at', { ...event, occurred_at: '2026-12-21T09:00:00+03:00' }],
    ['an impossible occurred_at', { ...event, occurred_at: '2026-02-30T09:00:00Z' }],
    ['array data', { ...event, data: [] }],
    ['null data', { ...event, data: null }],
  ])('refuses %s', (_case, value) => {
    expect(envelopeSchema.safeParse(value).success).toBe(false)
  })
})

describe('catalogue data schemas', () => {
  it.each(SUBSCRIPTION_TYPES)('parses the %s fixture data as a subscription snapshot', (type) => {
    const data = fixture(type).event.data
    expect(subscriptionSnapshotSchema.parse(data)).toEqual(data)
  })
  const data = fixture('subscription.created').event.data
  it('refuses a snapshot with a missing or an extra key, also in a nested object', () => {
    const { covered_until: _dropped, ...missing } = data
    expect(subscriptionSnapshotSchema.safeParse(missing).success).toBe(false)
    expect(subscriptionSnapshotSchema.safeParse({ ...data, extra: null }).success).toBe(false)
    const profile = data.company_profile as Record<string, unknown>
    expect(subscriptionSnapshotSchema.safeParse({ ...data, company_profile: { ...profile, extra: null } }).success).toBe(false)
    const { email: _email, ...profileMissing } = profile
    expect(subscriptionSnapshotSchema.safeParse({ ...data, company_profile: profileMissing }).success).toBe(false)
  })
  it('parses lines with their chosen modules, with an empty choice and without one, and refuses any other shape', () => {
    const [line] = data.lines as Record<string, unknown>[]
    for (const options of [['fieldwork.maps', 'fieldwork.routes'], []]) {
      const chosen = { ...data, lines: [{ ...line, options }, line] }
      expect(subscriptionSnapshotSchema.parse(chosen)).toEqual(chosen)
    }
    expect(subscriptionSnapshotSchema.parse(data).lines[0]).not.toHaveProperty('options')
    for (const options of [null, 'fieldwork.maps', [1], { 'fieldwork.maps': true }]) expect(subscriptionSnapshotSchema.safeParse({ ...data, lines: [{ ...line, options }] }).success).toBe(false)
  })
  it('parses lines with their limit overrides, with an empty map and without one, and refuses any other shape', () => {
    const [line] = data.lines as Record<string, unknown>[]
    for (const limits of [{ 'inbox.channels': 2 }, {}]) {
      const overridden = { ...data, lines: [{ ...line, limits }, line] }
      expect(subscriptionSnapshotSchema.parse(overridden)).toEqual(overridden)
    }
    expect(subscriptionSnapshotSchema.parse(data).lines[0]).not.toHaveProperty('limits')
    for (const limits of [null, [], { 'inbox.channels': -1 }, { 'inbox.channels': 1.5 }, { 'inbox.channels': 1_000_000_001 }, { 'inbox.channels': '2' }]) {
      expect(subscriptionSnapshotSchema.safeParse({ ...data, lines: [{ ...line, limits }] }).success, JSON.stringify(limits)).toBe(false)
    }
  })
  it('bounds the limit keys of a line to dotted feature keys of at most 64 characters, 50 to a line', () => {
    const [line] = data.lines as Record<string, unknown>[]
    const parses = (limits: Record<string, number>) => subscriptionSnapshotSchema.safeParse({ ...data, lines: [{ ...line, limits }] }).success
    const entries = (count: number) => Object.fromEntries(Array.from({ length: count }, (_, index) => [`inbox.limit_${index}`, index]))
    // `token` and `email` are denied keys of the billing archive: one stored here would stop every export.
    for (const key of ['', 'token', 'email', 'Inbox.channels', 'inbox.', '.channels', 'inbox..channels', ' inbox.channels', 'inbox.channels ', 'inbox.chan nels', `inbox.${'a'.repeat(59)}`]) {
      expect(parses({ [key]: 1 }), JSON.stringify(key)).toBe(false)
    }
    expect(parses({ [`inbox.${'a'.repeat(58)}`]: 1 })).toBe(true)
    expect(parses(entries(50))).toBe(true)
    expect(parses(entries(51))).toBe(false)
  })
  it('accepts a snapshot with the workspace address the customer chose, null included, and one without the key', () => {
    for (const workspace_slug of ['najd-trading', null]) expect(subscriptionSnapshotSchema.parse({ ...data, workspace_slug })).toEqual({ ...data, workspace_slug })
    expect(subscriptionSnapshotSchema.parse(data)).not.toHaveProperty('workspace_slug')
    expect(subscriptionSnapshotSchema.safeParse({ ...data, workspace_slug: 7 }).success).toBe(false)
    expect(subscriptionSnapshotSchema.safeParse({ ...data, workspace_slug: null, workspace_name: null }).success).toBe(false)
  })
  it('refuses a non-https portal URL, a malformed date and a local timestamp', () => {
    expect(subscriptionSnapshotSchema.safeParse({ ...data, customer_portal_url: 'http://billing.example.com/x' }).success).toBe(false)
    expect(subscriptionSnapshotSchema.safeParse({ ...data, renewal_date: '2027-3-1' }).success).toBe(false)
    expect(subscriptionSnapshotSchema.safeParse({ ...data, updated_at: '2026-12-21T09:00:00' }).success).toBe(false)
  })
  it('accepts a null portal URL (no portal yet) but refuses an empty string, and still requires the key', () => {
    expect(subscriptionSnapshotSchema.parse({ ...data, customer_portal_url: null }).customer_portal_url).toBeNull()
    expect(subscriptionSnapshotSchema.safeParse({ ...data, customer_portal_url: '' }).success).toBe(false)
    expect(subscriptionSnapshotSchema.safeParse({ ...data, customer_portal_url: 'http://billing.example.com/x' }).success).toBe(false)
    const { customer_portal_url: _dropped, ...missing } = data
    expect(subscriptionSnapshotSchema.safeParse(missing).success).toBe(false)
  })
  it('parses the finance.invoice.paid fixture data and refuses a zero quantity', () => {
    const invoice = fixture('finance.invoice.paid').event.data
    expect(invoicePaidSchema.parse(invoice)).toEqual(invoice)
    expect(invoicePaidSchema.safeParse({ ...invoice, lines: [{ product_code: null, quantity: 0 }] }).success).toBe(false)
  })
})

describe('handler registry', () => {
  const handler = (type: string): EventHandler<unknown> => ({ type, data: z.unknown(), handle: async () => {} })
  it('registers no handler while the billing source is not configured', () => {
    const registered = eventHandlers({ config: {} } as EventHandlerContext)
    expect(registered).toEqual([])
    expect(handlerRegistry(registered).size).toBe(0)
  })
  it('keeps one handler per valid type', () => {
    expect([...handlerRegistry([handler('subscription.created'), handler('finance.invoice.paid')]).keys()]).toEqual(['subscription.created', 'finance.invoice.paid'])
  })
  it('refuses a duplicate or malformed type at construction', () => {
    expect(() => handlerRegistry([handler('subscription.created'), handler('subscription.created')])).toThrow(/more than one handler/)
    expect(() => handlerRegistry([handler('Subscription')])).toThrow(/not a valid event type/)
  })
  it('accepts only a short fixed reason for a refusal', () => {
    expect(new EventRejected('stale_customer').reason).toBe('stale_customer')
    expect(() => new EventRejected('Not a code')).toThrow()
    expect(() => new EventRejected('x'.repeat(41))).toThrow()
  })
})
