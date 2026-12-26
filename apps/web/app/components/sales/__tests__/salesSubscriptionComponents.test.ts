import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import {
  SALES_SUBSCRIPTION_LIMITS,
  SalesSubscriptionProblemReasonSchema,
  SubscriptionCycleSchema,
  SubscriptionStatusSchema,
  type SalesOrderSubscription,
  type SalesSubscriptionTerms,
} from '@liwan/contracts'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { vueBindings } from '../../../../tests/vueBindings'
import { canReach, type AccessIdentity } from '../../../utils/accessPolicy'
import * as salesErrors from '../../../composables/sales/salesErrors'
import * as salesSubscriptionDraft from '../../../composables/sales/salesSubscriptionDraft'
import ar from '../../../../i18n/locales/ar/sales.json'
import en from '../../../../i18n/locales/en/sales.json'

const TERMS: SalesSubscriptionTerms = {
  cycle: 'monthly',
  founding_ends_on: '2027-01-15',
  admin_name: 'سارة القحطاني',
  admin_login: 'sara@nakheel.sa',
  workspace_slug: 'al-nakheel',
  currency: 'SAR',
  lines: [
    { product_id: 1, name: 'باقة أساسية', quantity: 2, unit_price: 108 },
    { product_id: 2, name: 'مستخدم إضافي', quantity: 10, unit_price: 25 },
  ],
}

const link = Vue.defineComponent({
  inheritAttrs: false,
  props: ['to'],
  setup: (props, { attrs, slots }) => () => Vue.h('a', { href: props.to, 'data-testid': attrs['data-testid'] }, slots.default?.()),
})
const badge = Vue.defineComponent({
  inheritAttrs: false,
  props: ['label', 'tone'],
  setup: (props, { attrs }) => () => Vue.h('span', { 'data-testid': attrs['data-testid'], 'data-badge': props.label, 'data-tone': props.tone }),
})
const section = Vue.defineComponent({
  inheritAttrs: false,
  props: ['title'],
  setup: (props, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [Vue.h('h2', props.title), slots.default?.()]),
})

const renderSection = (props: Record<string, unknown>) => renderShared(
  resolve(import.meta.dirname, '../SalesOrderSubscription.vue'),
  props,
  {},
  {
    hydrated: true,
    stubs: { NuxtLink: link, SharedStatusBadge: badge, SharedRecordSection: section },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDate: (day: string) => day },
      '@/utils/formatCurrency': { formatCurrency: (amount: number, currency: string) => `${amount} ${currency}` },
    },
  },
)

describe('SalesOrderSubscription', () => {
  it('renders cycle, first billing day, administrator, workspace address, lines and notes', async () => {
    const html = await renderSection({ terms: TERMS, problem: null, subscription: null })
    expect(html).toContain('data-testid="sales-subscription"')
    expect(html).toContain('sales.subscription.cycle.monthly')
    expect(html).toContain('2027-01-15')
    expect(html).toContain('سارة القحطاني')
    expect(html).toContain('sara@nakheel.sa')
    expect(html).toContain('al-nakheel')
    expect(html).toContain('data-testid="sales-subscription-line-0"')
    expect(html).toContain('باقة أساسية')
    expect(html).toContain('108 SAR')
    expect(html).toContain('sales.subscription.perCycleTaxExclusive')
    expect(html).toContain('data-testid="sales-subscription-every-line-note"')
    expect(html).toContain('data-testid="sales-subscription-pdf-hint"')
    expect(html).not.toContain('sales-subscription-problem')
    expect(html).not.toContain('sales-subscription-opened')
    expect(html).not.toContain('sales-subscription-draft-hint')
  })

  it('omits null administrator and workspace fields, and shows a localized problem warning without raw server text', async () => {
    const html = await renderSection({
      terms: { ...TERMS, admin_name: null, admin_login: null, workspace_slug: null },
      problem: { reason: 'currency', message: 'RAW SERVER ENGLISH MESSAGE' },
      subscription: null,
      returnToDraftHint: true,
    })
    expect(html).not.toContain('sales-subscription-admin-name')
    expect(html).not.toContain('sales-subscription-admin-login')
    expect(html).not.toContain('sales-subscription-workspace-slug')
    expect(html).toContain('data-testid="sales-subscription-problem"')
    expect(html).toContain('sales.subscription.reasons.currency')
    expect(html).not.toContain('RAW SERVER ENGLISH MESSAGE')
    expect(html).toContain('data-testid="sales-subscription-draft-hint"')
  })

  it('links to the opened subscription with its reference and status badge', async () => {
    const html = await renderSection({
      terms: { ...TERMS, admin_name: null, admin_login: null, workspace_slug: null },
      problem: null,
      subscription: { id: 12, reference: 'SUB-00012', status: 'active' },
    })
    expect(html).toContain('data-testid="sales-subscription-opened"')
    expect(html).toContain('href="/subscriptions/12"')
    expect(html).toContain('SUB-00012')
    expect(html).toContain('data-badge="sales.subscription.status.active"')
    expect(html).toContain('data-tone="success"')
  })
})

