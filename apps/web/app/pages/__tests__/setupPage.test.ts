import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { SETUP_STEP_KEYS, SetupProgressSchema, type SetupOutcome, type SetupProgressChange } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as setupSteps from '../../composables/setup/setupSteps'

const file = resolve(import.meta.dirname, '../setup.vue')

const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, label: { type: String, default: '' }, loading: { type: Boolean, default: false }, disabled: { type: Boolean, default: false } },
  setup: (props, { attrs }) => () => Vue.h(props.to ? 'a' : 'button', {
    ...attrs,
    href: props.to || undefined,
    'data-loading': props.loading ? 'true' : undefined,
    disabled: props.to ? undefined : props.disabled || undefined,
  }, props.label),
})
const SharedPageContainer = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('main', attrs, slots.default?.()) })
const SharedPageHeader = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: { type: String, default: '' }, description: { type: String, default: '' } },
  setup: (props, { slots }) => () => Vue.h('header', [Vue.h('h1', props.title), Vue.h('p', props.description), slots.actions?.()]),
})
const SharedPageState = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const SharedEmptyState = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: { type: String, default: '' }, description: { type: String, default: '' }, bordered: { type: Boolean, default: false }, compact: { type: Boolean, default: false } },
  setup: (props, { attrs, slots }) => () => Vue.h('section', { ...attrs, 'data-bordered': props.bordered ? 'true' : undefined, 'data-compact': props.compact ? 'true' : undefined }, [props.title, props.description, slots.action?.()]),
})
const SharedProgress = Vue.defineComponent({ props: { value: { type: Number, default: 0 } }, setup: props => () => Vue.h('div', { 'data-progress': props.value }) })
const SetupStepItemStub = Vue.defineComponent({
  props: {
    stepKey: { type: String, required: true },
    index: { type: Number, required: true },
    outcome: { type: String as Vue.PropType<SetupOutcome | null>, default: null },
    busy: { type: Boolean, default: false },
    loadingAction: { type: String as Vue.PropType<SetupOutcome | 'reopen' | null>, default: null },
    disabled: { type: Boolean, default: false },
  },
  emits: ['change'],
  setup: props => () => Vue.h('li', {
    'data-testid': `step-stub-${props.stepKey}`,
    'data-index': props.index,
    'data-disabled': props.disabled ? 'true' : 'false',
    'data-loading-action': props.loadingAction ?? '',
    'data-busy': props.busy ? 'true' : 'false',
  }),
})

const messages = {
  'app.productName': 'ليوان',
  'setup.title': 'إعداد ليوان',
  'setup.description': 'سبع خطوات قصيرة',
  'setup.progress': '{done} من {total} خطوات',
  'setup.progressLabel': 'تقدّم الإعداد',
  'setup.actions.openInteractive': 'افتح المعالج التفاعلي',
  'setup.actions.finish': 'إنهاء الإعداد',
  'setup.actions.finishAndGoHome': 'إنهاء الإعداد والانتقال إلى يومي',
  'setup.actions.reopenWizard': 'إعادة فتح الإعداد',
  'setup.actions.goHome': 'الانتقال إلى يومي',
  'setup.complete.title': 'اكتملت جميع خطوات الإعداد',
  'setup.complete.description': 'أصبح ليوان جاهزًا',
  'setup.closed.title': 'أُنهي الإعداد',
  'setup.closed.description': 'أعد فتح الإعداد من الأعلى',
  'setup.branch.title': 'الإعداد غير متاح في الفرع',
  'setup.branch.description': 'يخص الشركة الرئيسية',
  'setup.failed': 'تعذّر حفظ التغيير.',
}

const makeProgress = (outcomes: Array<SetupOutcome | null>, closed_at: string | null = null) => SetupProgressSchema.parse({
  steps: SETUP_STEP_KEYS.map((key, index) => ({ key, outcome: outcomes[index] ?? null, recorded_by: null, recorded_at: null })),
  closed_at,
  complete: outcomes.length === SETUP_STEP_KEYS.length && outcomes.every(value => value !== null),
})

