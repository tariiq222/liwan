import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { subscriptionDisplayState, tenantDeletionSchema } from '@liwan/commercial-contracts'
import * as subscriptionUtils from '../../utils/subscription'
import { cancelBlockedBy, contactIsPrimary, headerRequestButton, subscriptionStanding } from '../../utils/subscriptionStanding'

// The overview page's own script runs with a mocked API and the Nuxt auto-imports stood in for; its template renders with plain stand-ins.
const filename = resolve(import.meta.dirname, '../../components/subscription/Overview.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (source: string) => source.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const script = stripImports(compileScript(descriptor, { id: 'subscription-index' }).content).replaceAll('import.meta.client', 'true').replace('export default', 'return')
const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'subscription-index', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
const render = new Function('Vue', transpile(template.code))(Vue)

const sub = (overrides: Record<string, unknown> = {}) => ({
  state: 'active', pending_order: null, cancellation: null, cancellable: false, deletion: null, trial_ends_at: null,
  renewal_at: '2026-12-01',
  current_period: { start: '2026-11-01', end: '2026-12-01' },
  applied: { cadence: { unit: 'month', count: 1 } },
  auto_renew: { enabled: false, payment_method: null },
  ...overrides,
})

/** What `GET /agreement` answers for a customer: terms only, never a guide price, a floor, a seller or a draft. */
const agreementTerms = (over: Record<string, unknown> = {}) => ({
  id: '00000000-0000-4000-8000-000000000050', version: 1, status: 'active', issued_at: '2026-10-01T08:00:00.000Z', apps: ['crm', 'ai', 'tasks'], users: 12, storage_mb: 20480, extra_branches: 2,
  ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 }, term_months: 12, end_date: null, recurring_minor: 150000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', ...over,
})
const IN_FORCE = { active: agreementTerms(), pending: null }

async function mountPage(view: Record<string, unknown> | null, capabilities = ['subscription.read', 'subscription.manage'], query: Record<string, string> = {}, invoices: Record<string, unknown>[] = [], underReview = false, failInvoices = false, agreement: Record<string, unknown> | 'fail' = IN_FORCE) {
  const api = {
    subscription: vi.fn(async () => view), agreement: vi.fn(async () => { if (agreement === 'fail') throw new Error('offline'); return agreement }), usage: vi.fn(async () => null), branches: vi.fn(async () => null), invoices: vi.fn(async () => { if (failInvoices) throw new Error('offline'); return { items: invoices, total: invoices.length } }),
    bankTransfer: vi.fn(async () => ({ transfer_under_review: underReview })),
  }
  const bindings = {
    ...subscriptionUtils, subscriptionStanding, cancelBlockedBy, headerRequestButton, contactIsPrimary, subscriptionDisplayState, formatDate: (value: string) => `date:${value}`,
    payPath: (id: string) => `/subscription/pay/${id}`,
    _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, definePageMeta: () => {}, navigateTo: vi.fn(), useRoute: () => ({ query }),
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }),
    useHydrated: () => Vue.ref(true), useAccess: () => ({ can: () => true }), useRefreshShellNotice: () => async () => {},
    useSubscriptionApi: () => api,
    useCustomerCapabilities: () => ({ can: (capability: string) => capabilities.includes(capability), readOnly: Vue.ref(false), rootCompany: Vue.computed(() => true), canRequest: Vue.computed(() => capabilities.includes('subscription.manage')) }),
    useAsyncData: async (_key: unknown, fn: () => Promise<unknown>) => {
      const data = Vue.ref<unknown>(null); const error = Vue.ref<unknown>(null); const pending = Vue.ref(false)
      const refresh = vi.fn(async () => { data.value = await fn() })
      await refresh()
      return { data, error, pending, refresh }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = await scope.run(() => component.setup({}, { expose: () => {} }))
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render }))
  for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({
      name, inheritAttrs: false,
      setup(_, { attrs, slots }) {
        return () => Vue.h('div', { 'data-component': name, 'data-testid': attrs['data-testid'] as string | undefined, 'data-state': attrs['data-state'] as string | undefined, 'data-kind': (attrs.standing as { kind?: string } | undefined)?.kind, 'data-to': attrs.to as string | undefined },
          [[attrs.title, attrs.description, attrs.label, attrs.value].filter(Boolean).join(' '), slots.default?.(), slots.actions?.()])
      },
    }))
  }
  const html = await renderToString(app)
  scope.stop()
  return { html, api }
}

