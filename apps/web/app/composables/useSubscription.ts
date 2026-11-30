import { formPaymentSessionSchema, paymentAttemptRequestSchema, trialEndPreviewSchema, type TenantDeletion, type Branch, type Order, type BankTransferClaim, type BranchSummary, type CustomerInvoice, type FormPaymentSession, type Invoice, type Quote, type SubscriptionView, type UsageSnapshot } from '@liwan/commercial-contracts'
import { deriveCustomerCapabilities } from '@/utils/customerCapabilities'
import { autoRenewBody, paymentAttemptBody } from '@/utils/cardPayment'
import { csrfTokenFor, forgetIdempotencyKey, idempotencyKey, refusalCode, rememberTrialActivationCheck, sanitizeBody, trialActivationCheck, trialReadyDestination, type TrialReadyReads } from '@/utils/subscription'
import type { AccessIdentity } from '@/utils/accessPolicy'
import { SetupProgressSchema } from '@liwan/contracts'
import { SETUP_PROGRESS_ROUTE } from '@/composables/setup/useSetupProgress'

export type SubscriptionList<T> = { items: T[]; total: number }
export type CustomerCatalog = { plans: Array<Record<string, any>>; bundles: Array<Record<string, any>>; release?: Record<string, any> | null }
/** Read-only order status; the control plane answers 404 for an order that is not this customer's. */
export type CustomerOrderStatus = Pick<Order, 'id' | 'kind' | 'payment_state' | 'fulfillment_state' | 'due_now' | 'created_at'> & { cancelled: boolean }
export type CustomerOrderResult = { order: NonNullable<SubscriptionView['pending_order']> }
/** What the customer needs to make a bank transfer for one unpaid invoice (the vendor sets the account). */
export type BankTransferInstructions = {
  invoice_id: string; status: string; reference: string; amount_minor: number; currency: string; exponent: number
  bank: { account_name: string; account_number: string; iban: string; instructions_ar: string; instructions_en: string }
  claim: BankTransferClaim | null
}
const CSRF_COOKIE = 'liwan_csrf'
/** Session cookie (no maxAge): the settled trial check dies with the browser session, like the identity it names. */
const TRIAL_ACTIVATION_COOKIE = 'liwan_trial_activation_checked'
/** The live value of the double-submit cookie, or null on the server and while the browser holds none. */
function readCsrfCookie(): string | null {
  if (typeof document === 'undefined') return null
  const entry = document.cookie.split('; ').find(pair => pair.startsWith(`${CSRF_COOKIE}=`))
  if (!entry) return null
  try { return decodeURIComponent(entry.slice(CSRF_COOKIE.length + 1)) || null } catch { return null }
}
type TrialActivation = { state: 'not_required' | 'waiting' | 'applying' | 'ready' | 'failed'; trial_ends_at?: string }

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
    catalog: () => request<CustomerCatalog>('catalog'),
    usage: () => request<UsageSnapshot>('usage'),
    invoices: () => request<SubscriptionList<Invoice>>('invoices'),
    invoice: (id: string) => request<CustomerInvoice>(`invoices/${encodeURIComponent(id)}`),
    /** Where to transfer while an invoice is unpaid; the control plane answers 409 until the vendor sets the account. */
    bankTransfer: (id: string) => request<BankTransferInstructions>(`invoices/${encodeURIComponent(id)}/bank-transfer`),
    /** "I made the transfer": records the claim for the vendor to confirm; it never pays the invoice. */
    claimBankTransfer: (id: string, body: { value_date: string; sender_reference?: string }) => request<BankTransferClaim>(`invoices/${encodeURIComponent(id)}/bank-transfer-claim`, { method: 'POST', body }),
    order: (id: string) => request<CustomerOrderStatus>(`orders/${encodeURIComponent(id)}`),
    branches: () => request<BranchSummary>('branches'),
    quote: (body: unknown) => request<Quote>('quotes', { method: 'POST', body }),
    /** Prices the same request in memory; the control plane never writes a quote row for it. */
    preview: (body: unknown) => request<Quote>('preview', { method: 'POST', body }),
    trialActivation: () => request<TrialActivation>('trial/activation'),
    activateTrial: () => request<TrialActivation>('trial/activation', { method: 'POST', body: {} }),
    trialEndPreview: async () => trialEndPreviewSchema.parse(await request<unknown>('trial/end-preview')),
    retryTrialEnd: async () => trialEndPreviewSchema.parse(await request<unknown>('trial/retry', { method: 'POST', body: {} })),
    startTrial: (body: unknown) => request<{ order: NonNullable<SubscriptionView['pending_order']>; subscription: SubscriptionView }>('trial', { method: 'POST', body }),
    convertTrial: () => request<{ order: NonNullable<SubscriptionView['pending_order']> | null; pending: boolean }>('trial/convert', { method: 'POST', body: {} }),
    branchQuote: (body: unknown) => request<Quote & { branches?: Branch[] }>('branch-quotes', { method: 'POST', body }),
    /** Accepting reuses the stored key for `action` until `done()` so refresh/retry cannot create a second order. */
    accept: (action: string, body: { quote_id: string; expected_subscription_revision: number }) =>
      request<CustomerOrderResult>('orders', { method: 'POST', body: { ...body, idempotency_key: idempotencyKey(store(), action) } }),
    cancelOrder: (orderId: string, reason: string) =>
      request<unknown>(`orders/${encodeURIComponent(orderId)}/cancel`, { method: 'POST', body: { reason: reason.trim() } }),
    /** Opens one card form session for an unpaid order. The body is only the documented request; no card data ever passes through here. */
    startCardPayment: async (orderId: string, saveCard: boolean): Promise<FormPaymentSession> =>
      formPaymentSessionSchema.parse(await request<unknown>(`orders/${encodeURIComponent(orderId)}/payment-attempts`, { method: 'POST', body: paymentAttemptRequestSchema.parse(paymentAttemptBody(saveCard)) })),
    done: (action: string) => forgetIdempotencyKey(store(), action),
    /** Stops the renewal; the paid period stays and the subscription drops to the free base on its renewal date. */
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