const rootAdmin = {
  is_root_company: true,
  capabilities: ['settings.company.manage', 'settings.company.read', 'access.users.read', 'inbox.channels.manage', 'customers.read'],
  platform: { readable_features: ['inbox.enabled', 'inbox.whatsapp', 'customers.enabled'], writable_features: ['inbox.enabled', 'inbox.whatsapp', 'customers.enabled'], state: 'active', read_only: false },
}

async function renderPage(opts: {
  me?: Record<string, unknown>
  progress?: ReturnType<typeof makeProgress> | undefined
  isError?: boolean
  isPending?: boolean
  isSaas?: boolean
  mutate?: ReturnType<typeof vi.fn>
} = {}) {
  const usePageHeader = vi.fn()
  const useHead = vi.fn()
  const navigateTo = vi.fn()
  const useSetupProgress = vi.fn((_enabled: () => boolean) => ({
    data: Vue.ref(opts.progress),
    isLoading: Vue.ref(false),
    error: Vue.ref(null),
    refetch: vi.fn(),
  }))
  const mutate = opts.mutate ?? vi.fn()
  const useChangeSetupProgress = () => ({
    mutate,
    isPending: Vue.ref(opts.isPending ?? false),
    isError: Vue.ref(opts.isError ?? false),
  })
  const html = await renderShared(file, {}, {}, {
    messages,
    stubs: { ...DEFAULT_STUBS, UButton, SharedPageContainer, SharedPageHeader, SharedPageState, SharedEmptyState, SharedProgress },
    globals: {
      useMe: () => ({ me: Vue.ref(opts.me ?? rootAdmin), ready: Promise.resolve() }),
      usePageHeader,
      useHead,
      navigateTo,
    },
    modules: {
      '@/components/setup/SetupStepItem.vue': { __esModule: true, default: SetupStepItemStub },
      '@/composables/setup/setupSteps': setupSteps,
      '@/composables/setup/useSetupProgress': { useSetupProgress, useChangeSetupProgress },
      '@/composables/setup/useSetupWizard': { useSetupWizard: () => ({ openWizard: vi.fn() }), isSetupSaas: () => opts.isSaas ?? true },
    },
  })
  return { html, usePageHeader, useHead, navigateTo, useSetupProgress, mutate }
}

