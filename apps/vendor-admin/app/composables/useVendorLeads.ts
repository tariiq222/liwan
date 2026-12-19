import type { LeadAssigneeList, LeadDetail, LeadList, LeadUpdateBody } from '@liwan/commercial-contracts'

/** Typed access to the leads inbox (proxy /api/vendor/v1 → /v1/leads). The control plane owns every rule; the revision comes from the lead as last read. */
export function useVendorLeads() {
  const { request } = useVendorApi()
  const seg = encodeURIComponent
  return {
    list: (query: Record<string, unknown>) => request<LeadList>('leads', { query }),
    assignees: () => request<LeadAssigneeList>('leads/assignees'),
    lead: (id: string) => request<LeadDetail>(`leads/${seg(id)}`),
    update: (id: string, body: LeadUpdateBody) => request<LeadDetail>(`leads/${seg(id)}`, { method: 'PATCH', body }),
  }
}