/** The cookie is HTTPS-only wherever the page is: the app is served over plain HTTP only in local development. */
function trialCookieIsSecure(): boolean {
  return import.meta.server ? useRequestURL().protocol === 'https:' : typeof location !== 'undefined' && location.protocol === 'https:'
}
type TrialActivationCookie = ReturnType<typeof useCookie<string | null>>
const trialActivationCookies = new WeakMap<object, TrialActivationCookie>()

/** The trial activation gate: the user id whose check is settled. It lives in a session cookie rather than in
 *  sessionStorage, because the route guard also runs on the server: "continue without the trial" must survive a
 *  reload without asking the control plane again, and only a value the server can read does that. */
export function useTrialActivationChecked() {
  // One cookie owner per app (per request on the server): `useCookie` registers a watcher that is never closed, so the
  // route guard, which calls this on every navigation, must not create a new one each time. `useCookie` also binds its
  // writer watcher to the effect scope that created it and pauses that watcher when the scope is disposed: the first
  // caller can be a page (`subscription/activate.vue`) or the user menu, so a component-bound cookie would drop every
  // later write, the sign-out `null` and the guard settling the check included. The cookie therefore lives in a
  // detached scope, which never disposes; the ref keeps that scope alive through its writer watcher.
  const app = useNuxtApp()
  let cookie = trialActivationCookies.get(app)
  if (!cookie) {
    const created = effectScope(true).run(() => useCookie<string | null>(TRIAL_ACTIVATION_COOKIE, { sameSite: 'lax', path: '/', secure: trialCookieIsSecure(), default: () => null }))
    if (!created) throw new Error('The trial activation cookie could not be created')
    cookie = created
    trialActivationCookies.set(app, cookie)
  }
  return computed<number | null>({
    get: () => trialActivationCheck(cookie),
    set: (identity) => rememberTrialActivationCheck(cookie, identity),
  })
}

/** Where a founder whose trial is ready goes (`trialReadyDestination`), read against this app. The route guard runs it
 *  outside a component and on the server, so the setup progress is a plain request that carries the visitor's
 *  session (`useRequestFetch`), not the setup page's query. */
export function useTrialReadyDestination() {
  const router = useRouter()
  const requestFetch = useRequestFetch()
  const reads: TrialReadyReads = {
    setupProgress: async () => SetupProgressSchema.parse(await requestFetch(SETUP_PROGRESS_ROUTE)),
    // No catch-all page exists: an unknown path matches no route record.
    routeExists: path => router.resolve(path).matched.length > 0,
  }
  return (identity: NonNullable<AccessIdentity>, next: unknown) => trialReadyDestination(identity, next, reads)
}

/** Customer commercial capabilities for display gating only; the BFF recomputes them from the session. */
export function useCustomerCapabilities() {
  const { me } = useMe()
  const readOnly = computed(() => me.value?.read_only === true)
  const caps = computed(() => {
    const derived = deriveCustomerCapabilities(me.value?.capabilities)
    const dropped = new Set<string>()
    if (readOnly.value) ['subscription.manage', 'branches.manage', 'tenant.delete'].forEach(capability => dropped.add(capability))
    if (me.value?.is_root_company === false) dropped.add('tenant.delete')
    return derived.filter(capability => !dropped.has(capability))
  })
  return { caps, readOnly, can: (c: string) => (caps.value as string[]).includes(c) }
}
