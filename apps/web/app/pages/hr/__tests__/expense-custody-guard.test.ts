import { resolve } from 'node:path'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as registry from '../../../modules/registry'
import * as expenses from '../../../utils/hrExpenses'
import * as dates from '@liwan/ui/app/utils/formatDate'
import * as api from '../../../composables/useApi'
import * as origin from '../../../utils/recordListOrigin'
import * as params from '../../../utils/routeParams'
import * as tags from '@liwan/ui/app/utils/pageHeaderTag'

const category = { id: 2, name: 'Travel', active: true, sequence: 1, revision: 1, requires_receipt: null, finance: null }
const custody = { id: 7, name: 'Travel advance', balance: 80, currency: 'SAR' }
const claim = {
  id: 3, name: 'EXP/3', date: '2026-12-26', state: 'draft', revision: 2,
  funding: 'custody', custody: { id: custody.id, name: custody.name }, currency: 'SAR',
  allowed_actions: ['edit'], employee: { id: 5, name: 'Claimant' }, total: 20,
  lines: [{ id: 4, date: '2026-12-26', category, amount: 20, description: 'Taxi', merchant: null, receipts: [] }],
}
const layout = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
const unused = { __esModule: true, default: Vue.defineComponent({ render: () => null }) }
const query = <T>(data: T) => ({ data: Vue.ref(data), error: Vue.ref<unknown>(null), isLoading: Vue.ref(false), refetch: vi.fn() })

function editor(file: 'new' | '[claimId]', options: { feature?: boolean; company?: 'on' | 'off'; legacy?: boolean; editable?: boolean } = {}) {
  const features = ['hr.enabled', 'hr.expenses', ...(options.feature ? ['hr.custody'] : [])]
  const me = Vue.ref<registry.TenantIdentity>(options.legacy
    ? { capabilities: ['hr.expenses.submit'] }
    : { capabilities: ['hr.expenses.submit'], platform: { readable_features: features, writable_features: features } })
  const settings = query({ custody: options.company ?? 'on', currency: 'SAR' })
  const categories = query({ items: [category], total: 1 })
  const custodies = query({ items: [custody], total: 1 })
  const record = query({ ...claim, allowed_actions: options.editable === false ? [] : ['edit'] })
  const custodyRequests = vi.fn()
  const create = vi.fn(async () => claim)
  const patch = vi.fn(async () => claim)
  const hydrated = Vue.ref(true)
  const mutation = () => ({ isPending: Vue.ref(false), variables: Vue.ref(null), mutateAsync: vi.fn() })
  const formGlobals = {
    useHydrated: () => hydrated,
    useCreateHrExpenseClaim: () => ({ isPending: Vue.ref(false), mutateAsync: create }),
    usePatchHrExpenseClaim: () => ({ isPending: Vue.ref(false), mutateAsync: patch }),
  }
  const form = loadShared(resolve(import.meta.dirname, '../../../components/hr/expenses/ExpenseClaimForm.vue'), {
    globals: formGlobals,
    modules: { '@liwan/ui/app/utils/formatDate': dates, '@/composables/useApi': api, '@/utils/hrExpenses': expenses },
  })
  const page = loadShared(resolve(import.meta.dirname, `../expenses/${file}.vue`), {
    globals: {
      useRoute: () => ({ path: '/hr/expenses/3', params: { claimId: '3' }, query: { edit: '1' }, hash: '' }),
      useRouter: () => ({ resolve: () => ({ fullPath: '/hr/expenses' }), replace: vi.fn() }),
      useRecordListPaths: () => Vue.ref(['/hr/expenses']),
      useAccess: () => ({ can: () => true }), useMe: () => ({ me }),
      useHrExpenseSettings: () => settings, useHrExpenseCategories: () => categories,
      useHrExpenseClaim: () => record,
      useHrCustodyList: (input: unknown, enabled: Vue.MaybeRefOrGetter<boolean>) => {
        if (Vue.toValue(enabled)) custodyRequests(Vue.toValue(input))
        return custodies
      },
      useStepHrExpenseClaim: mutation, useRefuseHrExpenseClaim: mutation,
      usePostHrExpenseClaim: mutation, usePayHrExpenseClaim: mutation,
      useHrExpensePostingPreview: () => query(null), usePaymentJournals: () => query([]),
      navigateTo: vi.fn(),
    },
    modules: {
      '@/components/hr/expenses/ExpenseClaimForm.vue': { __esModule: true, default: form },
      ...Object.fromEntries(['ExpenseApprovalCard', 'ExpenseClaimActions', 'ExpenseJournalConfirm', 'ExpenseLineReceipts', 'ExpensePostingPreview'].map(name => [`@/components/hr/expenses/${name}.vue`, unused])),
      '@/modules/registry': registry, '@/utils/recordListOrigin': origin, '@/utils/routeParams': params,
      '@/composables/useApi': api, '@/utils/hrExpenses': expenses,
      '@liwan/ui/app/utils/formatDate': dates, '@liwan/ui/app/utils/pageHeaderTag': tags,
    },
  })
  let retry: (() => void) | undefined
  let submit: (() => Promise<void>) | undefined
  let formState: { funding: string; custodyId?: string; lines: expenses.ExpenseLineDraft[] } | undefined
  const pageState = Vue.defineComponent({
    inheritAttrs: false, props: ['loading', 'error'],
    setup(props, { attrs, slots }) {
      retry = attrs.onRetry as () => void
      return () => props.loading ? Vue.h('p', 'loading') : props.error ? Vue.h('p', 'error') : Vue.h('section', slots.default?.())
    },
  })
  const uform = Vue.defineComponent({
    inheritAttrs: false, props: ['state'],
    setup(props, { attrs, slots }) {
      submit = attrs.onSubmit as () => Promise<void>
      formState = props.state
      return () => Vue.h('form', { 'data-testid': 'editor' }, slots.default?.())
    },
  })
  const select = Vue.defineComponent({
    inheritAttrs: false, props: ['items', 'modelValue'],
    setup(props, { attrs }) {
      return () => Vue.h('select', attrs, (props.items as { value: string; label: string }[]).map(item => Vue.h('option', { value: item.value }, item.label)))
    },
  })
  async function render() {
    retry = undefined; submit = undefined; formState = undefined
    const app = Vue.createSSRApp({ render: () => Vue.h(page) })
    const stubs = {
      ...DEFAULT_STUBS, SharedCreatePanel: layout, SharedRecordPage: layout, SharedPageState: pageState,
      SharedUnsavedChanges: layout, SharedFormSection: layout, SharedFormActions: layout, SharedSubCard: layout,
      UForm: uform, UFormField: layout, USelect: select, UInput: layout, SharedDateField: layout, SharedMoneyField: layout,
      SharedRecordSection: layout, SharedPropertiesPanel: layout, SharedPropertyRow: layout,
    }
    for (const [name, component] of Object.entries(stubs)) app.component(name, component)
    return renderToString(app)
  }
  return { render, settings, categories, custodies, custodyRequests, create, patch, hydrated,
    retry: () => retry?.(), submit: () => submit?.(), formState: () => formState }
}

