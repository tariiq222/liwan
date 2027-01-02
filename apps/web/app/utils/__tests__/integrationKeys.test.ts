import { describe, expect, it } from 'vitest'
import type { IntegrationKey, IntegrationKeyScopeOption } from '@liwan/contracts'
import { chosenBindingModel, createBodyFor, integrationKeyPrefixLabel, integrationKeyRelativeTime, updateBodyFor, type IntegrationKeyDraft } from '../integrationKeys'

const options: IntegrationKeyScopeOption[] = [
  { key: 'crm.leads.create', binding_model: 'crm.lead.intake', needs_customer: false },
  { key: 'helpdesk.tickets.create', binding_model: 'helpdesk.intake', needs_customer: true },
  { key: 'subscriptions.read', binding_model: null, needs_customer: false },
]
const draft = (patch: Partial<IntegrationKeyDraft> = {}): IntegrationKeyDraft => ({ name: 'موقع الشركة', scopes: ['subscriptions.read'], boundRecordId: null, customerId: null, rateLimit: '60', ...patch })

describe('createBodyFor', () => {
  it('builds a secret key body without kind and origins', () => {
    expect(createBodyFor(draft(), options)).toEqual({ body: { name: 'موقع الشركة', scopes: ['subscriptions.read'], bound_record: null, customer_id: null, rate_limit_per_minute: 60 } })
  })

  it('sends the bound record of the chosen scope and names a rate limit out of range', () => {
    expect(createBodyFor(draft({ scopes: ['crm.leads.create'], boundRecordId: 4 }), options)).toEqual({ body: expect.objectContaining({ bound_record: { model: 'crm.lead.intake', id: 4 } }) })
    expect(createBodyFor(draft({ rateLimit: '601' }), options)).toEqual({ errors: { rate_limit_per_minute: 'rateLimitRange' } })
  })

  it('needs the customer of a ticket key and sends none for any other key', () => {
    expect(createBodyFor(draft({ scopes: ['helpdesk.tickets.create'], boundRecordId: 2 }), options)).toEqual({ errors: expect.objectContaining({ customer_id: 'customerRequired' }) })
    expect(createBodyFor(draft({ scopes: ['helpdesk.tickets.create'], boundRecordId: 2, customerId: 9 }), options)).toEqual({ body: expect.objectContaining({ customer_id: 9 }) })
    expect(createBodyFor(draft({ customerId: 9 }), options)).toEqual({ body: expect.objectContaining({ customer_id: null }) })
  })

  it('refuses scopes that need two different bindings, and an empty name or scope list', () => {
    expect(chosenBindingModel(options, ['crm.leads.create', 'helpdesk.tickets.create'])).toBe('conflict')
    expect(createBodyFor(draft({ scopes: ['crm.leads.create', 'helpdesk.tickets.create'] }), options)).toEqual({ errors: { scopes: 'bindingConflict' } })
    expect(createBodyFor(draft({ name: ' ', scopes: [] }), options)).toEqual({ errors: expect.objectContaining({ name: 'required', scopes: 'scopesRequired' }) })
  })
})

describe('updateBodyFor', () => {
  const key = { name: 'مفتاح', rate_limit_per_minute: 60 } as IntegrationKey
  it('sends only what changed', () => {
    expect(updateBodyFor(key, { name: 'مفتاح', rateLimit: '60' })).toEqual({ body: {} })
    expect(updateBodyFor(key, { name: 'جديد', rateLimit: '90' })).toEqual({ body: { name: 'جديد', rate_limit_per_minute: 90 } })
  })
  it('refuses bad values', () => {
    expect(updateBodyFor(key, { name: ' ', rateLimit: '0' })).toEqual({ errors: expect.objectContaining({ name: 'required', rate_limit_per_minute: 'rateLimitRange' }) })
  })
})

describe('presentation helpers', () => {
  it('masks the prefix to four characters', () => expect(integrationKeyPrefixLabel('abcdEFGHijkl')).toBe('liwan_sk_abcd…'))
  it('words an age relative to now', () => expect(integrationKeyRelativeTime('2030-01-13T10:00:00Z', Date.parse('2030-01-15T10:00:00Z'), 'en')).toBe('2 days ago'))
})
