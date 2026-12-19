import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as subscriptions from '../../utils/vendorSubscriptions'
import * as ownerOnly from '../../utils/ownerOnly'
import * as stuckRefund from '../../utils/stuckRefund'
import * as deletionUtils from '../../utils/vendorDeletion'
import * as commercial from '../../utils/vendorCommercial'
import * as clients from '../../utils/vendorClients'
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { adjustmentStatusBadge, paymentAttemptBadge, customerDisplayBadge, operationStatusBadge } from '../../utils/vendorBadges'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { formatBusinessDate, formatBusinessDateTime } from '../../utils/vendorTime'
import { transferBindings } from '../../__tests__/transferBindings'

const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const scopes: Vue.EffectScope[] = []
afterEach(() => scopes.splice(0).forEach(s => s.stop()))
const order = { id: 'order/1', kind: 'new', payment_state: 'awaiting_payment', fulfillment_state: 'not_started' }
const subscription = { id: 'sub1', applied: null, target: null, pending_order: order, revision: 1, auto_renew: { enabled: false, consent_at: null, payment_method: null } }
const customer = { id: 'customer1', name: 'Customer', subscription, tenant_id: null }
const money = { minor: 12345, exponent: 2, currency: 'SAR' }
const invoice = { id: 'invoice1', order_id: 'order/1', customer_id: 'customer1', status: 'issued', kind: 'initial', total: money, subtotal: money, tax: money, period_start: '2026-10-01', period_end: '2026-11-01', lines: [], adjustments: [],
  refund: { refundable: true, first_payment: true, until: '2026-11-20T23:59:59+03:00', window_days: 14, locks_subscription: false } }
const creditNote = { id: 'note1', invoice_id: invoice.id, customer_id: 'customer1', kind: 'credit_note', origin: 'system', reason: 'Provisioning failed after payment', amount: money, status: 'pending', created_at: '2026-10-04T12:34:00Z', created_by: 'system', refund_reference: null, refunded_at: null, refunded_by: null, automatic_refund: null, manual_record_allowed: true }
const plan = { id: 'plan2', name: 'New plan', included_bundle_revision_ids: ['bundle2'], optional_bundle_revision_ids: [] as string[], trial_days: 0, prices: [{ cadence: { unit: 'month', count: 1 }, amount: money }], included_users: 3, included_storage_mb: 5120 }
const attempt = { id: 'attempt1', order_id: order.id, invoice_id: invoice.id, status: 'pending', amount: money, created_at: '2026-10-04T12:34:00Z', provider_ref: 'private-provider-reference', redirect_url: 'https://private.example/pay' }

