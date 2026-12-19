import { describe, expect, it } from 'vitest'
import { LEAD_SOURCES, LEAD_STATUSES, changeRequestBodySchema, changeRequestReceiptSchema, leadAssigneeListSchema, leadAssigneeQuerySchema, leadDetailSchema, leadLinkCustomerBodySchema, leadListQuerySchema, leadRequestSchema, leadUpdateBodySchema, VENDOR_ROLES, vendorCapabilitySchema } from '../index'

const at = '2026-12-01T10:00:00.000Z'
const lead = { id: '00000000-0000-4000-8000-000000000001', created_at: at, updated_at: at, name: 'A', company: null, users: 5, status: 'new', assignee: null, source: 'website', customer: null, request: null }
const detail = { ...lead, email: 'a@acme.sa', mobile: null, message: 'hi', lang: 'ar', utm: {}, revision: 1 }

describe('leads contracts', () => {
  it('knows the five statuses', () => {
    expect([...LEAD_STATUSES]).toEqual(['new', 'contacted', 'qualified', 'won', 'lost'])
  })
  it('accepts the documented detail and refuses an added or unknown field', () => {
    expect(leadDetailSchema.safeParse(detail).success).toBe(true)
    expect(leadDetailSchema.safeParse({ ...detail, extra: 1 }).success).toBe(false)
    expect(leadDetailSchema.safeParse({ ...detail, status: 'archived' }).success).toBe(false)
  })
  it('lists assignees by id and display name only, never an e-mail', () => {
    expect(leadAssigneeListSchema.safeParse({ items: [{ id: 3, display_name: 'Sara' }] }).success).toBe(true)
    expect(leadAssigneeListSchema.safeParse({ items: [{ id: 3, display_name: 'Sara', email: 's@liwanos.com' }] }).success).toBe(false)
  })
  it('asks for the assignee choices of the assignment or of the filter, nothing else', () => {
    expect(leadAssigneeQuerySchema.safeParse({}).success).toBe(true)
    expect(leadAssigneeQuerySchema.safeParse({ for: 'filter' }).success).toBe(true)
    expect(leadAssigneeQuerySchema.safeParse({ for: 'all' }).success).toBe(false)
    expect(leadAssigneeQuerySchema.safeParse({ scope: 'filter' }).success).toBe(false)
  })
  it('needs a revision and at least one change to update', () => {
    expect(leadUpdateBodySchema.safeParse({ revision: 1, status: 'won' }).success).toBe(true)
    expect(leadUpdateBodySchema.safeParse({ revision: 2, assignee_id: null }).success).toBe(true)
    expect(leadUpdateBodySchema.safeParse({ revision: 1 }).success).toBe(false)
    expect(leadUpdateBodySchema.safeParse({ status: 'won' }).success).toBe(false)
    expect(leadUpdateBodySchema.safeParse({ revision: 1, status: 'won', name: 'x' }).success).toBe(false)
  })
  it('reads the list filters from a query string and refuses unknown ones', () => {
    expect(leadListQuerySchema.safeParse({ status: 'new', assignee: 'unassigned', q: ' acme ', page: '2' }).data).toEqual({ status: 'new', assignee: 'unassigned', q: 'acme', page: 2 })
    expect(leadListQuerySchema.safeParse({ assignee: '0' }).success).toBe(false)
    expect(leadListQuerySchema.safeParse({ sort: 'name' }).success).toBe(false)
  })
  it('carries the sales role and the two new capabilities, and no customer_success', () => {
    expect([...VENDOR_ROLES]).toContain('sales_manager')
    expect([...VENDOR_ROLES]).not.toContain('customer_success')
    expect(vendorCapabilitySchema.safeParse('vendor.invoices.read').success).toBe(true)
    expect(vendorCapabilitySchema.safeParse('vendor.leads.manage').success).toBe(true)
  })
  it('reads the source and customer filters of the list', () => {
    expect([...LEAD_SOURCES]).toEqual(['website', 'tenant_change'])
    expect(leadListQuerySchema.safeParse({ source: 'tenant_change', customer_id: '00000000-0000-4000-8000-000000000002' }).success).toBe(true)
    expect(leadListQuerySchema.safeParse({ source: 'phone' }).success).toBe(false)
    expect(leadListQuerySchema.safeParse({ customer_id: 'x' }).success).toBe(false)
  })
  it('shows a tenant lead with its customer and the request, and keeps prices out of it', () => {
    const tenantLead = { ...detail, source: 'tenant_change', customer: { id: '00000000-0000-4000-8000-000000000002', name: 'Acme' }, request: { topics: ['users'], requested: { users: 40 } } }
    expect(leadDetailSchema.safeParse(tenantLead).success).toBe(true)
    expect(leadRequestSchema.safeParse({ topics: ['users'], requested: { users: 40, price: 1 } }).success).toBe(false)
    expect(leadDetailSchema.safeParse({ ...tenantLead, customer: { id: 'x', name: 'Acme' } }).success).toBe(false)
  })
  it('links a lead to an existing customer or to a new one, never both', () => {
    const customer_id = '00000000-0000-4000-8000-000000000002'
    expect(leadLinkCustomerBodySchema.safeParse({ revision: 1, customer_id }).success).toBe(true)
    expect(leadLinkCustomerBodySchema.safeParse({ revision: 1, customer: { name: 'Acme', admin_login: 'a@acme.sa' } }).success).toBe(true)
    expect(leadLinkCustomerBodySchema.safeParse({ revision: 1, customer_id, customer: { name: 'Acme' } }).success).toBe(false)
    expect(leadLinkCustomerBodySchema.safeParse({ revision: 1 }).success).toBe(false)
    expect(leadLinkCustomerBodySchema.safeParse({ revision: 1, customer: { name: 'Acme', tenant_id: customer_id } }).success).toBe(false)
  })
})