function compileFormScript() {
  const filename = resolve(import.meta.dirname, '../SalesOrderSubscriptionForm.vue')
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'SalesOrderSubscriptionForm.vue', inlineTemplate: false }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  return ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
}

describe('SalesOrderSubscriptionForm', () => {
  function setupForm(terms: SalesSubscriptionTerms | null = TERMS) {
    const putCalls: unknown[] = []
    const deleteCalls: unknown[] = []
    const saveMutation = {
      behaviour: async (args: unknown): Promise<SalesOrderSubscription> => {
        putCalls.push(args)
        return { terms: TERMS, problem: null, subscription: null }
      },
      isPending: Vue.ref(false),
    }
    const clearMutation = {
      behaviour: async (id: number): Promise<SalesOrderSubscription> => {
        deleteCalls.push(id)
        return { terms: null, problem: null, subscription: null }
      },
      isPending: Vue.ref(false),
    }
    const scope = {
      Vue,
      ...vueBindings,
      SALES_SUBSCRIPTION_LIMITS,
      SubscriptionCycleSchema,
      focusFormField: () => false,
      companyDay: () => '2026-12-26',
      ...salesErrors,
      ...salesSubscriptionDraft,
      useI18n: () => ({ t: (key: string) => key }),
      useHydrated: () => Vue.ref(true),
      useSetSalesSubscriptionTerms: () => ({ mutateAsync: (args: unknown) => saveMutation.behaviour(args), isPending: saveMutation.isPending }),
      useClearSalesSubscriptionTerms: () => ({ mutateAsync: (id: number) => clearMutation.behaviour(id), isPending: clearMutation.isPending }),
    }
    const component = new Function(...Object.keys(scope), compileFormScript())(...Object.values(scope))
    const emitted: [string, unknown?][] = []
    const state = component.setup({ orderId: 7, terms }, { expose: () => {}, emit: (name: string, payload?: unknown) => emitted.push([name, payload]) })
    return { state, putCalls, deleteCalls, saveMutation, clearMutation, emitted }
  }

  it('saves valid terms via PUT, clears dirty state, and emits done', async () => {
    const { state, putCalls, emitted } = setupForm(null)
    expect(state.dirty.value).toBe(false)
    state.draft.value.cycle = 'yearly'
    state.draft.value.foundingEndsOn = '2027-02-01'
    state.draft.value.adminName = '  Sara  '
    state.draft.value.adminLogin = 'sara@example.com'
    state.draft.value.workspaceSlug = '  Al-Nakheel '
    expect(state.dirty.value).toBe(true)

    await state.save()
    expect(putCalls).toEqual([{
      id: 7,
      terms: {
        cycle: 'yearly',
        founding_ends_on: '2027-02-01',
        admin_name: 'Sara',
        admin_login: 'sara@example.com',
        workspace_slug: 'al-nakheel',
      },
    }])
    expect(state.dirty.value).toBe(false)
    expect(emitted[0]?.[0]).toBe('done')
  })

  it('shows server 422 field errors on the named field and keeps top alert hidden', async () => {
    const { state, saveMutation, emitted } = setupForm(TERMS)

    saveMutation.behaviour = async () => { throw Object.assign(new Error('raw'), { status: 422, code: 'invalid', field: 'founding_ends_on' }) }
    await state.save()
    expect(state.foundingEndsError.value).toBe('sales.subscription.errors.founding_ends_on')
    expect(state.alertVisible.value).toBe(false)

    saveMutation.behaviour = async () => { throw Object.assign(new Error('raw'), { status: 422, code: 'invalid', field: 'admin_login' }) }
    await state.save()
    expect(state.adminLoginError.value).toBe('sales.subscription.errors.admin_login')
    expect(state.alertVisible.value).toBe(false)

    saveMutation.behaviour = async () => { throw Object.assign(new Error('raw'), { status: 422, code: 'invalid', field: 'workspace_slug' }) }
    await state.save()
    expect(state.workspaceSlugError.value).toBe('sales.subscription.errors.workspace_slug')
    expect(state.alertVisible.value).toBe(false)
    expect(emitted).toEqual([])
  })

  it('shows reason refusals at the top without raw server text, and marks administrator fields on administrator_missing', async () => {
    const { state, saveMutation } = setupForm(TERMS)

    saveMutation.behaviour = async () => { throw Object.assign(new Error('RAW ENGLISH'), { status: 422, code: 'invalid', details: { reason: 'currency' } }) }
    await state.save()
    expect(state.alertVisible.value).toBe(true)
    expect(state.refusalMessage.value).toBe('sales.subscription.reasons.currency')
    expect(state.adminNameError.value).toBeUndefined()
    expect(state.adminLoginError.value).toBeUndefined()

    saveMutation.behaviour = async () => { throw Object.assign(new Error('RAW ENGLISH'), { status: 422, code: 'invalid', details: { reason: 'administrator_missing' } }) }
    await state.save()
    expect(state.alertVisible.value).toBe(true)
    expect(state.refusalMessage.value).toBe('sales.subscription.reasons.administrator_missing')
    expect(state.adminNameError.value).toBe('sales.subscription.reasons.administrator_missing')
    expect(state.adminLoginError.value).toBe('sales.subscription.reasons.administrator_missing')

    saveMutation.behaviour = async () => { throw Object.assign(new Error('RAW ENGLISH'), { status: 500, code: 'internal' }) }
    await state.save()
    expect(state.refusalMessage.value).toBe('errors.generic')
  })

  it('removes terms via DELETE and emits done', async () => {
    const { state, deleteCalls, emitted } = setupForm(TERMS)
    state.confirmingRemove.value = true
    await state.remove()
    expect(deleteCalls).toEqual([7])
    expect(state.confirmingRemove.value).toBe(false)
    expect(emitted[0]?.[0]).toBe('done')
  })

  it('waits for hydration before enabling save and remove buttons', async () => {
    const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
    const renderForm = (hydrated: boolean) => renderShared(
      resolve(import.meta.dirname, '../SalesOrderSubscriptionForm.vue'),
      { orderId: 7, terms: TERMS },
      {},
      {
        hydrated,
        stubs: {
          SharedUnsavedChanges: passthrough,
          SharedSubCard: passthrough,
          UFormField: passthrough,
          SharedSegmentedControl: passthrough,
          SharedDateField: passthrough,
          UInput: passthrough,
          SharedInlineConfirm: passthrough,
        },
        modules: {
          '@liwan/contracts': { SALES_SUBSCRIPTION_LIMITS, SubscriptionCycleSchema },
          '@liwan/ui/app/utils/formErrors': { focusFormField: () => false },
          '@/utils/companyDay': { companyDay: () => '2026-12-26' },
          '@/composables/sales/salesErrors': salesErrors,
          '@/composables/sales/salesSubscriptionDraft': salesSubscriptionDraft,
          '@/composables/sales/useSalesSubscriptionTerms': {
            useSetSalesSubscriptionTerms: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
            useClearSalesSubscriptionTerms: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
          },
        },
      },
    )
    const before = await renderForm(false)
    expect(before).toMatch(/<button[^>]*\sdisabled[^>]*data-testid="sales-subscription-save"/)
    expect(before).toMatch(/<button[^>]*\sdisabled[^>]*data-testid="sales-subscription-remove"/)
    const after = await renderForm(true)
    expect(after).not.toMatch(/<button[^>]*\sdisabled[^>]*data-testid="sales-subscription-save"/)
    expect(after).not.toMatch(/<button[^>]*\sdisabled[^>]*data-testid="sales-subscription-remove"/)
  })
})