async function page(name: string, options: { invoices?: unknown[]; path?: string; tab?: string; tenantId?: string; query?: Record<string, string>; grants?: string[]; subscription?: unknown; orderId?: string | null; attempts?: unknown[]; attemptsError?: unknown; attemptsLoading?: boolean; hydrated?: boolean; tenantError?: unknown; adjustments?: unknown[]; plansError?: unknown; bundlesError?: unknown } = {}) {
  const filename = resolve(import.meta.dirname, '..', name)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: 'admin-repairs' }).content).replaceAll('import.meta.client', 'false').replace('export default', 'return')
  let current = structuredClone(options.subscription ?? subscription)
  const calls: string[] = []
  const api = {
    customer: vi.fn(async () => { calls.push('customer'); return { ...customer, tenant_id: options.tenantId ?? null, subscription: current } }),
    subscription: vi.fn(async () => { calls.push('subscription'); return current }),
    branches: vi.fn(async () => null), usage: vi.fn(async () => null), listInvoices: vi.fn(async () => ({ items: options.invoices ?? [], total: (options.invoices ?? []).length })),
    invoice: vi.fn(async () => ({ ...invoice, adjustments: options.adjustments ?? invoice.adjustments, order_id: options.orderId === undefined ? invoice.order_id : options.orderId })),
    refundCreditNote: vi.fn(async () => ({ ...creditNote, status: 'refunded' })),
    paymentAttempts: vi.fn(async () => { if (options.attemptsError) throw options.attemptsError; return { items: options.attempts ?? [attempt], total: (options.attempts ?? [attempt]).length } }),
    changeQuote: vi.fn(async () => ({ id: 'new-quote' })), placeOrder: vi.fn(async () => order),
    createPaymentAttempt: vi.fn(async () => { calls.push('pay-link'); return { ...attempt, redirect_url: 'https://pay.example.test/i/1' } }),
    removePaymentMethod: vi.fn(async () => { calls.push('remove-card'); return current }),
    disableAutoRenew: vi.fn(async () => { calls.push('disable-auto-renew'); return current }),
    cancelOrder: vi.fn(async () => { calls.push('cancel'); current = { ...current, pending_order: null }; return order }),
  }
  const hydrated = Vue.ref(options.hydrated ?? true)
  const slots = new Map<string, unknown>()
  const bindings = {
    ...transferBindings, formatBusinessDate, formatBusinessDateTime,
    invoiceStatusBadge, adjustmentStatusBadge, paymentAttemptBadge, customerDisplayBadge, operationStatusBadge, formatCommercialMoney, cadenceLabel,
    ...subscriptions, ...ownerOnly, ...stuckRefund, ...deletionUtils, ...commercial, ...clients, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, reactive: Vue.reactive, onMounted: () => {}, onBeforeUnmount: () => {}, safeReturnTo, sharedTenantLoginUrl: () => null, buildVendorPolicy: () => ({}),
    definePageMeta: () => {}, useHydrated: () => hydrated,
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }),
    useRoute: () => ({ params: { id: options.tenantId && name.startsWith('tenants/') ? options.tenantId : 'customer1' }, path: options.path ?? '/customers/customer1', query: { returnTo: '/customers?state=active', ...(options.tab ? { tab: options.tab } : {}), ...options.query }, fullPath: '/customers/customer1?returnTo=%2Fcustomers' }),
    useVendorContext: () => ({ sharedOnboardingEnabled: Vue.ref(false), can: (grant: string) => (options.grants ?? ['vendor.read', 'vendor.invoices.read', 'vendor.billing.manage', 'vendor.subscriptions.manage']).includes(grant) }),
    useVendorSubscriptions: () => api, useCopyLink: () => ({ copy: vi.fn(), outcomeFor: () => null }),
    useVendorCommercial: () => ({ listPlans: async () => { if (options.plansError) throw options.plansError; return { items: [plan] } }, listBundles: async () => { if (options.bundlesError) throw options.bundlesError; return { items: [] } }, releases: async () => [] }),
    useVendorApi: () => ({ request: async (path: string) => path === 'catalog' ? { items: [] } : { tenants: 1, available_operations: [] } }),
    useTenantRecentOperations: async () => ({ data: Vue.ref([]), error: Vue.ref(null), pending: Vue.ref(false), refresh: vi.fn() }),
    useWorkspaceProvisioning: () => Vue.reactive({ provisioning: null, error: null, pending: false, loginUrl: null, failed: false, stage: 'pending', pollingPaused: false, refreshNow: vi.fn() }),
    useVendorTenant: async () => ({ data: Vue.ref(options.tenantError ? null : { id: options.tenantId ?? 'customer1', name: 'Workspace' }), error: Vue.ref(options.tenantError ?? null), pending: Vue.ref(false), refresh: vi.fn() }),
    refreshNuxtData: vi.fn(), navigateTo: vi.fn(),
    createError: (error: unknown) => error,
    useAsyncData: async (key: string | (() => string), fn: () => Promise<unknown>) => {
      const name = typeof key === 'function' ? key() : key
      const data = Vue.ref<unknown>(null); const error = Vue.ref<unknown>(null); const pending = Vue.ref(false)
      const refresh = vi.fn(async () => { pending.value = true; try { data.value = await fn(); error.value = null } catch (e) { error.value = e } finally { pending.value = false } })
      await refresh()
      if (name.includes('attempt') && options.attemptsLoading) pending.value = true
      const result = { data, error, pending, refresh }; slots.set(name, result); return result
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope(); scopes.push(scope)
  const state = await scope.run(() => component.setup({}, { expose: () => {} }))
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'admin-repairs', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const render = new Function('Vue', transpile(template.code))(Vue)
  async function rendered() {
    const captured: { name: string; props: Record<string, unknown> }[] = []
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render }))
    for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(m => m[1]!))) app.component(name, Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) {
      return () => { captured.push({ name, props: { ...attrs } }); return Vue.h('div', [name === 'NuxtPage' ? 'NESTED PAGE' : null, attrs.title as string, attrs.description as string, name === 'SharedStatusBadge' ? attrs.label as string : null, name === 'SharedPageState' && (attrs.loading || attrs.error) ? (attrs.loading ? 'LOADING' : 'ERROR') : slots.default?.(), slots.header?.(), slots.actions?.(), slots['order-actions']?.(), slots['card-actions']?.(), name === 'SharedRecordPage' ? slots.aside?.() : null]) }
    } }))
    return { html: await renderToString(app), captured }
  }
  return { state, api, calls, hydrated, slots, rendered }
}

function apiWith(request: ReturnType<typeof vi.fn>) {
  const source = stripImports(readFileSync(resolve(import.meta.dirname, '../../composables/useVendorSubscriptions.ts'), 'utf8')).replace('export function', 'function')
  const bindings = {
    invoiceStatusBadge, paymentAttemptBadge, customerDisplayBadge, operationStatusBadge, ...subscriptions, ...commercial, useVendorApi: () => ({ request }) }
  return new Function(...Object.keys(bindings), transpile(`${source}\nreturn useVendorSubscriptions()`))(...Object.values(bindings))
}