describe('the subscription page', () => {
  it('tells a reader who may not manage the subscription who to ask, instead of a dead button', async () => {
    const { html } = await mountPage(sub(), ['subscription.read'])
    expect(html).toContain('data-testid="ask-subscription-manager"'); expect(html).toContain('subscription.request.askManager')
    expect(html).not.toContain('data-testid="change-subscription"')
    expect((await mountPage(sub())).html).not.toContain('ask-subscription-manager')
  })
  it('confirms a request that was just sent, and only then', async () => {
    const sent = await mountPage(sub(), undefined, { request: 'sent' })
    expect(sent.html).toContain('data-testid="request-sent"'); expect(sent.html).toContain('subscription.request.sentTitle')
    expect((await mountPage(sub())).html).not.toContain('request-sent')
  })
  it('a paying workspace keeps its active badge, its agreement and the change button', async () => {
    const { html } = await mountPage(sub())
    expect(html).toContain('data-state="active"'); expect(html).toContain('subscription.state.active')
    expect(html).toContain('data-testid="agreement"')
    expect(html).toContain('data-testid="change-subscription"'); expect(html).toContain('subscription.summary.change')
  })
  it('keeps the request button for a workspace that is ending: the request is its way back to sales', async () => {
    const { html } = await mountPage(sub({ cancellation: { effective_on: '2026-12-31', requested_by: 'customer', requested_at: '2026-12-01T00:00:00.000Z' } }))
    expect(html).toContain('data-testid="cancelled-banner"'); expect(html).toContain('data-testid="change-subscription"')
  })
  it('a pending order still shows its own state', async () => {
    const pending = { id: 'o1', payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: false }
    const { html } = await mountPage(sub({ pending_order: pending }))
    expect(html).toContain('data-state="awaiting_payment"')
  })
})

const BILLING = ['subscription.read', 'subscription.manage', 'billing.read']
const TRIAL_END = '2027-03-14T21:00:00.000Z'
const invoice = (over: Record<string, unknown> = {}) => ({ id: 'inv-1', order_id: 'order-1', kind: 'renewal', status: 'issued', total: { currency: 'SAR', exponent: 2, minor: 345_000 }, period_start: '2027-03-15', due_at: TRIAL_END, ...over })

describe('where the subscription stands, in each state', () => {
  const kind = async (view: Record<string, unknown>, invoices: Record<string, unknown>[] = [], underReview = false, capabilities = BILLING) => {
    const { html } = await mountPage(view, capabilities, {}, invoices, underReview)
    return /data-kind="([a-z_]+)"/.exec(html)?.[1] ?? null
  }
  it('trial running, first invoice open, transfer under review', async () => {
    expect(await kind(sub({ state: 'trialing', trial_ends_at: '2099-01-01T00:00:00.000Z' }))).toBe('trial')
    expect(await kind(sub({ state: 'trialing', trial_ends_at: TRIAL_END }), [invoice()])).toBe('trial_invoice')
    expect(await kind(sub({ state: 'trialing', trial_ends_at: TRIAL_END }), [invoice()], true)).toBe('review')
  })
  it('stopped for the first invoice, stopped for a renewal, stopped with nothing to pay, and ended', async () => {
    expect(await kind(sub({ state: 'suspended', trial_ends_at: TRIAL_END }), [invoice()])).toBe('stopped_first')
    expect(await kind(sub({ state: 'suspended', trial_ends_at: null }), [invoice({ period_start: '2027-05-15' })])).toBe('stopped')
    expect(await kind(sub({ state: 'suspended', trial_ends_at: null }))).toBe('stopped_none')
    expect(await kind(sub({ state: 'cancelled', trial_ends_at: null }))).toBe('ended')
  })
  it('says nothing for a healthy paying subscription, and reads no invoice a reader may not see', async () => {
    expect(await kind(sub())).toBeNull()
    const page = await mountPage(sub({ state: 'suspended' }), ['subscription.read'])
    expect(page.api.invoices).not.toHaveBeenCalled()
  })
  it('says why the renewal cannot be cancelled while an invoice for a used period is owed, and points to it', async () => {
    const { html } = await mountPage(sub({ cancellable: false, used_period_unpaid: true }), BILLING, {}, [invoice({ period_start: '2026-11-01' })])
    expect(html).toContain('data-testid="cancel-blocked"'); expect(html).toContain('subscription.cancel.refusals.used_period_unpaid')
    expect(html).toContain('data-to="/subscription/invoices/inv-1"')
    expect((await mountPage(sub({ cancellable: false, used_period_unpaid: true }), BILLING)).html).not.toContain('cancel-blocked')
    expect((await mountPage(sub({ cancellable: true }), BILLING, {}, [invoice()])).html).not.toContain('cancel-blocked')
  })
})