describe('sales record page subscription visibility', () => {
  const PAGE = resolve(import.meta.dirname, '../../../pages/sales/[id].vue')
  const ACTIONS = { edit: true, confirm: true, cancel: true, reopen: false, lock: false, unlock: false, duplicate: true, assign: false, send: true }
  const ORDER = {
    id: 7, number: 'S00007', state: 'draft', locked: false, expired: false, source: 'staff', customer_answer: null,
    salesperson: { id: 2, name: 'Maha', user_id: 2 }, actions: ACTIONS, resend_refused: false, support_refused: false,
  }
  const block = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', [slots.actions?.(), slots.default?.(), slots.aside?.()]) })
  const rowActions = Vue.defineComponent({ props: { actions: { type: Array, required: true } }, setup: props => () => Vue.h('ul', (props.actions as { label: string }[]).map(action => Vue.h('li', action.label))) })
  const sectionStub = Vue.defineComponent({
    props: ['terms', 'returnToDraftHint'],
    setup: props => () => Vue.h('div', { 'data-testid': 'stub-subscription', 'data-draft-hint': String(Boolean(props.returnToDraftHint)) }),
  })
  const mutation = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false), variables: Vue.ref(undefined) })
  const OTHER_SECTIONS = ['CustomerAnswer', 'OrderAssign', 'OrderDelivery', 'OrderDetails', 'OrderInvoiceForm', 'OrderInvoicing', 'OrderLinesPanel', 'OrderOpportunity', 'OrderPayment', 'OrderRefund', 'OrderSubscriptionForm']

  const pageState = Vue.defineComponent({ props: ['error'], emits: ['retry'], setup: () => () => Vue.h('div', { 'data-testid': 'stub-page-state' }) })

  async function renderOrderPage(opts: { identity: AccessIdentity; edit: boolean; data: SalesOrderSubscription | null | undefined; error?: unknown }) {
    let queryEnabled: boolean | undefined
    const order = { ...ORDER, actions: { ...ACTIONS, edit: opts.edit } }
    const html = await renderShared(PAGE, {}, {}, {
      modules: {
        ...Object.fromEntries(OTHER_SECTIONS.map(name => [`@/components/sales/Sales${name}.vue`, { __esModule: true, default: block }])),
        '@/components/sales/SalesOrderSubscription.vue': { __esModule: true, default: sectionStub },
        '@liwan/ui/app/utils/statusTone': { STATUS_COLOR: {} },
        '@/utils/recordListOrigin': { owningListBack: () => '/sales', recordChildTo: (path: string) => path },
        '@/utils/routePath': { normalizedPath: (path: string) => path },
        '@/utils/formFeedback': { saveErrorMessage: () => 'error' },
        '@/utils/salesInvoicing': { salesInvoicePath: () => '/finance' },
        '@/composables/useApi': { ApiError: class ApiError extends Error {} },
        '@/components/sales/salesStatus': { SALES_STATE_TONE: {} },
        '@/composables/sales/salesErrors': salesErrors,
        '@/composables/sales/useSalesOrders': {
          useSalesOrder: () => ({ data: Vue.ref(order), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: () => undefined }),
          useSalesTransition: mutation, useDuplicateSalesOrder: mutation, useShareSalesOrderLink: mutation,
        },
        '@/composables/sales/useSalesSubscriptionTerms': {
          useSalesSubscriptionTerms: (_id: unknown, enabled: Vue.MaybeRefOrGetter<boolean>) => {
            queryEnabled = Boolean(Vue.toValue(enabled))
            return { data: Vue.ref(queryEnabled ? opts.data : null), error: Vue.ref(opts.error ?? null), isLoading: Vue.ref(false), refetch: () => undefined }
          },
        },
      },
      globals: {
        useRoute: () => ({ params: { id: '7' }, path: '/sales/7', query: {}, hash: '' }),
        useRecordListPaths: () => Vue.ref(['/sales']),
        useAccess: () => ({ can: (capability: string) => canReach(opts.identity, capability) }),
        useMe: () => ({ me: Vue.ref({ id: 2, company: { id: 1 } }) }),
        useToast: () => ({ add: () => undefined }),
        navigateTo: () => undefined,
      },
      stubs: { SharedRecordPage: block, SharedRecordSection: block, SharedInlineConfirm: block, SharedRowActions: rowActions, SharedPageState: pageState, UInput: block, NuxtPage: block },
    })
    return { html, queryEnabled }
  }

  const fullIdentity = (features: string[] = ['sales.enabled', 'subscriptions.enabled']): AccessIdentity => ({
    capabilities: ['sales.read', 'sales.quotations.manage', 'subscriptions.read', 'subscriptions.manage'],
    platform: { readable_features: features, writable_features: features },
  })

  it('fetches terms only with both read rights and both features on, and shows the action only with both manage rights and edit', async () => {
    const allowed = await renderOrderPage({ identity: fullIdentity(), edit: true, data: { terms: TERMS, problem: null, subscription: null } })
    expect(allowed.queryEnabled).toBe(true)
    expect(allowed.html).toContain('sales.subscription.open')
    expect(allowed.html).toContain('data-testid="stub-subscription" data-draft-hint="false"')

    // Missing subscriptions.enabled feature disables both read query and action.
    const noSubFeature = await renderOrderPage({ identity: fullIdentity(['sales.enabled']), edit: true, data: { terms: TERMS, problem: null, subscription: null } })
    expect(noSubFeature.queryEnabled).toBe(false)
    expect(noSubFeature.html).not.toContain('sales.subscription.open')
    expect(noSubFeature.html).not.toContain('stub-subscription')

    // Missing subscriptions.read disables the query; missing subscriptions.manage hides the action.
    const readOnly = await renderOrderPage({
      identity: { capabilities: ['sales.read', 'sales.quotations.manage', 'subscriptions.read'], platform: { readable_features: ['sales.enabled', 'subscriptions.enabled'], writable_features: ['sales.enabled', 'subscriptions.enabled'] } },
      edit: true,
      data: { terms: TERMS, problem: null, subscription: null },
    })
    expect(readOnly.queryEnabled).toBe(true)
    expect(readOnly.html).not.toContain('sales.subscription.open')
    expect(readOnly.html).toContain('data-testid="stub-subscription" data-draft-hint="false"')
  })

  it('offers the form only once the terms have loaded, and shows a failed read with a retry', async () => {
    const loading = await renderOrderPage({ identity: fullIdentity(), edit: true, data: undefined })
    expect(loading.html).not.toContain('sales.subscription.open')
    expect(loading.html).not.toContain('stub-page-state')

    const failed = await renderOrderPage({ identity: fullIdentity(), edit: true, data: undefined, error: new Error('down') })
    expect(failed.html).not.toContain('sales.subscription.open')
    expect(failed.html).toContain('data-testid="stub-page-state"')

    const ordinary = await renderOrderPage({ identity: fullIdentity(), edit: true, data: { terms: null, problem: null, subscription: null } })
    expect(ordinary.html).toContain('sales.subscription.open')
    expect(ordinary.html).not.toContain('stub-page-state')
  })

  it('hides the action and shows the return-to-draft hint when terms exist on a non-editable order, and renders nothing when data is null', async () => {
    const sent = await renderOrderPage({ identity: fullIdentity(), edit: false, data: { terms: TERMS, problem: null, subscription: null } })
    expect(sent.html).not.toContain('sales.subscription.open')
    expect(sent.html).toContain('data-testid="stub-subscription" data-draft-hint="true"')

    const absent = await renderOrderPage({ identity: fullIdentity(), edit: true, data: null })
    expect(absent.html).not.toContain('stub-subscription')
    expect(absent.html).not.toContain('sales-action-error')
  })
})