describe('commercial request contracts', () => {
  it('loads the encoded by-id customer, never scans a paginated list', async () => {
    const request = vi.fn(async () => customer)
    expect(await apiWith(request).customer('c/5001')).toEqual(customer)
    expect(request.mock.calls).toEqual([['commercial/customers/c%2F5001']])
  })
  it('returns null only for missing customers and propagates outages', async () => {
    const request = vi.fn().mockRejectedValueOnce({ statusCode: 404 }).mockRejectedValueOnce({ status: 503 })
    const api = apiWith(request)
    await expect(api.customer('missing')).resolves.toBeNull()
    await expect(api.customer('outage')).rejects.toEqual({ status: 503 })
  })
  it('sends trimmed cancellation reason and reads typed payment attempts for the order', async () => {
    const request = vi.fn().mockResolvedValueOnce(order).mockResolvedValueOnce({ items: [attempt], total: 1 })
    const api = apiWith(request)
    expect(await api.cancelOrder('order/1', '  customer request  ')).toEqual(order)
    expect(await api.paymentAttempts('order/1')).toEqual({ items: [attempt], total: 1 })
    expect(request.mock.calls).toEqual([['commercial/orders/order%2F1/cancel', { method: 'POST', body: { reason: 'customer request' } }], ['commercial/orders/order%2F1/payment-attempts']])
  })
})

