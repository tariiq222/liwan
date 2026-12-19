import { describe, expect, it } from 'vitest'
import { LEAD_STATUSES, leadAssigneeListSchema, leadAssigneeQuerySchema, leadDetailSchema, leadListQuerySchema, leadUpdateBodySchema, VENDOR_ROLES, vendorCapabilitySchema } from '../index'

const at = '2026-12-01T10:00:00.000Z'
const lead = { id: '00000000-0000-4000-8000-000000000001', created_at: at, updated_at: at, name: 'A', company: null, users: 5, status: 'new', assignee: null }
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
})
