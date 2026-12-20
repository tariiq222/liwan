import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { subscriptionDisplayState } from '@liwan/commercial-contracts'
import * as cardPayment from '../../utils/cardPayment'
import * as subscriptionUtils from '../../utils/subscription'

// The order status page's own script runs here with a mocked API; its template is rendered with plain stand-ins for the components.
const filename = resolve(import.meta.dirname, '../subscription/status.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (source: string) => source.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const script = stripImports(compileScript(descriptor, { id: 'subscription-status' }).content).replaceAll('import.meta.client', 'false').replace('export default', 'return')
const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'subscription-status', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
const render = new Function('Vue', transpile(template.code))(Vue)

const money = { minor: 34_500, currency: 'SAR', exponent: 2 }
const unpaid = { id: 'order-1', kind: 'new', payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: false, customer_cancellable: true, due_now: money, created_at: '2026-11-14T08:00:00.000Z' }
const invoice = { id: 'inv-1', number: 'INV-0001', order_id: 'order-1', status: 'issued', total: money }
const subscription = { state: 'pending', pending_order: unpaid, trial_ends_at: null, grace_ends_at: null }

async function html(options: { underReview?: boolean; bankTransferFails?: boolean; invoicesFail?: boolean; canBill?: boolean; order?: Record<string, unknown>; cancelOpen?: boolean } = {}) {
  const api = {
    subscription: vi.fn(async () => subscription),
    order: vi.fn(async () => ({ ...(options.order ?? unpaid) })),
    invoices: vi.fn(async () => { if (options.invoicesFail) throw new Error('offline'); return { items: [invoice], total: 1 } }),
    bankTransfer: vi.fn(async () => { if (options.bankTransferFails) throw Object.assign(new Error('none'), { data: { code: 'bank_account_unavailable' } }); return { invoice_id: 'inv-1', transfer_under_review: options.underReview ?? false } }),
    cancelOrder: vi.fn(),
  }
  const capabilities = ['subscription.read', 'subscription.manage', ...(options.canBill === false ? [] : ['billing.read'])]
  const bindings = {
    ...cardPayment, ...subscriptionUtils, subscriptionDisplayState, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onMounted: () => {}, onBeforeUnmount: () => {}, definePageMeta: () => {},
    window: { sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} } },
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }),
    useRoute: () => ({ query: { order: 'order-1' } }), useSubscriptionApi: () => api,
    useCustomerCapabilities: () => ({ can: (capability: string) => capabilities.includes(capability) }), useHydrated: () => Vue.ref(true),
    useAsyncData: async (_key: unknown, fn: () => Promise<unknown>) => {
      const data = Vue.ref<unknown>(null); const error = Vue.ref<unknown>(null); const pending = Vue.ref(false)
      const refresh = vi.fn(async () => { data.value = await fn() })
      await refresh()
      return { data, error, pending, refresh }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const state = await Vue.effectScope().run(() => component.setup({}, { expose: () => {} }))
  if (options.cancelOpen) state.cancelOpen.value = true
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render }))
  for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({ name, inheritAttrs: false, setup(_, { attrs, slots }) {
      return () => Vue.h('div', { 'data-testid': attrs['data-testid'] as string | undefined }, [[attrs.title, attrs.description, attrs.label, attrs.value].filter(Boolean).join(' '), slots.default?.(), slots.actions?.()])
    } }))
  }
  return { page: await renderToString(app), api }
}

describe('the order status page while a recorded transfer waits for finance', () => {
  it('shows the one notice, the payment as under review, and neither "complete payment" nor "cancel"', async () => {
    const { page } = await html({ underReview: true })
    expect(page).toContain('data-testid="order-under-review"')
    expect(page).toContain('subscription.bankTransfer.review.title'); expect(page).toContain('subscription.bankTransfer.review.detail')
    expect(page).toContain('subscription.status.payments.under_review')
    expect(page).not.toContain('data-testid="order-outcome"'); expect(page).not.toContain('subscription.status.outcomes.awaiting_payment')
    expect(page).not.toContain('pay-order'); expect(page).not.toContain('subscription.status.retryPayment'); expect(page).not.toContain('subscription.status.cancel.action')
    expect(page).toContain('subscription.status.refresh')
  })
  it('reads the state from the invoice of this order, not from another', async () => {
    const { api } = await html({ underReview: true })
    expect(api.bankTransfer).toHaveBeenCalledExactlyOnceWith('inv-1')
  })
  it('behaves as before when nothing waits for review', async () => {
    const { page } = await html()
    expect(page).toContain('data-testid="order-outcome"'); expect(page).toContain('pay-order'); expect(page).toContain('subscription.status.cancel.action')
    expect(page).not.toContain('order-under-review')
  })
  it.each([['no bank account', { bankTransferFails: true }], ['a failed invoice read', { invoicesFail: true }], ['no right to read invoices', { canBill: false, underReview: true }]])('behaves as before when it is not known (%s)', async (_name, options) => {
    const { page } = await html(options)
    expect(page).toContain('data-testid="order-outcome"'); expect(page).not.toContain('order-under-review')
  })
  it('reads nothing for an order that is not waiting for payment', async () => {
    const { page, api } = await html({ order: { ...unpaid, payment_state: 'paid', fulfillment_state: 'applied' }, underReview: true })
    expect(api.invoices).not.toHaveBeenCalled(); expect(page).not.toContain('order-under-review')
  })
})

describe('B8: the control plane says which unpaid orders a customer may cancel', () => {
  it('offers the cancel for an unpaid top-up it allows, not by the order kind', async () => {
    const topup = { ...unpaid, kind: 'ai_topup', customer_cancellable: true }
    expect((await html({ order: topup })).page).toContain('subscription.status.cancel.action')
    expect((await html({ order: { ...unpaid, customer_cancellable: false } })).page).not.toContain('subscription.status.cancel.action')
  })
  it('words the refusals a cancel can answer: a payment being checked, an order that is no longer cancellable', () => {
    expect(subscriptionUtils.refusalKey('payment_reconciliation_required')).toBe('subscription.status.cancelRefusals.payment_reconciliation_required')
    expect(subscriptionUtils.refusalKey('order_not_cancellable')).toBe('subscription.status.cancelRefusals.order_not_cancellable')
    expect(subscriptionUtils.refusalKey('transfer_review_pending')).toBe('subscription.bankTransfer.review.pending')
  })
})

describe('B8: cancelling an unpaid top-up is worded as a top-up, not as a first order', () => {
  it('names the balance order, and keeps the first-order wording for a first order', async () => {
    const topup = (await html({ order: { ...unpaid, kind: 'ai_topup' }, cancelOpen: true })).page
    expect(topup).toContain('subscription.status.cancelTopup.title'); expect(topup).toContain('subscription.status.cancelTopup.description')
    expect(topup).not.toContain('subscription.status.cancel.description')
    const first = (await html({ cancelOpen: true })).page
    expect(first).toContain('subscription.status.cancel.description'); expect(first).not.toContain('cancelTopup')
  })
})
