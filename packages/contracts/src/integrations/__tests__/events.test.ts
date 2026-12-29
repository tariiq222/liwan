/// <reference types="node" />
import { createHmac, timingSafeEqual } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import {
  BROWSER_SAFE_SCOPES,
  DELIVERY_RETRY_WINDOW_HOURS,
  EventTypeV1Schema,
  EventV1Schema,
  IntegrationDeliverySchema,
  IntegrationEndpointSchema,
  IntegrationKeyCreateSchema,
  IntegrationKeyScopeSchema,
  IntegrationKeySchema,
  IntegrationKeyListSchema,
  IntegrationKeyWithValueSchema,
  SIGNATURE_HEADER,
  SIGNATURE_TOLERANCE_SECONDS,
  parseSignatureHeader,
} from '../index'

interface Fixture {
  event: { type: string, data: Record<string, unknown> }
  signed: { secret: string, t: number, body: string, header: string }
}

const eventsDir = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'fixtures', 'events')
const TYPES = EventTypeV1Schema.options
const fixtures = Object.fromEntries(TYPES.map(type => [type, JSON.parse(readFileSync(join(eventsDir, `${type}.json`), 'utf8')) as Fixture]))

/** The receiver rules of the spec: raw bytes, HMAC-SHA256, constant-time compare, tolerance in both directions. */
function verify(secret: string, rawBody: Buffer, header: string, now: number): boolean {
  const parsed = parseSignatureHeader(header)
  if (!parsed || Math.abs(now - parsed.t) > SIGNATURE_TOLERANCE_SECONDS) return false
  const expected = createHmac('sha256', secret).update(Buffer.concat([Buffer.from(`${parsed.t}.`), rawBody])).digest()
  return parsed.v1.some((candidate) => {
    if (!/^[0-9a-f]{64}$/.test(candidate)) return false
    const given = Buffer.from(candidate, 'hex')
    return given.length === expected.length && timingSafeEqual(given, expected)
  })
}

const SNAPSHOT_KEYS = ['admin', 'company_profile', 'covered_until', 'customer', 'customer_portal_url', 'cycle', 'delivery_state',
  'external_ref', 'founding_ends_on', 'id', 'lines', 'renewal_date', 'revision', 'status', 'updated_at']
const NESTED_KEYS: Record<string, string[]> = {
  customer: ['external_ref', 'id'],
  company_profile: ['address', 'commercial_registration', 'email', 'legal_name', 'logo_url', 'name', 'phone', 'tax_number'],
  admin: ['login', 'name'],
}
const ADDRESS_KEYS = ['city', 'country_code', 'postal_code', 'street']
const LINE_KEYS = ['free_until', 'product_code', 'quantity']

describe('event fixtures', () => {
  it('has one fixture per catalogue v1 type, and each parses with EventV1Schema', () => {
    expect(TYPES).toEqual(['subscription.created', 'subscription.updated', 'subscription.ended', 'finance.invoice.paid'])
    for (const type of TYPES) {
      const { event, signed } = fixtures[type]!
      expect(event.type).toBe(type)
      expect(EventV1Schema.safeParse(event).error?.issues ?? []).toEqual([])
      expect(JSON.parse(signed.body)).toEqual(event)
    }
  })

  it('carries exactly the SubscriptionSnapshot keys of the spec in the subscription events', () => {
    for (const type of ['subscription.created', 'subscription.updated', 'subscription.ended']) {
      const data = fixtures[type]!.event.data as Record<string, Record<string, unknown> & unknown[]>
      // One fixture has a chosen workspace address; without one the key is left out.
      expect(Object.keys(data).sort()).toEqual([...SNAPSHOT_KEYS, ...(type === 'subscription.updated' ? ['workspace_slug'] : [])].sort())
      for (const [key, keys] of Object.entries(NESTED_KEYS)) expect(Object.keys(data[key]!).sort()).toEqual(keys)
      expect(Object.keys(data.company_profile!.address as object).sort()).toEqual(ADDRESS_KEYS)
      for (const line of data.lines!) expect(Object.keys(line as object).sort()).toEqual(LINE_KEYS)
    }
  })

  it('refuses an envelope with an extra key, an uppercase id or a time with an offset', () => {
    const { event } = fixtures['finance.invoice.paid']!
    expect(EventV1Schema.safeParse({ ...event, extra: 1 }).success).toBe(false)
    expect(EventV1Schema.safeParse({ ...event, id: (event as unknown as { id: string }).id.toUpperCase() }).success).toBe(false)
    expect(EventV1Schema.safeParse({ ...event, occurred_at: '2027-03-02T15:30:00+03:00' }).success).toBe(false)
    expect(EventV1Schema.safeParse({ ...event, type: 'finance.invoice.unknown' }).success).toBe(false)
  })
})

