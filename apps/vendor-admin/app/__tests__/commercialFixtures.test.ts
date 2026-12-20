import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { catalogReleaseSchema, invoiceSchema, orderSchema, paymentAttemptSchema, paymentMethodViewSchema, subscriptionRevisionSchema } from '@liwan/commercial-contracts'
import { handleCommercial } from '../../e2e/commercial-mock-routes.mjs'

// The stub control plane serves these records to the mock e2e. They must be valid wire shapes, or a
// page spec would pass against data the real control plane can never send.
const fixtures = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../e2e/commercial-fixtures.json'), 'utf8'))

describe('commercial e2e fixtures', () => {
  it('invoices, releases, orders, attempts and what a subscription runs on parse with the contract schemas', () => {
    // The vendor list adds the customer's name next to the exact customer-facing invoice.
    for (const { customer_name: name, ...invoice } of fixtures.invoices.items) expect(() => invoiceSchema.parse(invoice), invoice.id).not.toThrow()
    for (const { created_at: _created, ...release } of fixtures.releases) expect(() => catalogReleaseSchema.parse(release), release.id).not.toThrow()
    for (const { subscription } of fixtures.customers.items) if (subscription) expect(() => subscriptionRevisionSchema.parse(subscription.target), subscription.id).not.toThrow()
    for (const attempt of fixtures.paymentAttempts['order-beta'].items) expect(() => paymentAttemptSchema.parse(attempt)).not.toThrow()
    expect(() => orderSchema.parse(fixtures.customers.items.find((c: { id: string }) => c.id === '00000000-0000-4000-8000-00000000c002').subscription.pending_order)).not.toThrow()
  })

  it('the saved card parses with the contract schema', () => {
    expect(() => paymentMethodViewSchema.parse(fixtures.savedCard)).not.toThrow()
  })

  it('carries the fixed counts the page specs rely on', () => {
    expect(fixtures.customers.total).toBe(3)
    expect(fixtures.invoices.total).toBe(3)
    expect(fixtures.audit.total).toBe(60)
  })
})

function stubResponse(method: string, path: string, options?: { capabilities?: string[] }) {
  let status = 0
  let body: unknown
  const response = {
    writeHead(code: number) { status = code },
    end(raw: string) { body = JSON.parse(raw) },
  }
  handleCommercial({ method }, response, new URL(path, 'http://localhost'), options)
  return { status, body }
}

describe('commercial mock read operations', () => {
  it('accepts no order and no catalog mutation', () => {
    expect(stubResponse('POST', '/v1/commercial/orders').status).toBe(501)
    expect(stubResponse('POST', '/v1/catalog/00000000-0000-4000-8000-000000000401/publish').status).toBe(501)
  })

  it('lists the catalog versions read-only, newest first', () => {
    const statuses = (stubResponse('GET', '/v1/catalog').body as { items: { id: string, status: string }[] }).items.map(item => `${item.id.slice(-3)}:${item.status}`)
    expect(statuses).toEqual(['401:draft', '402:validated', 't-1:published'])
  })
})
