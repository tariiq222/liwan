import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { renderToString } from 'vue/server-renderer'
import type { FxRevaluationPreview as FxPreviewData } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import * as model from '../currencyModel'
import FxRevaluationPreview from '../FxRevaluationPreview.vue'

const DIGEST = 'a'.repeat(64)
const TODAY = '2026-12-17'
const BASE_PREVIEW: FxPreviewData = {
  date: '2026-11-30',
  method: 'open_items',
  reversal: 'next_day',
  reversal_date: '2026-12-01',
  rates: [{ currency: 'USD', date: '2026-11-30', rate: 3.76 }],
  totals: { gain: 25, loss: 0, net: 25 },
  by_currency: [{ currency: 'USD', gain: 25, loss: 0, net: 25 }],
  lines: { items: [], total: 0 },
  basis_digest: DIGEST,
  blockers: [],
}

const mocks = vi.hoisted(() => ({
  previewData: null as FxPreviewData | null,
  isPlaceholder: false,
  refetch: vi.fn(),
  post: vi.fn(),
  replace: vi.fn(),
}))

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/composables/finance/financeFiscalSetup', () => ({ financeToday: () => TODAY }))
vi.mock('@/utils/routeQuery', () => import('../../../../utils/routeQuery'))
vi.mock('../FxRevaluationLines.vue', () => ({ default: { name: 'FxRevaluationLines', render: () => null } }))
vi.mock('../FxRevaluationSummary.vue', () => ({ default: { name: 'FxRevaluationSummary', render: () => null } }))
vi.mock('@/composables/finance/useFinanceFxRevaluations', () => ({
  useFinanceFxPreview: () => ({
    data: Vue.ref(mocks.previewData),
    isPending: Vue.ref(false),
    isFetching: Vue.ref(false),
    isPlaceholderData: Vue.ref(mocks.isPlaceholder),
    error: Vue.ref(null),
    refetch: mocks.refetch,
  }),
  usePostFxRevaluation: () => ({ mutateAsync: mocks.post, isPending: Vue.ref(false) }),
}))

afterEach(() => {
  mocks.previewData = null
  mocks.isPlaceholder = false
  mocks.refetch.mockReset()
  mocks.post.mockReset()
  mocks.replace.mockReset()
  vi.unstubAllGlobals()
})

const previewFile = resolve(import.meta.dirname, '../FxRevaluationPreview.vue')
const translator = (key: string) => key === 'app.listSeparator' ? ', ' : key

