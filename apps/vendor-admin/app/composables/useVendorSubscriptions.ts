import { commercialFailure } from '@/utils/vendorCommercial'
import { normalizeQuoteResponse, withoutDraftTerms } from '@/utils/vendorSubscriptions'
import type { Attention, PaymentReceipt, TransferRejectionReason, ProcessLogList, RecordedTransferRequest, RecordedTransferResult, TransferReviewRequest, TransferReviewResult, TenantDeletionRequest, TenantDeletionRun, Adjustment, BranchSummary, ClientList, Quote, SubscriptionView, UsageSnapshot, CustomerTermsRevision, Order, PaymentAttempt, VoidRenewalOutcome, CustomerInvoice, InvoiceExport, ReturnedRefundResolution } from '@liwan/commercial-contracts'
import type { AdminLoginChange, AdminLoginPreview, StuckRefundResult, VendorCustomer, VendorInvoice, VendorInvoiceList } from '@/utils/vendorSubscriptions'

/** Typed access to the vendor customer / subscription / invoice endpoints (proxy /api/vendor/v1 → /v1). Totals and prices always come from the server. */
export function useVendorSubscriptions() {
  const { request } = useVendorApi()
  const seg = encodeURIComponent
  return {
    listClients: (query: Record<string, unknown>) => request<ClientList>('commercial/clients', { query }),
    createCustomer: (body: { name: string; tenant_id?: string; admin_name?: string; admin_login?: string; request_id?: string }) => request<VendorCustomer>('commercial/customers', { method: 'POST', body }),
    customer: async (id: string) => {
      try { return await request<VendorCustomer>(`commercial/customers/${seg(id)}`) }
      catch (cause) { if (commercialFailure(cause).status === 404) return null; throw cause }
    },
    cancelOrder: (id: string, reason: string) => request<Order>(`commercial/orders/${seg(id)}/cancel`, { method: 'POST', body: { reason: reason.trim() } }),
    resendInvitation: (customerId: string) => request<{ id: string; expires_at: string; delivery_status: string }>(`commercial/customers/${seg(customerId)}/invitations`, { method: 'POST', body: {} }),
    createPaymentAttempt: (orderId: string) => request<PaymentAttempt>(`commercial/orders/${seg(orderId)}/payment-attempts`, { method: 'POST', body: {} }),
    paymentAttempts: (orderId: string) => request<{ items: PaymentAttempt[]; total: number }>(`commercial/orders/${seg(orderId)}/payment-attempts`),
    subscription: (id: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}`),
    branches: (subscriptionId: string) => request<BranchSummary>(`commercial/subscriptions/${seg(subscriptionId)}/branches`),
    usage: (subscriptionId: string) => request<UsageSnapshot>(`commercial/subscriptions/${seg(subscriptionId)}/usage`),
    /** What needs the vendor for one customer (the same list as the overview, limited to this customer). */
    attention: (customerId: string) => request<Attention>('commercial/attention', { query: { customer_id: customerId } }),
    listInvoices: (query: Record<string, unknown>) => request<VendorInvoiceList>('commercial/invoices', { query }),
    invoice: (id: string) => request<VendorInvoice>(`commercial/invoices/${seg(id)}`),
    /** Records that this list is about to be downloaded (the filters and the row count); the file is only made after it succeeds. */
    recordInvoiceExport: (body: InvoiceExport) => request<{ id: string }>('commercial/invoices/export', { method: 'POST', body }),
    /** The invoice exactly as its customer prints it: the seller copied at issue, the legal name and typed credit notes, never an operator's text. */
    invoiceDocument: (id: string) => request<CustomerInvoice>(`commercial/invoices/${seg(id)}/document`),
    /** Records a refund the operator made by hand (a bank transfer, or after the system could not refund); nothing is refunded by this call. */
    refundCreditNote: (id: string, body: { external_reference: string; reason: string }) => request<Adjustment>(`commercial/invoice-adjustments/${seg(id)}/refund`, { method: 'POST', body: { external_reference: body.external_reference.trim(), reason: body.reason.trim() } }),
    /** Reads the payment of a stuck automatic refund at the provider and makes the row due for the worker. Moves no money. */
    checkStuckRefund: (noteId: string) => request<StuckRefundResult>(`commercial/invoice-adjustments/${seg(noteId)}/automatic-refund/check`, { method: 'POST', body: {} }),
    /** Lifts the `attempted` mark of a stuck refund when the provider's answer is definitive; the worker then takes its next step. Moves no money. */
    releaseRefundHold: (noteId: string, body: { reason: string }) => request<StuckRefundResult>(`commercial/invoice-adjustments/${seg(noteId)}/automatic-refund/release`, { method: 'POST', body: { reason: body.reason.trim() } }),
    /** Records the refund the provider already returned on its note, or closes the note as a duplicate of one that already credits the money. Moves no money. */
    recordReturnedRefund: (noteId: string, body: { reason: string; resolution: ReturnedRefundResolution }) => request<StuckRefundResult>(`commercial/invoice-adjustments/${seg(noteId)}/automatic-refund/record`, { method: 'POST', body: { reason: body.reason.trim(), resolution: body.resolution } }),
    /** Asks for the full refund of a paid invoice: a credit note the server creates only for the customer's first payment, inside the window; a card payment is then refunded through the provider by the control plane. An invoice with an AI top-up also states the units already spent. Nothing is refunded by this call. */
    requestRefund: (id: string, body: { reason: string; units_used?: number; requested_on?: string }) => request<Adjustment>(`commercial/invoices/${seg(id)}/refund-request`, { method: 'POST', body: { reason: body.reason.trim(), ...(body.units_used === undefined ? {} : { units_used: body.units_used }), ...(body.requested_on ? { requested_on: body.requested_on } : {}) } }),
    /** Refunds a later AI top-up the general refund refuses: the same credit note, provider refund and ledger lowering, for an unused top-up inside the window; the operator states the units already spent. */
    refundAiTopup: (orderId: string, body: { reason: string; units_used: number }) => request<{ adjustment_id: string }>(`commercial/ai-topups/${seg(orderId)}/refund`, { method: 'POST', body: { reason: body.reason.trim(), units_used: body.units_used } }),
    /** Voids one unpaid renewal invoice and chooses what happens to the subscription: `end` ends it now, read-only with export, `rebill` leaves the next renewal run to issue a new invoice for the same period. Nothing is refunded: no money was received. */
    voidRenewalInvoice: (id: string, body: { reason: string; outcome: VoidRenewalOutcome }) => request<VendorInvoice>(`commercial/invoices/${seg(id)}/void`, { method: 'POST', body: { reason: body.reason.trim(), outcome: body.outcome } }),
    // The vendor records a bank transfer that arrived; the control plane then pays the order through its normal path.
    recordBankTransfer: (id: string, body: { reference: string; amount: number; value_date: string }) => request<unknown>(`commercial/invoices/${seg(id)}/bank-transfer`, { method: 'POST', body: { reference: body.reference.trim(), amount: body.amount, value_date: body.value_date } }),
    /** Stores the receipt file of one invoice. The browser sends the file itself with its own type; the control plane checks the bytes and answers the same receipt for the same file. */
    uploadReceipt: (invoiceId: string, file: File) => request<PaymentReceipt>(`commercial/invoices/${seg(invoiceId)}/receipts`, { method: 'POST', body: file, headers: { 'content-type': file.type } }),
    /** Sales records a transfer that cites a stored receipt; the billing setting decides whether the account activates now or waits for finance. */
    recordTransfer: (invoiceId: string, body: RecordedTransferRequest) => request<RecordedTransferResult>(`commercial/invoices/${seg(invoiceId)}/recorded-transfer`, { method: 'POST', body: { ...body, reference: body.reference.trim() } }),
    /** Finance approves a recorded transfer or rejects it with a reason code (a fresh step-up is asked for). */
    reviewTransfer: (invoiceId: string, body: TransferReviewRequest) => request<TransferReviewResult>(`commercial/invoices/${seg(invoiceId)}/transfer-review`, { method: 'POST', body }),
    /** Finance found no transfer behind what the customer said it sent: only that word goes, the invoice follows its own dates again and no time to pay is given. */
    dismissTransferClaim: (invoiceId: string, reason_code: TransferRejectionReason) => request<{ invoice_id: string }>(`commercial/invoices/${seg(invoiceId)}/transfer-claim/dismiss`, { method: 'POST', body: { reason_code } }),
    /** The steps of one customer's payments, newest first, 25 a page. */
    processLog: (customerId: string, page: number) => request<ProcessLogList>(`commercial/customers/${seg(customerId)}/process-log`, { query: { page: page > 1 ? page : undefined } }),
    saveTerms: (body: unknown) => request<CustomerTermsRevision>('commercial/customer-terms', { method: 'POST', body }),
    /** Draft `terms` bodies return a preview only (never persisted, never acceptable). */
    customerQuote: async (body: Record<string, unknown>) => normalizeQuoteResponse<Quote>(await request<unknown>('commercial/customer-quotes', { method: 'POST', body })),
    /** Real quote for a subscription change: never sends draft terms; rejects preview responses. */
    changeQuote: async (body: Record<string, unknown>) => {
      const r = normalizeQuoteResponse<Quote>(await request<unknown>('commercial/customer-quotes', { method: 'POST', body: withoutDraftTerms(body) }))
      if (r.preview) throw Object.assign(new Error('preview_quote'), { code: 'preview_quote' })
      return r.quote
    },
    placeOrder: (body: { quote_id: string; expected_subscription_revision: number; idempotency_key: string }) => request<Order>('commercial/orders', { method: 'POST', body }),
    /** Starts the customer's trial; for a customer with no workspace yet its order provisions one. */
    startTrial: (customerId: string, body: Record<string, unknown>) => request<{ order: Order; subscription: SubscriptionView }>(`commercial/customers/${seg(customerId)}/trial`, { method: 'POST', body }),
    extendTrial: (id: string, body: { days: number; reason: string }) => request<{ customer_id: string; trial_ends_at: string }>(`commercial/trials/${seg(id)}/extend`, { method: 'POST', body }),
    /** Stops the workspace now (users are refused at sign-in); a payment does not lift it, only `resumeSubscription` does. */
    suspendSubscription: (id: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/suspend`, { method: 'POST', body: { reason: reason.trim() } }),
    resumeSubscription: (id: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/resume`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Ends the subscription now: read-only with export, every unpaid invoice voided, what was paid kept. A vendor suspension stands and stays. */
    cancelNow: (id: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/cancel-now`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Stops the renewal on the customer's behalf: the paid period stays and the subscription ends, read-only with export, on its renewal date. */
    cancelRenewal: (id: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/cancel-renewal`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Deletes the customer's saved card at the provider first; if that fails the card stays and the control plane answers 503. Automatic renewal stops with it. */
    removePaymentMethod: (id: string, paymentMethodId: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/payment-methods/${seg(paymentMethodId)}/remove`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Stops automatic renewal and keeps the card; the customer's next invoice is paid by hand. */
    disableAutoRenew: (id: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/disable-auto-renew`, { method: 'POST', body: { reason: reason.trim() } }),
    resumeRenewal: (id: string, reason: string) => request<SubscriptionView>(`commercial/subscriptions/${seg(id)}/resume-renewal`, { method: 'POST', body: { reason: reason.trim() } }),
    /** The customer's latest workspace-deletion request (any state) with its frozen plan, pre-checks and step ledger, or null. The customer asks for and confirms it; the console only reads it. */
    tenantDeletionRun: (customerId: string) => request<{ run: TenantDeletionRun | null }>(`commercial/customers/${seg(customerId)}/deletion/run`),
    /** Withdraws the open deletion request on the customer's behalf, any time before the deletion passes its point of no return. It never resumes a renewal the deletion stopped. */
    withdrawTenantDeletion: (customerId: string, reason: string) => request<{ deletion: TenantDeletionRequest | null }>(`commercial/customers/${seg(customerId)}/deletion/withdraw`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Changes the address that receives every control-plane mail for the workspace. No Odoo user, password or login changes; both addresses are told. */
    changeAdminLogin: (customerId: string, body: { admin_login: string; reason: string }) => request<{ change: AdminLoginChange }>(`commercial/customers/${seg(customerId)}/admin-login`, { method: 'PATCH', body: { admin_login: body.admin_login.trim(), reason: body.reason.trim() } }),
    /** Writes nothing: refuses a workspace nobody has activated, and says how many other customers already hold the address. */
    previewAdminLogin: (customerId: string, adminLogin: string) => request<{ preview: AdminLoginPreview }>(`commercial/customers/${seg(customerId)}/admin-login`, { method: 'PATCH', body: { admin_login: adminLogin.trim(), dry_run: true } }),
  }
}
