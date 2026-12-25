/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import {
  IntegrationKeyCreateSchema,
  PaidInvoicePullItemSchema,
  PaidInvoicePullQuerySchema,
  PaidInvoicePullResponseSchema,
} from '../index'

const fixture = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'fixtures', 'events', 'finance.invoice.paid.json')
const data = (JSON.parse(readFileSync(fixture, 'utf8')) as { event: { data: Record<string, unknown> } }).event.data
const ITEM = { announced_at: '2027-03-02T12:30:00Z', data }
const SINCE = '2027-03-01T00:00:00Z'

describe('paid invoices pull', () => {
  it('parses the event fixture data inside an item and a page', () => {
    expect(PaidInvoicePullItemSchema.parse(ITEM)).toEqual(ITEM)
    expect(PaidInvoicePullResponseSchema.parse({ items: [ITEM], total: 1 })).toEqual({ items: [ITEM], total: 1 })
  })

  it('refuses an extra key on the item, the page, the data and the query', () => {
    expect(PaidInvoicePullItemSchema.safeParse({ ...ITEM, extra: 1 }).success).toBe(false)
    expect(PaidInvoicePullResponseSchema.safeParse({ items: [ITEM], total: 1, extra: 1 }).success).toBe(false)
    expect(PaidInvoicePullItemSchema.safeParse({ ...ITEM, data: { ...data, extra: 1 } }).success).toBe(false)
    expect(PaidInvoicePullQuerySchema.safeParse({ updated_since: SINCE, offset: '0' }).success).toBe(false)
  })

  it('fills the query defaults and keeps its bounds', () => {
    expect(PaidInvoicePullQuerySchema.parse({ updated_since: SINCE })).toEqual({ updated_since: SINCE, after_id: 0, limit: 100 })
    expect(PaidInvoicePullQuerySchema.parse({ updated_since: SINCE, after_id: '7781', limit: '200' }))
      .toEqual({ updated_since: SINCE, after_id: 7781, limit: 200 })
    for (const bad of [{}, { updated_since: '2027-03-01T03:00:00+03:00' }, { updated_since: SINCE, after_id: '-1' },
      { updated_since: SINCE, limit: '0' }, { updated_since: SINCE, limit: '201' }]) {
      expect(PaidInvoicePullQuerySchema.safeParse(bad).success).toBe(false)
    }
  })

  it('gives its scope to an unbound secret key and never to a publishable key', () => {
    const scopes = ['finance.paid_invoices.read']
    expect(IntegrationKeyCreateSchema.safeParse({ name: 'CP', kind: 'secret', scopes }).success).toBe(true)
    expect(IntegrationKeyCreateSchema.safeParse({
      name: 'Site', kind: 'publishable', scopes, bound_record: { model: 'crm.lead.intake', id: 3 }, allowed_origins: ['https://www.example.com'],
    }).success).toBe(false)
  })
})