describe('tenant change request contract', () => {
  const ok = { idempotency_key: '00000000-0000-4000-8000-000000000003', topics: ['users', 'apps'], message: ' More users please ', lang: 'ar', requested: { app_ids: ['finance'], users: 40, storage_gb: 50, extra_branches: 2 } }
  it('accepts the documented body and trims the message', () => {
    expect(changeRequestBodySchema.parse(ok).message).toBe('More users please')
    expect(changeRequestBodySchema.safeParse({ ...ok, requested: undefined }).success).toBe(true)
  })
  it.each([
    ['no topics', { topics: [] }], ['a repeated topic', { topics: ['apps', 'apps'] }], ['an unknown topic', { topics: ['price'] }], ['an empty message', { message: '  ' }],
    ['a long message', { message: 'x'.repeat(1001) }], ['a bad language', { lang: 'en-US' }], ['a bad key', { idempotency_key: '1' }], ['an unknown field', { total: 1 }],
    ['zero users', { requested: { users: 0 } }], ['too many users', { requested: { users: 100001 } }], ['zero storage', { requested: { storage_gb: 0 } }],
    ['negative branches', { requested: { extra_branches: -1 } }], ['too many branches', { requested: { extra_branches: 1001 } }], ['a price', { requested: { amount: 5 } }],
    ['a repeated app', { requested: { app_ids: ['hr', 'hr'] } }], ['a bad app id', { requested: { app_ids: ['HR!'] } }], ['65 apps', { requested: { app_ids: Array.from({ length: 65 }, (_, i) => `a${i}`) } }],
  ])('refuses %s', (_name, over) => {
    expect(changeRequestBodySchema.safeParse({ ...ok, ...over }).success).toBe(false)
  })
  it('answers with the lead id, its status and its time only', () => {
    expect(changeRequestReceiptSchema.safeParse({ id: '00000000-0000-4000-8000-000000000001', status: 'new', created_at: at }).success).toBe(true)
    expect(changeRequestReceiptSchema.safeParse({ id: '00000000-0000-4000-8000-000000000001', status: 'new', created_at: at, email: 'a@b.c' }).success).toBe(false)
  })
})