describe('customer detail repairs', () => {
  it.each(['/customers/customer1/change', '/customers/customer1/change/', '/customers/customer1/terms/new'])('renders nested route %s through NuxtPage', async path => {
    const result = await page('customers/[id].vue', { path })
    const { html, captured } = await result.rendered()
    expect(html).toContain('NESTED PAGE')
    expect(captured.some(c => c.name === 'SharedRecordPage')).toBe(false)
  })
  it('keeps customer detail and filtered back target on its own route', async () => {
    const { captured, html } = await (await page('customers/[id].vue')).rendered()
    expect(html).not.toContain('NESTED PAGE')
    expect(captured.find(c => c.name === 'SharedRecordPage')?.props['back-to']).toBe('/customers?state=active')
  })
  it.each([['paid', 'not_started'], ['refund_pending', 'not_started'], ['awaiting_payment', 'queued']])('never offers cancellation for %s/%s', async (payment_state, fulfillment_state) => {
    const p = await page('customers/[id].vue', { tab: 'subscription', subscription: { ...subscription, pending_order: { ...order, payment_state, fulfillment_state } } })
    expect((await p.rendered()).html).not.toContain('vendor.customers.cancelOrder.action')
  })
  it('offers a payment link only with billing rights for an order awaiting payment, and shows the created link', async () => {
    const awaiting = { ...subscription, pending_order: { ...order, payment_state: 'awaiting_payment', fulfillment_state: 'not_started' } }
    const denied = await page('customers/[id].vue', { tab: 'subscription', subscription: awaiting, grants: ['vendor.read', 'vendor.subscriptions.manage'] })
    expect((await denied.rendered()).html).not.toContain('vendor.customers.payLink.create')
    const paid = await page('customers/[id].vue', { tab: 'subscription', subscription: { ...subscription, pending_order: { ...order, payment_state: 'paid', fulfillment_state: 'queued' } } })
    expect((await paid.rendered()).html).not.toContain('vendor.customers.payLink.create')
    const p = await page('customers/[id].vue', { tab: 'subscription', subscription: awaiting })
    expect((await p.rendered()).html).toContain('vendor.customers.payLink.create')
    await p.state.createPayLink()
    expect(p.api.createPaymentAttempt).toHaveBeenCalledWith(order.id)
    expect(p.state.payLink.value).toBe('https://pay.example.test/i/1')
  })
  it('offers neither cancellation nor a payment link while a transfer recorded for the order waits for finance, and a refused link says why', async () => {
    const awaiting = { ...subscription, pending_order: { ...order, payment_state: 'awaiting_payment', fulfillment_state: 'not_started' } }
    const reviewed = (state: string) => [{ ...invoice, transfer_review: { state } }]
    const open = await page('customers/[id].vue', { tab: 'subscription', subscription: awaiting, invoices: reviewed('rejected') })
    expect((await open.rendered()).html).toContain('vendor.customers.cancelOrder.action'); expect((await open.rendered()).html).toContain('vendor.customers.payLink.create')
    const waiting = await page('customers/[id].vue', { tab: 'subscription', subscription: awaiting, invoices: reviewed('pending') })
    const html = (await waiting.rendered()).html
    expect(html).not.toContain('vendor.customers.cancelOrder.action'); expect(html).not.toContain('vendor.customers.payLink.create')
    // Another order's review does not hide this order's actions.
    const other = await page('customers/[id].vue', { tab: 'subscription', subscription: awaiting, invoices: [{ ...invoice, order_id: 'someone-else', transfer_review: { state: 'pending' } }] })
    expect((await other.rendered()).html).toContain('vendor.customers.payLink.create')
    // A review that began after the page loaded: the server refuses, and the refusal is shown in words.
    open.api.createPaymentAttempt.mockRejectedValueOnce(Object.assign(new Error('x'), { statusCode: 409, data: { code: 'transfer_review_pending' } }))
    await open.state.createPayLink()
    expect(open.state.payLinkFailure.value).toBe('vendor.pricing.errors.transfer_review_pending')
  })
  it('closes an open cancellation form, and its typed reason, when the cancellation stops being offered', async () => {
    const awaiting = { ...subscription, pending_order: { ...order, payment_state: 'awaiting_payment', fulfillment_state: 'not_started' } }
    const p = await page('customers/[id].vue', { tab: 'subscription', subscription: awaiting })
    p.state.cancelOpen.value = true; p.state.cancelReason.value = 'customer asked'
    p.api.listInvoices.mockResolvedValue({ items: [{ ...invoice, transfer_review: { state: 'pending' } }], total: 1 })
    await (p.slots.get('vendor:customer-extra:customer1') as { refresh: () => Promise<void> }).refresh()
    expect(p.state.canCancel.value).toBe(false)
    expect(p.state.cancelOpen.value).toBe(false); expect(p.state.cancelReason.value).toBe('')
  })
  it('offers removing the saved card and stopping automatic renewal beside the card facts, with a reason, and only to a subscription manager', async () => {
    const card = { id: 'pm-1', brand: 'visa', last_four: '4242', exp_month: 3, exp_year: 2030, status: 'active', is_default: true }
    const saved = { ...subscription, auto_renew: { enabled: true, consent_at: '2026-10-01T08:00:00.000Z', payment_method: card } }
    const denied = await page('customers/[id].vue', { tab: 'subscription', subscription: saved, grants: ['vendor.read'] })
    expect((await denied.rendered()).html).not.toContain('vendor.customers.cardActions.remove')
    const none = await page('customers/[id].vue', { tab: 'subscription', subscription })
    expect((await none.rendered()).html).not.toContain('vendor.customers.cardActions.remove')
    const p = await page('customers/[id].vue', { tab: 'subscription', subscription: saved })
    const html = (await p.rendered()).html
    expect(html).toContain('vendor.customers.cardActions.remove'); expect(html).toContain('vendor.customers.cardActions.disableAutoRenew')
    // Nothing is sent without a reason; with one, the card is removed on this subscription and the page reads the truth again.
    p.state.cardAction.value = 'remove'
    await p.state.changeCard()
    expect(p.api.removePaymentMethod).not.toHaveBeenCalled()
    p.state.cardReason.value = 'Customer asked by phone'
    await p.state.changeCard()
    expect(p.api.removePaymentMethod).toHaveBeenCalledWith('sub1', 'pm-1', 'Customer asked by phone')
    expect(p.state.cardAction.value).toBeNull()
    p.state.cardAction.value = 'disableAutoRenew'; p.state.cardReason.value = 'Customer asked'
    await p.state.changeCard()
    expect(p.api.disableAutoRenew).toHaveBeenCalledWith('sub1', 'Customer asked')
  })
  it('says the card stays when the provider could not delete it', async () => {
    const card = { id: 'pm-1', brand: 'visa', last_four: '4242', exp_month: 3, exp_year: 2030, status: 'active', is_default: true }
    const p = await page('customers/[id].vue', { tab: 'subscription', subscription: { ...subscription, auto_renew: { enabled: true, consent_at: null, payment_method: card } } })
    p.api.removePaymentMethod.mockRejectedValueOnce({ status: 503, data: { code: 'provider_unavailable' } })
    p.state.cardAction.value = 'remove'; p.state.cardReason.value = 'Customer asked'
    await p.state.changeCard()
    expect(p.state.cardFailure.value).toBe('vendor.customers.cardActions.errors.provider_unavailable')
    expect(p.state.cardAction.value).toBe('remove')
  })
  it('hides and rejects cancellation of an unpaid renewal order', async () => {
    const p = await page('customers/[id].vue', { tab: 'subscription', subscription: { ...subscription, pending_order: { ...order, kind: 'renewal' } } })
    expect((await p.rendered()).html).not.toContain('vendor.customers.cancelOrder.action')
    p.state.cancelOpen.value = true; p.state.cancelReason.value = 'cancel renewal'
    await p.state.cancelPendingOrder()
    expect(p.api.cancelOrder).not.toHaveBeenCalled()
  })
  it('requires grant, hydration and reason, then refreshes truth without optimistic cancellation', async () => {
    const p = await page('customers/[id].vue', { tab: 'subscription' })
    expect((await p.rendered()).html).toContain('vendor.customers.cancelOrder.action')
    p.state.cancelOpen.value = true
    await p.state.cancelPendingOrder()
    expect(p.api.cancelOrder).not.toHaveBeenCalled()
    p.state.cancelReason.value = '  changed choice  '
    expect((await p.rendered()).captured.find(c => c.name === 'SharedUnsavedChanges')?.props.dirty).toBe(true)
    p.hydrated.value = false
    await p.state.cancelPendingOrder(); expect(p.api.cancelOrder).not.toHaveBeenCalled()
    p.hydrated.value = true
    let finish!: () => void
    p.api.cancelOrder.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(order) }))
    const inflight = p.state.cancelPendingOrder()
    expect(p.state.view.value.pending_order.id).toBe(order.id)
    expect((await p.rendered()).captured.find(c => c.name === 'SharedInlineConfirm')?.props.pending).toBe(true)
    finish(); await inflight
    expect(p.api.cancelOrder).toHaveBeenCalledWith(order.id, 'changed choice')
    expect(p.calls.slice(-2)).toEqual(['customer', 'subscription'])
    expect(p.state.cancelReason.value).toBe('')
  })
  it('offers reselection once an initial unpaid order is cancelled', async () => {
    const p = await page('customers/[id].vue', { tab: 'subscription' })
    p.state.cancelOpen.value = true; p.state.cancelReason.value = 'reselect plan'
    await p.state.cancelPendingOrder()
    const { html } = await p.rendered()
    expect(html).not.toContain('vendor.customers.cancelOrder.action')
    expect(html).toContain('vendor.customers.changeSubscription')
    const next = await page('customers/[id]/change.vue', { subscription: { ...subscription, pending_order: null } })
    next.state.planId.value = 'plan2'
    await Vue.nextTick()
    await next.state.recompute()
    expect(next.api.changeQuote).not.toHaveBeenCalled()
    next.state.cadence.value = 'month:1'
    await next.state.recompute()
    expect(next.api.changeQuote).toHaveBeenCalledWith({ customer_id: 'customer1', kind: 'new', subscription_id: 'sub1', expected_subscription_revision: 1, plan_revision_id: 'plan2', bundle_revision_ids: ['bundle2'], cadence: { unit: 'month', count: 1 }, requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 5120 })
    await next.state.place()
    expect(next.api.placeOrder).toHaveBeenCalledWith(expect.objectContaining({ quote_id: 'new-quote', expected_subscription_revision: 1, idempotency_key: expect.any(String) }))
  })
  it('clears the previous quote and freezes selections until a fresh quote resolves', async () => {
    const p = await page('customers/[id]/change.vue', { subscription: { ...subscription, pending_order: null } })
    p.state.planId.value = 'plan2'; await Vue.nextTick(); p.state.cadence.value = 'month:1'
    p.state.quote.value = { id: 'old-quote' }
    let finish!: () => void
    p.api.changeQuote.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve({ id: 'fresh-quote' }) }))
    const pending = p.state.recompute()
    expect(p.state.quote.value).toBeNull()
    const { captured } = await p.rendered()
    expect(captured.filter(c => ['USelect', 'UInput'].includes(c.name)).every(c => c.props.disabled)).toBe(true)
    await p.state.place(); expect(p.api.placeOrder).not.toHaveBeenCalled()
    finish(); await pending
    expect(p.state.quote.value.id).toBe('fresh-quote')
  })
  it.each([['plans', { plansError: { status: 503 } }], ['bundles', { bundlesError: { status: 503 } }]])('shows the retryable error state, not an empty form, when the %s catalog cannot be read', async (_name, options) => {
    const p = await page('customers/[id]/change.vue', { subscription: { ...subscription, pending_order: null }, ...options })
    const { html, captured } = await p.rendered()
    expect(html).toContain('ERROR')
    expect(captured.some(c => c.name === 'USelect')).toBe(false)
    expect(captured.find(c => c.name === 'SharedPageState')?.props.onRetry).toBeTypeOf('function')
  })
  it('preserves applied subscription change requests', async () => {
    const applied = { plan_revision_id: 'plan1', bundle_revision_ids: ['bundle1'], cadence: { unit: 'year', count: 1 }, extra_branch_count: 2, entitlement: { features: { 'users.limit': 3, 'storage.limit_mb': 5120 } } }
    expect(subscriptions.customerQuoteBody('customer1', { ...subscription, applied } as never, { planRevisionId: 'plan2', extraBranches: 3 })).toEqual({ customer_id: 'customer1', kind: 'change', subscription_id: 'sub1', expected_subscription_revision: 1, plan_revision_id: 'plan2', bundle_revision_ids: ['bundle1'], cadence: { unit: 'year', count: 1 }, requested_extra_branches: 3, requested_users: 3, requested_storage_mb: 5120 })
  })
  it('hides financial actions and invoice requests without grants', async () => {
    const p = await page('customers/[id].vue', { grants: ['vendor.read'], tab: 'invoices' })
    const { html } = await p.rendered()
    expect(html).not.toContain('vendor.customers.cancelOrder.action')
    expect(html).not.toContain('vendor.customers.sections.invoices')
    expect(p.state.tab.value).toBe('summary')
    expect(p.api.listInvoices).not.toHaveBeenCalled()
  })
  it.each(['order_not_cancellable', 'payment_reconciliation_required', 'provider_mismatch', 'reason_required'])('keeps %s retryable and reloads current truth', async code => {
    const p = await page('customers/[id].vue', { tab: 'subscription' })
    p.state.cancelOpen.value = true; p.state.cancelReason.value = 'changed choice'
    p.api.cancelOrder.mockRejectedValueOnce({ statusCode: 409, data: { code } })
    await p.state.cancelPendingOrder()
    expect(p.state.cancelFailure.value).toBe(`vendor.customers.cancelOrder.errors.${code}`)
    expect(p.state.cancelReason.value).toBe('changed choice')
    expect(p.state.view.value.pending_order.id).toBe(order.id)
    expect(p.calls.slice(-2)).toEqual(['customer', 'subscription'])
    expect((await p.rendered()).html).toContain(`vendor.customers.cancelOrder.errors.${code}`)
  })
})

