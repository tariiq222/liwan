import { describe, expect, it } from 'vitest'
import { LEAD_STATUSES } from '@liwan/commercial-contracts'
import { isLeadStatusFilter, leadAssigneeFilter, leadErrorKey, leadListQuery, leadsReturnTo, leadStatusBadge, LEAD_STATUS_FILTERS } from '../vendorLeads'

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
    expect(leadListQuery({ q: '  acme ', status: 'new', assignee: 'unassigned', page: 1 })).toEqual({ q: 'acme', status: 'new', assignee: 'unassigned', page: undefined })
    expect(leadListQuery({ q: '', status: 'all', assignee: '', page: 3 })).toEqual({ q: undefined, status: undefined, assignee: undefined, page: 3 })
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
})
