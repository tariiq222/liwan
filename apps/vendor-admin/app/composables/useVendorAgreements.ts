import type { Agreement, AgreementApproveRequest, AgreementDiscardRequest, AgreementDraft, AgreementEdit, AgreementIssueAnswer, AgreementIssueRequest, AgreementReturnRequest, AgreementWithdrawRequest, GuidePriceList, GuidePricePut } from '@liwan/commercial-contracts'
import type { VendorListEnvelope } from '@/utils/vendorCommercial'

/** Typed access to the agreements and the guide prices. The control plane owns every rule; the revision comes from the agreement as last read. */
export function useVendorAgreements() {
  const { request } = useVendorApi()
  const path = (id: string) => `commercial/agreements/${encodeURIComponent(id)}`
  const list = (query: { customer_id: string; page: number }) => request<VendorListEnvelope<Agreement>>('commercial/agreements', { query })
  /** Every page of a customer's list: one customer has few agreements. */
  const listAll = async (query: { customer_id: string }) => {
    const items: Agreement[] = []
    for (let page = 1; ; page++) {
      const answer = await list({ ...query, page })
      items.push(...answer.items)
      if (!answer.items.length || items.length >= answer.total) return items
    }
  }
  return {
    listAll,
    create: (body: AgreementDraft) => request<Agreement>('commercial/agreements', { method: 'POST', body }),
    update: (id: string, body: AgreementEdit) => request<Agreement>(path(id), { method: 'PATCH', body }),
    issue: (id: string, body: AgreementIssueRequest) => request<AgreementIssueAnswer>(`${path(id)}/issue`, { method: 'POST', body }),
    approve: (id: string, body: AgreementApproveRequest) => request<Agreement>(`${path(id)}/approve`, { method: 'POST', body }),
    sendBack: (id: string, body: AgreementReturnRequest) => request<Agreement>(`${path(id)}/return`, { method: 'POST', body }),
    discard: (id: string, body: AgreementDiscardRequest) => request<Agreement>(`${path(id)}/discard`, { method: 'POST', body }),
    withdraw: (id: string, body: AgreementWithdrawRequest) => request<Agreement>(`${path(id)}/withdraw`, { method: 'POST', body }),
    guidePrices: () => request<GuidePriceList>('commercial/guide-prices'),
    saveGuidePrices: (body: GuidePricePut) => request<GuidePriceList>('commercial/guide-prices', { method: 'PUT', body }),
  }
}