describe('invoice payment attempts', () => {
  it('renders actual status, amount, time and the provider reference, never the payment link', async () => {
    const p = await page('invoices/[id].vue')
    expect(p.api.paymentAttempts).toHaveBeenCalledWith(order.id)
    const { html } = await p.rendered()
    expect(html).toContain('vendor.invoices.attemptStatus.pending'); expect(html).toContain('123.45'); expect(html).toContain('2026')
    expect(html).not.toContain('vendor.invoices.attemptsNone'); expect(html).toContain('private-provider-reference'); expect(html).not.toContain('private.example')
  })
  it('shows true empty, loading and retryable error separately', async () => {
    const empty = await page('invoices/[id].vue', { attempts: [] })
    expect((await empty.rendered()).html).toContain('vendor.invoices.attemptsNone')
    const loading = await page('invoices/[id].vue', { attempts: [], attemptsLoading: true })
    expect((await loading.rendered()).html).toContain('LOADING'); expect((await loading.rendered()).html).not.toContain('vendor.invoices.attemptsNone')
    const failed = await page('invoices/[id].vue', { attemptsError: { status: 503 } })
    const { html, captured } = await failed.rendered()
    expect(html).toContain('ERROR'); expect(html).not.toContain('vendor.invoices.attemptsNone')
    const retry = captured.find(c => c.name === 'SharedPageState' && c.props.error)?.props.onRetry
    expect(retry).toBeTypeOf('function'); await (retry as () => Promise<void>)(); expect(failed.api.paymentAttempts).toHaveBeenCalledTimes(2)
  })
  it.each([{ orderId: null }, { grants: ['vendor.read'] }])('does not query attempts without an order or grant: %j', async options => {
    const p = await page('invoices/[id].vue', options)
    expect(p.api.paymentAttempts).not.toHaveBeenCalled()
  })
})