describe('redacted events', () => {
  const PERSONAL = ['CUST-0318', 'شركة الرواد', '300000000000003', '1010000000', 'طريق الملك فهد', 'الرياض', '12211', '+966500000001',
    'rowad', 'سارة', 'tok_fixture_only']

  for (const type of TYPES) {
    it(`${type}: parses with EventV1Schema, keeps the envelope and carries no personal value`, () => {
      const text = readFileSync(join(eventsDir, 'redacted', `${type}.json`), 'utf8')
      const { event } = JSON.parse(text) as Pick<Fixture, 'event'>
      expect(EventV1Schema.safeParse(event).error?.issues ?? []).toEqual([])
      const { data, ...envelope } = event
      const { data: original, ...originalEnvelope } = fixtures[type]!.event
      expect(envelope).toEqual(originalEnvelope)
      expect(Object.keys(data)).toEqual(Object.keys(original))
      expect(PERSONAL.filter(value => JSON.stringify(original).includes(value)).length).toBeGreaterThan(0)
      expect(PERSONAL.filter(value => text.includes(value))).toEqual([])
    })
  }
})

describe('signature', () => {
  it('names the header and the windows of the spec', () => {
    expect(SIGNATURE_HEADER).toBe('Liwan-Signature')
    expect(SIGNATURE_TOLERANCE_SECONDS).toBe(300)
    expect(DELIVERY_RETRY_WINDOW_HOURS).toBe(24)
  })

  for (const type of TYPES) {
    it(`${type}: verifies at t and at the edges, refuses a tampered body and +-301 s`, () => {
      const { secret, t, body, header } = fixtures[type]!.signed
      const raw = Buffer.from(body, 'utf8')
      expect(verify(secret, raw, header, t)).toBe(true)
      expect(verify(secret, raw, header, t + 300)).toBe(true)
      expect(verify(secret, raw, header, t - 300)).toBe(true)
      expect(verify(secret, raw, header, t + 301)).toBe(false)
      expect(verify(secret, raw, header, t - 301)).toBe(false)
      const tampered = Buffer.from(raw)
      tampered[tampered.length - 2] = tampered[tampered.length - 2]! ^ 1
      expect(verify(secret, tampered, header, t)).toBe(false)
      expect(verify('whsec_another_test_value', raw, header, t)).toBe(false)
    })
  }

  it('refuses a wrong-length or non-hex v1 without throwing', () => {
    const { secret, t, body, header } = fixtures['subscription.created']!.signed
    const raw = Buffer.from(body, 'utf8')
    const v1 = header.split('v1=')[1]!
    for (const bad of [v1.slice(2), `${v1}00`, `${v1.slice(1)}z`, v1.toUpperCase(), '']) {
      expect(() => verify(secret, raw, `t=${t},v1=${bad}`, t)).not.toThrow()
      expect(verify(secret, raw, `t=${t},v1=${bad}`, t)).toBe(false)
    }
  })

  it('accepts a rotation header where only the second v1 matches', () => {
    const { secret, t, body, header } = fixtures['finance.invoice.paid']!.signed
    const v1 = header.split('v1=')[1]!
    expect(verify(secret, Buffer.from(body, 'utf8'), `t=${t},v1=${'0'.repeat(64)},v1=${v1}`, t)).toBe(true)
  })

  it('parses the header grammar', () => {
    expect(parseSignatureHeader('t=12,v1=ab')).toEqual({ t: 12, v1: ['ab'] })
    expect(parseSignatureHeader('t=12, v0=x ,v1=ab,v1=cd')).toEqual({ t: 12, v1: ['ab', 'cd'] })
    expect(parseSignatureHeader(' t = 12 ,  v1 = ab ')).toEqual({ t: 12, v1: ['ab'] })
    expect(parseSignatureHeader('t=0,v1=ab')).toEqual({ t: 0, v1: ['ab'] })
    for (const bad of ['', 'v1=ab', 't=12', 't=1,t=2,v1=ab', 't=-1,v1=ab', 't=1.5,v1=ab', 't=012,v1=ab', 't=00,v1=ab', 't=+1,v1=ab',
      't=12,v1=a,v1=b,v1=c', 't=12,v1', ' =x,t=12,v1=ab', 'garbage']) {
      expect(parseSignatureHeader(bad)).toBeNull()
    }
  })
})

