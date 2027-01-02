import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { BRANCH_NAME_MAX_LENGTH, branchNameSchema, subscriptionDisplayState } from '@liwan/commercial-contracts'
import * as commercial from '@liwan/commercial-ui/app/utils/commercial'
import { entitledFeaturePrefixes } from '@liwan/commercial-ui/app/utils/entitlementApps'
import { invoiceLinesView } from '@liwan/commercial-ui/app/utils/invoiceDocument'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { safeListReturnTo } from '../../composables/useRouteListFilters'
import * as cardPayment from '../../utils/cardPayment'
import * as customerCapabilities from '../../utils/customerCapabilities'
import { queryText } from '../../utils/routeQuery'
import * as subscriptionUtils from '../../utils/subscription'

// Every subscription page as the vendor support account sees it: its own script and template run with a mocked API, plain
// stand-ins for the components, and the real capability rules over the session under test.
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (source: string) => source.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')

const money = { minor: 34_500, currency: 'SAR', exponent: 2 }
const order = { id: 'order-1', kind: 'new', payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: false, due_now: money, created_at: '2026-11-14T08:00:00.000Z' }
const invoice = { id: 'inv-1', number: 'INV-0001', order_id: 'order-1', status: 'issued', total: money, subtotal: money, tax: money, lines: [], period_start: '2026-11-14', period_end: '2026-12-14', due_at: '2026-11-21T09:00:00.000Z' }
const subscription = {
  id: 'sub-1', revision: 1, state: 'active', pending_order: null, cancellation: null, cancellable: true, deletion: null, trial_ends_at: null, trial_outcome: null, pending_free_base_lock: null,
  renewal_at: '2026-12-01', on_free_base: false, applied: { plan_revision_id: 'p', cadence: { unit: 'month', count: 1 }, bundle_revision_ids: [], entitlement: { features: {} } },
  auto_renew: { enabled: true, payment_method: { id: 'pm-1' } },
}
const transfer = { invoice_id: 'inv-1', reference: 'INV-0001', amount_minor: 34_500, currency: 'SAR', exponent: 2, bank: { account_name: 'Liwan', account_number: '1', iban: 'SA1' }, claim: null, transfer_under_review: false }

const EVERYTHING = ['settings.branding.manage', 'access.roles.manage', 'access.users.read', 'settings.company.vat.manage', 'settings.subscription.manage']
type Session = { role: string; capabilities: string[]; is_root_company: boolean; read_only: boolean }
const support: Session = { role: 'vendor', capabilities: EVERYTHING, is_root_company: true, read_only: false }
const administrator: Session = { ...support, role: 'admin' }