describe('the one primary button of a stopped or ended workspace is the notice\'s', () => {
  it('keeps the request button primary while running, secondary while stopped for non-payment, and gone when the notice itself sends to sales', async () => {
    const header = async (view: Record<string, unknown>, invoices: Record<string, unknown>[] = []) => {
      const { html } = await mountPage(view, BILLING, {}, invoices)
      const match = /data-testid="change-subscription"/.exec(html)
      return match ? 'shown' : 'hidden'
    }
    expect(await header(sub())).toBe('shown')
    expect(await header(sub({ state: 'suspended', trial_ends_at: TRIAL_END }), [invoice()])).toBe('shown')
    expect(headerRequestButton(null)).toBe('primary')
    expect(headerRequestButton({ kind: 'stopped_first' })).toBe('secondary'); expect(headerRequestButton({ kind: 'stopped' })).toBe('secondary')
    expect(headerRequestButton({ kind: 'trial_invoice' })).toBe('primary')
    for (const kind of ['ended', 'stopped_none'] as const) { expect(headerRequestButton({ kind }), kind).toBe('hidden'); expect(contactIsPrimary({ kind }), kind).toBe(true) }
    expect(await header(sub({ state: 'cancelled' }))).toBe('hidden')
    expect(await header(sub({ state: 'suspended', trial_ends_at: null }))).toBe('hidden')
    expect(contactIsPrimary({ kind: 'stopped' })).toBe(false)
  })
})

describe('the one primary button of a stopped or ended workspace is the notice\'s', () => {
  it('keeps the request button primary while running, secondary while stopped for non-payment, and gone when the notice itself sends to sales', async () => {
    const header = async (view: Record<string, unknown>, invoices: Record<string, unknown>[] = []) => {
      const { html } = await mountPage(view, BILLING, {}, invoices)
      return /data-testid="change-subscription"/.test(html) ? 'shown' : 'hidden'
    }
    expect(await header(sub())).toBe('shown')
    expect(await header(sub({ state: 'suspended', trial_ends_at: TRIAL_END }), [invoice()])).toBe('shown')
    expect(headerRequestButton(null)).toBe('primary')
    for (const kind of ['stopped_first', 'stopped', 'used_period'] as const) expect(headerRequestButton({ kind }), kind).toBe('secondary')
    expect(headerRequestButton({ kind: 'trial_invoice' })).toBe('primary')
    for (const kind of ['ended', 'stopped_none'] as const) { expect(headerRequestButton({ kind }), kind).toBe('hidden'); expect(contactIsPrimary({ kind }), kind).toBe(true) }
    expect(await header(sub({ state: 'cancelled' }))).toBe('hidden')
    expect(await header(sub({ state: 'suspended', trial_ends_at: null }))).toBe('hidden')
    expect(contactIsPrimary({ kind: 'stopped' })).toBe(false)
  })
})

