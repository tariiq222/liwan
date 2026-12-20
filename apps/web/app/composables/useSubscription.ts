import { aiTopupCatalogSchema, changeRequestReceiptSchema, customerAgreementAnswerSchema, formPaymentSessionSchema, paymentAttemptRequestSchema, type AiTopupRequest, type ChangeRequestBody, type TenantDeletion, type Order, type BankTransferClaim, type BranchSummary, type CustomerInvoice, type FormPaymentSession, type Invoice, type SubscriptionView, type UsageSnapshot, type BankTransferInstructions } from '@liwan/commercial-contracts'
import { canRequestChange, isRootCompanySession, sessionCustomerCapabilities } from '@/utils/customerCapabilities'
import { autoRenewBody, paymentAttemptBody } from '@/utils/cardPayment'
import { csrfTokenFor, forgetIdempotencyKey, idempotencyKey, refusalCode, sanitizeBody } from '@/utils/subscription'

export type SubscriptionList<T> = { items: T[]; total: number }
/** Read-only order status; the control plane answers 404 for an order that is not this customer's. */
export type CustomerOrderStatus = Pick<Order, 'id' | 'kind' | 'payment_state' | 'fulfillment_state' | 'due_now' | 'created_at'> & { cancelled: boolean; customer_cancellable: boolean }
/** What the order routes answer: 201 for a new order, 200 with `replay: true` when the same key and body come again. */
export type CustomerOrderResult = { order: Order; replay: boolean }
/** What the customer decides, with exactly one of the three lists filled; the key is kept per action until the call succeeds. */
export type BranchChangeBody = { expected_subscription_revision: number; add?: Array<{ name: string }>; archive?: string[]; restore?: string[] }
export type AiTopupBody = Omit<AiTopupRequest, 'idempotency_key'>

const CSRF_COOKIE = '__Host-liwan_csrf'
/** The live value of the double-submit cookie, or null on the server and while the browser holds none. */
function readCsrfCookie(): string | null {
  if (typeof document === 'undefined') return null
  const entry = document.cookie.split('; ').find(pair => pair.startsWith(`${CSRF_COOKIE}=`))
  if (!entry) return null
  try { return decodeURIComponent(entry.slice(CSRF_COOKIE.length + 1)) || null } catch { return null }
}