const at = (tree: unknown, path: string) => path.split('.').reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], tree)
const missing = (tree: unknown, locale: string, paths: string[]) => paths.filter(path => typeof at(tree, path) !== 'string' || at(tree, path) === '').map(path => `${locale}: ${path}`)

describe('the subscription strings', () => {
  it('has a word in both languages for every refusal reason, cycle, status, field error and label', () => {
    const paths = [
      ...SalesSubscriptionProblemReasonSchema.options.map(reason => `subscription.reasons.${reason}`),
      ...SubscriptionCycleSchema.options.map(cycle => `subscription.cycle.${cycle}`),
      ...SubscriptionStatusSchema.options.map(status => `subscription.status.${status}`),
      ...['cycle', 'founding_ends_on', 'admin_name', 'admin_login', 'workspace_slug', 'beingConfirmed', 'notOpened'].map(key => `subscription.errors.${key}`),
      ...['title', 'open', 'cycleLabel', 'foundingEnds', 'adminName', 'adminLogin', 'workspaceSlug', 'openedSubscription', 'linesTitle', 'linesEmpty', 'perCycleTaxExclusive', 'everyLineNote', 'pdfHint', 'returnToDraftHint', 'problemTitle'].map(key => `subscription.${key}`),
      ...['title', 'hint', 'cycle', 'cycleHint', 'foundingEnds', 'foundingEndsHint', 'adminName', 'adminLogin', 'adminLoginHint', 'workspaceSlug', 'workspaceSlugHint', 'save', 'saveError', 'remove', 'removeConfirmTitle', 'removeConfirmHint', 'removeConfirmAction'].map(key => `subscription.form.${key}`),
    ]
    expect([...missing(ar.sales, 'ar', paths), ...missing(en.sales, 'en', paths)]).toEqual([])
  })

  it('uses no em dash', () => {
    for (const tree of [ar.sales.subscription, en.sales.subscription]) expect(JSON.stringify(tree)).not.toContain('—')
  })
})
