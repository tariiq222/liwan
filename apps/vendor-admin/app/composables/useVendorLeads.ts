import type { LeadAssigneeList, LeadDetail, LeadLinkCustomerBody, LeadList, LeadUpdateBody } from '@liwan/commercial-contracts'

/** Typed access to the leads inbox (proxy /api/vendor/v1 → /v1/leads). The control plane owns every rule; the revision comes from the lead as last read. */
export function useVendorLeads() {
  const { request } = useVendorApi()
  const seg = encodeURIComponent
  return {
    list: (query: Record<string, unknown>) => request<LeadList>('leads', { query }),
    /** `assign`: who may take a lead. `filter`: those, plus anyone who still holds a lead but can no longer take leads. */
    assignees: (scope: 'assign' | 'filter' = 'assign') => request<LeadAssigneeList>('leads/assignees', { query: scope === 'filter' ? { for: 'filter' } : undefined }),
    lead: (id: string) => request<LeadDetail>(`leads/${seg(id)}`),
    update: (id: string, body: LeadUpdateBody) => request<LeadDetail>(`leads/${seg(id)}`, { method: 'PATCH', body }),
    /** Ties a website lead to an existing customer or to a new one made from the given fields. */
    linkCustomer: (id: string, body: LeadLinkCustomerBody) => request<LeadDetail>(`leads/${seg(id)}/customer`, { method: 'POST', body }),
  }
}