export function useSubscriptionApi() {
  // On the server this is the page request's own fetch: it carries the visitor's session, the tenant proof and the
  // release pin to the BFF without a header list to keep in step with the edge. In the browser it is `$fetch`.
  const requestFetch = useRequestFetch()
  // The live cookie is read only when a write needs it. A missing cookie (the page was rendered on the server, whose
  // Set-Cookie never reached the browser, or the browser dropped it) is asked for again, and the token that answer
  // carries is used for that attempt; the next write reads the cookie the browser stored.
  const issueCsrf = async () => (await $fetch<{ token: string }>('/api/commercial/csrf')).token
  const csrfToken = () => csrfTokenFor(readCsrfCookie(), issueCsrf)
  /** Only the BFF's own double-submit refusal is a stale token: HTTP 403 `csrf_failed`. The same code with another
   *  status is an upstream answer the caller must see, not a token to ask for again. */
  const staleToken = (cause: unknown) => {
    const e = cause as { statusCode?: number; status?: number } | null
    return (e?.statusCode ?? e?.status) === 403 && refusalCode(cause) === 'csrf_failed'
  }
  async function request<T>(path: string, options: { method?: string; body?: unknown; query?: Record<string, unknown> } = {}): Promise<T> {
    const send = async (token: string | null) => await requestFetch<unknown>(`/api/commercial/v1/${path.replace(/^\/+/, '')}`, {
      method: (options.method ?? 'GET') as any,
      body: options.body ? sanitizeBody(options.body as Record<string, unknown>) as any : undefined,
      query: options.query,
      headers: token ? { 'x-liwan-csrf': token } : undefined,
    }) as T
    if ((options.method ?? 'GET') === 'GET') return send(null)
    try {
      return await send(await csrfToken())
    } catch (cause) {
      // The token no longer matches the cookie (the browser dropped or replaced it while the page stayed open). The BFF
      // refuses before it forwards anything, so the write is sent once more with a newly answered token; a second
      // refusal is the caller's to show.
      if (!staleToken(cause)) throw cause
      return send(await issueCsrf())
    }
  }
  const store = (): Storage | null => (import.meta.client ? window.sessionStorage : null)
  return {
    subscription: () => request<SubscriptionView>('subscription'),
    /** What was agreed: the agreement in force and the one waiting to start. It never carries a guide price, a floor, a seller or a draft. */
    agreement: async () => customerAgreementAnswerSchema.parse(await request<unknown>('agreement')),
    usage: () => request<UsageSnapshot>('usage'),
    invoices: () => request<SubscriptionList<Invoice>>('invoices'),
    invoice: (id: string) => request<CustomerInvoice>(`invoices/${encodeURIComponent(id)}`),
    /** Where to transfer while an invoice is unpaid; the control plane answers 409 until the vendor sets the account. */
    bankTransfer: (id: string) => request<BankTransferInstructions>(`invoices/${encodeURIComponent(id)}/bank-transfer`),
    /** "I made the transfer": records the claim for the vendor to confirm; it never pays the invoice. */
    claimBankTransfer: (id: string, body: { value_date: string; sender_reference?: string }) => request<BankTransferClaim>(`invoices/${encodeURIComponent(id)}/bank-transfer-claim`, { method: 'POST', body }),
    order: (id: string) => request<CustomerOrderStatus>(`orders/${encodeURIComponent(id)}`),
    branches: () => request<BranchSummary>('branches'),
    /** Asks the sales team for a change; the request lands in the vendor's leads and never changes or prices the subscription. */
    requestChange: async (body: ChangeRequestBody) => changeRequestReceiptSchema.parse(await request<unknown>('change-request', { method: 'POST', body })),
    /** Adds, archives or restores branches inside the places the agreement gives, at once and free; the control plane refuses a place beyond them (403 `self_change_disabled`). Reuses the stored key for `action` until `done()`. */
    changeBranches: (action: string, body: BranchChangeBody) =>
      request<CustomerOrderResult>('branches', { method: 'POST', body: { ...body, idempotency_key: idempotencyKey(store(), action) } }),
    /** The amounts an AI top-up may be ordered for; the page shows one of them before anything is ordered. */
    aiTopupCatalog: async () => aiTopupCatalogSchema.parse(await request<unknown>('ai-topups')),
    /** Orders an AI top-up and places its invoice at once, with no tax: the amount is the one shown and confirmed. Reuses the stored key for `action` until `done()`. */
    orderAiTopup: (action: string, body: AiTopupBody) =>
      request<CustomerOrderResult>('ai-topups', { method: 'POST', body: { ...body, idempotency_key: idempotencyKey(store(), action) } }),
    cancelOrder: (orderId: string, reason: string) =>
      request<unknown>(`orders/${encodeURIComponent(orderId)}/cancel`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Opens one card form session for an unpaid order. The body is only the documented request; no card data ever passes through here. */
    startCardPayment: async (orderId: string, saveCard: boolean): Promise<FormPaymentSession> =>
      formPaymentSessionSchema.parse(await request<unknown>(`orders/${encodeURIComponent(orderId)}/payment-attempts`, { method: 'POST', body: paymentAttemptRequestSchema.parse(paymentAttemptBody(saveCard)) })),
    done: (action: string) => forgetIdempotencyKey(store(), action),
    /** Stops the renewal; the paid period stays and the subscription ends, read-only with export, on its renewal date. */
    cancelSubscription: (reason?: string) => request<SubscriptionView>('subscription/cancel', { method: 'POST', body: reason ? { reason } : {} }),
    resumeSubscription: () => request<SubscriptionView>('subscription/resume', { method: 'POST', body: {} }),
    /** Workspace deletion: ask for the emailed code, confirm with it and the company name, withdraw. Only the system administrator (`tenant.delete`) may, and only from the root company (a branch session loses the capability here). */
    requestDeletion: () => request<{ deletion: TenantDeletion | null }>('deletion/request', { method: 'POST', body: {} }),
    confirmDeletion: (input: { code: string; companyName: string }) => request<{ deletion: TenantDeletion | null }>('deletion/confirm', { method: 'POST', body: { code: input.code, company_name: input.companyName } }),
    withdrawDeletion: () => request<{ deletion: TenantDeletion | null }>('deletion/withdraw', { method: 'POST', body: {} }),
    setAutoRenew: (enabled: boolean) => request<SubscriptionView>('auto-renew', { method: 'POST', body: autoRenewBody(enabled) }),
    /** Deletes the saved card at the provider first; a 503 means it was NOT removed. Automatic renewal stops with the default card. */
    removeCard: (id: string) => request<SubscriptionView>(`payment-methods/${encodeURIComponent(id)}/remove`, { method: 'POST', body: {} }),
  }
}

/** Customer commercial capabilities for display gating only; the BFF recomputes them from the session. */
export function useCustomerCapabilities() {
  const { me } = useMe()
  const readOnly = computed(() => me.value?.read_only === true)
  const rootCompany = computed(() => isRootCompanySession(me.value))
  const caps = computed(() => sessionCustomerCapabilities(me.value))
  const canRequest = computed(() => canRequestChange(me.value))
  const can = (c: string) => (caps.value as string[]).includes(c)
  /** Adding, archiving or restoring a branch places an order, so it needs both; the relay and the control plane repeat the check. */
  const canManageBranches = computed(() => can('branches.manage') && can('subscription.manage'))
  return { caps, readOnly, rootCompany, canRequest, canManageBranches, can }
}
