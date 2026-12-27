import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { queryText } from '../../utils/routeQuery'
import * as subscriptionUtils from '../../utils/subscription'

// Compiles and executes the real `/subscription/change` page script with resolved `useAsyncData` so `?add=`
// initialization, cadence defaults, and `SharedUnsavedChanges` dirty-state behavior are verified end to end.
const filename = resolve(import.meta.dirname, '../subscription/change.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (source: string) => source.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const script = stripImports(compileScript(descriptor, { id: 'subscription-change' }).content).replaceAll('import.meta.client', 'true').replace('export default', 'return')
const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'subscription-change', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
const render = new Function('Vue', transpile(template.code))(Vue)

const sar = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const M = { unit: 'month' as const, count: 1 }
const Y = { unit: 'year' as const, count: 1 }
const Q = { unit: 'month' as const, count: 3 }

const catalogFixture = () => ({
  plans: [
    {
      id: 'plan-1',
      name: 'LiwanOS',
      included_bundle_revision_ids: ['b-included'],
      optional_bundle_revision_ids: ['b-crm', 'b-hr', 'b-annual-only'],
      included_users: 3,
      included_storage_mb: 20480,
      storage_step_mb: 10240,
      storage_step_threshold_mb: 102400,
      storage_large_step_mb: 102400,
      included_extra_branches: 0,
      trial_days: 14,
      prices: [{ cadence: M, amount: sar(10000) }, { cadence: Y, amount: sar(100000) }],
      user_prices: [{ cadence: M, amount: sar(2000) }, { cadence: Y, amount: sar(20000) }],
      storage_prices: [{ cadence: M, amount: sar(500) }, { cadence: Y, amount: sar(5000) }],
    },
  ],
  bundles: [
    { id: 'b-included', name: 'Included', prices: [{ cadence: M, amount: sar(0) }, { cadence: Y, amount: sar(0) }] },
    { id: 'b-crm', name: 'CRM', prices: [{ cadence: M, amount: sar(15000) }, { cadence: Y, amount: sar(150000) }] },
    { id: 'b-hr', name: 'HR', prices: [{ cadence: M, amount: sar(20000) }, { cadence: Y, amount: sar(200000) }] },
    { id: 'b-annual-only', name: 'Annual Only', prices: [{ cadence: Y, amount: sar(120000) }] },
  ],
})

const subscriberFixture = (overrides: Record<string, unknown> = {}) => ({
  id: 'sub-1',
  revision: 2,
  state: 'active',
  trial_ends_at: null,
  trial_outcome: null,
  pending_free_base_lock: null,
  applied: {
    plan_revision_id: 'plan-1',
    cadence: Y,
    bundle_revision_ids: ['b-crm'],
    extra_branch_count: 1,
    entitlement: { features: { 'users.limit': 5, 'storage.limit_mb': 30720 } },
    ...(overrides.applied as Record<string, unknown> | undefined),
  },
  ...overrides,
})

type PageState = Record<string, Vue.Ref> & { runPreview: () => Promise<void>; accept: () => Promise<void> }
type PageApi = Record<'preview' | 'quote' | 'accept', ReturnType<typeof vi.fn>>
type ChangePageOptions = {
  sub: Record<string, unknown> | null; add?: string; capabilities?: string[]; rootCompany?: boolean; onboardingAvailable?: boolean
  /** Works the mounted page before it is rendered and stopped. */
  act?: (state: PageState, api: PageApi) => Promise<void>
}
async function mountChangePage(options: ChangePageOptions = { sub: null }) {
  const capabilities = options.capabilities ?? ['subscription.read', 'subscription.manage', 'billing.read']
  const api = {
    catalog: vi.fn(async () => ({ ...catalogFixture(), onboarding_available: options.onboardingAvailable ?? false })),
    subscription: vi.fn(async () => {
      if (options.sub === null) throw { statusCode: 404 }
      return options.sub
    }),
    trialEndPreview: vi.fn(async () => null),
    preview: vi.fn(async () => null),
    quote: vi.fn(async () => null),
    accept: vi.fn(async () => null),
    done: vi.fn(),
  }
  const bindings = {
    ...subscriptionUtils,
    cadenceLabel,
    formatCommercialMoney,
    queryText,
    payPath: (id: string) => `/subscription/pay/${id}`,
    _defineComponent: Vue.defineComponent,
    _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    ref: Vue.ref,
    computed: Vue.computed,
    watch: Vue.watch,
    nextTick: Vue.nextTick,
    onMounted: () => {},
    onBeforeUnmount: () => {},
    definePageMeta: () => {},
    navigateTo: vi.fn(),
    useRoute: () => ({ query: options.add !== undefined ? { add: options.add } : {} }),
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }),
    useHydrated: () => Vue.ref(true),
    useSubscriptionApi: () => api,
    useCustomerCapabilities: () => ({ can: (capability: string) => capabilities.includes(capability), readOnly: Vue.ref(false), rootCompany: Vue.ref(options.rootCompany ?? true), vendorSupport: Vue.ref(false) }),
    useAsyncData: async (_key: unknown, fn: () => Promise<unknown>) => {
      const data = Vue.ref<unknown>(null)
      const error = Vue.ref<unknown>(null)
      const pending = Vue.ref(false)
      const refresh = vi.fn(async () => { data.value = await fn() })
      await refresh()
      return { data, error, pending, refresh }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = await scope.run(() => component.setup({}, { expose: () => {} }))
  await Vue.nextTick()
  await Vue.nextTick()
  await options.act?.(state, api)

  const app = Vue.createSSRApp(Vue.defineComponent({
    setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))),
    render,
  }))
  for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({
      name,
      inheritAttrs: false,
      setup(_, { attrs, slots }) {
        const checked = attrs.modelValue ?? attrs['model-value']
        return () => Vue.h('div', {
          'data-component': name,
          'data-label': attrs.label as string | undefined,
          'data-testid': attrs['data-testid'] as string | undefined,
          'data-help': attrs.help as string | undefined,
          'data-text': [attrs.title, attrs.description].filter(Boolean).join(' ') || undefined,
          'data-checked': checked !== undefined ? String(checked) : undefined,
          'data-dirty': attrs.dirty !== undefined ? String(attrs.dirty) : undefined,
        }, [slots.default?.(), slots.actions?.()])
      },
    }))
  }
  const html = await renderToString(app)
  const snapshot = {
    planId: state.planId.value as string,
    cadenceKey: state.cadenceKey.value as string,
    cadences: (state.cadenceOptions.value as { value: string }[]).map(option => option.value),
    bundleIds: [...(state.bundleIds.value as string[])],
    dirty: state.dirty.value as boolean,
    body: state.body.value as Record<string, unknown> | null,
    html,
  }
  scope.stop()
  return snapshot
}

