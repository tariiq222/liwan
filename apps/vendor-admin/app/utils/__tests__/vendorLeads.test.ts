import { describe, expect, it } from 'vitest'
import { LEAD_SOURCES, LEAD_STATUSES } from '@liwan/commercial-contracts'
import { isLeadSourceFilter, isLeadStatusFilter, leadAssigneeFilter, leadCustomerFilter, leadErrorKey, leadListQuery, leadRequestedLines, leadsReturnTo, leadSourceBadge, leadStatusBadge, LEAD_SOURCE_FILTERS, LEAD_STATUS_FILTERS } from '../vendorLeads'

describe('leads inbox helpers', () => {
  it('offers every status plus all, and refuses anything else as a filter', () => {
    expect(LEAD_STATUS_FILTERS).toEqual(['all', ...LEAD_STATUSES])
    expect(isLeadStatusFilter('won')).toBe(true)
    expect(isLeadStatusFilter('archived')).toBe(false)
    expect(isLeadStatusFilter(undefined)).toBe(false)
  })
  it('reads the assignee filter as unassigned or an account id, else no filter', () => {
    expect(leadAssigneeFilter('unassigned')).toBe('unassigned')
    expect(leadAssigneeFilter('42')).toBe('42')
    for (const bad of ['0', '-1', '4x', '', undefined, ['1']]) expect(leadAssigneeFilter(bad)).toBe('')
  })
  it('sends only the filters that are set, and no page for the first page', () => {
    expect(leadListQuery({ q: '  acme ', status: 'new', assignee: 'unassigned', page: 1 })).toEqual({ q: 'acme', status: 'new', assignee: 'unassigned', source: undefined, customer_id: undefined, page: undefined })
    expect(leadListQuery({ q: '', status: 'all', assignee: '', source: 'all', customer: '', page: 3 })).toEqual({ q: undefined, status: undefined, assignee: undefined, source: undefined, customer_id: undefined, page: 3 })
    expect(leadListQuery({ source: 'tenant_change', customer: '00000000-0000-4000-8000-000000000002', page: 1 })).toMatchObject({ source: 'tenant_change', customer_id: '00000000-0000-4000-8000-000000000002' })
  })
  it('has a badge text key for every status and a neutral one for an unknown status', () => {
    for (const status of LEAD_STATUSES) expect(leadStatusBadge(status).labelKey).toBe(`vendor.leads.status.${status}`)
    expect(leadStatusBadge('mystery')).toEqual({ tone: 'neutral', labelKey: '' })
  })
  it('names a stale edit as a conflict and keeps the other failures apart', () => {
    expect(leadErrorKey({ status: 409, data: { code: 'conflict' } })).toBe('vendor.leads.errors.conflict')
    expect(leadErrorKey({ status: 403 })).toBe('vendor.leads.errors.forbidden')
    expect(leadErrorKey({ status: 404 })).toBe('vendor.leads.errors.notFound')
    expect(leadErrorKey({ status: 422 })).toBe('vendor.leads.errors.invalid')
    expect(leadErrorKey(new Error('boom'))).toBe('vendor.leads.errors.generic')
  })
  it('returns only to a path under /leads', () => {
    expect(leadsReturnTo('/leads?status=new&page=2')).toBe('/leads?status=new&page=2')
    expect(leadsReturnTo('https://evil.example/leads')).toBe('/leads')
    expect(leadsReturnTo('/customers')).toBe('/leads')
    expect(leadsReturnTo(undefined)).toBe('/leads')
  })
  it('offers every source plus all, and reads the customer filter only as an id', () => {
    expect(LEAD_SOURCE_FILTERS).toEqual(['all', ...LEAD_SOURCES])
    expect(isLeadSourceFilter('tenant_change')).toBe(true)
    expect(isLeadSourceFilter('phone')).toBe(false)
    expect(leadCustomerFilter('00000000-0000-4000-8000-000000000002')).toBe('00000000-0000-4000-8000-000000000002')
    for (const bad of ['', 'x', '1', undefined, ['00000000-0000-4000-8000-000000000002']]) expect(leadCustomerFilter(bad)).toBe('')
  })
  it('has a badge text key for every source and a neutral one for an unknown source', () => {
    for (const source of LEAD_SOURCES) expect(leadSourceBadge(source).labelKey).toBe(`vendor.leads.source.${source}`)
    expect(leadSourceBadge('phone')).toEqual({ tone: 'neutral', labelKey: '' })
  })
  it('lists only what a tenant named, in order, and nothing when it named nothing', () => {
    expect(leadRequestedLines(undefined)).toEqual([])
    expect(leadRequestedLines({})).toEqual([])
    expect(leadRequestedLines({ app_ids: ['hr', 'finance'], users: 40, storage_gb: 50, extra_branches: 0 })).toEqual([
      { key: 'apps', value: 'hr · finance' }, { key: 'users', value: 40 }, { key: 'storage', value: 50 }, { key: 'branches', value: 0 }])
    // The page names each application the way the console names it everywhere else.
    expect(leadRequestedLines({ app_ids: ['hr', 'finance'] }, id => ({ hr: 'الموارد البشرية', finance: 'المالية' })[id] ?? id)).toEqual([{ key: 'apps', value: 'الموارد البشرية · المالية' }])
  })
  it('names a lead that already has a customer apart from a stale edit', () => {
    expect(leadErrorKey({ status: 409, data: { code: 'lead_already_linked' } })).toBe('vendor.leads.errors.alreadyLinked')
    expect(leadErrorKey({ status: 409, data: { code: 'customer_retiring' } })).toBe('vendor.leads.errors.customerRetiring')
  })
})
