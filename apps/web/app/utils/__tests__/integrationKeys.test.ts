import { describe, expect, it } from 'vitest'
import type { IntegrationKey, IntegrationKeyScopeOption } from '@liwan/contracts'
import { chosenBindingModel, createBodyFor, integrationKeyPrefixLabel, integrationKeyRelativeTime, parseOrigins, scopesForKind, updateBodyFor, type IntegrationKeyDraft } from '../integrationKeys'

const options: IntegrationKeyScopeOption[] = [
  { key: 'crm.leads.create', browser_safe: true, binding_model: 'crm.lead.intake', needs_customer: false },
  { key: 'helpdesk.tickets.create', browser_safe: false, binding_model: 'helpdesk.intake', needs_customer: true },
  { key: 'subscriptions.founding.execute', browser_safe: false, binding_model: null, needs_customer: false },
  { key: 'subscriptions.read', browser_safe: false, binding_model: null, needs_customer: false },
]
const draft = (patch: Partial<IntegrationKeyDraft> = {}): IntegrationKeyDraft => ({ name: 'موقع الشركة', kind: 'secret', scopes: ['subscriptions.read'], boundRecordId: null, customerId: null, rateLimit: '60', originsText: '', ...patch })

describe('createBodyFor', () => {
  it('builds a secret key body with no origins and no binding', () => {
    expect(createBodyFor(draft(), options)).toEqual({ body: expect.objectContaining({ kind: 'secret', bound_record: null, customer_id: null, allowed_origins: null, rate_limit_per_minute: 60 }) })
  })

  it('creates a founding execution secret key and rejects it on a publishable draft', () => {
    expect(createBodyFor(draft({ scopes: ['subscriptions.founding.execute'] }), options)).toEqual({ body: expect.objectContaining({ kind: 'secret', scopes: ['subscriptions.founding.execute'] }) })
    expect(createBodyFor(draft({ kind: 'publishable', scopes: ['crm.leads.create', 'subscriptions.founding.execute'], boundRecordId: 4, originsText: 'https://shop.example.com' }), options)).toEqual({ errors: { scopes: 'scopeNotBrowserSafe' } })
    expect(scopesForKind(options, 'secret').map(option => option.key)).toContain('subscriptions.founding.execute')
  })

  it('needs origins and a bound record for a publishable key', () => {
    const result = createBodyFor(draft({ kind: 'publishable', scopes: ['crm.leads.create'] }), options)
    expect(result).toEqual({ errors: expect.objectContaining({ allowed_origins: 'originsRequired', bound_record: 'bindingRequired' }) })
    const ok = createBodyFor(draft({ kind: 'publishable', scopes: ['crm.leads.create'], boundRecordId: 4, originsText: 'https://shop.example.com\nhttps://shop.example.com, https://b.example.com' }), options)
    expect(ok).toEqual({ body: expect.objectContaining({ bound_record: { model: 'crm.lead.intake', id: 4 }, allowed_origins: ['https://shop.example.com', 'https://b.example.com'] }) })
  })

  it('names a bad origin and a rate limit out of range', () => {
    const result = createBodyFor(draft({ kind: 'publishable', scopes: ['crm.leads.create'], boundRecordId: 4, originsText: 'http://shop.example.com/x', rateLimit: '601' }), options)
    expect(result).toEqual({ errors: expect.objectContaining({ allowed_origins: 'originInvalid', rate_limit_per_minute: 'rateLimitRange' }) })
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
  const key = { name: 'مفتاح', kind: 'publishable', rate_limit_per_minute: 60, allowed_origins: ['https://a.example.com'] } as IntegrationKey
  it('sends only what changed', () => {
    expect(updateBodyFor(key, { name: 'مفتاح', rateLimit: '60', originsText: 'https://a.example.com' })).toEqual({ body: {} })
    expect(updateBodyFor(key, { name: 'جديد', rateLimit: '90', originsText: 'https://a.example.com\nhttps://b.example.com' })).toEqual({ body: { name: 'جديد', rate_limit_per_minute: 90, allowed_origins: ['https://a.example.com', 'https://b.example.com'] } })
  })
  it('leaves the origins of a secret key alone and refuses bad values', () => {
    expect(updateBodyFor({ ...key, kind: 'secret', allowed_origins: null }, { name: 'مفتاح', rateLimit: '60', originsText: 'https://x.example.com' })).toEqual({ body: {} })
    expect(updateBodyFor(key, { name: ' ', rateLimit: '0', originsText: 'https://a.example.com' })).toEqual({ errors: expect.objectContaining({ name: 'required', rate_limit_per_minute: 'rateLimitRange' }) })
  })
})

describe('presentation helpers', () => {
  it('masks the prefix to four characters', () => expect(integrationKeyPrefixLabel({ kind: 'secret', prefix: 'abcdEFGHijkl' })).toBe('liwan_sk_abcd…'))
  it('offers a publishable key the browser-safe scopes only', () => expect(scopesForKind(options, 'publishable').map(option => option.key)).toEqual(['crm.leads.create']))
  it('splits origins and drops blanks and repeats', () => expect(parseOrigins(' a ,b\n\na a ')).toEqual(['a', 'b']))
  it('words an age relative to now', () => expect(integrationKeyRelativeTime('2030-01-13T10:00:00Z', Date.parse('2030-01-15T10:00:00Z'), 'en')).toBe('2 days ago'))
})