describe('/subscription/change ?add= pre-selection', () => {
  it('initializes cadence and pre-selects a valid ?add= bundle cleanly for a first-time buyer with dirty=false', async () => {
    const res = await mountChangePage({ sub: null, add: 'b-hr' })
    expect(res.planId).toBe('plan-1')
    expect(res.cadenceKey).toBe('month:1')
    expect(res.bundleIds).toEqual(['b-hr'])
    expect(res.dirty).toBe(false)
    expect(res.body).toMatchObject({ kind: 'new', plan_revision_id: 'plan-1', bundle_revision_ids: ['b-hr'], cadence: M })
    expect(res.html).toContain('data-component="SharedUnsavedChanges" data-dirty="false"')
    expect(res.html).toMatch(/data-component="UCheckbox" data-label="HR[^"]*" data-checked="true"/)
  })

  it('offers no trial start to a workspace without a subscription', async () => {
    const res = await mountChangePage({ sub: null })
    expect(res.html).toContain('subscription.change.continue')
    expect(res.html).not.toContain('subscription.trial.')
  })

  it('sends a branch session to the root company instead of a generic refusal', async () => {
    const res = await mountChangePage({ sub: subscriberFixture(), capabilities: ['subscription.read', 'branches.manage'], rootCompany: false })
    expect(res.html).toContain('change-root-company-required')
    expect(res.html).not.toContain('data-component="SharedForbiddenState"')
  })

  it('preserves existing applied bundles and adds a valid ?add= bundle for an existing subscriber with dirty=false', async () => {
    const res = await mountChangePage({ sub: subscriberFixture(), add: 'b-hr' })
    expect(res.cadenceKey).toBe('year:1')
    expect(res.bundleIds).toEqual(['b-crm', 'b-hr'])
    expect(res.dirty).toBe(false)
    expect(res.body).toMatchObject({ kind: 'change', bundle_revision_ids: ['b-crm', 'b-hr'], cadence: Y })
  })

  it('offers a subscriber the applied billing cycle only, and a first-time buyer every priced one', async () => {
    const subscriber = await mountChangePage({ sub: subscriberFixture() })
    expect(subscriber.cadences).toEqual(['year:1'])
    expect(subscriber.html).toContain('data-help="subscription.change.cadenceLocked"')
    expect(subscriber.html).not.toContain('change-cadence-unpriced')
    const buyer = await mountChangePage({ sub: null })
    expect(buyer.cadences).toEqual(['month:1', 'year:1'])
    expect(buyer.html).not.toContain('subscription.change.cadenceLocked')
  })

  it('keeps the applied cadence, asks for no price and says to contact us when the plan has no price for it', async () => {
    const withdrawn = subscriberFixture({
      applied: {
        plan_revision_id: 'plan-withdrawn',
        cadence: Q,
        bundle_revision_ids: ['b-crm'],
        extra_branch_count: 0,
        entitlement: { features: { 'users.limit': 3, 'storage.limit_mb': 20480 } },
      },
    })
    const res = await mountChangePage({ sub: withdrawn, add: 'b-hr' })
    expect(res.planId).toBe('plan-1')
    expect(res.cadenceKey).toBe('month:3')
    expect(res.cadences).toEqual([])
    expect(res.body).toBeNull()
    expect(res.dirty).toBe(false)
    expect(res.html).toMatch(/data-testid="change-cadence-unpriced" data-text="subscription\.change\.cadenceUnpriced subscription\.change\.cadenceLocked"/)
  })

  it('ignores unknown, unpriced-for-cadence, and already-included ?add= ids safely with dirty=false', async () => {
    const unknown = await mountChangePage({ sub: null, add: 'b-does-not-exist' })
    expect(unknown.cadenceKey).toBe('month:1')
    expect(unknown.bundleIds).toEqual([])
    expect(unknown.dirty).toBe(false)

    // First-time buyer defaults to month:1 where b-annual-only has no price.
    const unpriced = await mountChangePage({ sub: null, add: 'b-annual-only' })
    expect(unpriced.cadenceKey).toBe('month:1')
    expect(unpriced.bundleIds).toEqual([])
    expect(unpriced.dirty).toBe(false)

    const included = await mountChangePage({ sub: subscriberFixture(), add: 'b-included' })
    expect(included.bundleIds).toEqual(['b-crm'])
    expect(included.dirty).toBe(false)
  })
})