const ENDPOINT = {
  id: 1, company_id: 1, name: 'Control plane', url: 'https://cp.example.com/v1/events', event_types: ['subscription.created'], active: true,
  state: 'active', consecutive_failures: 0, last_success_at: null, disabled_at: null,
}
const DELIVERY = {
  id: 1, event_id: '6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f', endpoint_id: 1, event_type: 'subscription.created', attempt: 1,
  manual: false, attempted_at: '2026-12-21T09:00:01Z', status: 'failed', http_status: 503, duration_ms: 120, error: 'http_503',
  next_attempt_at: '2026-12-21T09:01:01Z',
}

describe('endpoints and delivery log', () => {
  it('parses an endpoint and keeps active equal to the state', () => {
    expect(IntegrationEndpointSchema.parse(ENDPOINT)).toEqual(ENDPOINT)
    expect(IntegrationEndpointSchema.safeParse({ ...ENDPOINT, state: 'disabled_failing' }).success).toBe(false)
    expect(IntegrationEndpointSchema.safeParse({ ...ENDPOINT, url: 'http://cp.example.com/v1/events' }).success).toBe(false)
    expect(IntegrationEndpointSchema.safeParse({ ...ENDPOINT, event_types: [] }).success).toBe(false)
  })

  it('parses a delivery row and accepts only a fixed error class', () => {
    expect(IntegrationDeliverySchema.parse(DELIVERY)).toEqual(DELIVERY)
    for (const error of ['timeout', 'tls', 'connect', 'dns', 'blocked_address', null]) {
      expect(IntegrationDeliverySchema.safeParse({ ...DELIVERY, error }).success).toBe(true)
    }
    for (const error of ['HTTP 503', 'http_99', 'http_600', 'timeout: body', '<html>', '']) {
      expect(IntegrationDeliverySchema.safeParse({ ...DELIVERY, error }).success).toBe(false)
    }
    expect(IntegrationDeliverySchema.safeParse({ ...DELIVERY, attempt: 0 }).success).toBe(false)
  })
})

const VALUE = `liwan_pk_${'A'.repeat(43)}`
const PUBLISHABLE = {
  id: 7, company_id: 1, name: 'Website form', kind: 'publishable', prefix: 'AAAAAAAAAAAA', scopes: ['crm.leads.create'],
  bound_record: { model: 'crm.lead.intake', id: 3 }, customer: null, rate_limit_per_minute: 60, allowed_origins: ['https://www.example.com'],
  active: true, created_at: '2026-12-21T09:00:00Z', last_used_at: null, rotated_at: null,
}
const SECRET = { ...PUBLISHABLE, id: 8, name: 'Control plane', kind: 'secret', scopes: ['subscriptions.read'], bound_record: null, allowed_origins: null }