async function mountPage(file: string, session: Session, view: Record<string, unknown> | null = subscription, reads: { order?: Record<string, unknown>; transfer?: Record<string, unknown> } = {}) {
  const filename = resolve(import.meta.dirname, '../subscription', file)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: file }).content).replaceAll('import.meta.client', 'false').replace('export default', 'return')
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: file, compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const render = new Function('Vue', transpile(template.code))(Vue)
  const writes = Object.fromEntries(['quote', 'accept', 'branchQuote', 'cancelOrder', 'startCardPayment', 'cancelSubscription', 'resumeSubscription', 'setAutoRenew', 'removeCard', 'convertTrial', 'retryTrialEnd', 'claimBankTransfer', 'requestDeletion', 'confirmDeletion', 'withdrawDeletion'].map(name => [name, vi.fn()]))
  const api = {
    ...writes, done: vi.fn(), preview: vi.fn(async () => null),
    paymentMethods: vi.fn(async () => ({ items: [], total: 0 })), deletion: vi.fn(async () => ({ deletion: null })),
    subscription: vi.fn(async () => { if (!view) throw Object.assign(new Error('none'), { statusCode: 404 }); return view }),
    catalog: vi.fn(async () => ({ plans: [{ id: 'p', name: 'Plan', prices: [] }], bundles: [] })), usage: vi.fn(async () => null),
    branches: vi.fn(async () => ({ items: [] })), trialEndPreview: vi.fn(async () => null),
    order: vi.fn(async () => ({ ...order, ...reads.order })), invoice: vi.fn(async () => invoice), invoices: vi.fn(async () => ({ items: [invoice], total: 1 })), bankTransfer: vi.fn(async () => ({ ...transfer, ...reads.transfer })),
  }
  const caps = customerCapabilities.sessionCustomerCapabilities(session) as string[]
  const bindings = {
    ...commercial, ...cardPayment, ...subscriptionUtils, BRANCH_NAME_MAX_LENGTH, branchNameSchema, subscriptionDisplayState, entitledFeaturePrefixes, humanizeId, queryText, safeListReturnTo, invoiceLinesView, formatDate: (value: string) => `date:${value}`,
    _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, onMounted: () => {}, onBeforeUnmount: () => {}, definePageMeta: () => {}, navigateTo: vi.fn(),
    useI18n: () => ({ t: (key: string) => key, te: () => false, locale: Vue.ref('en') }), useToast: () => ({ add: vi.fn() }), useHydrated: () => Vue.ref(true),
    useAccess: () => ({ can: () => true }), useRefreshShellNotice: () => async () => {}, useSubscriptionApi: () => api,
    useRoute: () => ({ query: { order: 'order-1' }, params: { order: 'order-1', id: 'inv-1' }, path: '/subscription' }),
    useCustomerCapabilities: () => ({
      can: (capability: string) => caps.includes(capability), readOnly: Vue.ref(session.read_only),
      rootCompany: Vue.ref(customerCapabilities.isRootCompanySession(session)), vendorSupport: Vue.ref(customerCapabilities.isVendorSupportSession(session)),
    }),
    useAsyncData: async (_key: unknown, fn: () => Promise<unknown>, options: { immediate?: boolean } = {}) => {
      const data = Vue.ref<unknown>(null); const error = Vue.ref<unknown>(null); const pending = Vue.ref(false)
      const refresh = vi.fn(async () => { data.value = await fn() })
      if (options.immediate !== false) await refresh()
      return { data, error, pending, refresh }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = await scope.run(() => component.setup({}, { expose: () => {} }))
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render }))
  for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({ name, inheritAttrs: false, setup(_, { attrs, slots }) {
      return () => Vue.h('div', { 'data-component': name, 'data-testid': attrs['data-testid'] as string | undefined, 'data-to': typeof attrs.to === 'string' ? attrs.to : undefined, 'data-can-manage': attrs['can-manage'] === undefined ? undefined : String(attrs['can-manage']), 'data-vendor-support': attrs['vendor-support'] === undefined ? undefined : String(attrs['vendor-support']), 'data-archivable': attrs.archivable === undefined ? undefined : String(attrs.archivable) },
        [[attrs.title, attrs.description, attrs.label].filter(value => typeof value === 'string').join(' '), slots.default?.(), slots.actions?.()])
    } }))
  }
  const html = await renderToString(app)
  scope.stop()
  return { html, writes, api }
}

const NOTICE = 'data-component="SubscriptionSupportNotice"'
/** What the page would tell a customer account that may not act; none of it is why support may not. */
const MISLEADING = ['subscription.change.rootCompanyRequired', 'subscription.branches.readOnly', 'subscription.pay.noPermission', 'subscription.trialEnd.accountReadOnly', 'data-component="SharedForbiddenState"']

// Page, and what only an account that may act is offered there.
const PAGES: Array<[string, string[]]> = [
  ['index.vue', ['data-testid="change-subscription"', 'data-can-manage="true"', 'data-testid="delete-workspace"']],
  ['change.vue', ['data-component="SharedFormActions"']],
  ['pay/[order].vue', ['data-testid="pay-continue"', 'data-testid="pay-by-transfer"']],
  ['status.vue', ['data-testid="pay-order"', 'subscription.status.cancel.action']],
  ['branches.vue', ['data-to="/subscription/branches/new"', 'data-archivable="true"']],
  ['branches/new.vue', ['data-component="SharedFormActions"']],
  ['invoices/[id].vue', ['data-testid="bank-transfer-claim"']],
]

