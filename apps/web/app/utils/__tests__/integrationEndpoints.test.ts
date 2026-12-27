import { describe, expect, it } from 'vitest'
import type { IntegrationEndpoint } from '@liwan/contracts'
import {
  canRedeliverTo,
  deliveryErrorLabel,
  endpointCreateBodyFor,
  endpointDraftChanged,
  endpointServerField,
  endpointUpdateBodyFor,
  eventIdFilter,
  groupEventTypes,
  integrationEventOwnerLabel,
  integrationEventTypeLabel,
  shortEventId,
} from '../integrationEndpoints'

const t = (key: string, params?: Record<string, unknown>) => (params ? `${key}:${JSON.stringify(params)}` : key)
const known = new Set(['integrations.endpoints.eventType.finance.invoice.paid', 'integrations.endpoints.owner.liwan_finance', 'integrations.endpoints.deliveries.error.timeout'])
const te = (key: string) => known.has(key)

const endpoint: IntegrationEndpoint = {
  id: 1, company_id: 1, name: 'نظام المحاسبة', url: 'https://accounting.example.com/events', event_types: ['finance.invoice.paid', 'subscription.created'],
  active: true, state: 'active', consecutive_failures: 0, last_success_at: null, disabled_at: null,
}
const draft = (patch = {}) => ({ name: endpoint.name, url: endpoint.url, eventTypes: [...endpoint.event_types], ...patch })

describe('endpointCreateBodyFor', () => {
  it('builds the body with a trimmed address', () => {
    expect(endpointCreateBodyFor({ name: 'محاسبة', url: ' https://a.example.com/e ', eventTypes: ['finance.invoice.paid'] })).toEqual({
      body: { name: 'محاسبة', url: 'https://a.example.com/e', event_types: ['finance.invoice.paid'] },
    })
  })

  it('names each field that fails the contract schema', () => {
    expect(endpointCreateBodyFor({ name: ' ', url: 'http://a.example.com', eventTypes: [] })).toEqual({
      errors: { name: 'required', url: 'urlInvalid', event_types: 'eventTypesRequired' },
    })
    expect(endpointCreateBodyFor({ name: 'x', url: 'not a url', eventTypes: ['finance.invoice.paid'] })).toEqual({ errors: { url: 'urlInvalid' } })
    expect(endpointCreateBodyFor({ name: 'x', url: 'https://a.example.com', eventTypes: ['Bad Type'] })).toEqual({ errors: { event_types: 'eventTypesRequired' } })
  })
})

describe('endpointUpdateBodyFor', () => {
  it('sends only what changed, and an empty body when nothing did', () => {
    expect(endpointUpdateBodyFor(endpoint, draft())).toEqual({ body: {} })
    expect(endpointUpdateBodyFor(endpoint, draft({ name: 'نظام جديد', url: 'https://b.example.com/e' }))).toEqual({ body: { name: 'نظام جديد', url: 'https://b.example.com/e' } })
  })

  it('treats the same event types in another order as no change and sends the new set otherwise', () => {
    expect(endpointUpdateBodyFor(endpoint, draft({ eventTypes: ['subscription.created', 'finance.invoice.paid'] }))).toEqual({ body: {} })
    expect(endpointUpdateBodyFor(endpoint, draft({ eventTypes: ['subscription.created'] }))).toEqual({ body: { event_types: ['subscription.created'] } })
  })

  it('names a refusable draft instead of building a body', () => {
    expect(endpointUpdateBodyFor(endpoint, draft({ name: ' ', url: 'http://x.example.com', eventTypes: [] }))).toEqual({
      errors: { name: 'required', url: 'urlInvalid', event_types: 'eventTypesRequired' },
    })
  })
})

describe('endpointDraftChanged', () => {
  it('is true for any field that differs, also a refusable one, and false for an untouched draft', () => {
    expect(endpointDraftChanged(endpoint, draft())).toBe(false)
    expect(endpointDraftChanged(endpoint, draft({ name: ' ' }))).toBe(true)
    expect(endpointDraftChanged(endpoint, draft({ url: 'https://b.example.com' }))).toBe(true)
    expect(endpointDraftChanged(endpoint, draft({ eventTypes: [] }))).toBe(true)
    expect(endpointDraftChanged(endpoint, draft({ eventTypes: [...endpoint.event_types].reverse() }))).toBe(false)
  })
})