describe.each(['new', '[claimId]'] as const)('%s expense editor custody availability', (page) => {
  it('opens out-of-pocket claims without requesting a disabled custody feature', async () => {
    const subject = editor(page)
    const html = await subject.render()
    expect(html).toContain('data-testid="editor"')
    if (page === 'new') expect(html).not.toContain('hr-expense-funding')
    expect(subject.custodyRequests).not.toHaveBeenCalled()
  })

  it.each(['error', 'loading'] as const)('ignores stale custody %s and skips its retry when unavailable', async (state) => {
    const subject = editor(page)
    subject.custodies.error.value = state === 'error' ? new Error('Custody disabled') : null
    subject.custodies.isLoading.value = state === 'loading'
    expect(await subject.render()).toContain('data-testid="editor"')
    subject.retry()
    expect(subject.settings.refetch).toHaveBeenCalledOnce()
    expect(subject.categories.refetch).toHaveBeenCalledOnce()
    expect(subject.custodies.refetch).not.toHaveBeenCalled()
  })

  it('also ignores stale custody errors when the company switch is off', async () => {
    const subject = editor(page, { feature: true, company: 'off' })
    subject.custodies.error.value = new Error('Earlier custody failure')
    expect(await subject.render()).toContain('data-testid="editor"')
    expect(subject.custodyRequests).not.toHaveBeenCalled()
  })

  it('keeps enabled custody requests, options, loading, errors and retry functional', async () => {
    const subject = editor(page, { feature: true })
    const html = await subject.render()
    expect(html).toContain('hr-expense-funding')
    if (page === '[claimId]') expect(html).toContain('Travel advance')
    expect(subject.custodyRequests).toHaveBeenCalledWith({ mine: true, state: 'issued', limit: 100 })
    subject.custodies.isLoading.value = true
    expect(await subject.render()).not.toContain('data-testid="editor"')
    subject.custodies.isLoading.value = false
    subject.custodies.error.value = new Error('Custody unavailable')
    expect(await subject.render()).not.toContain('data-testid="editor"')
    subject.retry()
    expect(subject.custodies.refetch).toHaveBeenCalledOnce()
  })

  it('retains the established ungated feature semantics for legacy identities', async () => {
    const subject = editor(page, { legacy: true })
    await subject.render()
    expect(subject.custodyRequests).toHaveBeenCalledOnce()
  })
})

it('keeps saved custody funding and its id when editing with custody unavailable', async () => {
  const subject = editor('[claimId]')
  await subject.render()
  expect(subject.formState()).toMatchObject({ funding: 'custody', custodyId: '7' })
  await subject.submit()
  expect(subject.patch).toHaveBeenCalledWith({ id: 3, body: expect.objectContaining({ funding: 'custody', custody_id: 7, revision: 2 }) })
})

it('creates an out-of-pocket claim with custody unavailable', async () => {
  const subject = editor('new')
  await subject.render()
  Object.assign(subject.formState()!.lines[0]!, { categoryId: '2', amount: '20', description: 'Taxi' })
  await subject.submit()
  expect(subject.create).toHaveBeenCalledWith(expect.objectContaining({ funding: 'out_of_pocket', custody_id: null }))
})

it('preserves the hydration guard on the claim save', async () => {
  const subject = editor('[claimId]')
  subject.hydrated.value = false
  const html = await subject.render()
  expect(html.match(/<button[^>]*data-testid="hr-expense-submit"[^>]*>/)?.[0]).toContain('disabled')
  await subject.submit()
  expect(subject.patch).not.toHaveBeenCalled()
  subject.hydrated.value = true
  expect((await subject.render()).match(/<button[^>]*data-testid="hr-expense-submit"[^>]*>/)?.[0]).not.toContain('disabled')
  await subject.submit()
  expect(subject.patch).toHaveBeenCalledOnce()
})

it('preserves the edit permission gate without requesting custody on the record view', async () => {
  const subject = editor('[claimId]', { feature: true, editable: false })
  expect(await subject.render()).not.toContain('data-testid="editor"')
  expect(subject.custodyRequests).not.toHaveBeenCalled()
})