describe('B8: past due, unreadable invoices and a scheduled deletion on a stopped workspace', () => {
  const kindOf = async (view: Record<string, unknown>, capabilities = BILLING, invoices: Record<string, unknown>[] = [], failInvoices = false) => {
    const { html } = await mountPage(view, capabilities, {}, invoices, false, failInvoices)
    return { html, kind: /data-kind="([a-z_]+)"/.exec(html)?.[1] ?? null }
  }
  it('past_due shows its own notice instead of silence', async () => {
    expect((await kindOf(sub({ state: 'past_due', grace_ends_at: '2099-01-01T00:00:00.000Z' }), BILLING, [invoice()])).kind).toBe('past_due')
  })
  it('invoices the reader may not see are not "no invoices"; a failed read offers a retry', async () => {
    expect((await kindOf(sub({ state: 'suspended' }), ['subscription.read', 'subscription.manage'])).kind).toBe('stopped_unread')
    expect((await kindOf(sub({ state: 'suspended' }), BILLING, [], true)).kind).toBe('stopped_unread')
    expect((await kindOf(sub({ state: 'suspended' }), BILLING, [])).kind).toBe('stopped_none')
  })
  it('a stopped workspace shows its scheduled deletion to whoever may withdraw it, and offers no new request', async () => {
    const CAN = [...BILLING, 'tenant.delete']
    // What the control plane sends, built through its schema: `can_withdraw` is true until the deletion runs.
    const scheduled = tenantDeletionSchema.parse({ state: 'confirmed', requested_at: '2099-01-11T21:30:00Z', code_expires_at: null, confirmed_at: '2099-01-11T22:00:00Z', due_at: '2099-02-11T21:30:00Z' })
    expect(scheduled.can_withdraw).toBe(true)
    expect((await kindOf(sub({ state: 'suspended', deletion: scheduled }), CAN)).html).toContain('data-testid="delete-workspace"')
    expect((await kindOf(sub({ state: 'cancelled', deletion: scheduled }), CAN)).html).toContain('data-testid="delete-workspace"')
    expect((await kindOf(sub({ state: 'suspended', deletion: null }), CAN)).html).not.toContain('delete-workspace')
    expect((await kindOf(sub({ state: 'active', deletion: null }), CAN)).html).toContain('data-testid="delete-workspace"')
    expect((await kindOf(sub({ state: 'suspended', deletion: scheduled }), BILLING)).html).not.toContain('delete-workspace')
  })
})