it('offers assisted onboarding only when the catalog enables it for a first order', async () => {
  expect((await mountChangePage({ sub: null, onboardingAvailable: false })).html).not.toContain('subscription.change.onboardingChoice')
  expect((await mountChangePage({ sub: null, onboardingAvailable: true })).html).toContain('subscription.change.onboardingChoice')
  expect((await mountChangePage({ sub: subscriberFixture(), onboardingAvailable: true })).html).not.toContain('subscription.change.onboardingChoice')
})

it('drops a price answered during the debounce, which priced the quantities before the edit', async () => {
  await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
    const answers: Array<(quote: unknown) => void> = []
    api.preview.mockImplementation(() => new Promise(resolve => { answers.push(resolve) }))
    const earlier = state.runPreview()
    state.users!.value += 1
    await Vue.nextTick()
    answers[0]!({ id: 'earlier-quantities' })
    await earlier
    expect(state.quote!.value).toBeNull()
    const current = state.runPreview()
    answers[1]!({ id: 'current-quantities' })
    await current
    expect(state.quote!.value).toEqual({ id: 'current-quantities' })
    expect(state.previewPending!.value).toBe(false)
  } })
})

describe('Continue orders only the total on the screen', () => {
  const priced = (id: string, minor: number) => ({ id, bundle_revision_ids: [], lines: [], due_now: sar(minor), next_renewal: sar(minor), expires_at: '2099-01-01T00:00:00.000Z' })
  const order = { order: { id: 'order-1', payment_state: 'awaiting_payment' } }
  /** Shows `total`, presses Continue, and leaves the persisted quote unanswered. */
  async function pressContinue(state: PageState, api: PageApi, total: number) {
    let answer!: { resolve: (quote: unknown) => void; reject: (cause: unknown) => void }
    api.preview.mockResolvedValue(priced('shown', total)); api.accept.mockResolvedValue(order)
    api.quote.mockImplementation(() => new Promise((resolve, reject) => { answer = { resolve, reject } }))
    await state.runPreview()
    const pressed = state.accept()
    return { pressed, answer }
  }
  const edit = async (state: PageState) => { state.users!.value += 1; await Vue.nextTick() }

  it.each([['at another price', 90000], ['at the price it had', 50000]])('places no order when the form is edited before the quote answers %s', async (_case, minor) => {
    await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
      const { pressed, answer } = await pressContinue(state, api, 50000)
      await edit(state)
      answer.resolve(priced('earlier-selection', minor)); await pressed
      expect(api.accept).not.toHaveBeenCalled()
      expect([state.quote!.value, state.notice!.value, state.busy!.value]).toEqual([null, null, false])
    } })
  })
  it('keeps the newer total when the quote of the earlier selection answers with a changed price', async () => {
    await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
      const { pressed, answer } = await pressContinue(state, api, 50000)
      await edit(state)
      api.preview.mockResolvedValue(priced('newer-selection', 60000)); await state.runPreview()
      answer.resolve(priced('earlier-selection', 90000)); await pressed
      expect(state.quote!.value).toMatchObject({ id: 'newer-selection' })
      expect(state.notice!.value).toBeNull()
      expect(api.accept).not.toHaveBeenCalled()
    } })
  })
  it('does not show the refusal of an earlier selection on the edited form', async () => {
    await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
      const { pressed, answer } = await pressContinue(state, api, 50000)
      await edit(state)
      answer.reject({ statusCode: 422, data: { code: 'storage_step_invalid' } }); await pressed
      expect(state.notice!.value).toBeNull()
    } })
  })
  it('shows a changed price first, and orders it only when Continue is pressed on it', async () => {
    await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
      const first = await pressContinue(state, api, 50000)
      first.answer.resolve(priced('changed', 90000)); await first.pressed
      expect(state.notice!.value).toBe('changed')
      expect(state.quote!.value).toMatchObject({ id: 'changed' })
      expect(api.accept).not.toHaveBeenCalled()
      api.quote.mockResolvedValue(priced('confirmed', 90000))
      await state.accept()
      expect(api.accept).toHaveBeenCalledExactlyOnceWith(expect.any(String), expect.objectContaining({ quote_id: 'confirmed' }))
    } })
  })
  it('orders nothing while no total is shown', async () => {
    await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
      await state.accept()
      expect(api.quote).not.toHaveBeenCalled(); expect(api.accept).not.toHaveBeenCalled()
    } })
  })
  it('still reports a failed order after an edit', async () => {
    await mountChangePage({ sub: subscriberFixture(), act: async (state, api) => {
      const { pressed, answer } = await pressContinue(state, api, 50000)
      let fail!: (cause: unknown) => void
      api.accept.mockImplementation(() => new Promise((_resolve, reject) => { fail = reject }))
      answer.resolve(priced('same', 50000))
      await vi.waitFor(() => expect(api.accept).toHaveBeenCalled())
      await edit(state)
      fail({ statusCode: 503 }); await pressed
      expect(state.notice!.value).toBe('failed')
    } })
  })
})