describe('integration keys', () => {
  it('lists exactly the v1 scopes of the spec and one browser-safe scope', () => {
    expect(IntegrationKeyScopeSchema.options).toEqual([
      'crm.leads.create', 'helpdesk.tickets.create', 'subscriptions.read', 'subscriptions.delivery.write',
      'subscriptions.usage.write', 'subscriptions.founding.execute', 'crm.leads.reference.write', 'finance.paid_invoices.read',
    ])
    expect(BROWSER_SAFE_SCOPES).toEqual(['crm.leads.create'])
  })

  it('supports founding execution on strict secret key create and list contracts only', () => {
    const scopes = ['subscriptions.founding.execute']
    const key = { ...SECRET, scopes }
    const create = { name: 'Workspace setup', kind: 'secret', scopes }
    expect(IntegrationKeyCreateSchema.parse(create).scopes).toEqual(scopes)
    expect(IntegrationKeyListSchema.parse({ items: [key], total: 1 }).items[0]).toEqual(key)
    expect(IntegrationKeyCreateSchema.safeParse({ ...create, extra: true }).success).toBe(false)
    expect(IntegrationKeyListSchema.safeParse({ items: [{ ...key, extra: true }], total: 1 }).success).toBe(false)
    expect(IntegrationKeyListSchema.safeParse({ items: [key], total: 1, extra: true }).success).toBe(false)
    expect(IntegrationKeySchema.safeParse({ ...PUBLISHABLE, scopes }).success).toBe(false)
    expect(IntegrationKeyCreateSchema.safeParse({ ...create, kind: 'publishable', bound_record: PUBLISHABLE.bound_record, allowed_origins: PUBLISHABLE.allowed_origins }).success).toBe(false)
  })

  it('parses both kinds and the shown-once value', () => {
    expect(IntegrationKeySchema.parse(PUBLISHABLE)).toEqual(PUBLISHABLE)
    expect(IntegrationKeySchema.parse(SECRET)).toEqual(SECRET)
    expect(IntegrationKeyWithValueSchema.parse({ key: PUBLISHABLE, value: VALUE }).value).toBe(VALUE)
    expect(IntegrationKeyWithValueSchema.safeParse({ key: PUBLISHABLE, value: 'liwan_pk_short' }).success).toBe(false)
  })

  it('refuses a publishable key with a non-browser scope, without origins or without a binding', () => {
    for (const bad of [
      { ...PUBLISHABLE, scopes: ['crm.leads.create', 'subscriptions.read'] },
      { ...PUBLISHABLE, allowed_origins: null },
      { ...PUBLISHABLE, bound_record: null },
    ]) expect(IntegrationKeySchema.safeParse(bad).success).toBe(false)
  })

  it('refuses an origin with a path, a wildcard, http, uppercase or a trailing slash', () => {
    for (const origin of ['https://www.example.com/form', 'https://*.example.com', 'http://www.example.com', 'https://WWW.example.com', 'https://www.example.com/']) {
      expect(IntegrationKeySchema.safeParse({ ...PUBLISHABLE, allowed_origins: [origin] }).success).toBe(false)
    }
    expect(IntegrationKeySchema.safeParse({ ...PUBLISHABLE, allowed_origins: ['https://www.example.com:8443'] }).success).toBe(true)
    expect(IntegrationKeySchema.safeParse({ ...PUBLISHABLE, allowed_origins: Array(21).fill('https://a.example.com') }).success).toBe(false)
  })

  it('refuses a secret key with origins and a rate limit outside 1..600', () => {
    expect(IntegrationKeySchema.safeParse({ ...SECRET, allowed_origins: ['https://www.example.com'] }).success).toBe(false)
    expect(IntegrationKeySchema.safeParse({ ...SECRET, rate_limit_per_minute: 601 }).success).toBe(false)
    expect(IntegrationKeySchema.safeParse({ ...SECRET, rate_limit_per_minute: 0 }).success).toBe(false)
  })

  it('requires a customer on a ticket key and refuses one on any other key', () => {
    const ticketKey = { ...SECRET, scopes: ['helpdesk.tickets.create'], bound_record: { model: 'helpdesk.intake', id: 2 }, customer: { id: 318, name: 'Customer Co' } }
    expect(IntegrationKeySchema.parse(ticketKey)).toEqual(ticketKey)
    expect(IntegrationKeySchema.safeParse({ ...ticketKey, customer: { id: 318, name: null } }).success).toBe(true)
    expect(IntegrationKeySchema.safeParse({ ...ticketKey, customer: null }).success).toBe(false)
    expect(IntegrationKeySchema.safeParse({ ...PUBLISHABLE, customer: ticketKey.customer }).success).toBe(false)
    expect(IntegrationKeySchema.safeParse({ ...SECRET, customer: ticketKey.customer }).success).toBe(false)
  })

  it('shows the company on a read and takes none on create', () => {
    const { company_id: _company, ...withoutCompany } = PUBLISHABLE
    expect(IntegrationKeySchema.safeParse(withoutCompany).success).toBe(false)
    expect(IntegrationKeyCreateSchema.safeParse({ name: 'CP', kind: 'secret', scopes: ['subscriptions.read'], company_id: 1 }).success).toBe(false)
  })

  it('fills the create defaults and applies the same kind rules', () => {
    expect(IntegrationKeyCreateSchema.parse({ name: 'CP', kind: 'secret', scopes: ['subscriptions.read'] }))
      .toEqual({ name: 'CP', kind: 'secret', scopes: ['subscriptions.read'], bound_record: null, customer_id: null, rate_limit_per_minute: 60, allowed_origins: null })
    expect(IntegrationKeyCreateSchema.safeParse({ name: 'T', kind: 'secret', scopes: ['helpdesk.tickets.create'] }).success).toBe(false)
    expect(IntegrationKeyCreateSchema.safeParse({ name: 'Site', kind: 'publishable', scopes: ['crm.leads.create'] }).success).toBe(false)
  })
})
