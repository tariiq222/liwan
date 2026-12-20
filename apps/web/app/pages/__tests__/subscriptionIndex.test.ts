import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { subscriptionDisplayState, tenantDeletionSchema } from '@liwan/commercial-contracts'
import { entitledFeaturePrefixes } from '@liwan/commercial-ui/app/utils/entitlementApps'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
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
  applied: { cadence: { unit: 'month', count: 1 }, entitlement: { features: { 'crm.enabled': true, 'ai.enabled': true, 'tasks.enabled': true, 'zzz.enabled': true } } },
  auto_renew: { enabled: false, payment_method: null },
  ...overrides,
})

async function mountPage(view: Record<string, unknown> | null, capabilities = ['subscription.read', 'subscription.manage'], query: Record<string, string> = {}, invoices: Record<string, unknown>[] = [], underReview = false, failInvoices = false) {
  const api = {
    subscription: vi.fn(async () => view), usage: vi.fn(async () => null), branches: vi.fn(async () => null), invoices: vi.fn(async () => { if (failInvoices) throw new Error('offline'); return { items: invoices, total: invoices.length } }),
    bankTransfer: vi.fn(async () => ({ transfer_under_review: underReview })),
  }
  const messages: Record<string, string> = { 'subscription.apps.crm': 'إدارة العملاء', 'subscription.apps.ai': 'Liwan AI', 'subscription.apps.tasks': 'مهام المشاريع' }
  const bindings = {
    ...subscriptionUtils, subscriptionStanding, cancelBlockedBy, headerRequestButton, contactIsPrimary, subscriptionDisplayState, entitledFeaturePrefixes, humanizeId, formatDate: (value: string) => `date:${value}`,
    payPath: (id: string) => `/subscription/pay/${id}`,
    _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, definePageMeta: () => {}, navigateTo: vi.fn(), useRoute: () => ({ query }),
    useI18n: () => ({ t: (key: string) => messages[key] ?? key, te: (key: string) => key in messages, locale: Vue.ref('ar') }),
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
          [[attrs.title, attrs.label, attrs.value].filter(Boolean).join(' '), slots.default?.(), slots.actions?.()])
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
  it('a paying workspace keeps its active badge, its renewal row and the change button', async () => {
    const { html } = await mountPage(sub())
    expect(html).toContain('data-state="active"'); expect(html).toContain('subscription.state.active')
    expect(html).toContain('subscription.summary.renewal'); expect(html).toContain('date:2026-12-01')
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

describe('the services of the workspace', () => {
  it('name every application in the customer language, never a Latin id', async () => {
    const { html } = await mountPage(sub())
    expect(html).toContain('Liwan AI'); expect(html).toContain('مهام المشاريع'); expect(html).toContain('إدارة العملاء')
    expect(html).not.toContain('>Tasks<'); expect(html).not.toContain('>Ai<')
  })
})