describe('groupEventTypes', () => {
  const items = [
    { type: 'subscription.updated', owner: 'liwan_subscriptions' },
    { type: 'finance.invoice.paid', owner: 'liwan_finance' },
    { type: 'subscription.created', owner: 'liwan_subscriptions' },
  ]

  it('groups by owner and sorts owners and types', () => {
    expect(groupEventTypes(items)).toEqual([
      { owner: 'liwan_finance', items: [{ type: 'finance.invoice.paid', owner: 'liwan_finance' }] },
      { owner: 'liwan_subscriptions', items: [{ type: 'subscription.created', owner: 'liwan_subscriptions' }, { type: 'subscription.updated', owner: 'liwan_subscriptions' }] },
    ])
  })

  it('closes the list with the selected types no application offers now', () => {
    const groups = groupEventTypes(items, ['finance.invoice.paid', 'hr.leave.approved', 'hr.leave.approved'])
    expect(groups.at(-1)).toEqual({ owner: '', items: [{ type: 'hr.leave.approved', owner: '' }] })
    expect(groupEventTypes([], [])).toEqual([])
  })
})

describe('labels', () => {
  it('words a known type and owner and shows the code of an unknown one', () => {
    expect(integrationEventTypeLabel('finance.invoice.paid', t, te)).toBe('integrations.endpoints.eventType.finance.invoice.paid')
    expect(integrationEventTypeLabel('hr.leave.approved', t, te)).toBe('hr.leave.approved')
    expect(integrationEventOwnerLabel('liwan_finance', t, te)).toBe('integrations.endpoints.owner.liwan_finance')
    expect(integrationEventOwnerLabel('liwan_x', t, te)).toBe('liwan_x')
    expect(integrationEventOwnerLabel('', t, te)).toBe('integrations.endpoints.form.unavailable')
  })

  it('words an http failure with its status, a known class by its key and keeps an unknown class', () => {
    expect(deliveryErrorLabel('http_503', t, te)).toBe('integrations.endpoints.deliveries.error.http:{"status":"503"}')
    expect(deliveryErrorLabel('timeout', t, te)).toBe('integrations.endpoints.deliveries.error.timeout')
    expect(deliveryErrorLabel('future_class', t, te)).toBe('future_class')
  })
})

describe('log helpers', () => {
  it('shortens an event id to eight characters', () => {
    expect(shortEventId('3f2b8c4e-1d5a-4e7b-9c3a-2b6d8e0f1a47')).toBe('3f2b8c4e')
  })

  it('applies an event id filter only for a whole id, lowercased', () => {
    expect(eventIdFilter(' 3F2B8C4E-1D5A-4E7B-9C3A-2B6D8E0F1A47 ')).toBe('3f2b8c4e-1d5a-4e7b-9c3a-2b6d8e0f1a47')
    expect(eventIdFilter('3f2b8c4e')).toBeUndefined()
    expect(eventIdFilter('3f2b8c4e-1d5a-1e7b-9c3a-2b6d8e0f1a47')).toBeUndefined()
    expect(eventIdFilter('3f2b8c4e-1d5a-4e7b-cc3a-2b6d8e0f1a47')).toBeUndefined()
    expect(eventIdFilter('')).toBeUndefined()
  })

  it('allows a redeliver to an active endpoint and to one the list does not hold yet, never to a switched-off one', () => {
    expect(canRedeliverTo({ state: 'active' })).toBe(true)
    expect(canRedeliverTo(undefined)).toBe(true)
    expect(canRedeliverTo({ state: 'disabled' })).toBe(false)
    expect(canRedeliverTo({ state: 'disabled_failing' })).toBe(false)
  })

  it('reads the field a server 422 names', () => {
    expect(endpointServerField('url')).toBe('url')
    expect(endpointServerField('event_types[0]')).toBe('event_types')
    expect(endpointServerField(undefined)).toBeNull()
  })
})