describe('the agreement on the subscription page', () => {
  const pending = (over: Record<string, unknown> = {}) => agreementTerms({ id: '00000000-0000-4000-8000-000000000051', version: 2, status: 'issued', ...over })
  it('shows the agreement in force and nothing pending when none waits', async () => {
    const { html, api } = await mountPage(sub())
    expect(api.agreement).toHaveBeenCalledOnce()
    expect(html).toContain('data-testid="agreement"'); expect(html).toContain('subscription.agreement.title')
    expect(html).not.toContain('data-testid="pending-agreement"')
    expect(html).not.toContain('subscription.summary.none')
  })
  it('shows an unpaid first deal as the pending agreement, with no agreement in force', async () => {
    const { html } = await mountPage(sub({ state: 'pending' }), undefined, {}, [], false, false, { active: null, pending: pending({ setup_fee_minor: 50000 }) })
    expect(html).toContain('data-testid="pending-agreement"'); expect(html).toContain('subscription.agreement.pendingPaymentTitle')
    // One card, not an empty agreement card above the one that holds everything.
    expect(html).not.toContain('data-testid="agreement"'); expect(html).not.toContain('subscription.summary.none')
    expect(html).toContain('subscription.agreement.hintFirstPayment')
  })
  it('names a change that waits for payment, and what it asks now only when its open order says so', async () => {
    const order = { id: 'order-9', payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: false, due_now: { currency: 'SAR', exponent: 2, minor: 4000 } }
    const asked = await mountPage(sub({ pending_order: order }), undefined, {}, [], false, false, { active: agreementTerms(), pending: pending({ recurring_minor: 180000 }) })
    expect(asked.html).toContain('subscription.agreement.pendingChangeTitle'); expect(asked.html).toContain('subscription.agreement.hintChangePayment')
    const free = await mountPage(sub({ pending_order: { ...order, due_now: { currency: 'SAR', exponent: 2, minor: 0 } } }), undefined, {}, [], false, false, { active: agreementTerms(), pending: pending({ recurring_minor: 180000 }) })
    expect(free.html).toContain('subscription.agreement.pendingChangeTitle')
  })
  it('shows a change that waits for the renewal day beside the one in force', async () => {
    const { html } = await mountPage(sub(), undefined, {}, [], false, false, { active: agreementTerms(), pending: pending({ starts: 'renewal', recurring_minor: 120000 }) })
    expect(html).toContain('subscription.agreement.pendingRenewalTitle'); expect(html).not.toContain('subscription.agreement.pendingPaymentTitle')
    expect(html).toContain('subscription.agreement.hintRenewal'); expect(html).not.toContain('data-testid="pending-agreement-payment"')
    expect(html).not.toContain('subscription.summary.none')
  })
  describe('the action on the agreement waiting for its first payment', () => {
    const firstDeal = { active: null, pending: pending() }
    const open = (over: Record<string, unknown> = {}) => ({ id: 'inv-1', order_id: 'order-1', kind: 'initial', status: 'issued', total: { currency: 'SAR', exponent: 2, minor: 150000 }, period_start: '2026-12-01', due_at: '2026-12-10T08:00:00.000Z', ...over })
    const awaiting = { id: 'order-1', payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: false }
    const state = (html: string) => /data-testid="pending-agreement-payment"[^>]*data-state="([a-z_]+)"|data-state="([a-z_]+)"[^>]*data-testid="pending-agreement-payment"/.exec(html)?.slice(1).find(Boolean) ?? null
    it('leads whoever may pay to the open order', async () => {
      const page = await mountPage(sub({ state: 'pending', pending_order: awaiting }), BILLING, {}, [open()], false, false, firstDeal)
      expect(state(page.html)).toBe('awaiting_payment'); expect(page.html).toContain('data-to="/subscription/pay/order-1"'); expect(page.html).toContain('subscription.agreement.pay')
    })
    it('leads to the open invoice order when the subscription carries no order of its own', async () => {
      const page = await mountPage(sub({ state: 'pending' }), BILLING, {}, [open()], false, false, firstDeal)
      expect(page.html).toContain('data-to="/subscription/pay/order-1"')
    })
    it('says the state to a reader but gives the button only to who may pay', async () => {
      const page = await mountPage(sub({ state: 'pending', pending_order: awaiting }), ['subscription.read'], {}, [], false, false, firstDeal)
      expect(state(page.html)).toBe('awaiting_payment'); expect(page.html).not.toContain('data-testid="pending-agreement-pay"'); expect(page.html).not.toContain('/subscription/pay/')
    })
    it('a transfer under review is shown as such, with the invoice and no payment', async () => {
      const page = await mountPage(sub({ state: 'pending', pending_order: awaiting }), BILLING, {}, [open()], true, false, firstDeal)
      expect(state(page.html)).toBe('under_review'); expect(page.html).toContain('data-to="/subscription/invoices/inv-1"'); expect(page.html).not.toContain('/subscription/pay/')
    })
    it('while the trial still runs nothing is issued, and there is nothing to pay', async () => {
      const page = await mountPage(sub({ state: 'trialing', trial_ends_at: '2099-01-01T00:00:00.000Z' }), BILLING, {}, [], false, false, firstDeal)
      expect(state(page.html)).toBe('trial_running'); expect(page.html).not.toContain('data-testid="pending-agreement-pay"')
    })
  })
  it('says the section could not be read, never that there is no agreement, and keeps the rest of the page', async () => {
    const { html } = await mountPage(sub(), undefined, {}, [], false, false, 'fail')
    expect(html).toContain('subscription.sectionError'); expect(html).not.toContain('subscription.summary.none')
    expect(html).toContain('data-testid="payment-method"')
  })
  it('offers the AI balance only to the manager of a running subscription whose agreement holds the AI application', async () => {
    const offered = (html: string) => html.includes('data-testid="ai-balance"')
    expect(offered((await mountPage(sub())).html)).toBe(true)
    expect(offered((await mountPage(sub({ state: 'trialing', trial_ends_at: '2099-01-01T00:00:00.000Z' }))).html)).toBe(true)
    expect(offered((await mountPage(sub(), ['subscription.read'])).html)).toBe(false)
    for (const state of ['suspended', 'cancelled', 'past_due']) expect(offered((await mountPage(sub({ state }))).html), state).toBe(false)
    expect(offered((await mountPage(sub(), undefined, {}, [], false, false, { active: agreementTerms({ apps: ['crm'] }), pending: null })).html)).toBe(false)
    expect(offered((await mountPage(sub(), undefined, {}, [], false, false, { active: null, pending: pending() })).html)).toBe(false)
    expect(offered((await mountPage(sub(), undefined, {}, [], false, false, 'fail')).html)).toBe(false)
  })
})