describe('invoice credit notes', () => {
  const draft = (p: Awaited<ReturnType<typeof page>>, reference = 'MOY-REFUND-77', reason = 'Refunded in the dashboard') => {
    p.state.openRefund('note1'); p.state.refundReference.value = reference; p.state.refundReason.value = reason
  }
  it('says there are no adjustments when there are none', async () => {
    const { html } = await (await page('invoices/[id].vue')).rendered()
    expect(html).toContain('vendor.invoices.adjustmentsNone'); expect(html).not.toContain('vendor.invoices.refund.action')
  })
  it('lists a pending credit note with the record-refund action', async () => {
    const { html } = await (await page('invoices/[id].vue', { adjustments: [creditNote] })).rendered()
    expect(html).toContain('vendor.invoices.adjustmentStatus.pending'); expect(html).toContain('vendor.invoices.adjustmentKind.credit_note')
    expect(html).toContain('Provisioning failed after payment'); expect(html).toContain('vendor.invoices.refund.action')
    expect(html).not.toContain('refund-record')
  })
  it('shows the recorded reference and no action once refunded', async () => {
    const refunded = { ...creditNote, status: 'refunded', refund_reference: 'MOY-REFUND-77', refunded_at: '2026-10-05T08:00:00Z', refunded_by: 'account:7', manual_record_allowed: false }
    const { html } = await (await page('invoices/[id].vue', { adjustments: [refunded] })).rendered()
    expect(html).toContain('refund-record'); expect(html).toContain('MOY-REFUND-77'); expect(html).toContain('account:7')
    expect(html).toContain('vendor.invoices.adjustmentStatus.refunded'); expect(html).not.toContain('vendor.invoices.refund.action')
  })
  it.each([{ grants: ['vendor.read'] }, {}])('offers no action to a debit note, a settled note or a role without billing: %j', async options => {
    const p = await page('invoices/[id].vue', { ...options, adjustments: [{ ...creditNote, kind: 'debit_note', manual_record_allowed: false }, { ...creditNote, id: 'note2', status: 'void', manual_record_allowed: false }] })
    expect((await p.rendered()).html).not.toContain('vendor.invoices.refund.action')
  })
  it('hides the action without the billing grant', async () => {
    const p = await page('invoices/[id].vue', { grants: ['vendor.read'], adjustments: [creditNote] })
    expect(p.state.canRecordRefund.value).toBe(false); expect((await p.rendered()).html).not.toContain('vendor.invoices.refund.action')
  })
  it('opens one inline form, validates the draft and records the refund once, then reloads the invoice', async () => {
    const p = await page('invoices/[id].vue', { adjustments: [creditNote] })
    draft(p, 'ab')
    expect((await p.rendered()).captured.find(c => c.name === 'SharedInlineConfirm')?.props.disabled).toBe(true)
    await p.state.recordRefund(); expect(p.api.refundCreditNote).not.toHaveBeenCalled()
    p.state.refundReference.value = '  MOY-REFUND-77  '
    const before = p.api.invoice.mock.calls.length
    await p.state.recordRefund()
    expect(p.api.refundCreditNote).toHaveBeenCalledTimes(1)
    expect(p.api.refundCreditNote).toHaveBeenCalledWith('note1', { external_reference: '  MOY-REFUND-77  ', reason: 'Refunded in the dashboard' })
    expect(p.api.invoice.mock.calls.length).toBe(before + 1)
    expect(p.state.refundNoteId.value).toBeNull(); expect(p.state.refundFailure.value).toBeUndefined()
  })
  it('does not record while another request is in flight or before hydration', async () => {
    const p = await page('invoices/[id].vue', { adjustments: [creditNote], hydrated: false }); draft(p)
    await p.state.recordRefund(); expect(p.api.refundCreditNote).not.toHaveBeenCalled()
    p.hydrated.value = true
    let finish!: () => void
    p.api.refundCreditNote.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(creditNote) }))
    const first = p.state.recordRefund(); await p.state.recordRefund()
    expect(p.api.refundCreditNote).toHaveBeenCalledTimes(1); expect((await p.rendered()).captured.find(c => c.name === 'SharedInlineConfirm')?.props.pending).toBe(true)
    finish(); await first
  })
  it('keeps the draft and says why when the note is no longer pending, and still reloads', async () => {
    const p = await page('invoices/[id].vue', { adjustments: [creditNote] }); draft(p)
    p.api.refundCreditNote.mockRejectedValueOnce({ statusCode: 409, data: { code: 'credit_note_not_pending' } })
    const before = p.api.invoice.mock.calls.length
    await p.state.recordRefund()
    expect(p.state.refundFailure.value).toBe('vendor.invoices.refund.errors.credit_note_not_pending')
    expect(p.state.refundReference.value).toBe('MOY-REFUND-77'); expect(p.api.invoice.mock.calls.length).toBe(before + 1)
    expect((await p.rendered()).html).toContain('vendor.invoices.refund.errors.credit_note_not_pending')
  })
  it('sends the refund request to the invoice route with a trimmed reason', async () => {
    const request = vi.fn(async () => creditNote)
    await apiWith(request).requestRefund('invoice/1', { reason: '  Customer asked on day 3  ' })
    expect(request).toHaveBeenCalledWith('commercial/invoices/invoice%2F1/refund-request', { method: 'POST', body: { reason: 'Customer asked on day 3' } })
  })
  it('sends the void to the invoice route with a trimmed reason and the chosen outcome', async () => {
    const request = vi.fn(async () => ({}))
    await apiWith(request).voidRenewalInvoice('invoice/1', { reason: '  Customer will not pay  ', outcome: 'end' })
    expect(request).toHaveBeenCalledWith('commercial/invoices/invoice%2F1/void', { method: 'POST', body: { reason: 'Customer will not pay', outcome: 'end' } })
  })
  it('sends the refund to the adjustment route with trimmed text', async () => {
    const request = vi.fn(async () => creditNote)
    await apiWith(request).refundCreditNote('note/1', { external_reference: ' MOY-1 ', reason: ' done ' })
    expect(request).toHaveBeenCalledWith('commercial/invoice-adjustments/note%2F1/refund', { method: 'POST', body: { external_reference: 'MOY-1', reason: 'done' } })
  })
})