describe('setup page', () => {
  it('offers only the app picker for a demo even with cached business setup progress', async () => {
    const { html, useSetupProgress, mutate } = await renderPage({ me: { ...rootAdmin, platform: { is_demo: true } }, progress: makeProgress([]) })
    expect(html).toContain('setup-demo-open')
    expect(html).not.toContain('step-stub-company')
    expect(html).not.toContain('setup-toggle-closed')
    expect(useSetupProgress.mock.calls[0]![0]()).toBe(false)
    expect(mutate).not.toHaveBeenCalled()
  })
  it('sets page header and document title and renders all 7 steps indexed 1..7', async () => {
    const { html, usePageHeader, useHead } = await renderPage({ progress: makeProgress(['done', 'skipped', null, null, null, null, null]) })
    expect((usePageHeader.mock.calls[0] as [() => string])[0]()).toBe('إعداد ليوان')
    expect((useHead.mock.calls[0] as [() => { title: string }])[0]()).toEqual({ title: 'إعداد ليوان — ليوان' })
    expect(html).toContain('2 من 7 خطوات')
    expect(html).toContain('data-testid="step-stub-company" data-index="1"')
    expect(html).toContain('data-testid="step-stub-apps" data-index="2"')
    expect(html).toContain('data-testid="step-stub-capacity" data-index="3"')
    expect(html).toContain('data-testid="step-stub-access" data-index="4"')
    expect(html).toContain('data-testid="step-stub-team" data-index="5"')
    expect(html).toContain('data-testid="step-stub-channels" data-index="6"')
    expect(html).toContain('data-testid="step-stub-contacts" data-index="7"')
    expect(html).toContain('data-testid="setup-open-wizard"')
    expect(html).not.toContain('setup-complete')
    expect(html).not.toContain('setup-closed')
  })

  it('shows the completion alert with finish-and-go-home CTA when all 7 steps are handled while open', async () => {
    const { html } = await renderPage({ progress: makeProgress(['done', 'skipped', 'done', 'done', 'done', 'done', 'done']) })
    expect(html).toContain('data-testid="setup-complete"')
    expect(html).toContain('اكتملت جميع خطوات الإعداد')
    expect(html).toContain('data-testid="setup-finish-home"')
    expect(html).toContain('إنهاء الإعداد والانتقال إلى يومي')
  })

  it('shows the closed state with a Today link and disables step mutations while closed', async () => {
    const { html } = await renderPage({ progress: makeProgress(['done', null, null, null, null, null, null], '2026-11-20T10:00:00Z') })
    expect(html).toContain('data-testid="setup-closed"')
    expect(html).toContain('data-testid="setup-closed-home"')
    expect(html).toMatch(/href="\/"[^>]*>الانتقال إلى يومي/)
    expect(html).toContain('data-testid="step-stub-company" data-index="1" data-disabled="true"')
    expect(html).not.toContain('data-testid="setup-open-wizard"')
    expect(html).not.toContain('data-testid="setup-complete"')
  })

  it('renders a bordered empty state with a Today link in a branch session and skips fetching progress', async () => {
    const { html, useSetupProgress } = await renderPage({ me: { ...rootAdmin, is_root_company: false } })
    expect(useSetupProgress.mock.calls[0]![0]()).toBe(false)
    expect(html).toContain('data-testid="setup-branch"')
    expect(html).toContain('data-bordered="true"')
    expect(html).toContain('data-testid="setup-branch-home"')
    expect(html).toMatch(/href="\/"[^>]*>الانتقال إلى يومي/)
  })

  it('renders a UAlert with role="alert" when saving fails', async () => {
    const { html } = await renderPage({ progress: makeProgress([]), isError: true })
    expect(html).toContain('data-testid="setup-failed"')
    expect(html).toContain('role="alert"')
    expect(html).toContain('تعذّر حفظ التغيير.')
  })

  it('hides out-of-plan steps and computes progress over visible steps only', async () => {
    const crmOnly = {
      ...rootAdmin,
      platform: { readable_features: ['crm.enabled'], writable_features: ['crm.enabled'], state: 'active', read_only: false },
    }
    const { html } = await renderPage({ me: crmOnly, progress: makeProgress(['done', 'done', 'done', 'done', 'done', null, null]) })
    expect(html).toContain('5 من 5 خطوات')
    expect(html).toContain('data-testid="step-stub-company" data-index="1"')
    expect(html).toContain('data-testid="step-stub-capacity" data-index="3"')
    expect(html).toContain('data-testid="step-stub-team" data-index="5"')
    expect(html).not.toContain('step-stub-channels')
    expect(html).not.toContain('step-stub-contacts')
    expect(html).toContain('data-testid="setup-complete"')

    const nonSaas = await renderPage({ me: crmOnly, isSaas: false, progress: makeProgress(['done', 'done', null, 'done', 'done', null, null]) })
    expect(nonSaas.html).toContain('4 من 4 خطوات')
    expect(nonSaas.html).not.toContain('step-stub-capacity')
    expect(nonSaas.html).toContain('data-testid="step-stub-team" data-index="4"')
    expect(nonSaas.html).toContain('data-testid="setup-complete"')
  })

  it('tracks the clicked action for loading while pending and navigates home after finishAndGoHome succeeds', async () => {
    const mutateCalls: Array<{ body: SetupProgressChange; resolve: () => void }> = []
    const isPending = Vue.ref(false)
    const navigateTo = vi.fn()
    const buttons = new Map<string, { onClick?: () => void; loading: boolean; disabled: boolean }>()
    const CapturingButton = Vue.defineComponent({
      inheritAttrs: false,
      props: { to: { type: String, default: '' }, label: { type: String, default: '' }, loading: { type: Boolean, default: false }, disabled: { type: Boolean, default: false } },
      setup: (props, { attrs }) => () => {
        const testid = String(attrs['data-testid'] ?? '')
        if (testid) buttons.set(testid, { onClick: attrs.onClick as (() => void) | undefined, loading: props.loading, disabled: props.disabled })
        return Vue.h(props.to ? 'a' : 'button', { ...attrs, href: props.to || undefined }, props.label)
      },
    })
    const stepEmitters = new Map<string, (outcome: SetupOutcome | null) => void>()
    const stepStates = new Map<string, { loadingAction: SetupOutcome | 'reopen' | null; busy: boolean }>()
    const CapturingStep = Vue.defineComponent({
      props: {
        stepKey: { type: String, required: true },
        index: { type: Number, required: true },
        outcome: { type: String as Vue.PropType<SetupOutcome | null>, default: null },
        busy: { type: Boolean, default: false },
        loadingAction: { type: String as Vue.PropType<SetupOutcome | 'reopen' | null>, default: null },
        disabled: { type: Boolean, default: false },
      },
      emits: ['change'],
      setup: (props, { emit }) => () => {
        stepStates.set(props.stepKey, { loadingAction: props.loadingAction, busy: props.busy })
        stepEmitters.set(props.stepKey, (outcome: SetupOutcome | null) => emit('change', outcome))
        return Vue.h('li', { 'data-testid': `step-stub-${props.stepKey}` })
      },
    })
    const progress = Vue.ref(makeProgress(['done', 'done', 'done', 'done', 'done', 'done', 'done']))
    const comp = loadShared(file, {
      messages,
      stubs: { ...DEFAULT_STUBS, UButton: CapturingButton, SharedPageContainer, SharedPageHeader, SharedPageState, SharedEmptyState, SharedProgress },
      globals: {
        useMe: () => ({ me: Vue.ref(rootAdmin), ready: Promise.resolve() }),
        usePageHeader: vi.fn(),
        useHead: vi.fn(),
        navigateTo,
      },
      modules: {
        '@/components/setup/SetupStepItem.vue': { __esModule: true, default: CapturingStep },
        '@/composables/setup/setupSteps': setupSteps,
        '@/composables/setup/useSetupWizard': { useSetupWizard: () => ({ openWizard: vi.fn() }), isSetupSaas: () => true },
        '@/composables/setup/useSetupProgress': {
          useSetupProgress: () => ({ data: progress, isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
          useChangeSetupProgress: () => ({
            mutate: (body: SetupProgressChange, options?: { onSuccess?: () => void; onSettled?: () => void }) => {
              isPending.value = true
              let finish!: () => void
              const deferred = new Promise<void>(resolve => { finish = resolve })
              void deferred.then(() => {
                options?.onSuccess?.()
                isPending.value = false
                options?.onSettled?.()
              })
              mutateCalls.push({ body, resolve: finish })
            },
            isPending,
            isError: Vue.ref(false),
          }),
        },
      },
    })
    interface HostNode { children: HostNode[]; parent: HostNode | null }
    const makeNode = (): HostNode => ({ children: [], parent: null })
    const renderer = Vue.createRenderer<HostNode, HostNode>({
      patchProp() {},
      insert(child, parent, anchor) {
        if (child.parent) {
          const prev = child.parent.children.indexOf(child)
          if (prev >= 0) child.parent.children.splice(prev, 1)
        }
        child.parent = parent
        const idx = anchor ? parent.children.indexOf(anchor) : -1
        if (idx >= 0) parent.children.splice(idx, 0, child)
        else parent.children.push(child)
      },
      remove(child) {
        if (!child.parent) return
        const i = child.parent.children.indexOf(child)
        if (i >= 0) child.parent.children.splice(i, 1)
        child.parent = null
      },
      createElement: makeNode,
      createText: makeNode,
      createComment: makeNode,
      setText() {},
      setElementText() {},
      parentNode: node => node.parent,
      nextSibling: node => {
        if (!node.parent) return null
        const i = node.parent.children.indexOf(node)
        return i >= 0 ? (node.parent.children[i + 1] ?? null) : null
      },
    })
    let resolved!: () => void
    const mounted = new Promise<void>(resolve => { resolved = resolve })
    const app = renderer.createApp({ render: () => Vue.h(Vue.Suspense, { onResolve: resolved }, { default: () => Vue.h(comp) }) })
    for (const [tag, stub] of Object.entries({ ...DEFAULT_STUBS, UButton: CapturingButton, SharedPageContainer, SharedPageHeader, SharedPageState, SharedEmptyState, SharedProgress })) {
      app.component(tag, stub)
    }
    app.mount(makeNode())
    await mounted
    await Vue.nextTick()

    try {
      expect(buttons.get('setup-finish-home')).toMatchObject({ loading: false, disabled: false })
      expect(buttons.get('setup-toggle-closed')).toMatchObject({ loading: false, disabled: false })

      // Click finishAndGoHome: while deferred promise is pending, only setup-finish-home shows loading=true.
      buttons.get('setup-finish-home')!.onClick!()
      await Vue.nextTick()
      expect(mutateCalls).toHaveLength(1)
      expect(mutateCalls[0]!.body).toEqual({ closed: true })
      expect(buttons.get('setup-finish-home')).toMatchObject({ loading: true, disabled: true })
      expect(buttons.get('setup-toggle-closed')).toMatchObject({ loading: false, disabled: true })
      for (const key of SETUP_STEP_KEYS) {
        expect(stepStates.get(key)).toEqual({ loadingAction: null, busy: true })
      }

      // Concurrent click while pending is ignored.
      buttons.get('setup-toggle-closed')!.onClick!()
      expect(mutateCalls).toHaveLength(1)

      // Resolving navigates to `/` and clears loading/disabled state.
      mutateCalls[0]!.resolve()
      await Promise.resolve()
      await Vue.nextTick()
      expect(navigateTo).toHaveBeenCalledWith('/')
      expect(buttons.get('setup-finish-home')).toMatchObject({ loading: false, disabled: false })
      expect(buttons.get('setup-toggle-closed')).toMatchObject({ loading: false, disabled: false })

      // Step mutation: while deferred promise is pending, only the clicked step receives loadingAction.
      stepEmitters.get('company')!('skipped')
      await Vue.nextTick()
      expect(mutateCalls).toHaveLength(2)
      expect(mutateCalls[1]!.body).toEqual({ step: 'company', outcome: 'skipped' })
      expect(stepStates.get('company')).toEqual({ loadingAction: 'skipped', busy: true })
      expect(stepStates.get('channels')).toEqual({ loadingAction: null, busy: true })
      expect(stepStates.get('team')).toEqual({ loadingAction: null, busy: true })
      expect(stepStates.get('contacts')).toEqual({ loadingAction: null, busy: true })
      expect(buttons.get('setup-finish-home')).toMatchObject({ loading: false, disabled: true })
      expect(buttons.get('setup-toggle-closed')).toMatchObject({ loading: false, disabled: true })

      // Resolving clears step loadingAction and busy.
      mutateCalls[1]!.resolve()
      await Promise.resolve()
      await Vue.nextTick()
      expect(stepStates.get('company')).toEqual({ loadingAction: null, busy: false })
    } finally {
      app.unmount()
    }
  })
})