describe('the subscription pages for the vendor support account', () => {
  it.each(PAGES)('%s states the support reason and offers no action', async (file, actions) => {
    for (const session of [support, { ...support, is_root_company: false }, { ...support, read_only: true }]) {
      const { html, writes } = await mountPage(file, session)
      expect(html.split(NOTICE)).toHaveLength(2)
      for (const absent of [...actions, ...MISLEADING]) expect(html).not.toContain(absent)
      for (const [name, call] of Object.entries(writes)) expect(call, name).not.toHaveBeenCalled()
    }
  })
  it.each(PAGES)('%s keeps its actions, and no notice, for the system administrator', async (file, actions) => {
    const { html } = await mountPage(file, administrator)
    expect(html).not.toContain(NOTICE)
    for (const action of actions) expect(html).toContain(action)
  })
  it('keeps the data readable: the plan and its panels, the order, the branches and the invoice', async () => {
    const overview = await mountPage('index.vue', support)
    expect(overview.html).toContain('subscription.summary.plan'); expect(overview.html).toContain('data-testid="payment-method"')
    expect(overview.html).toMatch(/SubscriptionCancelPanel"[^>]*data-can-manage="false" data-vendor-support="true"/)
    expect(overview.html).toMatch(/SubscriptionAutoRenewControl"[^>]*data-can-manage="false" data-vendor-support="true"/)
    expect((await mountPage('pay/[order].vue', support)).html).toContain('data-testid="pay-order"')
    expect((await mountPage('status.vue', support)).html).toContain('data-testid="order-status"')
    expect((await mountPage('branches.vue', support)).html).toContain('data-component="SubscriptionBranchSummary"')
    expect((await mountPage('invoices/[id].vue', support)).html).toContain('data-testid="bank-transfer"')
  })
  it('still reads that a transfer is under review, beside the reason, and that a trial payment request expired', async () => {
    const review = await mountPage('pay/[order].vue', support, subscription, { transfer: { transfer_under_review: true } })
    expect(review.html).toContain(NOTICE); expect(review.html).toContain('data-testid="pay-under-review"')
    const branch = await mountPage('pay/[order].vue', { ...support, is_root_company: false }, subscription, { transfer: { transfer_under_review: true } })
    expect(branch.html).toContain('data-testid="pay-under-review"')
    const stale = await mountPage('pay/[order].vue', support, { ...subscription, state: 'trialing' }, { order: { kind: 'renewal' } })
    expect(stale.html).toContain(NOTICE); expect(stale.html).toContain('data-testid="pay-checkout-expired"')
    expect(stale.html).toContain('subscription.pay.checkoutExpired.title'); expect(stale.html).not.toContain('subscription.pay.checkoutExpired.description')
    const staleForAdministrator = await mountPage('pay/[order].vue', administrator, { ...subscription, state: 'trialing' }, { order: { kind: 'renewal' } })
    expect(staleForAdministrator.html).toContain('subscription.pay.checkoutExpired.description')
    for (const { html } of [review, branch, stale]) { expect(html).not.toContain('data-testid="pay-continue"'); expect(html).not.toContain('data-testid="pay-by-transfer"') }
    expect((await mountPage('status.vue', support, subscription, { transfer: { transfer_under_review: true } })).html).toContain('data-testid="order-under-review"')
    expect((await mountPage('invoices/[id].vue', support, subscription, { transfer: { transfer_under_review: true } })).html).toContain('data-testid="bank-transfer-review"')
  })
  it.each([
    ['awaiting_payment', {}], ['activation_failed', { payment_state: 'not_required', fulfillment_state: 'failed' }], ['reversed', { payment_state: 'reversed' }],
  ])('names the order outcome %s without the step it asks of the customer', async (outcome, state) => {
    const asSupport = (await mountPage('status.vue', support, subscription, { order: state })).html
    expect(asSupport).toContain(`subscription.status.outcomes.${outcome}.title`); expect(asSupport).not.toContain(`subscription.status.outcomes.${outcome}.description`)
    expect((await mountPage('status.vue', administrator, subscription, { order: state })).html).toContain(`subscription.status.outcomes.${outcome}.description`)
  })
  it('keeps the description of an outcome that asks for nothing', async () => {
    expect((await mountPage('status.vue', support, subscription, { order: { cancelled: true } })).html).toContain('subscription.status.outcomes.cancelled.description')
  })
  it.each([
    ['invoices/[id].vue', 'subscription.bankTransfer.hint'], ['invoices/[id].vue', 'subscription.invoices.dueBy'], ['branches/new.vue', 'subscription.branches.newDescription'],
  ])('%s leaves out the text that tells the customer how to buy or pay', async (file, text) => {
    expect((await mountPage(file, support)).html).not.toContain(text)
    expect((await mountPage(file, administrator)).html).toContain(text)
  })
  it('still reads when the invoice is due', async () => {
    expect((await mountPage('invoices/[id].vue', support)).html).toContain('subscription.invoices.dueOn')
  })
  it('states the reason on a workspace with no subscription too', async () => {
    expect((await mountPage('index.vue', support, null)).html).toContain(NOTICE)
  })
  it('names the root company, not support, to a customer manager in a branch', async () => {
    const { html } = await mountPage('change.vue', { ...administrator, is_root_company: false })
    expect(html).toContain('subscription.change.rootCompanyRequired'); expect(html).not.toContain(NOTICE)
  })
})

describe('the support reason in the subscription panels', () => {
  const panel = (name: string) => resolve(import.meta.dirname, '../../components/subscription', name)
  const modules = { '@/utils/cardPayment': cardPayment, '@/utils/subscription': subscriptionUtils, '@liwan/ui/app/utils/formatDate': { formatDate: String } }
  it.each([
    ['CancelPanel.vue', { cancellation: null, cancellable: true, renewalOn: '2026-12-01' }, 'subscription.cancel.readOnly'],
    ['CancelPanel.vue', { cancellation: { requested_at: '2026-11-20', requested_by: 'customer', effective_on: '2026-12-01' }, cancellable: false, renewalOn: null }, 'subscription.cancel.readOnly'],
    ['AutoRenewControl.vue', { enabled: true }, 'subscription.autoRenew.readOnly'],
  ])('%s says why to support and keeps its own line for anyone else', async (name, props, ownLine) => {
    const asSupport = await renderShared(panel(name), { ...props, canManage: false, vendorSupport: true }, {}, { modules })
    expect(asSupport).toContain('subscription.support.title'); expect(asSupport).not.toContain(ownLine); expect(asSupport).not.toContain('<button')
    for (const own of ['subscription.cancel.intro', 'subscription.cancel.requestedBy']) expect(asSupport).not.toContain(own)
    if ('cancellation' in props && props.cancellation) expect(asSupport).toContain('subscription.cancel.supportRequestedBy.customer')
    const asReader = await renderShared(panel(name), { ...props, canManage: false }, {}, { modules })
    expect(asReader).toContain(ownLine); expect(asReader).not.toContain('subscription.support.title')
  })
  it('is one notice with the reason and what happens instead', async () => {
    const html = await renderShared(panel('SupportNotice.vue'))
    expect(html).toContain('subscription.support.title'); expect(html).toContain('subscription.support.description')
  })
  it('words a direct refusal from the server the same way', () => {
    expect(subscriptionUtils.refusalKey('support_cannot_decide')).toBe('subscription.support.title')
  })
})