describe('client record tabs', () => {
  const customerTabs = ['summary', 'subscription', 'invoices', 'workspace', 'operations', 'history']
  it('opens the summary by default and keeps the return target and the tab in every link', async () => {
    const p = await page('customers/[id].vue')
    expect(p.state.tab.value).toBe('summary')
    const items = p.state.tabs.value as { key: string; active: boolean; to: { path: string; query: Record<string, unknown> } }[]
    expect(items.map(item => item.key)).toEqual(customerTabs.map(tab => `customer-tab-${tab}`))
    expect(items.filter(item => item.active).map(item => item.key)).toEqual(['customer-tab-summary'])
    expect(items[0]!.to.query.tab).toBeUndefined()
    expect(items.find(item => item.key === 'customer-tab-history')!.to).toEqual({ path: '/customers/customer1', query: { returnTo: '/customers?state=active', tab: 'history' } })
  })
  it.each(customerTabs)('selects the %s tab from the URL and falls back to the summary for an unknown one', async tab => {
    expect((await page('customers/[id].vue', { tab })).state.tab.value).toBe(tab)
    expect((await page('customers/[id].vue', { tab: 'bogus' })).state.tab.value).toBe('summary')
  })
  it('offers no invoices tab without the billing grant', async () => {
    const p = await page('customers/[id].vue', { grants: ['vendor.read'] })
    expect((p.state.tabs.value as { key: string }[]).map(item => item.key)).toEqual(['customer-tab-summary', 'customer-tab-subscription', 'customer-tab-workspace', 'customer-tab-operations', 'customer-tab-history'])
  })
  it.each(['workspace', 'operations'])('says no workspace is set up on the %s tab of a customer without one', async tab => {
    const { html, captured } = await (await page('customers/[id].vue', { tab })).rendered()
    expect(html).toContain('vendor.customers.noWorkspaceYet')
    expect(captured.some(c => c.name === 'VendorWorkspacePanel' || c.name === 'VendorTenantOperationsPanel')).toBe(false)
  })
  it('shows the workspace and operations panels of the customer workspace', async () => {
    const workspace = (await (await page('customers/[id].vue', { tab: 'workspace', tenantId: 'tenant-9' })).rendered()).captured
    expect((workspace.find(c => c.name === 'VendorWorkspacePanel')?.props.tenant as { id: string }).id).toBe('tenant-9')
    const operations = (await (await page('customers/[id].vue', { tab: 'operations', tenantId: 'tenant-9' })).rendered()).captured
    expect(operations.find(c => c.name === 'VendorTenantOperationsPanel')?.props['tenant-id']).toBe('tenant-9')
    expect((workspace.find(c => c.name === 'VendorTenantProperties')?.props.tenant as { id: string }).id).toBe('tenant-9')
    const summary = (await (await page('customers/[id].vue', { tenantId: 'tenant-9' })).rendered()).captured
    expect(summary.find(c => c.name === 'VendorCustomerGlance')?.props['has-workspace']).toBe(true)
  })
  it('tells the summary when the workspace state could not be read and shows an unknown badge, not registered', async () => {
    const failed = (await (await page('customers/[id].vue', { tenantId: 'tenant-9', tenantError: { status: 503 } })).rendered()).captured.find(c => c.name === 'VendorCustomerGlance')
    expect(failed?.props['workspace-unreadable']).toBe(true)
    expect(failed?.props['workspace-badge']).toEqual({ tone: 'neutral', labelKey: 'vendor.customers.workspaceUnknown' })
    expect(failed?.props.onRetry).toBeTypeOf('function')
    const ok = (await (await page('customers/[id].vue', { tenantId: 'tenant-9' })).rendered()).captured.find(c => c.name === 'VendorCustomerGlance')
    expect(ok?.props['workspace-unreadable']).toBe(false)
    expect(ok?.props['workspace-badge']).toEqual(operationStatusBadge('registered'))
  })
  it('shows one error block with a retry on the workspace tab when the workspace cannot be read', async () => {
    const { html, captured } = await (await page('customers/[id].vue', { tab: 'workspace', tenantId: 'tenant-9', tenantError: { status: 503 } })).rendered()
    expect(html).toContain('ERROR')
    expect(captured.some(c => c.name === 'VendorWorkspacePanel' || c.name === 'VendorTenantProperties')).toBe(false)
  })
  it('passes the invoices-tab availability to the summary', async () => {
    const offered = (await (await page('customers/[id].vue')).rendered()).captured.find(c => c.name === 'VendorCustomerGlance')
    expect(offered?.props['invoices-offered']).toBe(true)
    const hidden = (await (await page('customers/[id].vue', { grants: ['vendor.read'] })).rendered()).captured.find(c => c.name === 'VendorCustomerGlance')
    expect(hidden?.props['invoices-offered']).toBe(false)
  })
  it('guards leaving the page, tab switches included, while a reason is typed on either tab', async () => {
    const p = await page('customers/[id].vue', { tab: 'operations', tenantId: 'tenant-9' })
    expect((await p.rendered()).captured.find(c => c.name === 'SharedUnsavedChanges')?.props).toMatchObject({ dirty: false, 'guard-route-updates': '' })
    p.state.operationsDirty.value = true
    expect((await p.rendered()).captured.find(c => c.name === 'SharedUnsavedChanges')?.props.dirty).toBe(true)
  })
  it('offers a workspace without a customer only the summary, workspace and operations tabs', async () => {
    const p = await page('tenants/[id].vue', { tenantId: 'tenant-9', tab: 'invoices' })
    expect(p.state.tab.value).toBe('summary')
    expect((p.state.tabs.value as { key: string }[]).map(item => item.key)).toEqual(['tenant-tab-summary', 'tenant-tab-workspace', 'tenant-tab-operations'])
    const { captured } = await (await page('tenants/[id].vue', { tenantId: 'tenant-9', tab: 'operations' })).rendered()
    expect(captured.find(c => c.name === 'VendorTenantOperationsPanel')?.props['tenant-id']).toBe('tenant-9')
    expect((await (await page('tenants/[id].vue', { tenantId: 'tenant-9', tab: 'workspace' })).rendered()).captured.some(c => c.name === 'VendorWorkspacePanel')).toBe(true)
    expect((await (await page('tenants/[id].vue', { tenantId: 'tenant-9' })).rendered()).captured.some(c => c.name === 'VendorTenantProperties')).toBe(true)
    expect(captured.find(c => c.name === 'SharedRecordPage')?.props['back-to']).toBe('/customers?state=active')
  })
})