function loadScript() {
  const descriptor = parse(readFileSync(previewFile, 'utf8'), { filename: previewFile }).descriptor
  const compiled = compileScript(descriptor, { id: 'fx-revaluation-preview', inlineTemplate: false }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  return ts.transpileModule(compiled, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
}

type PreviewState = {
  date: Vue.ComputedRef<string>
  blocked: Vue.ComputedRef<boolean>
  canPost: Vue.ComputedRef<boolean>
  failure: Vue.Ref<string>
  blockerRows: Vue.ComputedRef<Array<{ code: string; text: string; link: { to: string; label: string } | null }>>
  setDate: (value: string | null) => void
  submit: () => Promise<void>
}

function mountPreview(options: {
  preview?: FxPreviewData | null
  capabilities?: string[]
  hydrated?: boolean
  queryDate?: string
  placeholder?: boolean
} = {}) {
  const capabilities = new Set(options.capabilities ?? ['finance.currency.read', 'finance.currency.manage', 'finance.entries.post'])
  const query = Vue.reactive<Record<string, unknown>>(options.queryDate ? { date: options.queryDate } : { date: '2026-11-30' })
  const dataRef = Vue.ref<FxPreviewData | null>(options.preview === undefined ? BASE_PREVIEW : options.preview)
  const bindings: Record<string, unknown> = {
    _defineComponent: Vue.defineComponent,
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    useHydrated: () => Vue.ref(options.hydrated ?? true),
    useI18n: () => ({ t: translator }),
    useAccess: () => ({ can: (key: string) => capabilities.has(key) }),
    useRoute: () => ({ path: '/finance/accounting/fx-revaluations/new', query }),
    useRouter: () => ({ replace: mocks.replace }),
    queryDay: (v: unknown) => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : null,
    financeToday: () => TODAY,
    useFinanceFxPreview: () => ({
      data: dataRef,
      isPending: Vue.ref(false),
      isFetching: Vue.ref(false),
      isPlaceholderData: Vue.ref(options.placeholder ?? false),
      error: Vue.ref(null),
      refetch: mocks.refetch,
    }),
    usePostFxRevaluation: () => ({ mutateAsync: mocks.post, isPending: Vue.ref(false) }),
    FxRevaluationLines: {}, FxRevaluationSummary: {},
    ApiError, ...model,
  }
  const component = new Function(...Object.keys(bindings), loadScript())(...Object.values(bindings)) as {
    setup: (props: Record<string, unknown>, ctx: Record<string, unknown>) => PreviewState
  }
  const emitted: Array<[string, unknown]> = []
  const state = component.setup({ backTo: '/finance/accounting/fx-revaluations' }, {
    emit: (event: string, value?: unknown) => { emitted.push([event, value]) },
    expose: () => {}, attrs: {}, slots: {},
  })
  return { state, emitted }
}

async function renderMarkup(options: { preview?: FxPreviewData; capabilities?: string[]; hydrated?: boolean } = {}) {
  const capabilities = new Set(options.capabilities ?? ['finance.currency.read', 'finance.currency.manage', 'finance.entries.post'])
  mocks.previewData = options.preview ?? BASE_PREVIEW
  vi.stubGlobal('ref', Vue.ref)
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('watch', Vue.watch)
  vi.stubGlobal('useHydrated', () => Vue.ref(options.hydrated ?? true))
  vi.stubGlobal('useI18n', () => ({ t: translator }))
  vi.stubGlobal('useAccess', () => ({ can: (key: string) => capabilities.has(key) }))
  vi.stubGlobal('useRoute', () => ({ path: '/finance/accounting/fx-revaluations/new', query: { date: '2026-11-30' } }))
  vi.stubGlobal('useRouter', () => ({ replace: mocks.replace }))
  const app = Vue.createSSRApp(FxRevaluationPreview, { backTo: '/finance/accounting/fx-revaluations' })
  const pass = (tag: string) => Vue.defineComponent({ inheritAttrs: true, setup: (_, { slots, attrs }) => () => Vue.h(tag, attrs, slots.default?.()) })
  app.component('UForm', pass('form'))
    .component('UFormField', pass('div'))
    .component('UAlert', Vue.defineComponent({ props: ['title'], setup: (p, { attrs, slots }) => () => Vue.h('div', { ...attrs, role: 'alert' }, [p.title, slots.description?.()]) }))
    .component('UButton', Vue.defineComponent({ props: ['label', 'disabled', 'type'], setup: (p, { attrs }) => () => Vue.h('button', { ...attrs, type: p.type ?? 'button', disabled: p.disabled }, p.label) }))
    .component('NuxtLink', Vue.defineComponent({ props: ['to'], setup: (p, { slots }) => () => Vue.h('a', { href: String(p.to) }, slots.default?.()) }))
    .component('SharedFormSection', pass('section'))
    .component('SharedFormActions', pass('footer'))
    .component('SharedDateField', pass('input'))
    .component('SharedPageState', pass('div'))
    .component('FxRevaluationSummary', pass('div'))
    .component('FxRevaluationLines', pass('div'))
  return await renderToString(app)
}

describe('FxRevaluationPreview', () => {
  it('posts the preview date and basis digest and emits saved with the new run id', async () => {
    mocks.post.mockResolvedValue({ id: 42 })
    const { state, emitted } = mountPreview()
    await state.submit()
    expect(mocks.post).toHaveBeenCalledExactlyOnceWith({ date: '2026-11-30', basis_digest: DIGEST })
    expect(emitted).toEqual([['saved', 42]])
  })

  it('reloads the preview on a 409 fx_revaluation_changed refusal', async () => {
    mocks.post.mockRejectedValue(new ApiError(409, 'fx_revaluation_changed', 'stale digest'))
    const { state, emitted } = mountPreview()
    await state.submit()
    expect(mocks.refetch).toHaveBeenCalledOnce()
    expect(state.failure.value).toBe('financeCurrency.errors.fx_revaluation_changed')
    expect(emitted).toEqual([])
  })

  it('blocks posting and offers fix links for missing rate and exchange config blockers', async () => {
    const blockedPreview: FxPreviewData = {
      ...BASE_PREVIEW,
      blockers: [
        { code: 'missing_exchange_rate', details: { currencies: ['USD'] } },
        { code: 'exchange_config_missing', details: { field: 'currency_exchange_journal_id' } },
      ],
    }
    const { state } = mountPreview({ preview: blockedPreview })
    expect(state.blocked.value).toBe(true)
    expect(state.blockerRows.value.map(row => row.link?.to)).toEqual([
      '/settings/apps/finance/currencies/USD',
      '/settings/apps/finance?tab=accounts#setup-fiscal',
    ])
    await state.submit()
    expect(mocks.post).not.toHaveBeenCalled()
    const html = await renderMarkup({ preview: blockedPreview })
    expect(html).toContain('data-testid="finance-fx-blockers"')
    expect(html).toMatch(/<button\b[^>]*data-testid="finance-fx-post"[^>]*disabled/)
  })

  it('disables posting when finance.entries.post is missing and shows the reason', async () => {
    const { state } = mountPreview({ capabilities: ['finance.currency.read', 'finance.currency.manage'] })
    expect(state.canPost.value).toBe(false)
    await state.submit()
    expect(mocks.post).not.toHaveBeenCalled()
    const html = await renderMarkup({ capabilities: ['finance.currency.read', 'finance.currency.manage'] })
    expect(html).toContain('data-testid="finance-fx-post-forbidden"')
    expect(html).toMatch(/<button\b[^>]*data-testid="finance-fx-post"[^>]*disabled/)
  })

  it('updates the URL query when the date changes', () => {
    const { state } = mountPreview()
    state.setDate('2026-10-31')
    expect(mocks.replace).toHaveBeenCalledWith({
      path: '/finance/accounting/fx-revaluations/new',
      query: { date: '2026-10-31' },
    })
  })
})
